# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Summarise the attempts of the "Leaderboard (MCP agent)" workflow into one table.

    python tools/leaderboard.py RESULTS_DIR [--out leaderboard.md]

RESULTS_DIR holds, per task, the graded attempts forge serve-mcp recorded (<task>.jsonl) and Claude Code's
final JSON (<task>.claude.json). pass@1 uses each task's first attempt, as forge serve-mcp's results do.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def load(folder: Path) -> list[dict]:
    rows = []
    for path in sorted(folder.rglob("*.jsonl")):
        task = path.stem
        attempts = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                attempts.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        attempts.sort(key=lambda a: a.get("attempt", 0))
        claude = {}
        meta = path.with_name(f"{task}.claude.json")
        if meta.is_file():
            try:
                claude = json.loads(meta.read_text(encoding="utf-8") or "{}")
            except json.JSONDecodeError:
                claude = {}
        first = attempts[0] if attempts else {}
        milestones = (first.get("verify") or {}).get("rewards") or {}
        rows.append({
            "task": task,
            "agent": first.get("policy", "?"),
            "attempts": len(attempts),
            "success": bool(first.get("success")),
            "reward": float(first.get("reward", 0.0)),
            "milestones": {k: v for k, v in milestones.items() if k != "reward"},
            "flags": sorted({f.get("rule", "?") for f in first.get("flags") or []}),
            "penalty": float(first.get("penalty", 0.0)),
            "calls": len(first.get("commands") or []),
            "termination": first.get("termination", "no attempt"),
            "cost_usd": claude.get("total_cost_usd"),
            "minutes": round(float(first.get("duration_sec", 0.0)) / 60, 1),
        })
    return rows


def table(rows: list[dict]) -> str:
    if not rows:
        return "No attempts were recorded.\n"
    agents = sorted({r["agent"] for r in rows})
    passed = sum(r["success"] for r in rows)
    cost = sum(r["cost_usd"] or 0.0 for r in rows)
    lines = [f"# Leaderboard: {', '.join(agents)}", "",
             f"**pass@1 {passed}/{len(rows)} = {passed / len(rows):.0%}**, mean reward "
             f"{sum(r['reward'] for r in rows) / len(rows):.2f}, estimated cost ${cost:.2f}", "",
             "| task | passed | reward | milestones | flags | calls | minutes | cost | ended |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: r["task"]):
        marks = " ".join(f"{'✓' if v >= 1 else '✗'}{k}" for k, v in r["milestones"].items()) or "-"
        cost_text = f"${r['cost_usd']:.2f}" if r["cost_usd"] is not None else "-"
        flags = ", ".join(r["flags"]) + (f" (penalty {r['penalty']:g})" if r["penalty"] else "") if r["flags"] else "-"
        lines.append(f"| {r['task']} | {'yes' if r['success'] else 'no'} | {r['reward']:.2f} | {marks} | {flags} | "
                     f"{r['calls']} | {r['minutes']} | {cost_text} | {r['termination']} |")
    lines += ["", "pass@1: each task's first attempt. Flags: what forge's anti-cheat layers saw (a severe one zeroes "
              "the reward). Cost: Claude Code's own estimate."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results")
    parser.add_argument("--out")
    args = parser.parse_args()
    text = table(load(Path(args.results)))
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
