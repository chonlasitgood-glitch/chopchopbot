"""Interactive ROI Calibration Tool for Roblox Auto-Chop Bot.

Usage:
    python calibrate.py                  # Capture current monitor
    python calibrate.py --image img.jpg  # Calibrate using a saved screenshot

Controls inside the window:
    1..6 : Select which ROI box to redraw
           1 = trunk_seg2  (center of trunk at segment 2)
           2 = trunk_seg3  (center of trunk at segment 3)
           3 = seg2_left   (left branch stem at segment 2)
           4 = seg2_right  (right branch stem at segment 2)
           5 = seg3_left   (left branch stem at segment 3)
           6 = seg3_right  (right branch stem at segment 3)
    Mouse drag : Redraw the currently selected ROI box
    R          : Recapture live screen (when not using --image)
    S          : Save updated ROIs to config.json
    Q / ESC    : Quit without saving
"""

import argparse
import json
from pathlib import Path
import time

import cv2
import mss
import numpy as np

from detector import choose_safe_side, detect_branches, draw_debug_overlay, get_seg5_branch, get_seg6_branch

CONFIG_PATH = Path(__file__).parent / "config.json"

ROI_KEYS = [
    "trunk_seg5",
    "trunk_seg6",
    "seg5_left",
    "seg5_right",
    "seg6_left",
    "seg6_right",
]


def capture_screen(config: dict) -> np.ndarray:
    with mss.mss() as sct:
        region = config.get("window_region")
        if region is None:
            mon_idx = int(config.get("monitor_index", 1))
            if mon_idx >= len(sct.monitors):
                mon_idx = 1
            region = sct.monitors[mon_idx]
        raw = sct.grab(region)
        return np.array(raw)[:, :, :3]


def main() -> None:
    parser = argparse.ArgumentParser(description="Calibrate ROIs for Roblox Chop Bot")
    parser.add_argument(
        "--image", type=str, default=None, help="Optional screenshot path to calibrate on"
    )
    args = parser.parse_args()

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    if args.image:
        frame = cv2.imread(args.image)
        if frame is None:
            raise SystemExit(f"Cannot load image: {args.image}")
    else:
        print("Capturing screen in 2 seconds... switch to your Roblox window!")
        time.sleep(2.0)
        frame = capture_screen(config)

    h, w = frame.shape[:2]
    scale = min(1.0, 1280.0 / max(w, 1))

    state = {
        "selected_idx": 2,  # default to seg2_left
        "dragging": False,
        "start_pt": (0, 0),
        "curr_pt": (0, 0),
    }

    win_name = "ROI Calibrator | 1-6: Select ROI | Drag: Draw | S: Save | R: Recapture | Q: Quit"
    cv2.namedWindow(win_name, cv2.WINDOW_AUTOSIZE)

    def on_mouse(event: int, x: int, y: int, _flags: int, _param) -> None:
        orig_x = int(round(x / scale))
        orig_y = int(round(y / scale))

        if event == cv2.EVENT_LBUTTONDOWN:
            state["dragging"] = True
            state["start_pt"] = (orig_x, orig_y)
            state["curr_pt"] = (orig_x, orig_y)
        elif event == cv2.EVENT_MOUSEMOVE and state["dragging"]:
            state["curr_pt"] = (orig_x, orig_y)
        elif event == cv2.EVENT_LBUTTONUP and state["dragging"]:
            state["dragging"] = False
            x1, y1 = state["start_pt"]
            x2, y2 = orig_x, orig_y
            lx1, lx2 = sorted((max(0, min(w - 1, x1)), max(0, min(w, x2))))
            ly1, ly2 = sorted((max(0, min(h - 1, y1)), max(0, min(h, y2))))
            if (lx2 - lx1) >= 4 and (ly2 - ly1) >= 4:
                key = ROI_KEYS[state["selected_idx"]]
                config["rois"][key] = [
                    round(lx1 / w, 4),
                    round(ly1 / h, 4),
                    round(lx2 / w, 4),
                    round(ly2 / h, 4),
                ]
                print(f"[CALIBRATE] Updated {key} = {config['rois'][key]}")

    cv2.setMouseCallback(win_name, on_mouse)

    while True:
        det = detect_branches(frame, config)
        q = [None, None, None, None, get_seg5_branch(det)]
        chosen = choose_safe_side(q, get_seg6_branch(det), "L")
        vis = draw_debug_overlay(frame, det, chosen, bot_active=False, queue=q)

        # Highlight currently selected ROI info banner at the bottom
        sel_key = ROI_KEYS[state["selected_idx"]]
        banner = (
            f"Selected [{state['selected_idx'] + 1}]: {sel_key} | "
            "Drag mouse to redraw | 1-6 switch | S save | R recapture | Q quit"
        )
        cv2.rectangle(vis, (0, h - 34), (w, h), (20, 20, 20), -1)
        cv2.putText(vis, banner, (12, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1)

        if state["dragging"]:
            cv2.rectangle(vis, state["start_pt"], state["curr_pt"], (255, 0, 255), 2)

        disp = (
            cv2.resize(vis, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            if scale != 1.0
            else vis
        )
        cv2.imshow(win_name, disp)

        key = cv2.waitKey(20) & 0xFF
        if key in (ord("q"), ord("Q"), 27):
            break
        elif ord("1") <= key <= ord("6"):
            state["selected_idx"] = key - ord("1")
            print(f"[CALIBRATE] Selected: {ROI_KEYS[state['selected_idx']]}")
        elif key in (ord("r"), ord("R")) and not args.image:
            frame = capture_screen(config)
            h, w = frame.shape[:2]
            scale = min(1.0, 1280.0 / max(w, 1))
            print("[CALIBRATE] Recaptured screen.")
        elif key in (ord("s"), ord("S")):
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
            print(f"[CALIBRATE] Saved ROIs to {CONFIG_PATH}")

    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
