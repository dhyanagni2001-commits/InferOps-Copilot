import json

import httpx
import pytest

from app.agent.kubectl import FixtureRunner
from app.agent.workflow import DiagnosticWorkflow
from app.inference.vllm_client import VLLMClient
from app.schemas import DiagnoseRequest, Evidence, Workload


def request(name="oom-demo", kind="Deployment"):
    return DiagnoseRequest(question="Why is it restarting?", namespace="inferops-demo", workload=Workload(kind=kind, name=name))


class StubRetriever:
    def search(self, query, limit=3):
        return [Evidence(id="doc-1", source="search_docs", title="OOM", detail="memory", data={"url": "https://x"})]


class BrokenRetriever:
    def search(self, query, limit=3):
        raise ConnectionError("qdrant down")


def llm(content: str, status: int = 200) -> VLLMClient:
    def handler(http_request: httpx.Request) -> httpx.Response:
        body = json.loads(http_request.content)
        assert body["response_format"]["type"] == "json_schema"
        return httpx.Response(status, json={"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 9}})
    return VLLMClient(base_url="http://vllm/v1", transport=httpx.MockTransport(handler))


async def test_stream_emits_progress_before_completion():
    workflow = DiagnosticWorkflow(retriever=StubRetriever(), demo_mode=True, use_llm=False)
    events = [name async for name, _ in workflow.stream("r-1", request())]
    assert events[0] == "status"
    assert events.index("tool_started") < events.index("tool_result") < events.index("completed")
    assert events[-1] == "completed"


async def test_rule_diagnosis_cites_only_returned_evidence():
    result = await DiagnosticWorkflow(retriever=StubRetriever(), demo_mode=True, use_llm=False).run("r-1", request())
    assert result.mode == "demo" and result.diagnosis.cause == "oom_killed"
    assert set(result.diagnosis.evidence_ids) <= {item.id for item in result.evidence}
    assert any(item.source == "search_docs" for item in result.evidence)


async def test_retrieval_outage_degrades_to_limitation():
    result = await DiagnosticWorkflow(retriever=BrokenRetriever(), demo_mode=True, use_llm=False).run("r-1", request())
    assert result.diagnosis.cause == "oom_killed"
    assert any("Documentation search unavailable" in item for item in result.diagnosis.limitations)


def answer(ids, explanation="The app needs more memory than it is allowed."):
    return json.dumps({"explanation": explanation, "evidence_ids": ids})


async def run_with_model(model: VLLMClient, name="oom-demo"):
    return await DiagnosticWorkflow(retriever=StubRetriever(), llm=model, demo_mode=True, use_llm=True).run("r-1", request(name))


async def test_explanation_is_added_without_changing_the_diagnosis():
    rules = await DiagnosticWorkflow(retriever=StubRetriever(), demo_mode=True, use_llm=False).run("r-1", request())
    result = await run_with_model(llm(answer(["status-1"])))
    assert result.diagnosis.explanation == "The app needs more memory than it is allowed."
    assert result.diagnosis.model_copy(update={"explanation": None}) == rules.diagnosis


async def test_model_sees_only_the_evidence_behind_the_finding():
    seen = {}

    class Recorder:
        async def explain(self, messages, valid_ids):
            seen.update(prompt=messages[1]["content"], ids=valid_ids)
            return {"explanation": "x", "evidence_ids": ["status-1"]}

    await run_with_model(Recorder())
    assert seen["ids"] == {"status-1"}
    assert '"status-1"' in seen["prompt"] and "doc-1" not in seen["prompt"]


@pytest.mark.parametrize("content", [
    answer(["status-99"]), answer(["doc-1"]), answer([]), answer(["status-1"], " "), "not json", "[]",
])
async def test_unusable_model_output_is_dropped(content):
    result = await run_with_model(llm(content))
    assert result.diagnosis.cause == "oom_killed" and result.diagnosis.explanation is None
    assert any("InvalidModelOutput" in item for item in result.diagnosis.limitations)


@pytest.mark.parametrize("text, expected", [
    ("One. Two. Three. Four. Five.", "One. Two. Three. Four."),
    ("One. Two. Cut off in the mid", "One. Two."),
    ("No punctuation at all", "No punctuation at all"),
])
async def test_rambling_explanations_are_shortened(text, expected):
    result = await run_with_model(llm(answer(["status-1"], text)))
    assert result.diagnosis.explanation == expected


async def test_model_outage_keeps_the_diagnosis():
    result = await run_with_model(llm("", status=503))
    assert result.diagnosis.cause == "oom_killed" and result.diagnosis.explanation is None
    assert any("HTTPStatusError" in item for item in result.diagnosis.limitations)


@pytest.mark.parametrize("name, cause", [("healthy-demo", "healthy"), ("my-app", "evidence_unavailable"),
                                         ("killed-demo", "unexplained_kill")])
async def test_model_is_not_asked_when_there_is_no_failure_to_explain(name, cause):
    result = await run_with_model(llm(answer(["status-1"])), name)
    assert result.diagnosis.cause == cause and result.diagnosis.explanation is None
    assert not any("AI explanation" in item for item in result.diagnosis.limitations)


async def test_injected_runner_is_used_for_cluster_mode():
    workflow = DiagnosticWorkflow(runner=FixtureRunner("broken-service"), retriever=StubRetriever(), demo_mode=False, use_llm=False)
    result = await workflow.run("r-1", request("broken-service", "Service"))
    assert result.mode == "cluster"
    assert result.diagnosis.cause == "service_port_mismatch"
