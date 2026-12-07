"""Roblox Auto-Chop Wood Bot (Timberman-style minigame).

Reads branches at the highest unobstructed level right below the timer bar
(Segment 6: y=0.285..0.340) and maintains a 5-segment queue [S1, S2, S3, S4, S5].

Usage:
    python bot.py                     # Run live bot (F6 toggle, F8 quit)
    python bot.py --test image.jpg    # Test branch detection on a screenshot
    python bot.py --no-preview        # Run live bot without debug window
"""

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path
from typing import List, Optional

import cv2
import mss
import numpy as np

from detector import (
    choose_safe_side,
    detect_branches,
    detect_play_again,
    draw_debug_overlay,
    find_play_again_click,
    get_seg5_branch,
    get_seg6_branch,
    get_side,
    measure_timer_bar,
)
from learner import SelfLearner
from recorder import SessionRecorder
from tree_profiles import TreeDatabase

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).parent
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR))
    CONFIG_PATH = APP_DIR / "config.json" if (APP_DIR / "config.json").exists() else BUNDLE_DIR / "config.json"
else:
    APP_DIR = Path(__file__).parent
    CONFIG_PATH = APP_DIR / "config.json"


def load_config(path: Path = CONFIG_PATH) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_test_image(image_path: str, config: dict) -> None:
    frame = cv2.imread(image_path)
    if frame is None:
        print(f"[ERROR] Cannot read image: {image_path}")
        sys.exit(1)

    q_len = int(config["detection"].get("queue_length", 5))
    det = detect_branches(frame, config)
    q: List[Optional[str]] = [None] * max(0, q_len - 1) + [get_seg5_branch(det)]
    s6 = get_seg6_branch(det)
    chosen = choose_safe_side(q, s6, current_side="L")

    print("=== Branch Detection Test ===")
    for k, ratio in det.ratios.items():
        flag = getattr(det, k)
        print(f"  {k:12s}: {ratio * 100:5.1f}%  -> {'BRANCH' if flag else 'clear'}")
    print(f"  Seg5: {q[-1] or '-'} | Seg6: {s6 or '-'} | Safe side: {'LEFT (A)' if chosen == 'L' else 'RIGHT (D)'}")

    vis = draw_debug_overlay(frame, det, chosen, bot_active=False, queue=q)
    cv2.imshow("Roblox Chop Bot - Test Preview (press any key to close)", vis)
    cv2.waitKey(0)
    cv2.destroyAllWindows()


def run_live_bot(
    config: dict,
    force_no_preview: bool = False,
    force_preview: bool = False,
    shared_state: Optional[dict] = None,
) -> None:
    from input_backend import (
        HotkeyManager,
        IS_MACOS,
        check_macos_permissions,
        click_at,
        is_roblox_focused,
        press_key,
        set_dpi_aware,
    )

    set_dpi_aware()
    if IS_MACOS:
        perms = check_macos_permissions()
        if not perms["accessibility"]:
            print(
                "[WARN] macOS Accessibility permission not granted! "
                "Enable your Terminal/Python in: System Settings > Privacy & Security > Accessibility"
            )
        if not perms["screen_recording"]:
            print(
                "[WARN] macOS Screen Recording permission not granted! "
                "Enable your Terminal/Python in: System Settings > Privacy & Security > Screen Recording"
            )

    hotkeys = config["hotkeys"]
    toggle_key = hotkeys["toggle_bot"]
    stop_key = hotkeys["stop_script"]
    slower_key = hotkeys.get("slower", "f9")
    faster_key = hotkeys.get("faster", "f10")

    controls = config["controls"]
    left_key = controls["left_key"]
    right_key = controls["right_key"]
    key_hold_min = float(controls.get("key_hold_min_sec", 0.006))
    key_hold_max = float(controls.get("key_hold_max_sec", 0.016))
    delay_min = float(controls.get("chop_delay_min_sec", 0.062))
    delay_max = float(controls.get("chop_delay_max_sec", 0.098))
    sw_min = float(controls.get("switch_extra_min_sec", 0.005))
    sw_max = float(controls.get("switch_extra_max_sec", 0.022))

    q_len = int(config["detection"].get("queue_length", 5))
    min_diff = float(config["detection"].get("min_side_diff", 0.04))
    event_move_diff = float(config["detection"].get("event_move_diff", 2.5))
    event_settle_diff = float(config["detection"].get("event_settle_diff", 3.0))
    show_debug = (
        True
        if force_preview
        else (bool(config["detection"]["show_debug_window"]) and not force_no_preview)
    )
    debug_scale = float(config["detection"].get("debug_scale", 0.65))

    state = shared_state if shared_state is not None else {}
    state.setdefault("active", False)
    state.setdefault("running", True)
    state.setdefault("needs_init", True)
    state.setdefault("queue", [None] * q_len)
    state.setdefault("speed_offset", 0.0)
    state.setdefault(
        "bg_refs",
        {
            "seg5_left": None,
            "seg5_right": None,
            "seg6_left": None,
            "seg6_right": None,
            "seg4_left": None,
            "seg4_right": None,
        },
    )
    state.setdefault("auto_restart", bool(config.get("auto_restart", {}).get("enabled", True)))
    state.setdefault("recording", bool(config.get("logging", {}).get("enabled", True)))
    state.setdefault("self_learn", True)
    state.setdefault("event_sync", bool(config["detection"].get("event_sync", False)))
    state.setdefault("target_score", 0)  # 0 = MAX, or 100 / 200 / 300 / 400
    state.setdefault("_paused_round", False)
    state.setdefault("status_text", "PAUSED")
    state.setdefault("round_chops", 0)
    state.setdefault("best_chops", 0)
    state.setdefault("total_chops", 0)
    state.setdefault("rounds", 0)
    state.setdefault("timer_pct", 0.0)
    state.setdefault("last_dt_ms", 0.0)
    state.setdefault("current_tree", "พร้อมตรวจจับต้นไม้")
    state.setdefault("show_overlay", True)
    state.setdefault("overlay_data", {})

    learner = SelfLearner(APP_DIR / "brain_v7.json")
    tree_db = TreeDatabase(APP_DIR / "trees.json")
    state["brain_stats"] = learner.get_ui_summary()
    if learner.get_ui_summary()["all_time_best"] > state["best_chops"]:
        state["best_chops"] = learner.get_ui_summary()["all_time_best"]

    def on_toggle() -> None:
        state["active"] = not state["active"]
        if state["active"]:
            state["needs_init"] = True
            state["queue"] = [None] * q_len
            state["bg_refs"] = {
                "seg5_left": None,
                "seg5_right": None,
                "seg6_left": None,
                "seg6_right": None,
                "seg4_left": None,
                "seg4_right": None,
            }
            state["status_text"] = "RUNNING"
        else:
            state["_paused_round"] = True
            state["status_text"] = "PAUSED"
        print(f"[BOT] {'STARTED' if state['active'] else 'PAUSED'}")

    def on_stop() -> None:
        state["running"] = False
        state["status_text"] = "STOPPED"
        print("[BOT] Stopping...")

    def on_slower() -> None:
        state["speed_offset"] = round(min(0.25, state["speed_offset"] + 0.005), 3)
        print(f"[SPEED] Slower -> offset = {state['speed_offset']:+.3f}s")

    def on_faster() -> None:
        state["speed_offset"] = round(max(-0.025, state["speed_offset"] - 0.005), 3)
        print(f"[SPEED] Faster -> offset = {state['speed_offset']:+.3f}s")

    def on_reset_brain() -> None:
        learner.reset()
        state["brain_stats"] = learner.get_ui_summary()

    state["_toggle_fn"] = on_toggle
    state["_stop_fn"] = on_stop
    state["_slower_fn"] = on_slower
    state["_faster_fn"] = on_faster
    state["_reset_brain_fn"] = on_reset_brain

    def next_human_delay(
        switching: bool,
        timer_pct: float,
        step_idx: int,
        tree_delay_ms: Optional[float] = None,
    ) -> float:
        """Compute chop delay using per-tree target speed + low-timer protection."""
        wave = 0.5 + 0.5 * math.sin(step_idx * 0.27 + random.uniform(-0.3, 0.3))
        sw_add = random.uniform(sw_min, sw_max) if switching else 0.0

        if tree_delay_ms is not None:
            # v8.3 Fast-Early / Steady-Late + Target-Mode Pace Scaling:
            # 100/200/300 use slightly calmer cadence for maximum consistency; MAX uses full speed!
            t_goal = int(state.get("target_score", 0))
            goal_pad = {100: 0.012, 200: 0.008, 300: 0.004, 400: 0.0}.get(t_goal, 0.0)
            base_s = float(tree_delay_ms) / 1000.0 + goal_pad
            safe_turbo = 0.050 if t_goal == 0 else 0.055
            delay = base_s + (wave - 0.5) * 0.006
            if switching:
                delay += sw_add * (0.5 if (0.5 < timer_pct < 40.0 or step_idx > 350) else 1.0)
            floor = max(safe_turbo, base_s - 0.004)
            if 0.5 < timer_pct < 32.0:
                delay = min(delay * 0.84, safe_turbo + 0.002)
                floor = safe_turbo
            delay += state["speed_offset"]
            return max(floor, min(0.140, delay))

        if state.get("self_learn", True):
            return learner.compute_delay(
                base_jitter_ratio=wave,
                switching=switching,
                sw_add=sw_add,
                timer_pct=timer_pct,
                step_idx=step_idx,
                speed_offset=state["speed_offset"],
            )

        base = delay_min + wave * (delay_max - delay_min)
        base += random.gauss(0.0, 0.004)
        if switching:
            if 2.0 < timer_pct < 50.0 or step_idx > 380:
                sw_add *= 0.45
            base += sw_add
        floor = 0.078
        if 0.5 < timer_pct < 25.0:
            base *= 0.58
            floor = 0.048
        elif 0.5 < timer_pct < 45.0:
            base *= 0.68
            floor = 0.056
        elif 0.5 < timer_pct < 65.0:
            base *= 0.80
            floor = 0.068

        base += state["speed_offset"]
        return max(floor, min(0.140, base))

    hotkey_mgr = HotkeyManager()
    hotkey_mgr.register(toggle_key, on_toggle)
    hotkey_mgr.register(stop_key, on_stop)
    hotkey_mgr.register(slower_key, on_slower)
    hotkey_mgr.register(faster_key, on_faster)
    hotkey_mgr.start()

    print("=========================================")
    print("  Roblox Auto-Chop Bot v8.4 Ready (606-Record Core + Target Goal + 3-Pair Fix)")
    print(f"  Trees DB: {tree_db.path.name} ({len(tree_db.trees)} trees) | Brain: {learner.brain_path.name} | Best: {learner.brain['all_time_best']}")
    print(f"  [{toggle_key.upper()}] Start/Pause | [{stop_key.upper()}] Quit | [{slower_key.upper()}] Slower | [{faster_key.upper()}] Faster")
    print("=========================================")

    current_side = "L"
    chop_count = 0
    last_chop_time = 0.0

    mss_cls = getattr(mss, "MSS", mss.mss)
    with mss_cls() as sct:
        region = config.get("window_region")
        if region is None:
            mon_idx = int(config.get("monitor_index", 1))
            if mon_idx >= len(sct.monitors):
                mon_idx = 1
            region = sct.monitors[mon_idx]

        # Fast-mode cropped capture: dynamically wrap all active ROIs + timer + auto-restart boxes
        # so any screen resolution / aspect ratio (16:9, 16:10, 21:9, Windowed) works cleanly!
        mon_w, mon_h = region["width"], region["height"]
        if not show_debug:
            all_boxes = list(config["rois"].values())
            if "timer_bar_roi" in config["detection"]:
                all_boxes.append(config["detection"]["timer_bar_roi"])
            if config.get("auto_restart"):
                for rk in ("play_again_roi", "close_roi", "header_roi"):
                    if rk in config["auto_restart"]:
                        all_boxes.append(config["auto_restart"][rk])
            min_nx = max(0.0, min(min(b[0] for b in all_boxes) - 0.025, 0.22))
            min_ny = max(0.0, min(min(b[1] for b in all_boxes) - 0.025, 0.14))
            max_nx = min(1.0, max(max(b[2] for b in all_boxes) + 0.025, 0.78))
            max_ny = min(1.0, max(max(b[3] for b in all_boxes) + 0.025, 0.80))
            crop_x1 = int(mon_w * min_nx)
            crop_y1 = int(mon_h * min_ny)
            crop_x2 = max(crop_x1 + 10, int(mon_w * max_nx))
            crop_y2 = max(crop_y1 + 10, int(mon_h * max_ny))
            fast_region = {
                "left": region["left"] + crop_x1,
                "top": region["top"] + crop_y1,
                "width": crop_x2 - crop_x1,
                "height": crop_y2 - crop_y1,
            }
            # Remap normalized ROIs into the cropped frame coordinate space
            def _remap_roi(r: list) -> list:
                return [
                    (r[0] * mon_w - crop_x1) / fast_region["width"],
                    (r[1] * mon_h - crop_y1) / fast_region["height"],
                    (r[2] * mon_w - crop_x1) / fast_region["width"],
                    (r[3] * mon_h - crop_y1) / fast_region["height"],
                ]

            work_config = json.loads(json.dumps(config))
            for k, v in work_config["rois"].items():
                work_config["rois"][k] = _remap_roi(v)
            if "timer_bar_roi" in work_config["detection"]:
                work_config["detection"]["timer_bar_roi"] = _remap_roi(
                    work_config["detection"]["timer_bar_roi"]
                )
            if work_config.get("auto_restart"):
                work_config["auto_restart"]["play_again_roi"] = _remap_roi(
                    work_config["auto_restart"]["play_again_roi"]
                )
                work_config["auto_restart"]["close_roi"] = _remap_roi(
                    work_config["auto_restart"]["close_roi"]
                )
                if "header_roi" in work_config["auto_restart"]:
                    work_config["auto_restart"]["header_roi"] = _remap_roi(
                        work_config["auto_restart"]["header_roi"]
                    )
            grab_region = fast_region
        else:
            work_config = config
            grab_region = region

        prev_trunk_lab = None
        prev_sync_patch = None
        prev_loop_patch = None
        tree_moved_since_chop = False
        prev_s6_strength = 0.0
        frozen_skips = 0
        round_frozen_skips = 0
        tall_tree_streak = 0
        dead_timer_frames = 0
        last_alive_timer = 0.0
        death_dumped = False
        round_chops = 0
        round_id = 0
        round_start_t = time.perf_counter()
        target_delay = delay_min

        def _extract_sync_patch(img: np.ndarray, boxes: dict) -> np.ndarray:
            """Extract grayscale patch spanning trunk + S6 branches to detect real tree drops."""
            tx1, ty1, tx2, ty2 = boxes["trunk_seg6"]
            sx1, sy1, sx2, sy2 = boxes["trunk_seg5"]
            y_top = min(ty1, sy1)
            y_bot = max(ty2, sy2)
            x_left = boxes["seg6_left"][0]
            x_right = boxes["seg6_right"][2]
            patch = img[y_top:y_bot, x_left:x_right]
            return cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).astype(np.float32)

        recorder = SessionRecorder(APP_DIR, config, region)
        recorder.set_enabled(bool(state.get("recording", True)))
        state["session_dir"] = str(recorder.session_dir)
        state["recordings_root"] = str(recorder.recordings_root)

        while state["running"]:
            recorder.set_enabled(bool(state.get("recording", True)))

            if state.get("_paused_round"):
                state["_paused_round"] = False
                if round_chops > 0:
                    recorder.finish_round(
                        "branch_hit" if death_dumped else "manual_pause",
                        time.perf_counter(),
                        state["speed_offset"],
                    )
                    round_chops = 0

            if state["active"] and not is_roblox_focused():
                state["status_text"] = "WAIT ROBLOX"
                time.sleep(0.1)
                continue
            elif state["active"]:
                state["status_text"] = "RUNNING"
            else:
                state["status_text"] = "PAUSED"

            try:
                raw = sct.grab(grab_region)
            except Exception:
                time.sleep(0.05)
                continue
            frame_bgr = np.array(raw)[:, :, :3]

            # Auto-click "Play Again" if the Game Over popup appears while active
            play_click_rel = (
                find_play_again_click(frame_bgr, work_config)
                if (state["active"] and state.get("auto_restart", True))
                else None
            )
            if play_click_rel is not None:
                # Confirm on a 2nd frame (~80ms later) so flying red logs never false-trigger
                time.sleep(0.08)
                confirm_frame = np.array(sct.grab(grab_region))[:, :, :3]
                confirm_click_rel = find_play_again_click(confirm_frame, work_config)
                if confirm_click_rel is None:
                    continue
                play_click_rel = confirm_click_rel
                state["status_text"] = "PLAY AGAIN..."
                full_go_frame = None
                if recorder.enabled and recorder.save_full_screen:
                    try:
                        full_go_frame = np.array(sct.grab(region))[:, :, :3]
                    except Exception:
                        full_go_frame = None
                if round_chops > 0:
                    state["rounds"] = state.get("rounds", 0) + 1
                    state["best_chops"] = max(state.get("best_chops", 0), round_chops)
                    t_goal = int(state.get("target_score", 0))
                    reached_goal = (t_goal > 0) and (round_chops >= t_goal)
                    if reached_goal:
                        end_reason = f"goal_{t_goal}"
                    else:
                        end_reason = (
                            "timeout"
                            if (0.0 < last_alive_timer <= 15.0)
                            else ("branch_hit" if death_dumped else "gameover_popup")
                        )
                    recent_meta = recorder.get_recent_steps_meta()
                    round_avg_dt = recorder.get_round_avg_dt()
                    recorder.finish_round(
                        end_reason,
                        time.perf_counter(),
                        state["speed_offset"],
                        gameover_full_frame=full_go_frame,
                    )
                    # Do NOT penalize SelfLearner when we intentionally stopped at Target Score!
                    if state.get("self_learn", True) and not reached_goal:
                        learner.learn_from_round(
                            chops=round_chops,
                            end_reason=end_reason,
                            avg_dt_ms=round_avg_dt,
                            last_timer_pct=last_alive_timer,
                            recent_steps=recent_meta,
                            frozen_skip_count=round_frozen_skips,
                        )
                        state["brain_stats"] = learner.get_ui_summary()
                ar = config["auto_restart"]
                cx = grab_region["left"] + int(round(grab_region["width"] * play_click_rel[0]))
                cy = grab_region["top"] + int(round(grab_region["height"] * play_click_rel[1]))
                pre_wait = random.uniform(
                    float(ar.get("click_delay_min_sec", 1.2)),
                    float(ar.get("click_delay_max_sec", 2.4)),
                )
                print(
                    f"[GAMEOVER] Round chops={round_chops} | Offset={state['speed_offset']:+.3f}s "
                    f"| Waiting {pre_wait:.2f}s before clicking Play Again at ({cx}, {cy})..."
                )
                # Natural human pause before clicking Play Again (interruptible by F6/F8)
                wait_end = time.perf_counter() + pre_wait
                while state["running"] and state["active"] and time.perf_counter() < wait_end:
                    time.sleep(0.05)

                # Retry clicking Play Again until the popup actually closes
                popup_closed = False
                for attempt in range(1, 9):
                    if not state["running"] or not state["active"]:
                        break
                    if not is_roblox_focused():
                        time.sleep(0.2)
                        continue
                    # Re-check button position before clicking (handles window movement/resize)
                    live_chk = np.array(sct.grab(grab_region))[:, :, :3]
                    live_rel = find_play_again_click(live_chk, work_config)
                    if live_rel is None:
                        popup_closed = True
                        break
                    cx = grab_region["left"] + int(round(grab_region["width"] * live_rel[0]))
                    cy = grab_region["top"] + int(round(grab_region["height"] * live_rel[1]))
                    # Slight human-like random offset on Play Again click
                    click_at(cx + random.randint(-12, 12), cy + random.randint(-5, 5))
                    # Wait up to 0.75s checking if the popup disappears
                    wait_until = time.perf_counter() + 0.75
                    while state["running"] and state["active"] and time.perf_counter() < wait_until:
                        time.sleep(0.08)
                        chk = np.array(sct.grab(grab_region))[:, :, :3]
                        if not detect_play_again(chk, work_config):
                            popup_closed = True
                            break
                    if popup_closed:
                        break
                    print(f"[GAMEOVER] Popup still visible, retrying click ({attempt + 1}/8)...")

                if popup_closed and state["running"] and state["active"]:
                    # Wait for transition/fade to finish and real timer bar to appear
                    time.sleep(0.35)
                    deadline = time.perf_counter() + 4.0
                    while state["running"] and state["active"] and time.perf_counter() < deadline:
                        chk = np.array(sct.grab(grab_region))[:, :, :3]
                        if detect_play_again(chk, work_config):
                            break
                        t_chk = measure_timer_bar(chk, work_config)
                        chk_det = detect_branches(chk, work_config, bg_refs=state["bg_refs"])
                        clear_view = (
                            chk_det.ratios["seg6_left"] < 0.90
                            or chk_det.ratios["seg6_right"] < 0.90
                        )
                        if clear_view and 0.25 < t_chk < 0.96:
                            time.sleep(0.20)
                            break
                        time.sleep(0.06)

                state["needs_init"] = True
                state["queue"] = [None] * q_len
                current_side = "L"
                prev_trunk_lab = None
                prev_sync_patch = None
                prev_loop_patch = None
                tree_moved_since_chop = False
                prev_s6_strength = 0.0
                frozen_skips = 0
                round_frozen_skips = 0
                tall_tree_streak = 0
                dead_timer_frames = 0
                round_chops = 0
                target_delay = delay_min
                last_chop_time = time.perf_counter()
                continue

            # Only learn background while actively chopping on clean frames
            bg_refs = state["bg_refs"] if state["active"] else None
            det = detect_branches(frame_bgr, work_config, bg_refs=bg_refs)
            active_tree = tree_db.identify(round_chops, det.trunk6_rgb)
            if state.get("self_learn", True):
                learned_thresh, _ = learner.get_tree_settings(det.trunk6_rgb)
                tree_thresh = (float(active_tree["branch_threshold"]) + learned_thresh) / 2.0
                eff_min_diff = float(active_tree.get("min_side_diff", learner.params["min_side_diff"]))
            else:
                tree_thresh = float(active_tree["branch_threshold"])
                eff_min_diff = float(active_tree.get("min_side_diff", min_diff))
            s6_l_flag = det.ratios["seg6_left"] >= tree_thresh
            s6_r_flag = det.ratios["seg6_right"] >= tree_thresh
            seg6_branch = get_side(
                s6_l_flag, s6_r_flag, det.ratios["seg6_left"], det.ratios["seg6_right"], eff_min_diff
            )

            # If both S6 boxes are >92% blocked (transition/overlay/menu), wait instead of blind chopping
            if (
                state["active"]
                and det.ratios["seg6_left"] > 0.92
                and det.ratios["seg6_right"] > 0.92
            ):
                time.sleep(0.05)
                continue

            # If trunk_seg6 turns into exact blue sky RGB~(127,190,219) (server lag / tree despawn),
            # wait so Q doesn't empty. Must check G > 175 so Purple/Neon trees (G~65, B~229) never trigger it!
            tr_r0, tr_g0, tr_b0 = det.trunk6_rgb
            if (
                state["active"]
                and not state["needs_init"]
                and round_chops > 5
                and 110 <= tr_r0 <= 145
                and 175 <= tr_g0 <= 210
                and 205 <= tr_b0 <= 235
            ):
                time.sleep(0.03)
                continue

            if state["active"] and state["needs_init"]:
                # At Score 0, S1-S4 are empty; seed S5 from seg5 box before any logs fly
                init_s5 = get_seg5_branch(det, min_diff=min_diff)
                state["queue"] = [None] * max(0, q_len - 1) + [init_s5]
                state["needs_init"] = False
                prev_trunk_lab = det.trunk6_lab
                prev_sync_patch = None
                prev_loop_patch = None
                tree_moved_since_chop = False
                prev_s6_strength = max(det.ratios["seg5_left"], det.ratios["seg5_right"])
                frozen_skips = 0
                round_frozen_skips = 0
                tall_tree_streak = 0
                dead_timer_frames = 0
                round_chops = 0
                round_id += 1
                round_start_t = time.perf_counter()
                target_delay = delay_min
                init_full_frame = None
                if recorder.enabled and recorder.save_full_screen:
                    try:
                        init_full_frame = np.array(sct.grab(region))[:, :, :3]
                    except Exception:
                        init_full_frame = None
                recorder.start_round(
                    round_id=round_id,
                    start_perf=round_start_t,
                    det=det,
                    timer_pct=measure_timer_bar(frame_bgr, work_config) * 100.0,
                    target_delay=target_delay,
                    seg6_branch=seg6_branch,
                    queue=state["queue"],
                    init_full_frame=init_full_frame,
                )
                last_alive_timer = 0.0
                death_dumped = False
                print(f"[INIT] Clean start -> S5={init_s5 or '-'}, Live S6={seg6_branch or '-'}")

            q = state["queue"]
            is_tall_top = active_tree.get("queue_mode") in ("tall", "safe_lookahead")
            req_trans = int(active_tree.get("transition_chops", 4))
            is_tall_tree = is_tall_top and (tall_tree_streak >= req_trans)
            state["current_tree"] = (
                f"{active_tree['display_name']} "
                f"[{'LOOK' if is_tall_tree else 'NORM'} | {float(active_tree['target_delay_ms']):.0f}ms]"
            )
            chosen_side = choose_safe_side(
                q, seg6_branch, current_side=current_side, tall_tree=is_tall_tree
            )

            # Publish live vision & decision telemetry for the transparent 3-pair overlay
            if state.get("show_overlay", True):
                live_t_pct = measure_timer_bar(frame_bgr, work_config) * 100.0
                state["overlay_data"] = {
                    "s6_left_pct": det.ratios["seg6_left"] * 100.0,
                    "s6_right_pct": det.ratios["seg6_right"] * 100.0,
                    "s5_left_pct": det.ratios["seg5_left"] * 100.0,
                    "s5_right_pct": det.ratios["seg5_right"] * 100.0,
                    "s4_left_pct": det.ratios.get("seg4_left", 0.0) * 100.0,
                    "s4_right_pct": det.ratios.get("seg4_right", 0.0) * 100.0,
                    "s6_branch": seg6_branch,
                    "thresh_pct": tree_thresh * 100.0,
                    "trunk_rgb": det.trunk6_rgb,
                    "d_trunk": float(np.linalg.norm(det.trunk6_lab - prev_trunk_lab)) if prev_trunk_lab is not None else 0.0,
                    "timer_pct": live_t_pct,
                    "queue": list(q),
                    "chosen_side": chosen_side,
                    "dt_ms": state.get("last_dt_ms", 0.0),
                    "target_ms": target_delay * 1000.0,
                    "guard": state.get("last_guard", ""),
                    "target_score": int(state.get("target_score", 0)),
                }

            # Target Score Stop: if user picked 100/200/300/400 and we reached it,
            # stop chopping cleanly and let the timer expire -> Play Again!
            target_goal = int(state.get("target_score", 0))
            if state["active"] and target_goal > 0 and round_chops >= target_goal:
                state["status_text"] = f"GOAL {target_goal}"
                time.sleep(0.05)
                continue

            now = time.perf_counter()
            if state["active"]:
                elapsed_since_chop = now - last_chop_time
                cur_sync_patch = _extract_sync_patch(frame_bgr, det.boxes_px)

                # v7.2 Late-Game Event-Sync Overdrive:
                # Use rock-solid fixed cadence while timer >= 40% (proven 577-chop accuracy!),
                # and engage Event-Driven Frame Sync ONLY when timer < 40% or score > 450
                # so we blast past 577 -> 1000+ without premature early-round misses!
                ready_to_chop = elapsed_since_chop >= target_delay
                overdrive_zone = (0.5 < last_alive_timer < 40.0) or (round_chops >= 450)
                if (
                    not ready_to_chop
                    and overdrive_zone
                    and state.get("event_sync", True)
                    and prev_sync_patch is not None
                    and prev_sync_patch.shape == cur_sync_patch.shape
                ):
                    move_diff = float(np.mean(np.abs(cur_sync_patch - prev_sync_patch)))
                    if move_diff >= event_move_diff:
                        tree_moved_since_chop = True
                    settle_diff = (
                        float(np.mean(np.abs(cur_sync_patch - prev_loop_patch)))
                        if prev_loop_patch is not None and prev_loop_patch.shape == cur_sync_patch.shape
                        else 99.0
                    )
                    min_sync_sec = learner.get_event_sync_min_sec(
                        timer_pct=last_alive_timer if last_alive_timer > 0 else 80.0,
                        step_idx=round_chops,
                        speed_offset=state["speed_offset"],
                    )
                    if (
                        tree_moved_since_chop
                        and settle_diff <= event_settle_diff
                        and elapsed_since_chop >= min_sync_sec
                    ):
                        ready_to_chop = True

                prev_loop_patch = cur_sync_patch

                if ready_to_chop:
                    key_to_press = left_key if chosen_side == "L" else right_key
                    r = det.ratios
                    dt_ms = elapsed_since_chop * 1000.0 if last_chop_time > 0 else 0.0
                    d_trunk = (
                        float(np.linalg.norm(det.trunk6_lab - prev_trunk_lab))
                        if prev_trunk_lab is not None
                        else 0.0
                    )
                    timer_pct = measure_timer_bar(frame_bgr, work_config) * 100.0
                    # Instant death/timeout guard: stop ghost-chopping once the timer bar hits 0%
                    if timer_pct > 0.5:
                        last_alive_timer = timer_pct
                        dead_timer_frames = 0
                    elif last_alive_timer > 5.0 and round_chops > 1:
                        dead_timer_frames += 1
                        if not death_dumped:
                            death_dumped = True
                            recorder.dump_replay("branch_hit" if last_alive_timer > 12.0 else "timeout")
                        if dead_timer_frames >= 2:
                            time.sleep(0.03)
                            continue

                    # Guard 1 (Visual Sync Guard): Wait if Roblox has not rendered the drop yet
                    frame_diff = (
                        float(np.mean(np.abs(cur_sync_patch - prev_sync_patch)))
                        if prev_sync_patch is not None and prev_sync_patch.shape == cur_sync_patch.shape
                        else 99.0
                    )
                    sync_thresh = float(learner.params["sync_diff_thresh"]) if state.get("self_learn", True) else 1.0
                    if (
                        round_chops >= 1
                        and timer_pct > 2.0
                        and frame_diff < sync_thresh
                        and dt_ms < 115.0
                        and frozen_skips < 6
                    ):
                        frozen_skips += 1
                        round_frozen_skips += 1
                        time.sleep(0.003)
                        continue
                    frozen_skips = 0

                    # Tri-Sensor Pair 2 (S5 Mid-Sky Confirmation) & Pair 3 (S4 Clean-Side Safety):
                    # Use relative side difference (>= 30%) so static ~10% distant-tree tips in S5_L
                    # never block S5_CONFIRM from catching real missed branches (e.g. R=56.5% vs L=10.5%)!
                    guard_tag = ""
                    if seg6_branch is None and q[-1] is None:
                        s5_l, s5_r = r["seg5_left"], r["seg5_right"]
                        s5_br: Optional[str] = None
                        if s5_l >= 0.45 and (s5_l - s5_r) >= 0.30:
                            s5_br = "L"
                        elif s5_r >= 0.45 and (s5_r - s5_l) >= 0.30:
                            s5_br = "R"
                        if s5_br is not None and (q_len < 2 or q[-2] in (None, s5_br)):
                            q = q[:-1] + [s5_br]
                            state["queue"] = q
                            prev_s6_strength = max(s5_l, s5_r)
                            chosen_side = choose_safe_side(
                                q, seg6_branch, current_side=current_side, tall_tree=is_tall_tree
                            )
                            key_to_press = left_key if chosen_side == "L" else right_key
                            guard_tag = "S5_CONFIRM"

                    if q_len >= 3 and q[0] is None and q[1] is None and q[2] is None:
                        s4_l, s4_r = r.get("seg4_left", 0.0), r.get("seg4_right", 0.0)
                        if current_side == "L" and s4_l >= 0.55 and s4_r < 0.15:
                            q = [q[0], q[1], "L"] + q[3:]
                            state["queue"] = q
                            guard_tag = "S4_GUARD"
                        elif current_side == "R" and s4_r >= 0.55 and s4_l < 0.15:
                            q = [q[0], q[1], "R"] + q[3:]
                            state["queue"] = q
                            guard_tag = "S4_GUARD"

                    # Guard 2 (Timberman Invariant): L and R branches NEVER appear directly
                    # adjacent without an empty '-' gap between them. Keep whichever side
                    # has the stronger signal and clear the weaker early-peek / exiting-tail.
                    cur_s6_strength = max(r["seg6_left"], r["seg6_right"])
                    if (
                        seg6_branch is not None
                        and q[-1] is not None
                        and seg6_branch != q[-1]
                    ):
                        if prev_s6_strength > cur_s6_strength:
                            # q[-1] is strong/real; current is an early top-edge peek -> defer it
                            seg6_branch = None
                            guard_tag = "G2_DEFER_CUR"
                        else:
                            # current is strong/real; q[-1] was a weak exiting tail -> clear q[-1]
                            q = q[:-1] + [None]
                            state["queue"] = q
                            chosen_side = choose_safe_side(
                                q, seg6_branch, current_side=current_side, tall_tree=is_tall_tree
                            )
                            key_to_press = left_key if chosen_side == "L" else right_key
                            guard_tag = "G2_CLEAR_PREV"

                    q_fmt = ",".join(b or "-" for b in q)
                    print(
                        f"[#{round_chops + 1:03d} {dt_ms:4.0f}ms dT:{d_trunk:4.1f} T:{timer_pct:3.0f}%] "
                        f"Q:[{q_fmt}] S6(L:{r['seg6_left']*100:4.1f}% R:{r['seg6_right']*100:4.1f}%) -> {key_to_press.upper()}"
                    )
                    hold = random.uniform(key_hold_min, key_hold_max)
                    planned_ms = target_delay * 1000.0
                    press_key(key_to_press, hold_sec=hold)
                    recorder.record_chop(
                        step=round_chops + 1,
                        elapsed_s=now - round_start_t,
                        dt_ms=dt_ms,
                        planned_ms=planned_ms,
                        hold_ms=hold * 1000.0,
                        timer_pct=timer_pct,
                        d_trunk=d_trunk,
                        det=det,
                        seg6_branch=seg6_branch,
                        q_fmt=q_fmt,
                        key_upper=key_to_press.upper(),
                        guard_tag=guard_tag,
                        frame_bgr=frame_bgr,
                    )
                    prev_trunk_lab = det.trunk6_lab
                    prev_sync_patch = cur_sync_patch
                    prev_loop_patch = cur_sync_patch
                    tree_moved_since_chop = False
                    prev_s6_strength = cur_s6_strength
                    # Advance queue by 1 segment: drop S1, push live S6 to end
                    state["queue"] = q[1:] + [seg6_branch]
                    next_side_preview = choose_safe_side(
                        state["queue"], seg6_branch, current_side=chosen_side, tall_tree=is_tall_tree
                    )
                    target_delay = next_human_delay(
                        switching=(next_side_preview != chosen_side),
                        timer_pct=timer_pct,
                        step_idx=round_chops + 1,
                        tree_delay_ms=float(active_tree["target_delay_ms"]),
                    )
                    current_side = chosen_side
                    tall_tree_streak = (tall_tree_streak + 1) if is_tall_top else 0
                    chop_count += 1
                    round_chops += 1
                    state["round_chops"] = round_chops
                    state["total_chops"] = chop_count
                    state["best_chops"] = max(state.get("best_chops", 0), round_chops)
                    state["timer_pct"] = timer_pct
                    state["last_dt_ms"] = dt_ms
                    state["last_guard"] = guard_tag
                    last_chop_time = time.perf_counter()

            if show_debug:
                vis = draw_debug_overlay(
                    frame_bgr,
                    det,
                    chosen_side,
                    state["active"],
                    chop_count,
                    queue=state["queue"],
                )
                if debug_scale != 1.0:
                    vis = cv2.resize(
                        vis,
                        None,
                        fx=debug_scale,
                        fy=debug_scale,
                        interpolation=cv2.INTER_AREA,
                    )
                cv2.imshow("Roblox Chop Bot (F6: Start/Pause | F8: Quit)", vis)
                if (cv2.waitKey(1) & 0xFF) == 27:
                    state["running"] = False
            else:
                time.sleep(0.001 if state["active"] else 0.01)

        recorder.close(speed_offset=state["speed_offset"])

    if show_debug:
        cv2.destroyAllWindows()
    hotkey_mgr.stop()
    print(f"[BOT] Exited cleanly. Total chops: {chop_count}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Roblox Auto-Chop Wood Bot")
    parser.add_argument(
        "--test",
        type=str,
        default=None,
        help="Path to a screenshot image to test branch detection offline",
    )
    parser.add_argument(
        "--no-preview",
        action="store_true",
        help="Disable the OpenCV debug preview window for maximum speed",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Force-enable the OpenCV debug preview window",
    )
    args = parser.parse_args()

    config = load_config()
    if args.test:
        run_test_image(args.test, config)
    else:
        run_live_bot(config, force_no_preview=args.no_preview, force_preview=args.preview)


if __name__ == "__main__":
    main()
