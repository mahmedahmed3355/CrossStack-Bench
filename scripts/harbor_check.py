# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
"""Check that Harbor itself reads and runs a task like forge does.

    python scripts/harbor_check.py tasks/train/orders-api            # parse + lint
    python scripts/harbor_check.py tasks/train/orders-api --run      # also run Harbor's oracle and nop agents

Parse: Harbor's own task model and forge's loader agree on timeouts, users, workdir, network and memory.
Lint: Harbor's linter finds nothing but the two recommendations this benchmark does not follow on purpose
(images pinned by tag, not digest; a shared verifier, made safe by the measures in CONTRIBUTING.md).
Run: with Harbor's harness, the oracle agent scores 1 and the nop agent 0 on every milestone, so anyone can
run their own Harbor agent on these tasks and get the same per-milestone scores as forge.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ALLOWED_LINT = {"unpinned-image", "shared-verifier"}


def parse_and_lint(task: Path) -> list[str]:
    from harbor import lint
    from harbor.models.task.task import Task

    from forge_rl.tasks.loader import load_task
    theirs, ours = Task(task).config, load_task(task, task.parent.name)
    problems = []
    pairs = {
        "agent timeout": (ours.agent_timeout_sec, theirs.agent.timeout_sec),
        "verifier timeout": (ours.verifier_timeout_sec, theirs.verifier.timeout_sec),
        "agent user": (ours.agent_user, None if theirs.agent.user is None else str(theirs.agent.user)),
        "workdir": (ours.workdir, theirs.environment.workdir),
        "network": (ours.network, theirs.environment.network_mode.value),
        "memory": (ours.memory_mb, theirs.environment.memory_mb),
    }
    problems += [f"forge and Harbor read {name} differently: {a!r} / {b!r}" for name, (a, b) in pairs.items() if a != b]
    for finding in lint.lint_task(task):
        rule = str(getattr(finding.rule, "value", finding.rule))
        if rule not in ALLOWED_LINT:
            problems.append(f"harbor lint {rule}: {finding.message}")
    return problems


def run_agent(task: Path, agent: str) -> dict:
    """The rewards Harbor's verifier recorded for one trial of `agent`."""
    with tempfile.TemporaryDirectory(prefix=f"harbor-{agent}-") as jobs:
        command = ["harbor", "run", "-p", str(task), "-a", agent, "-o", jobs, "-y", "-q", "-n", "1"]
        done = subprocess.run(command, capture_output=True, text=True)
        results = [json.loads(p.read_text()) for p in Path(jobs).rglob("result.json")]
        trials = [r for r in results if isinstance(r, dict) and "verifier_result" in r]
        if not trials:
            raise SystemExit(f"harbor run -a {agent} left no trial result (exit {done.returncode}):\n"
                             f"{done.stdout[-2000:]}\n{done.stderr[-2000:]}")
        trial = trials[0]
        if trial.get("exception_info"):
            raise SystemExit(f"harbor run -a {agent}: {json.dumps(trial['exception_info'])[:2000]}")
        return (trial.get("verifier_result") or {}).get("rewards") or {}


def main(argv: list[str]) -> int:
    run = "--run" in argv
    tasks = [Path(a) for a in argv if not a.startswith("--")]
    problems = []
    for task in tasks:
        import tomllib
        milestones = tomllib.loads((task / "task.toml").read_text())["metadata"]["forge_milestones"]
        found = parse_and_lint(task)
        if run and not found:
            for agent, want in (("oracle", 1), ("nop", 0)):
                rewards = run_agent(task, agent)
                print(f"{task.name} {agent}: {rewards}")
                wrong = [m for m in milestones if rewards.get(m) != want]
                if wrong:
                    found.append(f"harbor {agent}: milestones {', '.join(wrong)} are not {want}: {rewards}")
        problems += [f"{task}: {p}" for p in found]
        print(f"{task}: {'ok' if not found else f'{len(found)} problem(s)'}")
    for problem in problems:
        print(f"error: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
