# vLLM

`serve.sh` starts an OpenAI-compatible server for the pinned instruction model. In a GPU environment with vLLM installed:

```bash
./inference/vllm/serve.sh
USE_LLM=true VLLM_BASE_URL=http://127.0.0.1:8000/v1 make dev
```

The backend sends a `json_schema` `response_format`, so vLLM constrains decoding to `{explanation, evidence_ids}`. Output is still validated: cited IDs must be among the evidence behind the finding. On any failure the diagnosis is returned without an explanation, and `inferops_dependency_failures_total{dependency="llm"}` is incremented.

The same model and request format are validated on CPU with llama.cpp (see `docs/carc.md`). vLLM itself has not been run on GPU hardware; see `docs/gpu-deployment.md`.
