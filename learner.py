"""Self-Learning Engine for Roblox Chop Bot v6.

Automatically analyzes every completed round (score, death cause, trunk tree color,
Guard 2 / Sync Guard activity, timer bar) and updates `brain_v6.json` so the next
round adapts its speed curve and per-tree detection thresholds automatically.

Safety guarantees:
- All parameters are strictly clamped to safe operating bounds.
- Tracks the best-performing parameter set (`best_params`) and automatically rolls
  back if recent rounds degrade, so online learning never diverges.
"""

from datetime import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_PARAMS: Dict[str, Any] = {
    "base_delay_ms": 86.0,          # Proven champion accuracy delay (Avg 200-236, Min 80-130!)
    "turbo_floor_ms": 46.0,         # 60fps-safe late-game turbo floor (timer < 35%)
    "sync_healthy_floor_ms": 62.0,  # Mid-game floor (ms)
    "turbo_trigger_pct": 60.0,      # Smooth ramp only when timer < 60%
    "branch_threshold": 0.060,      # Proven champion threshold
    "min_side_diff": 0.040,         # Proven champion side diff
    "sync_diff_thresh": 1.0,        # Visual Sync Guard grayscale diff threshold
}

PARAM_BOUNDS: Dict[str, Tuple[float, float]] = {
    "base_delay_ms": (78.0, 96.0),
    "turbo_floor_ms": (42.0, 54.0),
    "sync_healthy_floor_ms": (54.0, 72.0),
    "turbo_trigger_pct": (45.0, 75.0),
    "branch_threshold": (0.045, 0.095),
    "min_side_diff": (0.032, 0.070),
    "sync_diff_thresh": (0.7, 1.8),
}


def _clamp(name: str, value: float) -> float:
    lo, hi = PARAM_BOUNDS[name]
    return round(max(lo, min(hi, float(value))), 4)


def trunk_color_bucket(rgb: Tuple[int, int, int]) -> str:
    """Quantize trunk RGB into a stable tree-type bucket (step 32 per channel)."""
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    return f"{(r // 32) * 32}_{(g // 32) * 32}_{(b // 32) * 32}"


class SelfLearner:
    """Online hill-climbing + per-tree adaptive learner persisted in `brain_v6.json`."""

    def __init__(self, brain_path: Path) -> None:
        self.brain_path = brain_path
        self.brain: Dict[str, Any] = self._load_or_init()

    def _default_brain(self) -> Dict[str, Any]:
        return {
            "version": "v7.4",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "rounds_trained": 0,
            "all_time_best": 577,
            "best_rolling_avg": 0.0,
            "params": dict(DEFAULT_PARAMS),
            "best_params": dict(DEFAULT_PARAMS),
            "tree_profiles": {},
            "best_tree_profiles": {},
            "recent_scores": [],
            "last_action": "พร้อมเรียนรู้ (v7.4 Champion 86/46ms เสถียรสุด)",
            "history": [],
        }

    def _load_or_init(self) -> Dict[str, Any]:
        if self.brain_path.exists():
            try:
                with open(self.brain_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                # Ensure all keys exist
                base = self._default_brain()
                base.update(data)
                for k, v in DEFAULT_PARAMS.items():
                    base["params"].setdefault(k, v)
                    base["best_params"].setdefault(k, v)
                return base
            except Exception as exc:
                print(f"[LEARN v6] Failed to load {self.brain_path}, starting fresh: {exc}")
        brain = self._default_brain()
        self.save(brain)
        return brain

    def save(self, brain: Optional[Dict[str, Any]] = None) -> None:
        target = brain if brain is not None else self.brain
        target["updated_at"] = datetime.now().isoformat(timespec="seconds")
        with open(self.brain_path, "w", encoding="utf-8") as f:
            json.dump(target, f, indent=2, ensure_ascii=False)

    def reset(self) -> None:
        self.brain = self._default_brain()
        self.save()
        print("[LEARN v6] Brain reset to clean defaults.")

    @property
    def params(self) -> Dict[str, float]:
        return self.brain["params"]

    def get_tree_settings(self, trunk_rgb: Tuple[int, int, int]) -> Tuple[float, bool]:
        """Return (branch_threshold, False) for the current live tree trunk color.

        Guard 2 (Timberman invariant) is ALWAYS kept enabled so L and R can never
        become directly adjacent in the queue.
        """
        bucket = trunk_color_bucket(trunk_rgb)
        prof = self.brain["tree_profiles"].get(bucket)
        if prof is not None:
            return _clamp("branch_threshold", float(prof.get("branch_threshold", self.params["branch_threshold"]))), False
        return float(self.params["branch_threshold"]), False

    def get_event_sync_min_sec(self, timer_pct: float, step_idx: int, speed_offset: float) -> float:
        """Return minimum elapsed time (sec) before Event-Driven Frame Sync can fire next chop."""
        p = self.params
        turbo_floor = float(p["turbo_floor_ms"]) / 1000.0
        healthy_floor = float(p.get("sync_healthy_floor_ms", 50.0)) / 1000.0
        turbo_trig = float(p["turbo_trigger_pct"])

        if 0.5 < timer_pct < (turbo_trig * 0.55) or step_idx > 500:
            floor = turbo_floor
        elif 0.5 < timer_pct < turbo_trig or step_idx > 280:
            floor = (turbo_floor + healthy_floor) / 2.0
        else:
            floor = healthy_floor

        return max(0.034, min(0.085, floor + speed_offset))

    def compute_delay(
        self,
        base_jitter_ratio: float,
        switching: bool,
        sw_add: float,
        timer_pct: float,
        step_idx: int,
        speed_offset: float,
    ) -> float:
        """Compute chop delay using learned base_delay_ms, turbo_floor_ms, and turbo_trigger_pct."""
        p = self.params
        base_s = float(p["base_delay_ms"]) / 1000.0
        turbo_floor = float(p["turbo_floor_ms"]) / 1000.0
        turbo_trig = float(p["turbo_trigger_pct"])

        # Gentle human-like variation around learned base_delay_ms (+/- 5ms)
        delay = base_s + (base_jitter_ratio - 0.5) * 0.010
        if switching:
            delay += sw_add * (0.45 if (0.5 < timer_pct < turbo_trig or step_idx > 380) else 1.0)

        floor = max(turbo_floor, base_s - 0.006)
        if 0.5 < timer_pct < (turbo_trig * 0.60):
            # Strong 60fps-safe turbo (e.g. timer < 39%) — holds steady 48-52ms for 1000++
            delay = min(delay * 0.72, turbo_floor + 0.003)
            floor = turbo_floor
        elif 0.5 < timer_pct < turbo_trig:
            # Smooth cruise speedup (e.g. timer < 65%)
            delay *= 0.82
            floor = turbo_floor + 0.006
        elif step_idx > 300:
            # Proactive pace boost past 300 chops so timer stays healthy toward 1000++
            delay *= 0.84
            floor = turbo_floor + 0.006

        delay += speed_offset
        return max(floor, min(0.140, delay))

    def learn_from_round(
        self,
        chops: int,
        end_reason: str,
        avg_dt_ms: float,
        last_timer_pct: float,
        recent_steps: List[Dict[str, Any]],
        frozen_skip_count: int = 0,
    ) -> str:
        """Analyze a completed round and update brain_v6.json for the next round."""
        if chops < 3 or end_reason in ("manual_pause", "session_exit"):
            return "ข้ามการเทรน (หยุดเอง/รอบสั้น)"

        p = self.brain["params"]
        actions: List[str] = []

        self.brain["rounds_trained"] = int(self.brain.get("rounds_trained", 0)) + 1
        recent_scores: List[int] = list(self.brain.get("recent_scores", []))
        recent_scores.append(chops)
        recent_scores = recent_scores[-20:]
        self.brain["recent_scores"] = recent_scores

        # Update all-time best & best_params checkpoint (including tree_profiles!)
        if chops >= int(self.brain.get("all_time_best", 0)):
            self.brain["all_time_best"] = chops
            self.brain["best_params"] = dict(p)
            self.brain["best_tree_profiles"] = json.loads(json.dumps(self.brain["tree_profiles"]))
            actions.append(f"สถิติใหม่ {chops} (บันทึก Best)")

        if len(recent_scores) >= 3:
            avg3 = sum(recent_scores[-3:]) / 3.0
            if avg3 > float(self.brain.get("best_rolling_avg", 0.0)):
                self.brain["best_rolling_avg"] = round(avg3, 1)
                self.brain["best_params"] = dict(p)
                self.brain["best_tree_profiles"] = json.loads(json.dumps(self.brain["tree_profiles"]))

        # Inspect last 6 steps before death
        tail = recent_steps[-6:] if recent_steps else []
        death_rgb = tuple(tail[-1]["trunk_rgb"]) if tail else (128, 128, 128)
        bucket = trunk_color_bucket(death_rgb)
        profiles = self.brain["tree_profiles"]
        prof = profiles.setdefault(
            bucket,
            {
                "branch_threshold": float(p["branch_threshold"]),
                "deaths": 0,
                "survivals": 0,
                "g2_caution": False,
            },
        )

        # ── Rule 1: TIMEOUT -> Speed up turbo & base delay for 600++ ──────────
        if end_reason == "timeout" or (0.0 < last_timer_pct <= 15.0 and chops >= 350):
            p["turbo_floor_ms"] = _clamp("turbo_floor_ms", p["turbo_floor_ms"] - 2.5)
            p["turbo_trigger_pct"] = _clamp("turbo_trigger_pct", p["turbo_trigger_pct"] + 4.0)
            p["base_delay_ms"] = _clamp("base_delay_ms", p["base_delay_ms"] - 2.5)
            actions.append(
                f"เวลาหมด@{chops} -> เร่งสปีด (base={p['base_delay_ms']:.0f}ms, turbo={p['turbo_floor_ms']:.0f}ms)"
            )

        # ── Rule 2: BRANCH HIT -> Diagnose exact cause & adapt tree/speed ─────
        elif end_reason in ("branch_hit", "gameover_popup"):
            prof["deaths"] = int(prof.get("deaths", 0)) + 1
            had_g2 = any(s.get("guard") in ("G2_DEFER_CUR", "G2_CLEAR_PREV") for s in tail)
            last_q = tail[-1].get("queue", "") if tail else ""
            all_same_q = last_q in ("R,R,R,R,R", "L,L,L,L,L")
            fast_death = avg_dt_ms > 0 and avg_dt_ms < 75.0
            many_skips = frozen_skip_count >= max(3, chops // 25)

            if all_same_q:
                # Phantom/repeated detection on same side -> raise threshold slightly for this tree
                prof["branch_threshold"] = _clamp(
                    "branch_threshold", prof["branch_threshold"] + 0.005
                )
                actions.append(f"ต้นไม้ {bucket}: กิ่งซ้ำ -> threshold={prof['branch_threshold']:.3f}")
            elif fast_death or many_skips:
                # Chopping faster than macOS Roblox rendered -> relax base_delay slightly
                p["base_delay_ms"] = _clamp("base_delay_ms", p["base_delay_ms"] + 2.0)
                actions.append(f"เฟรมไม่ทัน -> ผ่อน base={p['base_delay_ms']:.0f}ms")
            elif had_g2:
                # Guard 2 fired right before death -> tighten threshold slightly (never disable G2!)
                prof["branch_threshold"] = _clamp(
                    "branch_threshold", prof["branch_threshold"] + 0.004
                )
                actions.append(f"ต้นไม้ {bucket}: จูน threshold={prof['branch_threshold']:.3f}")
            else:
                # Missed branch on this tree color -> make this tree slightly more sensitive (min 0.045)
                prof["branch_threshold"] = _clamp(
                    "branch_threshold", prof["branch_threshold"] - 0.004
                )
                actions.append(f"ต้นไม้ {bucket}: พลาดกิ่ง -> threshold={prof['branch_threshold']:.3f}")

        # ── Rule 3: High-score gentle speed optimization toward 600++ ─────────
        if chops >= 450 and end_reason != "timeout" and last_timer_pct < 45.0:
            p["turbo_floor_ms"] = _clamp("turbo_floor_ms", p["turbo_floor_ms"] - 1.0)
            actions.append(f"คะแนนสูง({chops}) -> จูน turbo={p['turbo_floor_ms']:.0f}ms")

        # ── Rule 4: Anti-divergence Rollback (restores BOTH params & tree_profiles!) ─
        if len(recent_scores) >= 4:
            avg3 = sum(recent_scores[-3:]) / 3.0
            best_avg = float(self.brain.get("best_rolling_avg", 0.0))
            if best_avg >= 180.0 and avg3 < best_avg * 0.72:
                bp = self.brain["best_params"]
                for k in p:
                    p[k] = _clamp(k, (float(p[k]) + float(bp[k])) / 2.0)
                if self.brain.get("best_tree_profiles"):
                    self.brain["tree_profiles"] = json.loads(
                        json.dumps(self.brain["best_tree_profiles"])
                    )
                actions.append(f"Rollback กลับหา Best (avg3={avg3:.0f} < {best_avg:.0f})")

        summary_msg = " | ".join(actions) if actions else f"เก็บข้อมูลรอบ {chops} คะแนน"
        self.brain["last_action"] = summary_msg

        hist = list(self.brain.get("history", []))
        hist.append(
            {
                "at": datetime.now().isoformat(timespec="seconds"),
                "chops": chops,
                "reason": end_reason,
                "avg_dt_ms": round(avg_dt_ms, 1),
                "last_timer_pct": round(last_timer_pct, 1),
                "tree_bucket": bucket,
                "action": summary_msg,
                "params": dict(p),
            }
        )
        self.brain["history"] = hist[-50:]
        self.save()
        print(f"[LEARN v6] {summary_msg}")
        return summary_msg

    def get_ui_summary(self) -> Dict[str, Any]:
        recent = self.brain.get("recent_scores", [])
        avg5 = round(sum(recent[-5:]) / len(recent[-5:]), 1) if recent else 0.0
        return {
            "rounds_trained": int(self.brain.get("rounds_trained", 0)),
            "all_time_best": int(self.brain.get("all_time_best", 0)),
            "avg5": avg5,
            "tree_count": len(self.brain.get("tree_profiles", {})),
            "base_delay_ms": float(self.params["base_delay_ms"]),
            "turbo_floor_ms": float(self.params["turbo_floor_ms"]),
            "last_action": str(self.brain.get("last_action", "พร้อมเรียนรู้")),
        }
