# Architecture

```text
Browser ──POST /api/diagnose──▶ nginx (frontend pod) ──▶ FastAPI (backend pod)
                 ◀──── SSE: status, tool_started, tool_result, completed | error

FastAPI workflow (bounded by AGENT_TIMEOUT_SECONDS, MAX_CONCURRENT_REQUESTS, rate limit)
  1. ToolRunner       kubectl get/logs as fixed argument lists, read-only RBAC, call budget
  2. rules.evaluate   normalized evidence ─▶ ordered findings, each citing evidence IDs
  3. Retriever        query embedding (hash | Triton) ─▶ local JSON index | Qdrant
  4. VLLMClient       optional explanation; JSON-schema output, citations validated
```

## Evidence model

Every observation is an `Evidence` record: `id`, `source` (the tool name), `title`, a human-readable `detail`, a compact structured `data` payload, and an `error` when the tool failed. Raw kubectl JSON is normalized inside the tool (see `agent/tools/*.py`) and never forwarded whole. Rules read `data`, the UI shows `detail`, and citations refer to `id`.

| ID | Tool | Contents |
|---|---|---|
| `workload-1` | get_workload | Desired and ready replicas and any replica-creation failure, or the error when the workload cannot be read |
| `endpoints-1` | service_inspect | Only produced when EndpointSlices cannot be read |
| `service-1` | service_inspect | Ports, selector, matched and ready pods, container ports, mismatches, EndpointSlice readiness |
| `status-1` | pod_status | Least healthy active pod: phase, conditions, state of each main and unfinished init container, last termination, limits, probes. Evicted, finished, and terminating pods are ignored while others exist |
| `event-1` | pod_events | Up to 15 most recent events for that pod |
| `logs-N` | pod_logs | Bounded current or previous logs per container, plus extracted error lines |
| `doc-N` | search_docs | Runbook chunks with upstream URL and similarity score |

## Why a fixed plan instead of model-chosen tools

The evidence needed for these failure classes is always the same small set, so letting a model pick tools adds latency and failure modes without adding coverage. A fixed plan makes every API call predictable for security review and keeps the system fully functional when the model is down. The model only adds an explanation next to the diagnosis: the cause, summary, and actions always come from rules. It receives just the evidence behind the finding, and it is not asked about healthy or undetermined workloads, because a small model tends to invent a failure when there is none.

## Demo mode

`FixtureRunner` replays kubectl output recorded from real scenarios (`scripts/capture_fixtures.py`, stored in `backend/app/agent/fixtures/`). Demo mode therefore runs exactly the same normalization, rules, retrieval, and streaming code as cluster mode. Only the subprocess is replaced. A workload without a recording returns `evidence_unavailable`. Diagnoses in demo mode carry a limitation saying so.

## Retrieval consistency

`HashEmbedder` (offline, lexical) and `TritonEmbedder` (MiniLM via Triton) each have a `model_id`. Local indexes and Qdrant collections store it, and searching an index built by a different embedder raises `IndexMismatchError`. The workflow then degrades to "documentation unavailable" rather than returning wrong passages.

## Failure behavior

| Failure | Behavior |
|---|---|
| kubectl error or timeout on one call | That evidence record carries `error`; other evidence and rules continue |
| Workload or its pods cannot be read | `evidence_unavailable` with the API error; never reported as "no pods" |
| kubectl output too large or not valid JSON | Treated as an error, not as an empty result |
| Evidence fits several causes | `unexplained_kill` with low confidence, competing causes, and a check for each ([example](ambiguous-incident.md)); the AI model is not asked |
| Previous logs unavailable | One retry, then a logs error; the crash-loop summary says the logs could not be retrieved |
| Retrieval, Triton, or Qdrant down | Diagnosis returned without docs, plus a limitation |
| AI model down, slow, or invalid output | Diagnosis returned without an explanation, plus a limitation |
| Documentation index missing | Diagnosis returned without docs, plus a limitation |
| Overall deadline, or the wait for a free slot, exceeded | SSE `error` event |
| Client disconnects | Generator cancelled, kubectl subprocess killed |
