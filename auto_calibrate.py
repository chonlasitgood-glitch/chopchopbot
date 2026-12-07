"""Automatic Multi-Resolution ROI Calibrator for Roblox Chop Bot (Windows + macOS).

Detects the Roblox timer bar on ANY screen size or aspect ratio (16:9 Windows Fullscreen,
16:10 macOS Windowed, 21:9 Ultrawide, 4K, etc.) and geometrically scales all ROIs
(S6, S5, S4, trunk, timer_bar, Play Again / Close buttons) relative to the timer bar.

Usage:
    python auto_calibrate.py                  # Capture live screen in 2s and save to config.json
    python auto_calibrate.py --image img.jpg  # Test calibration on a saved screenshot
"""

import argparse
import json
from pathlib import Path
import time
from typing import Optional, Tuple

import cv2
import mss
import numpy as np

CONFIG_PATH = Path(__file__).parent / "config.json"

# Proven reference geometry (1440x900 16:10 macOS Windowed)
REF_BAR = (0.360, 0.187, 0.640, 0.214)  # x1, y1, x2, y2
REF_CX = 0.500
REF_BAR_W = REF_BAR[2] - REF_BAR[0]     # 0.280
REF_BAR_Y2 = REF_BAR[3]                 # 0.214
REF_BAR_H = REF_BAR[3] - REF_BAR[1]     # 0.027

REF_ROIS = {
    "trunk_seg5": [0.460, 0.312, 0.540, 0.362],
    "trunk_seg6": [0.460, 0.242, 0.540, 0.312],
    "seg6_left":  [0.355, 0.242, 0.390, 0.312],
    "seg6_right": [0.610, 0.242, 0.645, 0.312],
    "seg5_left":  [0.355, 0.312, 0.390, 0.362],
    "seg5_right": [0.610, 0.312, 0.645, 0.362],
    "seg4_left":  [0.355, 0.375, 0.390, 0.430],
    "seg4_right": [0.610, 0.375, 0.645, 0.430],
}

REF_AUTO_RESTART = {
    "play_again_roi": [0.34, 0.63, 0.48, 0.70],
    "close_roi":      [0.52, 0.63, 0.66, 0.70],
    "header_roi":     [0.35, 0.27, 0.65, 0.34],
    "click_pos":      [0.41, 0.665],
}


def detect_timer_bar_bounds(frame_bgr: np.ndarray) -> Optional[Tuple[float, float, float, float]]:
    """Locate the top timer bar [x1, y1, x2, y2] in normalized coordinates (0..1)."""
    h, w = frame_bgr.shape[:2]
    y_min, y_max = int(h * 0.08), int(h * 0.32)
    x_min, x_max = int(w * 0.20), int(w * 0.80)
    band = frame_bgr[y_min:y_max, x_min:x_max].astype(np.int16)
    if band.size == 0:
        return None

    b, g, r = band[:, :, 0], band[:, :, 1], band[:, :, 2]
    # Timer bar lit pixels are bright green / yellow / orange (low blue, high green or red)
    lit = ((g > 130) & ((g - b) > 55)) | ((r > 180) & (g > 100) & ((r - b) > 70))
    row_frac = np.mean(lit, axis=1)
    lit_rows = np.where(row_frac > 0.14)[0]
    if len(lit_rows) < 6:
        return None

    # Take the thickest contiguous vertical band (the timer bar)
    splits = np.where(np.diff(lit_rows) > 3)[0] + 1
    groups = np.split(lit_rows, splits)
    best_grp = max(groups, key=len)
    if len(best_grp) < 6:
        return None

    by1 = y_min + int(best_grp[0])
    by2 = y_min + int(best_grp[-1])
    mid_y = (by1 + by2) // 2

    # Find full horizontal span of the timer bar (lit interior + dark empty right half + black border)
    row_bgr = frame_bgr[mid_y, x_min:x_max].astype(np.int16)
    rb, rg, rr = row_bgr[:, 0], row_bgr[:, 1], row_bgr[:, 2]
    is_bar_col = (
        ((rg > 120) & ((rg - rb) > 50))
        | ((rr > 170) & ((rr - rb) > 65))
        | ((rr < 48) & (rg < 48) & (rb < 48))
    )
    cols = np.where(is_bar_col)[0]
    if len(cols) < int(w * 0.12):
        return None

    # Keep the widest contiguous horizontal span
    csplits = np.where(np.diff(cols) > 6)[0] + 1
    cgroups = np.split(cols, csplits)
    best_c = max(cgroups, key=len)
    bx1 = x_min + int(best_c[0])
    bx2 = x_min + int(best_c[-1])

    # Inset slightly from the outer black border
    pad_x = max(2, int((bx2 - bx1) * 0.015))
    pad_y = max(1, int((by2 - by1) * 0.08))
    return (
        round((bx1 + pad_x) / w, 4),
        round((by1 + pad_y) / h, 4),
        round((bx2 - pad_x) / w, 4),
        round((by2 - pad_y) / h, 4),
    )


def scale_config_from_bar(bar: Tuple[float, float, float, float], config: dict) -> dict:
    """Scale all ROIs and auto_restart coordinates relative to the detected timer bar."""
    bx1, by1, bx2, by2 = bar
    cx = (bx1 + bx2) / 2.0
    bw = bx2 - bx1
    bh = by2 - by1
    sx = max(0.55, min(1.45, bw / REF_BAR_W))
    sy = max(0.75, min(1.35, bh / REF_BAR_H))

    def _map_box(r: list) -> list:
        nx1 = max(0.0, min(0.99, cx + (r[0] - REF_CX) * sx))
        ny1 = max(0.0, min(0.99, by2 + (r[1] - REF_BAR_Y2) * sy))
        nx2 = max(nx1 + 0.005, min(1.0, cx + (r[2] - REF_CX) * sx))
        ny2 = max(ny1 + 0.005, min(1.0, by2 + (r[3] - REF_BAR_Y2) * sy))
        return [round(nx1, 4), round(ny1, 4), round(nx2, 4), round(ny2, 4)]

    out = json.loads(json.dumps(config))
    out["detection"]["timer_bar_roi"] = [bx1, by1, bx2, by2]
    out["rois"] = {k: _map_box(v) for k, v in REF_ROIS.items()}

    if "auto_restart" in out:
        for k in ("play_again_roi", "close_roi", "header_roi"):
            out["auto_restart"][k] = _map_box(REF_AUTO_RESTART[k])
        cp = REF_AUTO_RESTART["click_pos"]
        out["auto_restart"]["click_pos"] = [
            round(max(0.0, min(1.0, cx + (cp[0] - REF_CX) * sx)), 4),
            round(max(0.0, min(1.0, by2 + (cp[1] - REF_BAR_Y2) * sy)), 4),
        ]
    return out


def auto_calibrate_screen(config: dict, frame_bgr: Optional[np.ndarray] = None) -> Tuple[bool, dict, str]:
    """Detect timer bar on live screen (or provided frame) and return (ok, new_config, message)."""
    if frame_bgr is None:
        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            region = config.get("window_region")
            if region is None:
                mon_idx = int(config.get("monitor_index", 1))
                if mon_idx >= len(sct.monitors):
                    mon_idx = 1
                region = sct.monitors[mon_idx]
            frame_bgr = np.array(sct.grab(region))[:, :, :3]

    bar = detect_timer_bar_bounds(frame_bgr)
    if bar is None:
        return False, config, "ไม่พบแถบเวลา (กรุณาเปิดหน้าเกม Roblox ตอนเริ่มตัดไม้ก่อน)"

    new_cfg = scale_config_from_bar(bar, config)
    h, w = frame_bgr.shape[:2]
    return (
        True,
        new_cfg,
        f"ปรับกรอบอัตโนมัติสำเร็จ ({w}x{h} | timer_bar={list(bar)})",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-Calibrate ROIs for any screen resolution")
    parser.add_argument("--image", type=str, default=None, help="Optional screenshot path")
    parser.add_argument("--dry-run", action="store_true", help="Print calibrated ROIs without saving")
    args = parser.parse_args()

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    if args.image:
        frame = cv2.imread(args.image)
        if frame is None:
            raise SystemExit(f"Cannot load image: {args.image}")
    else:
        print("Switching to Roblox... capturing screen in 2 seconds!")
        time.sleep(2.0)
        frame = None

    ok, new_cfg, msg = auto_calibrate_screen(config, frame_bgr=frame)
    print(f"[AUTO-CALIBRATE] {msg}")
    if not ok:
        raise SystemExit(1)

    if not args.dry_run:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(new_cfg, f, indent=2)
        print(f"[AUTO-CALIBRATE] Saved updated ROIs to {CONFIG_PATH}")
    else:
        print(json.dumps(new_cfg["rois"], indent=2))


if __name__ == "__main__":
    main()
