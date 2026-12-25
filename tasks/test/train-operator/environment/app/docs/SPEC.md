# TrainingJob operator

A `TrainingJob` trains one PyTorch model with several workers (DistributedDataParallel over gloo). The operator
(`controller/`) turns it into pods, watches them, and starts them again when something breaks. The workers (`trainer/`) save
checkpoints, so that a job goes on where it was. Machines are cheap and disappear at any time.

`controller/kube.py`, `trainer/model.py` and `cluster/` are fine. Everything else is up to you, but the operator and the worker must
be started as described here.

## The API (`deploy/crd.yaml`, `deploy/rbac.yaml`)

`TrainingJob`: group `ml.crossstack.dev`, version `v1`, namespaced, plural `trainingjobs`, short name `tj`. The API server itself must
refuse wrong objects. Fields of `spec`:

| Field | Rules | |
| --- | --- | --- |
| `workers` | required, 1 to 64 | wanted number of workers |
| `minWorkers` | 1 to `workers` | the job may run with fewer workers, but not fewer than this. Not given: always `workers` |
| `image`, `command` | required, not empty | `command` is a list of strings |
| `env` | list of `name` (not empty) and `value`, both required | more environment variables |
| `port` | 1024 to 65535, default 29500 | rendezvous port |
| `gpusPerWorker` | 0 or more, default 0 | |
| `checkpointClaim` | not empty | name of a PersistentVolumeClaim |
| `backoffLimit` | 0 or more, default 3 | how often the job may fail before it is given up |
| `scheduleTimeoutSeconds` | 1 or more, default 60 | see "Number of workers" |
| `gracePeriodSeconds` | 0 or more, default 30 | time that a worker has to save and stop |
| `suspend` | default false | |

- The name of a job becomes part of host names: at most 40 characters of `a-z`, `0-9` and `-`, first a letter, last not `-`. Other
  names are refused.
- `status` is a subresource. It has the fields of "Status" below, and all of them must survive a write.
- `kubectl scale` works (`workers` in `spec` and in `status`), and `kubectl get tj` has the columns `Phase`, `Workers` (wanted), `Ready`,
  `Restarts` and `Age`.

`rbac.yaml` makes the namespace `train-system` and in it the ServiceAccount `train-operator`, with exactly the rights that the operator needs:

- jobs in all namespaces: `get`, `list`, `watch`; of their status `get`, `update`, `patch`; `update` of `trainingjobs/finalizers` (needed for
  `blockOwnerDeletion`). It never changes a job itself.
- pods in all namespaces: `get`, `list`, `watch`, `create`, `delete`; services: `get`, `create`
- leases in `train-system` only: `get`, `create`, `update`

## Pods (`controller/resources.py`)

The workers that run together are a *round*, counted from 0. When one is lost the others cannot go on, so there is a new round with new
pods. A job consists of

- a headless Service with the name of the job. It selects all pods of the job and has the `port`. The workers need each other's names
  before they are ready, so it publishes addresses that are not ready.
- one pod `<job>-<round>-<rank>` for each worker, with the labels `ml.crossstack.dev/job`, `ml.crossstack.dev/round` and `ml.crossstack.dev/rank`.

The operator finds both by their owner: they have an owner reference to the job, as its controller and with `blockOwnerDeletion`.

About the pod: it is never restarted in place. Its host name is its name, and it is reachable as `<pod>.<job>.<namespace>.svc`. The only
container is `worker`, with the image and command of the job. It gets `RANK`, `WORLD_SIZE` (workers *of this round*), `MASTER_ADDR` (the full name
as above of the pod with rank 0) and `MASTER_PORT`, and the variables in `env`, which cannot replace these four. With `gpusPerWorker` it has a limit
for `nvidia.com/gpu` (without it, no such limit), with `checkpointClaim` the claim is mounted at `/checkpoints`. It has `gracePeriodSeconds` to stop.

## Status (`controller/status.py`)

| Field | |
| --- | --- |
| `round` | the current round |
| `workers` | size of the current round |
| `targetWorkers` | `spec.workers` when the round was planned |
| `podsCreated` | whether all pods of the round have been created (stays true when one disappears later) |
| `restarts` | how many failures counted (see below) |
| `phase` | see the next table |
| `readyWorkers` | pods of the round with the condition `Ready` |
| `conditions` | `Running`, `Succeeded` and `Failed`, always all three: `status` is `"True"` for the one that is the phase now, else `"False"`. `reason` is the phase, `lastTransitionTime` is when `status` changed the last time |
| `observedGeneration` | generation of the job that this status is about |
| `startTime` | when the job was `Running` for the first time; never changes later |
| `completionTime` | when it became `Succeeded` or `Failed` |

| Phase | The first that is true |
| --- | --- |
| `Succeeded` | all workers of the round ended with success. Final |
| `Failed` | given up. Final |
| `Suspended` | `spec.suspend` is true |
| `Restarting` | the pods of a round later than 0 are not created yet |
| `Running` | all pods of the round are created, and each one is running or has ended with success |
| `Pending` | everything else |

If nothing has changed, the operator does not write the status.

## Rounds (`controller/reconcile.py`)

The status is the memory of the operator, which can die at any point. So a new round is in the status before a pod is deleted
or created, and an operator that finds only some pods of a round with `podsCreated: false` creates the missing ones.

A round with `podsCreated: true` is over when

- all its pods have succeeded: the job is `Succeeded`.
- it was **disrupted**: a pod is missing, is being deleted, or has the condition `DisruptionTarget` with the status `"True"`. This does not count,
  however often it happens, and also if other pods of the round have failed: workers crash when they lose one of them.
- it **failed**: a pod has the phase `Failed`, and there was no disruption. If `restarts` is `backoffLimit` already, the job is `Failed`. Otherwise
  `restarts` grows by 1.

After a disruption or a failure there is a new round: the number grows by 1, and it has `spec.workers` workers again.

- Two rounds never run at the same time; they would write the same checkpoints. All pods of older rounds are deleted, and only when they
  are really gone (not just being deleted) the operator creates new ones.
- `suspend`: all pods are deleted, and the job goes on with a new round when it is false again. This does not count as a failure. Without pods to
  delete the round stays the same.
- When a job is `Succeeded` or `Failed`, pods that have not ended are deleted. Pods that have ended stay, for their logs. Nothing else happens to a job
  in a final phase, also if its spec changes.
- A job with a `deletionTimestamp` is left alone; Kubernetes deletes what it owns.
- Pods with the labels of a job that do not belong to it (another owner `uid`, or none) are not counted and not touched.

## Number of workers (`controller/sizing.py`)

- `spec.workers` changed: new round with the new number. It does not count as a failure. A change of `minWorkers` alone changes nothing.
- Not enough room: a pod has the condition `PodScheduled` with the status `"False"` and the reason `Unschedulable`, for at least `scheduleTimeoutSeconds`
  since its `lastTransitionTime`. If at least `minWorkers` pods of the round have a node, there is a new round with as many workers as pods have a
  node. Otherwise the job waits.
- A round that runs with fewer workers is left alone. The next round after a failure or a disruption tries `spec.workers` again.

## The operator process (`controller/main.py`)

It finds the API server in `KUBE_SERVER` and `KUBE_TOKEN`. `python -m controller.main --once` looks at every job of all namespaces one time and ends, with 0
if there was no error. Without `--once` it runs until SIGTERM and then ends with 0:

- It reacts within 3 seconds to changes of jobs and of their pods, and when `scheduleTimeoutSeconds` are over (nothing changes in the cluster at that moment). It watches them and does not ask for lists all the time: when nothing happens, it sends
  less than 2 requests per second. Every `--resync-seconds` (default 30) it looks at all jobs, whatever the watches say.
- Watches end, connections break, the API server is away for a while or answers with an error, a watch starts too late and gets an `ERROR`
  event with the code 410: the operator goes on and misses nothing.
- An error with one job, for example a conflict, is tried again after about a second and does not stop other jobs.
- Several operators can run, but only one works: the one that holds the Lease `train-operator` in the namespace `--lease-namespace` (default
  `default`). Its `holderIdentity` is different for every process, `leaseDurationSeconds` is `--lease-seconds` (default 15), and `renewTime` is updated often enough.
  Another operator takes over when the lease has not been renewed for this time, or when it was released: on SIGTERM the holder sets
  `holderIdentity` to `""`. An operator that cannot renew its lease in time, or has lost it, stops working and ends with 1.

## Workers (`trainer/worker.py`)

`python -m trainer.worker --data <folder> --checkpoints <folder> [--epochs --batch-size --lr --seed --save-every]`, with the variables above. The result
does not depend on the number of workers, nor on interruptions.

Let `N` be the rows of `train.npz`, `B` the batch size, `W` the number of workers. There are `S = ceil(N / B)` steps per epoch.

- The order of the rows in epoch `e` is `numpy.random.default_rng([seed, e]).permutation(N)`; its first `B` rows are the batch of the first step, and so on. The last
  batch can be smaller. `B` is for *all* workers together: worker `r` takes `batch[r::W]`, which can also be empty.
- The gradient is that of the mean squared error over the whole batch. Its norm (over all parameters) is clipped to 1.0. Then follows a step of SGD with
  momentum 0.9 and the learning rate `lr * 0.5 ** (e // 2)`.
- The weights start as those of `Regressor` right after `torch.manual_seed(seed)`.
- `last.pt` is the checkpoint: a dictionary with `step` (finished steps), `model` and `optimizer` (their `state_dict`s, without `module.`). It is written after every
  `--save-every` steps and after the last one. A file with this name is always complete, whatever happens while it is written. A worker that finds it goes on
  from there, also in the middle of an epoch and with another `W`.
- **SIGTERM** can reach any of the workers, one or several, and at different times. They finish the current step, *all* stop after the same step, and the checkpoint of
  this step is saved. Then all end with 143. If this was the last step they end normally instead.
- At the end there is `model.pt` (`state_dict`) and `result.json` with `steps` (total) and `val_loss`: the mean squared error over all rows of `val.npz`, to which every worker
  contributes the rows `[r::W]`. All workers end with 0.

Only the worker with rank 0 writes files.
