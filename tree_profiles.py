"""Per-Tree Strategy Engine for Roblox Chop Bot v8.

Identifies the active tree in < 0.05ms using (score_band + trunk_rgb) against `trees.json`
and returns its tailored strategy:
  - queue_mode: 'normal' (Q[0:2]) vs 'tall' (Q[1:3] after transition_chops)
  - branch_threshold & min_side_diff
  - target_delay_ms
"""

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


class TreeDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.default_profile: Dict[str, Any] = {
            "name": "default",
            "display_name": "Unknown Tree",
            "queue_mode": "normal",
            "transition_chops": 4,
            "branch_threshold": 0.06,
            "min_side_diff": 0.04,
            "target_delay_ms": 84.0,
        }
        self.trees: List[Dict[str, Any]] = []
        self._by_name: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        with open(self.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if "default" in data:
            self.default_profile.update(data["default"])
        self.trees = list(data.get("trees", []))
        self._by_name = {t["name"]: t for t in self.trees}

    def save(self) -> None:
        payload = {
            "version": "v8",
            "default": self.default_profile,
            "trees": self.trees,
        }
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def get_by_name(self, name: str) -> Dict[str, Any]:
        return self._by_name.get(name, self.default_profile)

    def identify(self, score: int, trunk_rgb: Tuple[int, int, int]) -> Dict[str, Any]:
        """Match current (score, trunk_rgb) to the closest tree profile in trees.json."""
        r, g, b = int(trunk_rgb[0]), int(trunk_rgb[1]), int(trunk_rgb[2])
        best_tree: Optional[Dict[str, Any]] = None
        best_dist = 1e9

        for t in self.trees:
            if not (int(t["score_min"]) <= score <= int(t["score_max"])):
                continue
            cr, cg, cb = t["rgb_center"]
            dist = math.sqrt((r - cr) ** 2 + (g - cg) ** 2 + (b - cb) ** 2)
            if dist <= float(t.get("rgb_tol", 45)) and dist < best_dist:
                best_dist = dist
                best_tree = t

        if best_tree is not None:
            return best_tree

        # Fallback: high-score unknown tree (500+) still gets fast high-tier delay
        fallback = dict(self.default_profile)
        if score >= 500:
            fallback["target_delay_ms"] = 48.0
            fallback["display_name"] = f"High-Tier ({score}+)"
        elif score >= 350:
            fallback["target_delay_ms"] = 62.0
        return fallback
