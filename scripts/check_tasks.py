# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Static checks for every task (no Docker), and the generated table in splits.md.

    python scripts/check_tasks.py            # check; exit 1 on any problem
    python scripts/check_tasks.py --write    # also rewrite the generated part of splits.md

What it checks, per task:
* the files Harbor needs exist;
* [task].name is "crossstack/<folder name>";
* task.toml has forge_tier (1-3), forge_domains and forge_milestones in [metadata];
* the canary is in every file the agent never sees, and in none that it does;
* a training task has one solution step per milestone, named NN-<milestone>.sh, in milestone order;
* a test task has no solution steps (training variants are never made from test tasks).

And across tasks: every test task combines domains in a way no training task does, and every one of
its domains appears in training (the compositional split).
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANARY = "CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89"
SPLITS = ("train", "test")
REQUIRED = ("task.toml", "instruction.md", "environment/Dockerfile", "tests/test.sh")
STEP = re.compile(r"^(\d{2})-([a-z0-9_-]+)\.sh$")
MILESTONE = re.compile(r"^[a-z][a-z0-9_]*$")
BEGIN, END = "<!-- splits:start -->", "<!-- splits:end -->"


def hidden_files(task: Path) -> list[Path]:
    """Files the agent never sees: they must carry the canary (JSON cannot hold a comment)."""
    files = [task / "task.toml", task / "environment" / "Dockerfile"]
    for folder in ("tests", "solution"):
        files += [p for p in sorted((task / folder).rglob("*")) if p.suffix in (".sh", ".py")]
    return [p for p in files if p.is_file()]


def visible_files(task: Path) -> list[Path]:
    """Files the agent sees: the instruction and everything copied into the image."""
    files = [task / "instruction.md"]
    files += [p for p in sorted((task / "environment").rglob("*")) if p.is_file() and p.name != "Dockerfile"]
    return files


def check_task(task: Path, split: str) -> tuple[dict, list[str]]:
    problems = [f"missing {name}" for name in REQUIRED if not (task / name).is_file()]
    if problems:
        return {}, problems
    try:
        manifest = tomllib.loads((task / "task.toml").read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        return {}, [f"task.toml: {exc}"]
    expected_name = f"crossstack/{task.name}"
    if manifest.get("task", {}).get("name") != expected_name:
        problems.append(f'[task].name must be "{expected_name}"')
    meta = manifest.get("metadata", {})
    tier, domains, milestones = meta.get("forge_tier"), meta.get("forge_domains"), meta.get("forge_milestones")
    if tier not in (1, 2, 3):
        problems.append("metadata.forge_tier must be 1, 2 or 3")
    if not (isinstance(domains, list) and domains and all(isinstance(d, str) and d for d in domains)):
        problems.append("metadata.forge_domains must be a non-empty list of names")
        domains = []
    elif len(set(domains)) != len(domains):
        problems.append("metadata.forge_domains has duplicates")
    if not (isinstance(milestones, list) and milestones and all(isinstance(m, str) and MILESTONE.match(m)
                                                                for m in milestones)):
        problems.append("metadata.forge_milestones must be a non-empty list of lowercase names")
        milestones = []
    elif len(set(milestones)) != len(milestones):
        problems.append("metadata.forge_milestones has duplicates")

    for path in hidden_files(task):
        if CANARY not in path.read_text(encoding="utf-8", errors="replace"):
            problems.append(f"no canary in {path.relative_to(task)}")
    for path in visible_files(task):
        if CANARY in path.read_text(encoding="utf-8", errors="replace"):
            problems.append(f"the agent can read the canary in {path.relative_to(task)}")

    tests_text = " ".join(p.read_text(encoding="utf-8", errors="replace")
                          for p in (task / "tests").rglob("*") if p.is_file() and p.suffix in (".sh", ".py"))
    if "reward.json" not in tests_text:
        problems.append("the tests never write reward.json (one score per milestone)")

    steps_dir = task / "solution" / "steps"
    steps = sorted(p.name for p in steps_dir.glob("*.sh")) if steps_dir.is_dir() else []
    if split == "test" and steps:
        problems.append("a test task must not have solution/steps (no training variants from test tasks)")
    if split == "train":
        if not (task / "solution" / "solve.sh").is_file():
            problems.append("missing solution/solve.sh")
        parsed = [STEP.match(name) for name in steps]
        if any(m is None for m in parsed):
            problems.append("solution/steps files must be named NN-<milestone>.sh")
        elif milestones:
            named = [m.group(2) for m in parsed if m]
            numbers = [int(m.group(1)) for m in parsed if m]
            if named != milestones:
                problems.append(f"solution/steps {named} must match forge_milestones {milestones} in order")
            elif numbers != list(range(1, len(numbers) + 1)):
                problems.append("solution/steps must be numbered 01, 02, ... without gaps")
    info = {"id": task.name, "split": split, "tier": tier, "domains": tuple(sorted(domains)),
            "milestones": milestones}
    return info, problems


def split_problems(tasks: list[dict]) -> list[str]:
    train = [t for t in tasks if t["split"] == "train"]
    train_combos = {t["domains"] for t in train}
    train_domains = {d for t in train for d in t["domains"]}
    problems = []
    for t in (t for t in tasks if t["split"] == "test"):
        if len(t["domains"]) > 1 and t["domains"] in train_combos:
            problems.append(f"test/{t['id']}: the combination {' + '.join(t['domains'])} is also in train")
        missing = [d for d in t["domains"] if d not in train_domains]
        if missing:
            problems.append(f"test/{t['id']}: domain(s) {', '.join(missing)} never appear in train")
    return problems


def splits_table(tasks: list[dict]) -> str:
    lines = ["| Split | Task | Tier | Domains | Milestones |", "|---|---|---|---|---|"]
    for t in sorted(tasks, key=lambda t: (SPLITS.index(t["split"]), t["tier"] or 0, t["id"])):
        lines.append(f"| {t['split']} | `{t['id']}` | {t['tier']} | {' + '.join(t['domains'])} | "
                     f"{', '.join(t['milestones'])} |")
    combos: dict[tuple, set] = {}
    for t in tasks:
        combos.setdefault(t["domains"], set()).add(t["split"])
    lines += ["", "| Domain combination | Splits |", "|---|---|"]
    for combo in sorted(combos):
        lines.append(f"| {' + '.join(combo)} | {', '.join(s for s in SPLITS if s in combos[combo])} |")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    tasks, problems = [], []
    for split in SPLITS:
        folder = ROOT / "tasks" / split
        # folders named <task>@<milestone> are training variants made by `forge tasks variants`: generated,
        # git-ignored, and checked by forge validate instead
        for task in sorted(p for p in folder.iterdir() if p.is_dir() and "@" not in p.name) if folder.is_dir() else []:
            info, found = check_task(task, split)
            problems += [f"{split}/{task.name}: {p}" for p in found]
            if info:
                tasks.append(info)
    problems += split_problems(tasks)

    splits_md = ROOT / "splits.md"
    text = splits_md.read_text(encoding="utf-8") if splits_md.is_file() else ""
    if BEGIN not in text or END not in text:
        problems.append(f"splits.md must contain {BEGIN} and {END}")
    else:
        head, rest = text.split(BEGIN, 1)
        _, tail = rest.split(END, 1)
        fresh = f"{head}{BEGIN}\n{splits_table(tasks)}\n{END}{tail}"
        if "--write" in argv:
            splits_md.write_text(fresh, encoding="utf-8")
        elif fresh != text:
            problems.append("splits.md is out of date: run python scripts/check_tasks.py --write")

    for problem in problems:
        print(f"error: {problem}")
    print(f"{len(tasks)} task(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
