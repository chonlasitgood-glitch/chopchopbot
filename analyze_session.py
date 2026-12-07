"""Analyze recorded Chop Bot sessions to diagnose failures and prepare v5 improvements.

Usage:
    .venv/bin/python analyze_session.py                        # Analyze latest session
    .venv/bin/python analyze_session.py recordings/session_... # Analyze specific session
"""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys


def find_latest_session(root: Path) -> Path:
    sessions = sorted(
        [p for p in root.glob("session_*") if p.is_dir()],
        key=lambda p: p.name,
    )
    if not sessions:
        raise SystemExit(f"No recorded sessions found in {root}")
    return sessions[-1]


def analyze(session_dir: Path) -> None:
    summary_path = session_dir / "session_summary.json"
    chops_path = session_dir / "chops.csv"
    rounds_path = session_dir / "rounds.csv"

    print("============================================================")
    print(f"  Session Analysis: {session_dir.name}")
    print("============================================================")

    if summary_path.exists():
        with open(summary_path, "r", encoding="utf-8") as f:
            summary = json.load(f)
        mon = summary.get("monitor_region", {})
        print(f"  Screen       : {mon.get('width', '?')}x{mon.get('height', '?')}")
        print(f"  Total Rounds : {summary.get('total_rounds', 0)}")
        print(f"  Total Chops  : {summary.get('total_chops', 0)}")
        print(
            f"  Score (Chops): Best={summary.get('best_chops', 0)} | "
            f"Avg={summary.get('avg_chops', 0.0)} | Min={summary.get('min_chops', 0)}"
        )

    rounds = []
    if rounds_path.exists():
        with open(rounds_path, "r", encoding="utf-8") as f:
            rounds = list(csv.DictReader(f))

    if rounds:
        reasons = Counter(r["end_reason"] for r in rounds)
        print(f"  End Reasons  : {dict(reasons)}")
        print("\n--- Per-Round Breakdown ---")
        print(
            f"{'Rnd':>3} | {'Chops':>5} | {'Dur(s)':>6} | {'AvgMs':>5} | "
            f"{'LastT%':>6} | {'Reason':<14} | {'LastQ -> Key':<16} | Replay Folder"
        )
        print("-" * 92)
        for r in rounds:
            print(
                f"{int(r['round_id']):3d} | {int(r['chops']):5d} | {float(r['duration_s']):6.1f} | "
                f"{float(r['avg_dt_ms']):5.0f} | {float(r['last_timer_pct']):5.1f}% | "
                f"{r['end_reason']:<14} | {r['last_queue']} -> {r['last_key']:<3} | {r['replay_dir']}"
            )
    else:
        print("\n  (No completed rounds recorded in rounds.csv yet)")

    if chops_path.exists():
        guards = Counter()
        total_chop_rows = 0
        dt_vals = []
        with open(chops_path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["event"] == "CHOP":
                    total_chop_rows += 1
                    if row["guard"]:
                        guards[row["guard"]] += 1
                    try:
                        v = float(row["dt_ms"])
                        if v > 0:
                            dt_vals.append(v)
                    except ValueError:
                        pass
        if total_chop_rows:
            avg_dt = sum(dt_vals) / len(dt_vals) if dt_vals else 0.0
            print("\n--- Telemetry Diagnostics ---")
            print(f"  Logged CHOP rows : {total_chop_rows}")
            print(f"  Overall avg dt   : {avg_dt:.1f} ms")
            print(f"  Guard triggers   : {dict(guards) if guards else 'None'}")

            early_deaths = [r for r in rounds if int(r["chops"]) <= 8]
            if early_deaths:
                print(
                    f"  [HINT] {len(early_deaths)}/{len(rounds)} round(s) ended at <= 8 chops. "
                    "Check init_annotated.jpg to verify ROI box alignment on your screen!"
                )


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze a recorded Chop Bot session")
    parser.add_argument(
        "session",
        nargs="?",
        default=None,
        help="Path to session folder (default: latest in recordings/)",
    )
    args = parser.parse_args()

    if args.session:
        session_dir = Path(args.session)
    else:
        session_dir = find_latest_session(Path(__file__).parent / "recordings")

    if not session_dir.exists():
        print(f"[ERROR] Session directory not found: {session_dir}")
        sys.exit(1)

    analyze(session_dir)


if __name__ == "__main__":
    main()
