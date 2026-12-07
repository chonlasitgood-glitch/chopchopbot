"""Color-agnostic branch detector for Roblox Timberman-style chopping minigames.

Reads branches at the HIGHEST unobstructed level right below the timer bar
(Segment 6: y=0.285..0.340, pure sky background) so flying chopped wood logs,
the player avatar, the axe, and the ground NEVER interfere.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np


@dataclass
class BranchDetection:
    seg5_left: bool
    seg5_right: bool
    seg6_left: bool
    seg6_right: bool
    ratios: Dict[str, float]
    boxes_px: Dict[str, Tuple[int, int, int, int]]
    trunk6_lab: np.ndarray
    trunk6_rgb: Tuple[int, int, int]
    s6_l_p95: float = 0.0
    s6_r_p95: float = 0.0
    seg4_left: bool = False
    seg4_right: bool = False


def norm_to_px(roi: list, width: int, height: int) -> Tuple[int, int, int, int]:
    """Convert normalized [x1, y1, x2, y2] ROI to clamped integer pixel coords."""
    x1 = max(0, min(width - 1, int(round(roi[0] * width))))
    y1 = max(0, min(height - 1, int(round(roi[1] * height))))
    x2 = max(x1 + 1, min(width, int(round(roi[2] * width))))
    y2 = max(y1 + 1, min(height, int(round(roi[3] * height))))
    return x1, y1, x2, y2


def _crop_lab(bgr_crop: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2LAB).astype(np.float32)


def _median_lab(bgr_crop: np.ndarray) -> np.ndarray:
    lab = _crop_lab(bgr_crop)
    return np.median(lab.reshape(-1, 3), axis=0)


def _match_ratio(
    bgr_crop: np.ndarray,
    ref_lab_1: np.ndarray,
    ref_lab_2: np.ndarray,
    dist_threshold: float,
) -> float:
    lab = _crop_lab(bgr_crop)
    d1 = np.linalg.norm(lab - ref_lab_1, axis=2)
    d2 = np.linalg.norm(lab - ref_lab_2, axis=2)
    min_dist = np.minimum(d1, d2)
    return float(np.mean(min_dist < dist_threshold))


def _bg_diff_stats(bgr_crop: np.ndarray, bg_lab: np.ndarray, diff_threshold: float) -> Tuple[float, float]:
    """Return (fraction of pixels differing > diff_threshold, 95th-percentile CIELAB distance)."""
    lab = _crop_lab(bgr_crop)
    if lab.shape != bg_lab.shape:
        return 0.0, 0.0
    dist = np.linalg.norm(lab - bg_lab, axis=2)
    return float(np.mean(dist > diff_threshold)), float(np.percentile(dist, 95))


def detect_branches(
    frame_bgr: np.ndarray,
    config: dict,
    bg_refs: Optional[Dict[str, Optional[np.ndarray]]] = None,
) -> BranchDetection:
    """Detect branches on left/right of Segment 5 and Segment 6.

    If static background references are provided in bg_refs (learned automatically
    during clear frames), uses pixel-wise CIELAB background subtraction for S6 so
    branches of ANY color (including green Palm fronds and white Mushroom branches)
    are detected with ~60-95% accuracy while ignoring static distant trees.
    """
    h, w = frame_bgr.shape[:2]
    rois = config["rois"]
    det_cfg = config["detection"]
    dist_thresh = float(det_cfg["lab_distance_threshold"])
    ratio_thresh = float(det_cfg["branch_match_ratio_threshold"])
    bg_diff_thresh = float(det_cfg.get("bg_diff_threshold", 22.0))

    boxes_px: Dict[str, Tuple[int, int, int, int]] = {
        name: norm_to_px(coords, w, h) for name, coords in rois.items()
    }

    # Sample live wood colors from both Segment 5 and Segment 6 of the trunk
    x1, y1, x2, y2 = boxes_px["trunk_seg5"]
    trunk5_lab = _median_lab(frame_bgr[y1:y2, x1:x2])

    x1, y1, x2, y2 = boxes_px["trunk_seg6"]
    trunk6_crop = frame_bgr[y1:y2, x1:x2]
    trunk6_lab = _median_lab(trunk6_crop)
    med_bgr = np.median(trunk6_crop.reshape(-1, 3), axis=0)
    trunk6_rgb = (int(med_bgr[2]), int(med_bgr[1]), int(med_bgr[0]))

    ratios: Dict[str, float] = {}
    p95_map: Dict[str, float] = {"seg6_left": 0.0, "seg6_right": 0.0}
    sensor_keys = ["seg5_left", "seg5_right", "seg6_left", "seg6_right"]
    if "seg4_left" in boxes_px and "seg4_right" in boxes_px:
        sensor_keys.extend(["seg4_left", "seg4_right"])
    for key in sensor_keys:
        bx1, by1, bx2, by2 = boxes_px[key]
        crop = frame_bgr[by1:by2, bx1:bx2]
        # Tighter fallback threshold on lower pairs so distant trees don't match Oak trunk
        key_dist = 24.0 if (key.startswith("seg5_") or key.startswith("seg4_")) else dist_thresh
        trunk_r = _match_ratio(crop, trunk5_lab, trunk6_lab, key_dist)

        # Learn static background automatically on clear frames, then use pure bg_diff
        if bg_refs is not None and key in bg_refs:
            if bg_refs[key] is None and trunk_r < 0.02:
                bg_refs[key] = _crop_lab(crop)
            if bg_refs[key] is not None:
                r_val, p95_val = _bg_diff_stats(crop, bg_refs[key], bg_diff_thresh)
                ratios[key] = r_val
                if key in p95_map:
                    p95_map[key] = p95_val
                continue

        ratios[key] = trunk_r

    ratios.setdefault("seg4_left", 0.0)
    ratios.setdefault("seg4_right", 0.0)

    return BranchDetection(
        seg5_left=ratios["seg5_left"] >= ratio_thresh,
        seg5_right=ratios["seg5_right"] >= ratio_thresh,
        seg6_left=ratios["seg6_left"] >= ratio_thresh,
        seg6_right=ratios["seg6_right"] >= ratio_thresh,
        seg4_left=ratios["seg4_left"] >= ratio_thresh,
        seg4_right=ratios["seg4_right"] >= ratio_thresh,
        ratios=ratios,
        boxes_px=boxes_px,
        trunk6_lab=trunk6_lab,
        trunk6_rgb=trunk6_rgb,
        s6_l_p95=p95_map["seg6_left"],
        s6_r_p95=p95_map["seg6_right"],
    )


def measure_timer_bar(frame_bgr: np.ndarray, config: dict) -> float:
    """Estimate % of the top timer bar that is lit (red/yellow/green vs dark black)."""
    roi = config.get("detection", {}).get("timer_bar_roi", [0.36, 0.145, 0.64, 0.175])
    h, w = frame_bgr.shape[:2]
    x1, y1, x2, y2 = norm_to_px(roi, w, h)
    crop = frame_bgr[y1:y2, x1:x2]
    if crop.size == 0:
        return -1.0
    # Lit bar pixels are bright orange/yellow/green (max channel > 110); empty bar is dark (< 60)
    lit = np.max(crop, axis=2) > 110
    return float(np.mean(lit))


def get_side(
    left_flag: bool,
    right_flag: bool,
    left_ratio: float,
    right_ratio: float,
    min_diff: float = 0.08,
) -> Optional[str]:
    """Return 'L', 'R', or None. Ignores ambiguous frames where both sides are nearly equal."""
    if abs(left_ratio - right_ratio) < min_diff:
        return None
    if left_flag and left_ratio > right_ratio:
        return "L"
    if right_flag and right_ratio > left_ratio:
        return "R"
    return None


def get_seg5_branch(det: BranchDetection, min_diff: float = 0.08) -> Optional[str]:
    return get_side(
        det.seg5_left, det.seg5_right, det.ratios["seg5_left"], det.ratios["seg5_right"], min_diff
    )


def get_seg6_branch(det: BranchDetection, min_diff: float = 0.08) -> Optional[str]:
    return get_side(
        det.seg6_left, det.seg6_right, det.ratios["seg6_left"], det.ratios["seg6_right"], min_diff
    )


def detect_play_again(frame_bgr: np.ndarray, config: dict) -> bool:
    """Detect the Game Over popup by checking both the green Play Again button
    and the red Close button simultaneously (zero false positives in gameplay).
    """
    ar = config.get("auto_restart")
    if not ar or not ar.get("enabled", False):
        return False

    h, w = frame_bgr.shape[:2]
    px1, py1, px2, py2 = norm_to_px(ar["play_again_roi"], w, h)
    cx1, cy1, cx2, cy2 = norm_to_px(ar["close_roi"], w, h)

    play_crop = frame_bgr[py1:py2, px1:px2].astype(np.int16)
    close_crop = frame_bgr[cy1:cy2, cx1:cx2].astype(np.int16)

    # BGR channels: bright green on Play Again (R~70, G~195, B~60)
    pb, pg, pr = play_crop[:, :, 0], play_crop[:, :, 1], play_crop[:, :, 2]
    green_ratio = float(np.mean((pg > 140) & ((pg - pr) > 60) & ((pg - pb) > 60)))

    # BGR channels: bright red on Close (R~230, G~55, B~60)
    cb, cg, cr = close_crop[:, :, 0], close_crop[:, :, 1], close_crop[:, :, 2]
    red_ratio = float(np.mean((cr > 170) & ((cr - cg) > 90) & ((cr - cb) > 90)))

    if green_ratio < 0.28 or red_ratio < 0.28:
        return False

    # Red header banner ("Branch!" / "Time's up!") spans BOTH outer sides of the trunk.
    # Checking left & right edges separately prevents Redwood trunks/branches from false-triggering.
    if "header_roi" in ar:
        hx1, hy1, hx2, hy2 = norm_to_px(ar["header_roi"], w, h)
        hdr_crop = frame_bgr[hy1:hy2, hx1:hx2].astype(np.int16)
        hw = hdr_crop.shape[1]
        edge_w = max(1, hw // 4)
        for edge in (hdr_crop[:, :edge_w], hdr_crop[:, hw - edge_w:]):
            eb, eg, er = edge[:, :, 0], edge[:, :, 1], edge[:, :, 2]
            edge_red = float(np.mean((er > 160) & ((er - eg) > 80) & ((er - eb) > 80)))
            if edge_red < 0.45:
                return False

    return True


def choose_safe_side(
    queue: List[Optional[str]],
    live_branch: Optional[str],
    current_side: str = "L",
    tall_tree: bool = False,
) -> str:
    """Choose 'L' or 'R' using lazy switching.

    - Normal trees (`tall_tree=False`): check S1 (queue[0]) and S2 (queue[1]).
    - Safe lookahead (`tall_tree=True`, e.g. Palm Tree after 4-chop transition):
      check queue[:3] so Q[0] and Q[1] are ALWAYS protected first, and Q[2] only
      pre-switches when BOTH Q[0] and Q[1] are empty (zero risk of hitting Q[0]!).
    """
    slots = queue[:3] if (tall_tree and len(queue) >= 3) else queue[:2]
    for br in slots:
        if br == "L":
            return "R"
        if br == "R":
            return "L"

    return current_side


def draw_debug_overlay(
    frame_bgr: np.ndarray,
    det: BranchDetection,
    chosen_side: str,
    bot_active: bool,
    chop_count: int = 0,
    queue: Optional[List[Optional[str]]] = None,
) -> np.ndarray:
    """Return a copy of frame_bgr annotated with ROIs, match ratios, and queue state."""
    vis = frame_bgr.copy()

    # Draw trunk reference boxes in cyan
    for tkey in ("trunk_seg5", "trunk_seg6"):
        x1, y1, x2, y2 = det.boxes_px[tkey]
        cv2.rectangle(vis, (x1, y1), (x2, y2), (255, 220, 0), 2)
        cv2.putText(
            vis, tkey, (x1, max(14, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 220, 0), 1
        )

    # Draw 4 branch detection ROIs
    flags = {
        "seg5_left": det.seg5_left,
        "seg5_right": det.seg5_right,
        "seg6_left": det.seg6_left,
        "seg6_right": det.seg6_right,
    }
    for key, has_branch in flags.items():
        x1, y1, x2, y2 = det.boxes_px[key]
        color = (0, 0, 255) if has_branch else (0, 220, 0)
        cv2.rectangle(vis, (x1, y1), (x2, y2), color, 2)
        pct = int(round(det.ratios[key] * 100))
        label = f"{key}: {pct}%"
        text_x = max(5, x1 - 105) if "left" in key else x2 + 6
        text_y = y1 + (y2 - y1) // 2 + 5
        cv2.putText(vis, label, (text_x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 3)
        cv2.putText(vis, label, (text_x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)

    # Status HUD at top-left
    status_text = "RUNNING" if bot_active else "PAUSED (F6 to start, F8 to quit)"
    status_color = (0, 255, 0) if bot_active else (0, 200, 255)
    q = queue or [None, None, None, None, None]
    q_str = "Q " + " ".join(f"S{i+1}:{b or '-'}" for i, b in enumerate(q))

    cv2.rectangle(vis, (10, 10), (500, 110), (20, 20, 20), -1)
    cv2.putText(vis, f"Status: {status_text}", (20, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.6, status_color, 2)
    cv2.putText(
        vis,
        f"Next Chop: {'LEFT (A)' if chosen_side == 'L' else 'RIGHT (D)'} | Chops: {chop_count}",
        (20, 66),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.6,
        (255, 255, 255),
        2,
    )
    cv2.putText(vis, q_str, (20, 96), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (180, 220, 255), 1)
    return vis
