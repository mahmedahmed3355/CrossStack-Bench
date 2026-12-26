#!/usr/bin/env bash
# The first hour on a rented GPU machine. Run it from the repository root:
#
#     bash scripts/gpu-smoke.sh
#
# It checks the machine (GPU, Docker, disk), installs forge with vLLM in .venv-forge, checks the model,
# and runs experiments/smoke-gpu.yaml (Qwen3-4B, vLLM, 5 GRPO steps for two arms) on a few real tasks.
# Everything goes to gpu-smoke/log.txt, and gpu-smoke.tar.gz at the end holds the log and the reports:
# send that. It stops at the first failed step, so a broken machine costs minutes, not hours.
#
# Change the tasks or the model with environment variables:
#     TRAIN="metrics-exporter cdc-sync" TEST="eval-cluster" MODEL=Qwen/Qwen3-1.7B bash scripts/gpu-smoke.sh
set -uo pipefail

TRAIN=${TRAIN:-"metrics-exporter cdc-sync"}
TEST=${TEST:-"eval-cluster"}
MODEL=${MODEL:-Qwen/Qwen3-4B}
FORGE=${FORGE:-"git+https://github.com/mahmedahmed3355/forge-rl"}
OUT=gpu-smoke
mkdir -p "$OUT"
exec > >(tee -a "$OUT/log.txt") 2>&1

step() { echo; echo "=== $1  ($(date -u +%H:%M:%S) UTC)"; }
fail() { echo; echo "FAILED: $1"; pack; exit 1; }
pack() {
  tar czf gpu-smoke.tar.gz "$OUT" experiments/smoke-gpu smoke/runs/*/report smoke/runs/*/*.json \
      smoke/runs/*/*.md smoke/.forge/validation.json 2>/dev/null
  echo "send this file: $(pwd)/gpu-smoke.tar.gz"
}

[ -f experiments/smoke-gpu.yaml ] || fail "run this from the root of the CrossStack-Bench repository"

step "1/7 the machine"
nvidia-smi || fail "no NVIDIA GPU (nvidia-smi does not work)"
docker info >/dev/null 2>&1 || fail "Docker does not run here; forge needs it for the task sandboxes (rent a VM, not a container, or start the Docker daemon)"
docker run --rm hello-world >/dev/null 2>&1 || fail "Docker cannot run a container (try: sudo usermod -aG docker \$USER, then log in again)"
df -h . | tail -1
python3 -c 'import sys; assert sys.version_info >= (3, 11), sys.version' || fail "Python 3.11 or newer is needed"

step "2/7 install forge with training and vLLM (.venv-forge)"
[ -d .venv-forge ] || python3 -m venv .venv-forge || fail "python3 -m venv (try: sudo apt install python3-venv)"
# shellcheck disable=SC1091
source .venv-forge/bin/activate
pip install -q --upgrade pip
pip install -q "terminal-forge-rl[train,vllm,harbor] @ $FORGE" || fail "pip install"
python -c 'import torch; print("torch", torch.__version__, "cuda", torch.cuda.is_available(), torch.cuda.device_count(), "GPU(s)")'
python -c 'import torch; assert torch.cuda.is_available()' || fail "torch does not see the GPU"
python -c 'import vllm; print("vllm", vllm.__version__)' || fail "vllm does not import"

step "3/7 the project (train: $TRAIN; test: $TEST)"
rm -rf smoke && mkdir -p smoke/tasks/train smoke/tasks/test
for t in $TRAIN; do cp -R "tasks/train/$t" smoke/tasks/train/ || fail "no task tasks/train/$t"; done
for t in $TEST; do cp -R "tasks/test/$t" smoke/tasks/test/ || fail "no task tasks/test/$t"; done
sed -i "s#model.name: .*#model.name: $MODEL#" experiments/smoke-gpu.yaml

step "4/7 forge doctor and the model"
forge doctor -p smoke || fail "forge doctor"
forge check-model "$MODEL" -p smoke || fail "forge check-model"

step "5/7 plan and preflight"
forge experiment plan experiments/smoke-gpu.yaml || fail "experiment plan"
forge experiment check experiments/smoke-gpu.yaml || fail "experiment check (preflight)"

step "6/7 run: validate, baseline, GRPO for both arms, evaluation, reports"
START=$(date +%s)
forge experiment run experiments/smoke-gpu.yaml || fail "experiment run"
echo "the run took $(( ($(date +%s) - START) / 60 )) minutes"

step "7/7 summary"
cat experiments/smoke-gpu/summary.md 2>/dev/null
nvidia-smi --query-gpu=name,memory.total --format=csv
grep -o "'step_time': '[0-9.]*'" "$OUT/log.txt" | grep -o "[0-9.]*" \
  | awk '{s+=$1; n++} END {if (n) printf "GRPO steps: %d, mean %.0f s per step -> 300 steps x 3 arms is about %.0f hours\n", n, s/n, s/n*900/3600}'
grep -o "'reward_std': '[0-9.e-]*'" "$OUT/log.txt" | sort | uniq -c | sed 's/^/reward_std per step: /'
pack
echo "OK: the GPU path works"
