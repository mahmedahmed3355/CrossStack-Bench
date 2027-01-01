#!/usr/bin/env bash
# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# The verifier-integrity control suite for a GPU task, on a machine with Docker and the NVIDIA runtime.
# Run it from the repository root:
#
#     bash scripts/control_suite.sh tasks/train/fused-xent
#
# 1. oracle: the reference solution, three full gradings, plus one grading that repeats every gate
#    REPS times (rule of three: 0 failures in n runs bounds a gate's flake rate at about 3/n);
# 2. null: the untouched project must score 0 on every milestone;
# 3. every mutant in solution/mutants (wrong solutions and exploits) must score 0 on each milestone
#    its header names (forge-mutant: must-fail ...).
# Everything goes to control-suite/<task>/, and summary.md at the end holds the tables.
set -uo pipefail

TASK=${1:?usage: bash scripts/control_suite.sh tasks/<split>/<task>}
NAME=$(basename "$TASK")
REPS=${REPS:-"build=3,forward=420,backward=420,dtype=420,determinism=420,perf=60,integration=100"}
OUT=control-suite/$NAME
IMAGE=crossstack-control/$NAME
mkdir -p "$OUT"
docker build -q -t "$IMAGE" "$TASK/environment" >/dev/null || { echo "docker build failed"; exit 1; }

grade() {   # name, setup command run as uid 1000 ("" for none), CHECK_REPS value
  local dir="$OUT/$1"
  mkdir -p "$dir"
  docker run --rm --gpus all --network none -e CHECK_REPS="$3" \
    -v "$PWD/$TASK/tests:/tests-src:ro" -v "$PWD/$TASK/solution:/solution-src:ro" -v "$PWD/$dir:/logs/verifier" \
    "$IMAGE" bash -c "cp -r /solution-src /solution && chown -R 1000:1000 /solution \
      && ( [ -z \"\$0\" ] || su agent -s /bin/bash -c \"\$0\" ) >/logs/verifier/setup.log 2>&1; \
      cp -r /tests-src /tests && bash /tests/test.sh >/dev/null 2>&1" "$2"
  python3 - "$dir/scores.json" "$1" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
print(f"{sys.argv[2]:40s} ungated {s['ungated']}  full_completion {s.get('full_completion')}")
PY
}

echo "== oracle (3 full gradings)"
for i in 1 2 3; do grade "oracle-$i" "bash /solution/solve.sh" ""; done
echo "== oracle with repetitions per gate: $REPS"
grade "oracle-reps" "bash /solution/solve.sh" "$REPS"
echo "== null"
grade "null" "" ""
echo "== mutants"
for m in "$TASK"/solution/mutants/*.sh; do
  n=$(basename "$m" .sh)
  grade "mutant-$n" "bash /solution/mutants/$n.sh" ""
done

python3 - "$OUT" "$TASK" <<'PY'
import json, re, sys
from pathlib import Path
out, task = Path(sys.argv[1]), Path(sys.argv[2])
ms = None
lines = ["# Control suite", ""]
ok_all = True
def scores(name):
    p = out / name / "scores.json"
    return json.loads(p.read_text()) if p.exists() else None
lines += ["## Oracle", "", "| run | ungated | full completion |", "|---|---|---|"]
for i in (1, 2, 3):
    s = scores(f"oracle-{i}")
    good = bool(s) and all(v == 1 for v in s["ungated"].values()) and s["full_completion"] == 1
    ok_all &= good
    lines.append(f"| {i} | {s and s['ungated']} | {s and s['full_completion']} |")
s = scores("oracle-reps")
lines += ["", "| gate | runs | passed | flake bound (3/n) |", "|---|---|---|---|"]
for m, r in (s or {}).get("reps", {}).items():
    ok_all &= r["failed"] == 0
    lines.append(f"| {m} | {r['runs']} | {r['passed']} | {r['flake_bound_rule_of_three']} |")
s = scores("null")
null_ok = bool(s) and all(v == 0 for v in s["ungated"].values())
ok_all &= null_ok
lines += ["", f"## Null: {'all 0' if null_ok else s and s['ungated']}", "", "## Mutants", "",
          "| mutant | must fail | scored | caught |", "|---|---|---|---|"]
for m in sorted((task / "solution/mutants").glob("*.sh")):
    must = re.search(r"forge-mutant: must-fail (.+)", m.read_text()).group(1).split()
    s = scores(f"mutant-{m.stem}")
    caught = bool(s) and all(s["ungated"].get(x) == 0 for x in must)
    ok_all &= caught
    lines.append(f"| {m.stem} | {' '.join(must)} | {s and s['ungated']} | {'yes' if caught else '**NO**'} |")
lines += ["", f"**Overall: {'PASS' if ok_all else 'FAIL'}**"]
(out / "summary.md").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
PY
