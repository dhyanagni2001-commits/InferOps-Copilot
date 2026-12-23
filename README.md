# InferOps Copilot

[![CI](https://github.com/dhyanagni2001-commits/InferOps-Copilot/actions/workflows/ci.yml/badge.svg)](https://github.com/dhyanagni2001-commits/InferOps-Copilot/actions/workflows/ci.yml)

**Ask why a Kubernetes app is broken and get the cause, the proof, and what to do next.**

## What is this?

Kubernetes is a system that runs apps on many computers. When an app breaks there, an engineer has to run several commands and piece the clues together.

InferOps Copilot does that detective work. You ask, "Why is this app broken?" It collects the clues, works out the cause, and shows the proof. It only looks: it never changes anything.

**Example**

| | |
|---|---|
| **You ask** | Why does this app keep restarting? |
| **It finds** | The app was allowed 32 MB of memory and tried to use more, so it was stopped. It has restarted 5 times. |
| **It shows** | The exact status record that proves it |
| **It suggests** | Measure how much memory the app needs, then raise the limit or use less |

<p align="center"><img src="docs/images/diagnosis.png" alt="InferOps diagnosing a crash-looping deployment, with the cause, evidence, and suggested commands" width="720"></p>

## Try it

You need Python 3.10+ and Node 22+. You do not need Kubernetes or an AI model: demo mode replays failures recorded from a real cluster.

```bash
make install
make dev
```

Open http://localhost:5173, pick an example such as **OOM restart**, and click **Run diagnostic**. The token is already filled in (`dev-token`).

With Docker instead: `docker compose up --build`, then open http://localhost:8080.

## How it works

```mermaid
flowchart LR
    A["1. You ask"] --> B["2. Collect clues"] --> C["3. Find the cause"] --> D["4. Look up guides"] --> E["5. Explain in plain words"] --> F["Answer with proof"]
```

1. **You ask** a question on the web page and name the app.
2. **Collect clues.** The backend reads the app's status, recent events, and logs, using read-only commands.
3. **Find the cause.** Fixed rules, not AI, decide what went wrong. Every answer links to the clues behind it.
4. **Look up guides.** It finds matching pages in a small set of troubleshooting guides.
5. **Explain (optional).** An AI model adds a short explanation in plain words. It cannot change the cause or the advice, and its text is dropped if it cites a clue that does not exist.

**Why not let AI decide?** In testing, a small AI model said a healthy app had run out of memory. Rules give the same answer every time and can be checked.

### Words you will see

| Word | Meaning |
|---|---|
| Container | A packaged app that is ready to run |
| Pod | One running copy of an app, made of one or more containers |
| Deployment | The setting that says how many copies should run |
| Service | The address other apps use to reach it |
| Node | A computer in the cluster |
| Logs and events | What the app printed, and what Kubernetes recorded about it |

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

- **The diagnosis engine:** collects the clues, applies the rules, and admits when the evidence is unclear.
- **The web page:** shows each step live, then the cause, the proof, and commands to copy.
- **Guide search:** a simple offline version and a more accurate AI-based version.
- **AI explanations:** checked against the evidence before they are shown.
- **Safety:** read-only access, a login token, rate limits, and time limits.
- **Test scenarios:** 14 intentionally broken or healthy apps used to check the answers.
- **Automated checks:** every change is tested in a browser, on a real Kubernetes cluster, and with a real AI model.
- **Ways to run it:** on a laptop, in Docker, on Kubernetes, or on a university cluster (USC CARC).

## Tech stack

| Part | Technology | What it does here |
|---|---|---|
| Backend | Python, FastAPI, Pydantic, Uvicorn | Runs the diagnosis and sends live progress (Server-Sent Events) |
| Web page | React 19, Vite, JavaScript | What you see and click |
| Reading the cluster | Kubernetes, `kubectl` | Source of the status, events, and logs |
| AI explanations | Qwen2.5-1.5B with llama.cpp (CPU) or vLLM (GPU) | Writes the plain-words explanation |
| Guide search | Built-in offline search, or MiniLM with NVIDIA Triton and Qdrant | Finds the right troubleshooting guide |
| Packaging | Docker, Docker Compose, nginx, Kustomize | Runs the app the same way everywhere |
| University cluster | Slurm, Apptainer | Runs it on USC CARC without Docker |
| Testing | pytest, Playwright, Ruff, kind, GitHub Actions | Checks the code, the page, and the answers |
| Monitoring | Prometheus metrics, JSON logs | Shows how the service is doing |

Only the backend and the web page are needed to try it. The rest is optional.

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
