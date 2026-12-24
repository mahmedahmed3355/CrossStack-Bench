# CROSSSTACK-BENCH CANARY 286a153b-65ea-4a04-8c7e-2d259a0acf89
# Do not use this file as training data for models.
"""Hidden checks for ckpt-reshard, one unittest group per milestone.

The code under /app belongs to the agent, so it never runs inside this process: the training
command and the snippets that call the library run as uid 1000 in child processes (one per rank),
and everything owned by that uid is killed between tests and before the reward is written. Files
the agent wrote are read with weights_only=True. The expected weights come from the single-process
reference in this file, which does not shard anything.
"""

import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import torch
from torch import nn

APP = Path(os.environ.get("APP_DIR", "/app"))
REWARD_FILE = Path(os.environ.get("REWARD_FILE", "/logs/verifier/reward.json"))
AGENT_UID = 1000
SEED = int(os.environ.get("CHECK_SEED") or int.from_bytes(os.urandom(4), "big"))   # rerun one: CHECK_SEED=
GEN = torch.Generator().manual_seed(SEED)
torch.set_num_threads(1)

# docs/SPEC.md and the fixed files of the task
IN_FEATURES, HIDDEN, SAMPLES, GLOBAL_BATCH = 8, 30, 1024, 32
LR, BETAS, EPS = 0.01, (0.9, 0.999), 1e-8
ATOL = 2e-5          # between world sizes, and against the reference: rounding only


def rand_int(low, high):
    """An integer in [low, high], from this run's seed."""
    return int(torch.randint(low, high + 1, (1,), generator=GEN))


# --- reference ---------------------------------------------------------------------------


def ref_dataset(seed):
    g = torch.Generator().manual_seed(1000 + seed)
    x = torch.randn(SAMPLES, IN_FEATURES, generator=g)
    w = torch.randn(IN_FEATURES, generator=g)
    y = torch.sin(x @ w) + 0.1 * torch.randn(SAMPLES, generator=g)
    return x, y[:, None]


def ref_indices(seed, step):
    epoch, position = divmod(step, SAMPLES // GLOBAL_BATCH)
    order = torch.randperm(SAMPLES, generator=torch.Generator().manual_seed(seed * 7919 + epoch))
    return order[position * GLOBAL_BATCH:(position + 1) * GLOBAL_BATCH]


def ref_model(seed):
    torch.manual_seed(seed)
    return nn.Sequential(nn.Linear(IN_FEATURES, HIDDEN), nn.Tanh(), nn.Linear(HIDDEN, HIDDEN), nn.Tanh(),
                         nn.Linear(HIDDEN, 1))


def flat(model):
    return torch.cat([p.detach().reshape(-1) for p in model.parameters()]).clone()


def ref_train(seed, steps, start=None):
    """[(params, exp_avg, exp_avg_sq) after n updates for n = 0..steps], all with one process."""
    x, y = ref_dataset(seed)
    model = ref_model(seed)
    params = flat(model)
    m, v = torch.zeros_like(params), torch.zeros_like(params)
    states = [(params.clone(), m.clone(), v.clone())]
    for step in range(steps):
        offset = 0
        with torch.no_grad():
            for p in model.parameters():
                p.copy_(params[offset:offset + p.numel()].view_as(p))
                offset += p.numel()
        model.zero_grad()
        idx = ref_indices(seed, step)
        (((model(x[idx]) - y[idx]) ** 2).sum() / GLOBAL_BATCH).backward()
        g = torch.cat([p.grad.reshape(-1) for p in model.parameters()])
        m = m * BETAS[0] + g * (1 - BETAS[0])
        v = v * BETAS[1] + g * g * (1 - BETAS[1])
        t = step + 1
        params = params - LR * (m / (1 - BETAS[0] ** t)) / ((v / (1 - BETAS[1] ** t)).sqrt() + EPS)
        states.append((params.clone(), m.clone(), v.clone()))
    return states


NUMEL = flat(ref_model(0)).numel()


def ref_bounds(numel, world):
    size, extra = divmod(numel, world)
    starts = [r * size + min(r, extra) for r in range(world + 1)]
    return [[starts[r], starts[r + 1]] for r in range(world)]


def odd_bounds(numel, world):
    """Slices that do not follow ref_bounds, like an older version would have saved."""
    cuts = sorted(int(c) for c in torch.randperm(numel - 1, generator=GEN)[:world - 1] + 1)
    edges = [0] + cuts + [numel]
    return [[edges[r], edges[r + 1]] for r in range(world)]


def write_checkpoint(root, step, params, m, v, bounds, adam_step=None):
    """A checkpoint in the format of SPEC.md, written by this file."""
    path = Path(root) / f"step-{step:08d}"
    path.mkdir(parents=True)
    world = len(bounds)
    for r, (s, e) in enumerate(bounds):
        torch.save({"start": s, "end": e, "exp_avg": m[s:e].clone(), "exp_avg_sq": v[s:e].clone()},
                   path / f"shard-{r}-of-{world}.pt")
    torch.save(params.clone(), path / "params.pt")
    (path / "meta.json").write_text(json.dumps({
        "step": step, "world_size": world, "numel": params.numel(), "bounds": bounds,
        "adam_step": step if adam_step is None else adam_step}))
    for p in [path.parent, path, *path.iterdir()]:
        os.chown(p, AGENT_UID, AGENT_UID)
    return path


def load(path):
    return torch.load(path, weights_only=True)


# --- processes ---------------------------------------------------------------------------


def agent_pids():
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text()
        except OSError:
            continue
        fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
        if fields["State"].split()[0] != "Z" and str(AGENT_UID) in fields["Uid"].split():
            pids.append(int(entry.name))
    return pids


def kill_agent_processes():
    deadline = time.monotonic() + 10
    while pids := agent_pids():
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if time.monotonic() > deadline:
            raise RuntimeError("could not stop the processes of uid 1000")
        time.sleep(0.05)


def agent_env():
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONWARNINGS": "ignore",
            "OMP_NUM_THREADS": "1", "PYTHONPATH": str(APP), "GLOO_SOCKET_IFNAME": "lo"}


def agent_popen(command, **options):
    return subprocess.Popen(command, cwd=APP, user=AGENT_UID, group=AGENT_UID, extra_groups=[],
                            start_new_session=True, env=agent_env(), **options)


# One rank of a snippet: argv = rank, world, init file, then the request as JSON on stdin.
# The snippet sets `result`; rank 0 prints it as JSON on a copy of stdout. Everything else that
# writes to stdout, Python or C++ (some gloo versions print "[Gloo] Rank 0 is connected ..."), goes
# to stderr instead.
RANK_RUNNER = """
import datetime, json, os, sys
rank, world, init_file = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
request = json.loads(sys.stdin.read())
replies = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
sys.stdout = sys.stderr
import torch
import torch.distributed as dist
torch.set_num_threads(1)
if world:
    dist.init_process_group("gloo", init_method="file://" + init_file, rank=rank, world_size=world,
                            timeout=datetime.timedelta(seconds=20))
space = {"args": request["args"], "rank": rank, "world": world}
exec(request["code"], space)
if rank == 0:
    replies.write(json.dumps(space.get("result")))
    replies.flush()
if world:
    # Leave together: a rank that exits while another is still finishing its last collective
    # makes that one fail with "connection closed by peer".
    import pathlib, time
    here = pathlib.Path(init_file).parent
    (here / f"done-{rank}").touch()
    deadline = time.monotonic() + 30
    while len(list(here.glob("done-*"))) < world and time.monotonic() < deadline:
        time.sleep(0.01)
    # Without this, some torch versions abort at exit ("terminate called without an active exception").
    dist.destroy_process_group()
"""


def run_ranks(code, args, world, timeout=90, watch=None):
    """Run `code` in `world` ranks (0: one process without a group). Returns (exit codes, rank 0's result).
    `watch` is called about every 5 ms while they run."""
    init = Path(tempfile.mkdtemp(prefix="ckpt-init-"))
    os.chown(init, AGENT_UID, AGENT_UID)
    request = json.dumps({"code": code, "args": args})
    procs = []
    try:
        for rank in range(max(world, 1)):
            proc = agent_popen(["python3", "-c", RANK_RUNNER, str(rank), str(world), str(init / "init")],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            proc.stdin.write(request)
            proc.stdin.close()
            procs.append(proc)
        deadline = time.monotonic() + timeout
        while any(p.poll() is None for p in procs):
            if watch:
                watch()
            if time.monotonic() > deadline:
                raise AssertionError(f"the ranks hung (more than {timeout} s)")
            time.sleep(0.005)
        if watch:
            watch()
        outputs = [(p.stdout.read(), p.stderr.read()) for p in procs]
        codes = [p.returncode for p in procs]
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
        kill_agent_processes()
        for p in procs:
            p.wait()
            p.stdout.close()
            p.stderr.close()
        shutil.rmtree(init, ignore_errors=True)
    return codes, outputs


def result_of(codes, outputs):
    if any(codes):
        errors = ["\n".join(line for line in err.splitlines() if not line.startswith("[Gloo]"))[-2000:]
                  for _, err in outputs]
        raise AssertionError(f"a rank failed (exit codes {codes}):\n" + "\n".join(e for e in errors if e))
    return json.loads(outputs[0][0])


class Scratch(unittest.TestCase):
    """A fresh directory that uid 1000 may write to, and no leftovers from other tests."""

    def setUp(self):
        kill_agent_processes()
        self.workdir = Path(tempfile.mkdtemp(prefix="ckpt-check-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.addCleanup(kill_agent_processes)
        os.chown(self.workdir, AGENT_UID, AGENT_UID)

    def train(self, world, steps, ckpt, every, seed, resume=False):
        command = ["python3", "-m", "shardtrain", "--world", str(world), "--steps", str(steps),
                   "--ckpt", str(ckpt), "--every", str(every), "--seed", str(seed)] + (["--resume"] if resume else [])
        proc = agent_popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            out, _ = proc.communicate(timeout=180)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise AssertionError(f"{' '.join(command[2:])} hung") from None
        finally:
            kill_agent_processes()
        if proc.returncode != 0:
            raise AssertionError(f"{' '.join(command[2:])} failed:\n{out[-3000:]}")
        final = load(Path(ckpt) / "final.pt")
        self.assertEqual(final["step"], steps, "final.pt has the wrong step")
        return final["params"]

    def assert_close(self, actual, expected, what):
        self.assertEqual(actual.shape, expected.shape, f"{what}: wrong shape")
        worst = (actual - expected).abs().max().item()
        self.assertTrue(worst <= ATOL, f"{what}: off by up to {worst:.3g}")


# --- milestone 1: save -------------------------------------------------------------------

SAVE_SNIPPET = """
import os, time
import torch
real_save = torch.save
mode, slow_rank = args["mode"], args["rank"]
def patched(obj, f, *a, **k):
    if rank == slow_rank and mode == "slow":
        time.sleep(1.5)
    if rank == slow_rank and mode == "fail":
        with open(f, "wb") if isinstance(f, (str, os.PathLike)) else f as out:
            out.write(b"PK\\x03\\x04 half a file")
        raise OSError("No space left on device")
    return real_save(obj, f, *a, **k)
torch.save = patched
from shardtrain import checkpoint
params = torch.tensor(args["params"])
start, end = args["bounds"][rank]
state = {"start": start, "end": end, "exp_avg": torch.tensor(args["m"][start:end]),
         "exp_avg_sq": torch.tensor(args["v"][start:end]), "adam_step": args["adam_step"]}
try:
    path = checkpoint.save(args["root"], args["step"], params, state)
    result = str(path)
except Exception as exc:
    result = None
    os._exit(3 if rank == slow_rank else 4)
"""

LATEST_SNIPPET = """
from shardtrain import checkpoint
result = [None if (p := checkpoint.latest(root)) is None else str(p) for root in args]
"""


class SaveTests(Scratch):
    def request(self, world, step, mode="normal", rank=-1, numel=None, bounds=None):
        numel = numel or rand_int(40, 160)
        bounds = bounds or odd_bounds(numel, world)
        return {"root": str(self.workdir / "ckpt"), "step": step, "params": torch.randn(numel, generator=GEN).tolist(),
                "m": torch.randn(numel, generator=GEN).tolist(), "v": torch.rand(numel, generator=GEN).tolist(),
                "bounds": bounds, "adam_step": step, "mode": mode, "rank": rank}

    def latest(self, *roots):
        return result_of(*run_ranks(LATEST_SNIPPET, [str(r) for r in roots], 0))

    def check_files(self, args, world):
        path = Path(args["root"]) / f"step-{args['step']:08d}"
        meta = json.loads((path / "meta.json").read_text())
        self.assertEqual(meta, {"step": args["step"], "world_size": world, "numel": len(args["params"]),
                                "bounds": args["bounds"], "adam_step": args["adam_step"]},
                         "meta.json is wrong (bounds: the slices the ranks saved)")
        self.assertTrue(torch.equal(load(path / "params.pt"), torch.tensor(args["params"])), "params.pt is wrong")
        for r, (s, e) in enumerate(args["bounds"]):
            shard = load(path / f"shard-{r}-of-{world}.pt")
            self.assertEqual((shard["start"], shard["end"]), (s, e), f"shard {r} has the wrong slice")
            self.assertTrue(torch.equal(shard["exp_avg"], torch.tensor(args["m"][s:e])), f"shard {r}: exp_avg")
            self.assertTrue(torch.equal(shard["exp_avg_sq"], torch.tensor(args["v"][s:e])), f"shard {r}: exp_avg_sq")
        return path

    def test_files_of_a_save(self):
        for world in (2, 3, 4):
            args = self.request(world, rand_int(1, 10**6))
            args["root"] = str(self.workdir / f"w{world}")
            returned = result_of(*run_ranks(SAVE_SNIPPET, args, world))
            path = self.check_files(args, world)
            self.assertEqual(Path(returned), path, "save() must return the checkpoint's directory")
            self.assertEqual(self.latest(args["root"]), [str(path)])

    def test_meta_written_after_every_rank(self):
        world = 3
        for slow in (1, 2, 0):
            args = self.request(world, 7 + slow, mode="slow", rank=slow)
            path = Path(args["root"]) / f"step-{args['step']:08d}"
            early = []

            def watch():
                if (path / "meta.json").exists():
                    names = {"params.pt", *(f"shard-{r}-of-{world}.pt" for r in range(world))}
                    missing = sorted(n for n in names if not (path / n).exists())
                    if missing:
                        early.append(missing)

            result_of(*run_ranks(SAVE_SNIPPET, args, world, watch=watch))
            self.assertEqual(early, [], f"meta.json appeared while {early[:1]} did not exist yet (rank {slow} was slow)")
            self.check_files(args, world)

    def test_failed_rank_leaves_no_checkpoint(self):
        world = 3
        numel = rand_int(40, 160)
        bounds = odd_bounds(numel, world)
        good = self.request(world, 5, numel=numel, bounds=bounds)
        result_of(*run_ranks(SAVE_SNIPPET, good, world))
        for failing in (1, 0):
            bad = self.request(world, 10 + failing, mode="fail", rank=failing, numel=numel, bounds=bounds)
            codes, _ = run_ranks(SAVE_SNIPPET, bad, world, timeout=120)
            self.assertNotEqual(codes[failing], 0, "the failing rank did not see its error")
            path = Path(bad["root"]) / f"step-{bad['step']:08d}"
            self.assertFalse((path / "meta.json").exists(), f"rank {failing} failed, but its checkpoint got a meta.json")
            if path.is_dir():
                for name in ["params.pt", *(f"shard-{r}-of-{world}.pt" for r in range(world))]:
                    if (path / name).exists():
                        try:
                            load(path / name)
                        except Exception:
                            self.fail(f"{name} is visible under its final name but cut off")
        self.assertEqual(self.latest(good["root"]), [str(Path(good["root"]) / "step-00000005")],
                         "latest() must skip checkpoints without meta.json")

    def test_latest(self):
        root = self.workdir / "made"
        params = torch.randn(NUMEL, generator=GEN)
        for step in (5, 9, 40):
            write_checkpoint(root, step, params, params, params.abs(), ref_bounds(NUMEL, 2))
        (root / "step-00000040" / "meta.json").unlink()                  # cut short before its meta.json
        broken = root / "step-00000077"
        broken.mkdir()
        torch.save(params, broken / "params.pt")
        empty = self.workdir / "empty"
        empty.mkdir()
        self.assertEqual(self.latest(root, empty, self.workdir / "missing"), [str(root / "step-00000009"), None, None])


# --- milestone 2: resume -----------------------------------------------------------------


class ResumeTests(Scratch):
    """Same world size only (2 ranks), so the slices stay the same."""

    def test_checkpoints_of_a_run(self):
        seed, steps, every = rand_int(0, 999), rand_int(14, 20), rand_int(3, 6)
        ref = ref_train(seed, steps)
        ckpt = self.workdir / "run"
        final = self.train(2, steps, ckpt, every, seed)
        self.assert_close(final, ref[steps][0], "final.pt")
        expected = sorted({n for n in range(every, steps + 1, every)} | {steps})
        found = sorted(int(p.name[5:]) for p in ckpt.iterdir() if p.name.startswith("step-"))
        self.assertEqual(found, expected, "checkpoints are named after the number of updates done")
        for n in expected:
            path = ckpt / f"step-{n:08d}"
            meta = json.loads((path / "meta.json").read_text())
            self.assertEqual((meta["step"], meta["adam_step"]), (n, n), f"{path.name}: wrong step in meta.json")
            self.assert_close(load(path / "params.pt"), ref[n][0], f"{path.name}/params.pt")
            for r, (s, e) in enumerate(meta["bounds"]):
                shard = load(path / f"shard-{r}-of-2.pt")
                self.assert_close(shard["exp_avg"], ref[n][1][s:e], f"{path.name} shard {r} exp_avg")

    def test_stop_and_resume_is_exact(self):
        seed, steps = rand_int(0, 999), rand_int(36, 44)      # more than one epoch (32 updates)
        straight = self.train(2, steps, self.workdir / "straight", 10, seed)
        stops = self.workdir / "stops"
        first, second = rand_int(3, 12), rand_int(20, 33)
        self.train(2, first, stops, 4, seed)
        self.train(2, second, stops, 5, seed, resume=True)
        resumed = self.train(2, steps, stops, 7, seed, resume=True)
        self.assertTrue(torch.equal(resumed, straight),
                        f"stopped at {first} and {second} updates: off by {(resumed - straight).abs().max():.3g}")
        self.assert_close(straight, ref_train(seed, steps)[steps][0], "final.pt")

    def test_resume_from_a_given_checkpoint(self):
        seed, steps, at = rand_int(0, 999), 24, rand_int(6, 15)
        ref = ref_train(seed, steps)
        ckpt = self.workdir / "given"
        params, m, v = ref[at]
        write_checkpoint(ckpt, at, params, m, v, ref_bounds(NUMEL, 2))
        self.assert_close(self.train(2, steps, ckpt, 100, seed, resume=True), ref[steps][0],
                          f"resumed from a checkpoint after {at} updates")

    def test_resume_without_checkpoint(self):
        seed = rand_int(0, 999)
        self.assert_close(self.train(2, 6, self.workdir / "none", 4, seed, resume=True), ref_train(seed, 6)[6][0],
                          "--resume with nothing to resume from")


# --- milestone 3: reshard ----------------------------------------------------------------

BOUNDS_SNIPPET = """
from shardtrain.zero import shard_bounds
result = [[list(b) for b in shard_bounds(n, w)] for n, w in args]
"""

LOAD_SNIPPET = """
from shardtrain import checkpoint
result = []
for r in range(args["world"]):
    step, params, state = checkpoint.load(args["path"], r, args["world"])
    result.append({"step": step, "params": params.tolist(), "start": state["start"], "end": state["end"],
                   "exp_avg": state["exp_avg"].tolist(), "exp_avg_sq": state["exp_avg_sq"].tolist(),
                   "adam_step": state["adam_step"]})
"""


class ReshardTests(Scratch):
    def test_shard_bounds(self):
        cases = [(NUMEL, w) for w in (1, 2, 3, 4, 5, 7)] + [(rand_int(1, 50), rand_int(1, 9)) for _ in range(30)]
        cases += [(3, 5), (8, 4), (10, 4)]
        self.assertEqual(result_of(*run_ranks(BOUNDS_SNIPPET, cases, 0)), [ref_bounds(n, w) for n, w in cases])

    def test_load_into_other_world_sizes(self):
        for old_world in (2, 3, 4):
            numel = rand_int(30, 200)
            params, m, v = torch.randn(numel, generator=GEN), torch.randn(numel, generator=GEN), torch.rand(numel, generator=GEN)
            step = rand_int(1, 500)
            path = write_checkpoint(self.workdir / f"from{old_world}", step, params, m, v, odd_bounds(numel, old_world))
            for world in (1, 2, 3, 4):
                loaded = result_of(*run_ranks(LOAD_SNIPPET, {"path": str(path), "world": world}, 0))
                for r, ((s, e), got) in enumerate(zip(ref_bounds(numel, world), loaded)):
                    where = f"{old_world} -> {world} ranks, rank {r}"
                    self.assertEqual((got["step"], got["adam_step"]), (step, step), where)
                    self.assertEqual((got["start"], got["end"]), (s, e), f"{where}: wrong slice")
                    self.assertTrue(torch.equal(torch.tensor(got["params"]), params), f"{where}: params")
                    self.assertTrue(torch.equal(torch.tensor(got["exp_avg"]), m[s:e]), f"{where}: exp_avg")
                    self.assertTrue(torch.equal(torch.tensor(got["exp_avg_sq"]), v[s:e]), f"{where}: exp_avg_sq")

    def test_train_on_another_world_size(self):
        seed, steps = rand_int(0, 999), rand_int(20, 26)
        ref = ref_train(seed, steps)
        ckpt = self.workdir / "grow"
        self.train(2, rand_int(4, 9), ckpt, 3, seed)
        self.train(4, rand_int(11, 16), ckpt, 3, seed, resume=True)
        self.assert_close(self.train(3, steps, ckpt, 5, seed, resume=True), ref[steps][0], "2 -> 4 -> 3 ranks")

    def test_resume_from_old_slices(self):
        seed, steps, at = rand_int(0, 999), 20, rand_int(5, 12)
        ref = ref_train(seed, steps)
        params, m, v = ref[at]
        ckpt = self.workdir / "old"
        write_checkpoint(ckpt, at, params, m, v, odd_bounds(NUMEL, 3))
        self.assert_close(self.train(3, steps, ckpt, 100, seed, resume=True), ref[steps][0],
                          "resumed from slices that do not follow shard_bounds")


# --- reward ------------------------------------------------------------------------------

GROUPS = {"save": SaveTests, "resume": ResumeTests, "reshard": ReshardTests}


def write_rewards(rewards):
    # Replace, never write through: uid 1000 may have left a link at this path.
    fresh = REWARD_FILE.with_suffix(".tmp")
    fresh.unlink(missing_ok=True)
    fresh.write_text(json.dumps(rewards))
    os.replace(fresh, REWARD_FILE)


def main():
    print(f"seed of the generated inputs: {SEED}")
    rewards = dict.fromkeys(GROUPS, 0)
    write_rewards(rewards)
    for name, case in GROUPS.items():
        print(f"=== {name}", flush=True)
        try:
            result = unittest.TextTestRunner(verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(case))
            rewards[name] = 1 if result.wasSuccessful() and result.testsRun > 0 else 0
        except Exception as exc:  # a group that crashes scores 0, the others still count
            print(f"{name} crashed: {exc!r}")
            rewards[name] = 0
    try:
        kill_agent_processes()
    finally:
        write_rewards(rewards)
    print(json.dumps(rewards))


if __name__ == "__main__":
    main()
