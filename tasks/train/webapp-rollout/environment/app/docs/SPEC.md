# WebApp controller

A `WebApp` (`deploy/crd.yaml`) has a number of `replicas`, an `image` and `env`. The controller creates its pods directly. Our cluster has no Deployments.

`python -m controller.main --once` looks at every app one time and does the next step for it. Without `--once` it does that every second.

## Which pods count (`controller/scaling.py`)

Pods have the labels `web.crossstack.dev/app` (name of the app) and `web.crossstack.dev/revision`. Labels can be copied, so a pod only belongs to an app if it has an owner
reference with the `uid` of the app. Others are not counted and not touched.

A pod does not count any more when it is being deleted (`deletionTimestamp`) or has ended (phase `Failed` or `Succeeded`). The app needs a new one instead;
the ended pod stays for its logs.

When there are too many pods of the current version, those go first that are not ready, and among equals the newest (`creationTimestamp`).

*Ready* always means: the pod has the condition `Ready` with the status `"True"`. A pod can be `Running` and not ready.

## Rollout (`controller/rollout.py`)

The revision of a pod says which version it is. When something changes that is part of the pods, `image` or `env`, the revision changes and the pods are replaced. Other changes (`replicas`,
`maxSurge`, `maxUnavailable`) do not change it. Back to an earlier version means back to its revision: its pods that are still there are used again.

As long as there are pods of another revision, every step keeps these rules, whatever `replicas` is at that moment:

- never more than `replicas + maxSurge` pods that count, and never more than `replicas` of the new version
- the ready pods of all versions together never go below `replicas - maxUnavailable` because we delete a pod

Within these rules it goes on as fast as possible: a step creates all pods that it may create and deletes all old pods that it may delete. The step counts the pods that were there
when it started. Old pods that are not ready do not help anybody and are deleted at once. If the new version never gets ready, the rollout stops there, and the old pods go on.

## Status (`controller/status.py`)

It describes the pods that count, as they were at the start of the step.

| Field | |
| --- | --- |
| `replicas` | pods of all versions |
| `updatedReplicas` | pods of the current version |
| `readyReplicas` | ready pods of all versions |
| `observedGeneration` | `metadata.generation` of the app that this status is about |
| `conditions` | `Available`: at least `replicas - maxUnavailable` pods are ready. `Progressing`: `"False"` when there are exactly `replicas` pods, all of the current version and ready, else `"True"` |

`lastTransitionTime` of a condition is when its `status` changed the last time. The controller does not write a status in which nothing has changed.
