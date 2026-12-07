"""Session recorder for collecting telemetry logs and screenshots for v5 training.

Organizes each run into:
    recordings/session_YYYYMMDD_HHMMSS/
        chops.csv                # Per-chop telemetry (timing, RGB/LAB, ratios, queue, key, guard)
        rounds.csv               # Per-round summary (chops, duration, end_reason, avg dt, etc.)
        session_summary.json     # Overall session stats + config snapshot
        round_001_chops_042_<reason>/
            init_full.jpg        # Raw full-screen capture at round start
            init_annotated.jpg   # Full-screen capture with all ROIs drawn (for calibration check)
            gameover_full.jpg    # Raw full-screen capture at Game Over popup (if detected)
            metadata.json        # Structured step-by-step data for the last N chops
            raw/                 # Clean un-annotated frames for retraining / offline replay
            annotated/           # Annotated frames with boxes, ratios, queue, key, timer
            samples/             # Optional periodic raw frames during the round
"""

from collections import deque
import csv
from datetime import datetime
import json
from pathlib import Path
import shutil
import time
from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from detector import norm_to_px

CHOP_CSV_HEADER = [
    "event",
    "round_id",
    "step",
    "elapsed_s",
    "dt_ms",
    "target_ms",
    "hold_ms",
    "timer_pct",
    "trunk_r",
    "trunk_g",
    "trunk_b",
    "trunk_L",
    "trunk_a",
    "trunk_b_lab",
    "d_trunk",
    "s6_left_pct",
    "s6_right_pct",
    "s6_branch",
    "queue",
    "key",
    "s5_left_pct",
    "s5_right_pct",
    "s6_l_p95",
    "s6_r_p95",
    "guard",
]

ROUND_CSV_HEADER = [
    "round_id",
    "started_at",
    "ended_at",
    "chops",
    "duration_s",
    "end_reason",
    "avg_dt_ms",
    "min_timer_pct",
    "last_timer_pct",
    "last_key",
    "last_queue",
    "speed_offset_ms",
    "replay_dir",
]


def draw_full_calibration_overlay(frame_bgr: np.ndarray, config: dict) -> np.ndarray:
    """Draw all configured ROIs (trunk, branches, timer bar, auto-restart buttons) on a full-screen frame."""
    vis = frame_bgr.copy()
    h, w = vis.shape[:2]

    for name, roi in config.get("rois", {}).items():
        x1, y1, x2, y2 = norm_to_px(roi, w, h)
        color = (255, 220, 0) if name.startswith("trunk") else (0, 220, 0)
        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)
        cv2.putText(vis, name, (x1, max(16, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

    t_roi = config.get("detection", {}).get("timer_bar_roi")
    if t_roi:
        x1, y1, x2, y2 = norm_to_px(t_roi, w, h)
        cv2.rectangle(vis, (x1, y1), (x2, y2), (0, 255, 255), 2)
        cv2.putText(vis, "timer_bar", (x1, max(16, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)

    ar = config.get("auto_restart", {})
    for key, col in (
        ("play_again_roi", (0, 255, 0)),
        ("close_roi", (0, 0, 255)),
        ("header_roi", (0, 128, 255)),
    ):
        if key in ar:
            x1, y1, x2, y2 = norm_to_px(ar[key], w, h)
            cv2.rectangle(vis, (x1, y1), (x2, y2), col, 2)
            cv2.putText(vis, key, (x1, max(16, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1)

    if "click_pos" in ar:
        cx = int(round(w * float(ar["click_pos"][0])))
        cy = int(round(h * float(ar["click_pos"][1])))
        cv2.drawMarker(vis, (cx, cy), (255, 0, 255), cv2.MARKER_CROSS, 18, 2)

    return vis


def _annotate_step_frame(item: Dict[str, Any]) -> np.ndarray:
    vis = item["frame"].copy()
    det = item["det"]
    for k_box in ("trunk_seg5", "trunk_seg6"):
        bx1, by1, bx2, by2 = det.boxes_px[k_box]
        cv2.rectangle(vis, (bx1, by1), (bx2, by2), (255, 220, 0), 1)
    for k_box in ("seg5_left", "seg5_right", "seg6_left", "seg6_right"):
        bx1, by1, bx2, by2 = det.boxes_px[k_box]
        col = (0, 0, 255) if getattr(det, k_box) else (0, 220, 0)
        cv2.rectangle(vis, (bx1, by1), (bx2, by2), col, 2)

    header1 = (
        f"#{item['step']:03d} {item['dt_ms']:.0f}ms T:{item['timer_pct']:.0f}% "
        f"Q:[{item['queue']}] -> {item['key']}"
    )
    if item["guard"]:
        header1 += f" [{item['guard']}]"
    header2 = (
        f"S6 L:{det.ratios['seg6_left']*100:.1f}%({det.s6_l_p95:.0f}) "
        f"R:{det.ratios['seg6_right']*100:.1f}%({det.s6_r_p95:.0f}) | "
        f"S5 L:{det.ratios['seg5_left']*100:.1f}% R:{det.ratios['seg5_right']*100:.1f}%"
    )
    cv2.rectangle(vis, (4, 4), (max(360, vis.shape[1] - 4), 60), (15, 15, 15), -1)
    cv2.putText(vis, header1, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (0, 255, 255), 1)
    cv2.putText(vis, header2, (10, 50), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1)
    return vis


class SessionRecorder:
    """Zero-lag in-RAM ring buffer + structured disk recorder for v5 analysis/training."""

    def __init__(self, app_dir: Path, config: dict, monitor_region: dict) -> None:
        self.app_dir = app_dir
        self.config = config
        self.monitor_region = dict(monitor_region)

        log_cfg = config.get("logging", {})
        self.enabled = bool(
            log_cfg.get("enabled", log_cfg.get("save_csv", False) or log_cfg.get("save_debug_frames", False))
        )
        self.save_csv = bool(log_cfg.get("save_csv", True))
        self.save_frames = bool(log_cfg.get("save_debug_frames", True))
        self.save_full_screen = bool(log_cfg.get("save_full_screen", True))
        self.pre_death_frames = max(4, int(log_cfg.get("pre_death_frames", 12)))
        self.sample_every_n = max(0, int(log_cfg.get("sample_every_n_chops", 0)))
        self.max_death_replays = max(1, int(log_cfg.get("max_death_replays", 50)))

        self.session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.recordings_root = self.app_dir / "recordings"
        self.session_dir = self.recordings_root / f"session_{self.session_id}"

        self._chops_file = None
        self._chops_writer = None
        self._rounds_file = None
        self._rounds_writer = None
        self._initialized_files = False

        # Current round RAM buffers (no disk I/O during active chopping)
        self._round_active = False
        self._round_id = 0
        self._round_started_at = ""
        self._round_start_perf = 0.0
        self._round_chops = 0
        self._round_dts: List[float] = []
        self._round_min_timer = 100.0
        self._round_last_timer = 0.0
        self._round_last_key = ""
        self._round_last_queue = ""
        self._round_init_full: Optional[np.ndarray] = None
        self._round_dumped_dir: Optional[Path] = None
        self._recent_frames: deque = deque(maxlen=self.pre_death_frames)
        self._sample_frames: List[Dict[str, Any]] = []
        self._rounds_summary: List[Dict[str, Any]] = []

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)

    def _ensure_files(self) -> None:
        if self._initialized_files:
            return
        self.session_dir.mkdir(parents=True, exist_ok=True)
        if self.save_csv:
            self._chops_file = open(
                self.session_dir / "chops.csv", "w", newline="", encoding="utf-8"
            )
            self._chops_writer = csv.writer(self._chops_file)
            self._chops_writer.writerow(CHOP_CSV_HEADER)

            self._rounds_file = open(
                self.session_dir / "rounds.csv", "w", newline="", encoding="utf-8"
            )
            self._rounds_writer = csv.writer(self._rounds_file)
            self._rounds_writer.writerow(ROUND_CSV_HEADER)
        self._initialized_files = True
        self._write_session_summary()
        print(f"[REC] Recording session to: {self.session_dir}")

    def start_round(
        self,
        round_id: int,
        start_perf: float,
        det,
        timer_pct: float,
        target_delay: float,
        seg6_branch: Optional[str],
        queue: List[Optional[str]],
        init_full_frame: Optional[np.ndarray] = None,
    ) -> None:
        self._round_active = True
        self._round_id = round_id
        self._round_started_at = datetime.now().isoformat(timespec="seconds")
        self._round_start_perf = start_perf
        self._round_chops = 0
        self._round_dts = []
        self._round_min_timer = timer_pct if timer_pct > 0 else 100.0
        self._round_last_timer = timer_pct
        self._round_last_key = ""
        self._round_last_queue = ",".join(b or "-" for b in queue)
        self._round_init_full = init_full_frame.copy() if init_full_frame is not None else None
        self._round_dumped_dir = None
        self._recent_frames.clear()
        self._sample_frames.clear()

        if not self.enabled:
            return
        self._ensure_files()

        if self._chops_writer is not None:
            tr_r, tr_g, tr_b = det.trunk6_rgb
            tL, ta, tb = det.trunk6_lab
            self._chops_writer.writerow(
                [
                    "INIT",
                    round_id,
                    0,
                    "0.000",
                    "0.0",
                    f"{target_delay * 1000.0:.1f}",
                    "0.0",
                    f"{timer_pct:.1f}",
                    tr_r,
                    tr_g,
                    tr_b,
                    f"{tL:.1f}",
                    f"{ta:.1f}",
                    f"{tb:.1f}",
                    "0.0",
                    f"{det.ratios['seg6_left'] * 100.0:.1f}",
                    f"{det.ratios['seg6_right'] * 100.0:.1f}",
                    seg6_branch or "-",
                    self._round_last_queue,
                    "",
                    f"{det.ratios['seg5_left'] * 100.0:.1f}",
                    f"{det.ratios['seg5_right'] * 100.0:.1f}",
                    f"{det.s6_l_p95:.1f}",
                    f"{det.s6_r_p95:.1f}",
                    "",
                ]
            )
            self._chops_file.flush()

    def record_chop(
        self,
        step: int,
        elapsed_s: float,
        dt_ms: float,
        planned_ms: float,
        hold_ms: float,
        timer_pct: float,
        d_trunk: float,
        det,
        seg6_branch: Optional[str],
        q_fmt: str,
        key_upper: str,
        guard_tag: str,
        frame_bgr: np.ndarray,
    ) -> None:
        self._round_chops = step
        if dt_ms > 0:
            self._round_dts.append(dt_ms)
        if timer_pct > 0:
            self._round_min_timer = min(self._round_min_timer, timer_pct)
        self._round_last_timer = timer_pct
        self._round_last_key = key_upper
        self._round_last_queue = q_fmt

        if not self.enabled:
            return
        self._ensure_files()

        tr_r, tr_g, tr_b = det.trunk6_rgb
        tL, ta, tb = det.trunk6_lab

        if self._chops_writer is not None:
            self._chops_writer.writerow(
                [
                    "CHOP",
                    self._round_id,
                    step,
                    f"{elapsed_s:.3f}",
                    f"{dt_ms:.1f}",
                    f"{planned_ms:.1f}",
                    f"{hold_ms:.1f}",
                    f"{timer_pct:.1f}",
                    tr_r,
                    tr_g,
                    tr_b,
                    f"{tL:.1f}",
                    f"{ta:.1f}",
                    f"{tb:.1f}",
                    f"{d_trunk:.1f}",
                    f"{det.ratios['seg6_left'] * 100.0:.1f}",
                    f"{det.ratios['seg6_right'] * 100.0:.1f}",
                    seg6_branch or "-",
                    q_fmt,
                    key_upper,
                    f"{det.ratios['seg5_left'] * 100.0:.1f}",
                    f"{det.ratios['seg5_right'] * 100.0:.1f}",
                    f"{det.s6_l_p95:.1f}",
                    f"{det.s6_r_p95:.1f}",
                    guard_tag,
                ]
            )
            if step % 25 == 0:
                self._chops_file.flush()

        if self.save_frames:
            item = {
                "step": step,
                "elapsed_s": round(elapsed_s, 3),
                "dt_ms": round(dt_ms, 1),
                "planned_ms": round(planned_ms, 1),
                "hold_ms": round(hold_ms, 1),
                "timer_pct": round(timer_pct, 1),
                "d_trunk": round(d_trunk, 1),
                "trunk_rgb": [tr_r, tr_g, tr_b],
                "s6_left_pct": round(det.ratios["seg6_left"] * 100.0, 2),
                "s6_right_pct": round(det.ratios["seg6_right"] * 100.0, 2),
                "s5_left_pct": round(det.ratios["seg5_left"] * 100.0, 2),
                "s5_right_pct": round(det.ratios["seg5_right"] * 100.0, 2),
                "s6_l_p95": round(det.s6_l_p95, 1),
                "s6_r_p95": round(det.s6_r_p95, 1),
                "s6_branch": seg6_branch or "-",
                "queue": q_fmt,
                "key": key_upper,
                "guard": guard_tag,
                "det": det,
                "frame": frame_bgr.copy(),
            }
            self._recent_frames.append(item)
            if self.sample_every_n > 0 and (step % self.sample_every_n == 0):
                self._sample_frames.append(item)

    def get_recent_steps_meta(self) -> List[Dict[str, Any]]:
        """Return lightweight metadata dicts for the buffered recent steps (for v6 SelfLearner)."""
        return [
            {k: v for k, v in item.items() if k not in ("frame", "det")}
            for item in self._recent_frames
        ]

    def get_round_avg_dt(self) -> float:
        return (sum(self._round_dts) / len(self._round_dts)) if self._round_dts else 0.0

    def dump_replay(
        self,
        reason: str,
        gameover_full_frame: Optional[np.ndarray] = None,
    ) -> Optional[Path]:
        """Write buffered pre-death frames (raw + annotated), full-screen snapshots, and metadata.json."""
        if not self.enabled or not self.save_frames:
            return None
        self._ensure_files()

        if self._round_dumped_dir is None:
            folder_name = f"round_{self._round_id:03d}_chops_{self._round_chops:03d}_{reason}"
            out_dir = self.session_dir / folder_name
            out_dir.mkdir(parents=True, exist_ok=True)
            self._round_dumped_dir = out_dir

            raw_dir = out_dir / "raw"
            ann_dir = out_dir / "annotated"
            raw_dir.mkdir(exist_ok=True)
            ann_dir.mkdir(exist_ok=True)

            if self.save_full_screen and self._round_init_full is not None:
                cv2.imwrite(str(out_dir / "init_full.jpg"), self._round_init_full)
                init_ann = draw_full_calibration_overlay(self._round_init_full, self.config)
                cv2.imwrite(str(out_dir / "init_annotated.jpg"), init_ann)

            meta_steps = []
            for item in self._recent_frames:
                fname = f"step_{item['step']:04d}.jpg"
                cv2.imwrite(str(raw_dir / fname), item["frame"])
                cv2.imwrite(str(ann_dir / fname), _annotate_step_frame(item))
                step_meta = {k: v for k, v in item.items() if k not in ("frame", "det")}
                step_meta["image"] = fname
                meta_steps.append(step_meta)

            if self._sample_frames:
                samp_dir = out_dir / "samples"
                samp_dir.mkdir(exist_ok=True)
                for item in self._sample_frames:
                    cv2.imwrite(str(samp_dir / f"step_{item['step']:04d}.jpg"), item["frame"])

            metadata = {
                "round_id": self._round_id,
                "chops": self._round_chops,
                "reason": reason,
                "started_at": self._round_started_at,
                "saved_at": datetime.now().isoformat(timespec="seconds"),
                "steps": meta_steps,
            }
            with open(out_dir / "metadata.json", "w", encoding="utf-8") as f:
                json.dump(metadata, f, indent=2, ensure_ascii=False)

            # Enforce max_death_replays limit within this session
            replay_dirs = sorted(
                [p for p in self.session_dir.glob("round_*") if p.is_dir()],
                key=lambda p: p.stat().st_mtime,
            )
            for old_dir in replay_dirs[: -self.max_death_replays]:
                shutil.rmtree(old_dir, ignore_errors=True)

            print(f"[REC] Saved {len(meta_steps)}-frame replay ({reason}) -> {out_dir.name}")

        # Always attach gameover_full.jpg if captured later (e.g. popup appears slightly after branch hit)
        if self.save_full_screen and gameover_full_frame is not None and self._round_dumped_dir is not None:
            cv2.imwrite(str(self._round_dumped_dir / "gameover_full.jpg"), gameover_full_frame)

        return self._round_dumped_dir

    def finish_round(
        self,
        end_reason: str,
        end_perf: float,
        speed_offset: float,
        gameover_full_frame: Optional[np.ndarray] = None,
    ) -> None:
        if not self._round_active or self._round_chops <= 0:
            self._round_active = False
            return

        duration_s = max(0.0, end_perf - self._round_start_perf)
        avg_dt = (sum(self._round_dts) / len(self._round_dts)) if self._round_dts else 0.0
        ended_at = datetime.now().isoformat(timespec="seconds")

        replay_dir = self.dump_replay(end_reason, gameover_full_frame=gameover_full_frame)
        replay_name = replay_dir.name if replay_dir is not None else ""

        if self.enabled:
            self._ensure_files()
            if self._chops_writer is not None:
                row = [""] * len(CHOP_CSV_HEADER)
                row[0] = "GAMEOVER"
                row[1] = self._round_id
                row[2] = self._round_chops
                row[3] = f"{duration_s:.3f}"
                row[7] = f"{self._round_last_timer:.1f}"
                row[18] = self._round_last_queue
                row[19] = self._round_last_key
                row[24] = end_reason
                self._chops_writer.writerow(row)
                self._chops_file.flush()

            if self._rounds_writer is not None:
                self._rounds_writer.writerow(
                    [
                        self._round_id,
                        self._round_started_at,
                        ended_at,
                        self._round_chops,
                        f"{duration_s:.3f}",
                        end_reason,
                        f"{avg_dt:.1f}",
                        f"{self._round_min_timer:.1f}",
                        f"{self._round_last_timer:.1f}",
                        self._round_last_key,
                        self._round_last_queue,
                        int(round(speed_offset * 1000)),
                        replay_name,
                    ]
                )
                self._rounds_file.flush()

            self._rounds_summary.append(
                {
                    "round_id": self._round_id,
                    "chops": self._round_chops,
                    "duration_s": round(duration_s, 3),
                    "end_reason": end_reason,
                    "avg_dt_ms": round(avg_dt, 1),
                    "last_timer_pct": round(self._round_last_timer, 1),
                    "last_key": self._round_last_key,
                    "last_queue": self._round_last_queue,
                    "speed_offset_ms": int(round(speed_offset * 1000)),
                    "replay_dir": replay_name,
                }
            )
            self._write_session_summary()

        print(
            f"[ROUND #{self._round_id}] Chops={self._round_chops} | "
            f"Duration={duration_s:.1f}s | Avg={avg_dt:.0f}ms | Reason={end_reason}"
        )
        self._round_active = False

    def _write_session_summary(self) -> None:
        if not self._initialized_files:
            return
        chops_list = [r["chops"] for r in self._rounds_summary]
        summary = {
            "session_id": self.session_id,
            "monitor_region": self.monitor_region,
            "total_rounds": len(chops_list),
            "total_chops": sum(chops_list),
            "best_chops": max(chops_list) if chops_list else 0,
            "avg_chops": round(sum(chops_list) / len(chops_list), 1) if chops_list else 0.0,
            "min_chops": min(chops_list) if chops_list else 0,
            "rounds": self._rounds_summary,
            "config": self.config,
        }
        with open(self.session_dir / "session_summary.json", "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2, ensure_ascii=False)

    def close(self, speed_offset: float = 0.0) -> None:
        if self._round_active and self._round_chops > 0:
            self.finish_round("session_exit", time.perf_counter(), speed_offset)
        if self._chops_file is not None:
            self._chops_file.flush()
            self._chops_file.close()
            self._chops_file = None
        if self._rounds_file is not None:
            self._rounds_file.flush()
            self._rounds_file.close()
            self._rounds_file = None
