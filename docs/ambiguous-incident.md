# An ambiguous incident: exit code 137

Most scenarios in this project have one clear cause. This one does not, and it shows what the system does when the evidence runs out.

## The incident

`scenarios/ambiguous-kill.yaml` runs an app that keeps restarting. This is what Kubernetes reports:

| Evidence | What it says |
|---|---|
| `status-1` | `reason=Error, exitCode=137`, memory limit 64Mi |
| `event-1` | Back-off restarting failed container; no probe failure |
| `logs-1` | `ERROR: worker stopped with status 137` |

It looks like an out-of-memory kill: the exit code is 137 and the memory limit is small. **It is not.** The scenario's launcher kills its own worker. Exit code 137 only means that something sent `SIGKILL`.

## What the system used to say

> **Out of memory, medium confidence.** Killed with SIGKILL (exit code 137) under a 64Mi memory limit, which most likely means it exceeded that limit.

It then suggested measuring memory and raising the limit. That is a reasonable guess, but wrong here, and it would send an engineer to change the wrong setting.

## What it says now

> **Killed, reason unclear, low confidence.** Container 'api' was killed with SIGKILL (exit code 137), but the evidence does not show what killed it.

| Possible cause | For | Against | What would settle it |
|---|---|---|---|
| Out of memory | Same exit code; a 64Mi limit is set | Kubernetes did not report `OOMKilled` | An oom-kill entry in the node's kernel log |
| Failed health check | None | No liveness or startup probe exists, so this is **ruled out** | Not needed |
| Killed from inside the container | A launcher can pass on 137; the log mentions a worker | None | The start command and process manager settings |

It also says not to raise the memory limit yet.

## The rules behind it

1. **Certainty needs direct evidence.** If Kubernetes reports `OOMKilled`, the answer is still "out of memory, high confidence". If a probe failure event exists, the probe is blamed.
2. **A missing record is not proof.** Events expire after about an hour. If a probe is configured but has no failure event, it stays possible. It is ruled out only when no such probe exists.
3. **Every open possibility comes with a check** that could confirm or exclude it.
4. **The AI model is not asked.** It explains causes that are already settled. With no settled cause, a small model tends to pick one.

## How it is tested

- CI creates this failure on a real Kubernetes cluster and checks both the cause and that confidence is `low` (`confidence_match` in the evaluation).
- Unit tests cover the neighbouring cases: a reported `OOMKilled`, a failing probe, and a configured probe whose event is missing.

## What it still cannot do

It cannot name the killer. That needs the node's kernel log or the app's own configuration, and the service account is deliberately not allowed to read nodes. The system hands over a short list of checks instead of an answer.

## Try it

Run `make dev`, open http://localhost:5173, choose **Ambiguous kill**, and click **Run diagnostic**.
