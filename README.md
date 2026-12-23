# InferOps Copilot

[![CI](https://github.com/dhyanagni2001-commits/InferOps-Copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/dhyanagni2001-commits/InferOps-Copilot/actions/workflows/ci.yml)

**Ask why a Kubernetes app is broken and get the cause, the proof, and what to do next.**

When an app fails on Kubernetes, you normally run several `kubectl` commands and piece the answer together yourself. InferOps Copilot does that for you. It reads the app's status, events, and logs, works out what went wrong, and shows the exact evidence behind its answer. It never changes anything in your cluster.

<p align="center"><img src="docs/images/diagnosis.png" alt="InferOps diagnosing a crash-looping deployment, with the cause, evidence, and suggested commands" width="720"></p>

## Try it

You need Python 3.10+ and Node 22+. You do not need a cluster: demo mode replays output recorded from real failures.

```bash
make install
make dev
```

Open http://localhost:5173, pick an example such as **OOM restart**, and click **Run diagnostic**. The token is already filled in (`dev-token`).

With Docker instead: `docker compose up --build`, then open http://localhost:8080.

## How it works

```mermaid
flowchart LR
    A["You ask a question"] --> B["Read status, events, logs"] --> C["Rules find the cause"] --> D["Look up matching runbooks"] --> E["Answer with evidence"]
```

1. **Read.** The backend runs a fixed set of read-only `kubectl` commands.
2. **Diagnose.** Plain rules, not AI, decide the cause. Each answer points to the evidence it used.
3. **Look up.** It searches a small set of troubleshooting guides in [`knowledge/`](knowledge/).
4. **Explain (optional).** An AI model adds a short explanation in plain words. It never changes the cause or the advice, and its text is thrown away if it cites evidence that does not exist.

## What it can detect

| Problem | Meaning |
|---|---|
| Out of memory | The container used more memory than allowed |
| Crash loop | The app, or a setup (init) container, keeps exiting |
| Image pull error | The container image cannot be downloaded |
| Configuration error | A ConfigMap or Secret is missing |
| Volume error | Storage or a mounted file is missing |
| Cannot be scheduled | No node has room for the pod |
| Evicted | The node removed the pod because it ran low on resources |
| Failing health checks | A liveness, startup, or readiness probe fails |
| Service problems | The Service uses the wrong port or matches no pods |
| No pods | The app is scaled to zero, or a quota blocks new pods |
| Healthy | Nothing is wrong |
| Killed, reason unclear | Something killed the app, but the evidence does not show what |

If the evidence is unclear, it says so instead of guessing. It lists the possible causes, the evidence for and against each, and what to check next. [See a worked example](docs/ambiguous-incident.md) where the obvious answer, out of memory, is wrong.

## What I built

- **Backend** (Python, FastAPI): collects evidence, runs the rules, and streams progress live. It has login tokens, rate limits, and timeouts.
- **Frontend** (React): shows each step, the cause, the evidence, and commands to copy.
- **Document search**: a simple offline search, or better AI embeddings served by NVIDIA Triton and stored in Qdrant.
- **AI explanations**: optional, using a small open model (Qwen2.5-1.5B) served by llama.cpp on a CPU or vLLM on a GPU.
- **USC CARC setup**: one Slurm job that runs everything on a CPU node.
- **Kubernetes deployment**: read-only permissions, network rules, and setups for a local (kind) or GPU cluster.
- **Test scenarios**: 14 intentionally broken or healthy apps used to check the answers.
- **Automated checks**: GitHub Actions runs the backend, browser, real-cluster, and real AI model tests.

## Results

| Check | Result |
|---|---|
| Correct cause on a real test cluster | 15 of 15 cases |
| Right guide ranked first, simple search | 59% of 32 questions |
| Right guide ranked first, Triton embeddings | 91% of 32 questions |
| AI explanation accepted (real model, 4 CPUs) | 12 of 12 settled failures, about 5 seconds each |
| Typical answer time on the test cluster, without AI | about 0.1 seconds |

The cluster and AI checks ran on GitHub Actions on 2026-12-23; the search results are from 2026-10-15. Details are in the [technical report](docs/technical-report.md).

**Not tested yet:** vLLM on a real GPU, and a run on CARC itself. The CARC scripts are tested on GitHub Actions with the same container tool (Apptainer).

## Run it somewhere else

| Goal | Command |
|---|---|
| Run it on USC CARC, with AI, on CPUs | See the [CARC guide](docs/carc.md) |
| Try everything on a local test cluster (needs Docker, kind, kubectl) | `make e2e` |
| Check your own cluster from your computer | `DEMO_MODE=false K8S_ALLOWED_NAMESPACES=my-namespace make dev` |
| Deploy with a GPU | See [GPU deployment](docs/gpu-deployment.md) |

To change settings, copy [`.env.example`](.env.example) to `.env`. Every option is explained there.

## Run the tests

```bash
make lint       # code style
make test       # backend tests
make test-ui    # browser tests (first time: cd frontend && npx playwright install chromium)
```

`make help` lists every command.

## Project layout

| Folder | What is inside |
|---|---|
| `backend/` | API, evidence collection, and rules |
| `frontend/` | Web page |
| `knowledge/`, `ingestion/` | Troubleshooting guides and the code that indexes them |
| `inference/` | Setup for the Triton and vLLM model servers |
| `scenarios/` | Intentionally broken apps for testing |
| `evaluation/` | Accuracy and speed measurements |
| `deploy/` | Docker and Kubernetes files |
| `scripts/` | Helper scripts |
| `docs/` | [Architecture](docs/architecture.md), [setup](docs/local-setup.md), [CARC](docs/carc.md), [ambiguous incident](docs/ambiguous-incident.md), [evaluation](docs/evaluation-methodology.md), [demo script](docs/demo-script.md) |

## Limits

- It only recognizes the problems listed above.
- Everyone shares one access token, so it suits a single team.
- Demo mode only knows the 14 recorded examples.
- The AI model is small, so its wording can be clumsy. Trust the cause and evidence first.

## License

[MIT](LICENSE)
