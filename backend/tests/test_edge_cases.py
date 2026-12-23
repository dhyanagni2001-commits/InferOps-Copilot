"""Cluster states the recorded scenarios do not cover, fed through the real collection and rule code."""

import json

import pytest

from app.agent.kubectl import CommandResult
from app.agent.rules import evaluate
from app.agent.tools import ToolRunner
from app.schemas import DiagnoseRequest, Evidence, Workload


class Cluster:
    """Answer kubectl calls from Kubernetes-shaped objects, or from an error per resource."""

    def __init__(self, pods=(), events=(), logs="", workload=None, slices=(), errors=None):
        self.items = {"pods": list(pods), "events": list(events), "endpointslices": list(slices)}
        self.workload, self.logs, self.errors, self.calls = workload, logs, errors or {}, []

    async def run(self, args):
        self.calls.append(args)
        resource = args[1] if args[0] == "get" else "logs"
        if resource in self.errors:
            return CommandResult(error=self.errors[resource])
        if resource == "logs":
            return CommandResult(text=self.logs)
        return CommandResult(text=json.dumps({"items": self.items[resource]} if resource in self.items else self.workload))


def deployment(replicas=1, ready=0, conditions=()):
    return {"kind": "Deployment", "metadata": {"name": "api"},
            "spec": {"replicas": replicas, "selector": {"matchLabels": {"app": "api"}}},
            "status": {"readyReplicas": ready, "conditions": list(conditions)}}


def service(**spec):
    return {"kind": "Service", "metadata": {"name": "api"},
            "spec": {"selector": {"app": "api"}, "ports": [{"port": 80, "targetPort": 8080}], **spec}}


def container(name="app", ready=False, restarts=0, last=None, **state):
    return {"name": name, "ready": ready, "restartCount": restarts, "state": state or {"running": {}},
            "lastState": {"terminated": last} if last else {}}


def pod(*containers, name="api-1", phase="Running", init=(), status=None, spec=None, metadata=None, container_spec=None):
    return {
        "metadata": {"name": name, **(metadata or {})},
        "spec": {"nodeName": "n1", "initContainers": [{"name": item["name"]} for item in init],
                 "containers": [{"name": item["name"], "ports": [{"containerPort": 8080}], **(container_spec or {})} for item in containers],
                 **(spec or {})},
        "status": {"phase": phase, "containerStatuses": list(containers), "initContainerStatuses": list(init), **(status or {})},
    }


def warning(reason, message):
    return {"type": "Warning", "reason": reason, "message": message, "lastTimestamp": "2026-01-01T00:00:00Z"}


async def diagnose(cluster, kind="Deployment"):
    request = DiagnoseRequest(question="why?", namespace="ns", workload=Workload(kind=kind, name="api"))
    evidence = [step async for step in ToolRunner(cluster).collect(request) if isinstance(step, Evidence)]
    findings = evaluate(evidence, "ns", "api")
    usable = {item.id for item in evidence if not item.error}
    assert all(set(finding.evidence_ids) <= usable for finding in findings)
    return findings


READY = container(ready=True)
CRASH = {"reason": "Error", "exitCode": 1}


async def test_failing_init_container_is_the_cause():
    init = container("migrate", restarts=3, last=CRASH, waiting={"reason": "CrashLoopBackOff"})
    cluster = Cluster([pod(container(waiting={"reason": "PodInitializing"}), init=[init], phase="Pending")],
                      logs="ERROR database refused", workload=deployment())
    finding = (await diagnose(cluster))[0]
    assert finding.cause == "crash_loop" and "migrate" in finding.summary and "database refused" in finding.summary


async def test_finished_init_container_is_ignored():
    init = container("migrate", ready=True, terminated={"reason": "Completed", "exitCode": 0})
    assert (await diagnose(Cluster([pod(READY, init=[init])], workload=deployment(ready=1))))[0].cause == "healthy"


async def test_failing_third_container_is_found_behind_sidecars():
    bad = container("worker", restarts=5, last=CRASH, waiting={"reason": "CrashLoopBackOff"})
    cluster = Cluster([pod(container("a", ready=True), container("b", ready=True), bad)], logs="fatal: boom", workload=deployment())
    finding = (await diagnose(cluster))[0]
    assert "worker" in finding.summary and "boom" in finding.summary


@pytest.mark.parametrize("kind", ["Deployment", "Service"])
async def test_failed_pod_listing_is_not_reported_as_no_pods(kind):
    workload = deployment() if kind == "Deployment" else service()
    finding = (await diagnose(Cluster(workload=workload, errors={"pods": "Forbidden"}), kind))[0]
    assert finding.cause == "evidence_unavailable" and "Forbidden" in finding.summary


async def test_scaled_to_zero():
    assert (await diagnose(Cluster(workload=deployment(replicas=0))))[0].cause == "scaled_to_zero"


@pytest.mark.parametrize("pods", [[], [pod(READY)]])
async def test_quota_blocks_replicas(pods):
    condition = {"type": "ReplicaFailure", "status": "True", "message": "exceeded quota: compute"}
    finding = (await diagnose(Cluster(pods, workload=deployment(replicas=2, ready=len(pods), conditions=[condition]))))[0]
    assert finding.cause == "replica_creation_failure" and "exceeded quota" in finding.summary


async def test_missing_volume_source():
    cluster = Cluster([pod(container(waiting={"reason": "ContainerCreating"}), phase="Pending")],
                      [warning("FailedMount", 'secret "tls" not found')], workload=deployment())
    finding = (await diagnose(cluster))[0]
    assert finding.cause == "volume_mount_error" and "tls" in finding.summary


async def test_evicted_pod_and_leftover_after_recovery():
    evicted = pod(name="old", phase="Failed", status={"reason": "Evicted", "message": "The node was low on resource: memory."})
    assert (await diagnose(Cluster([evicted], workload=deployment())))[0].cause == "evicted"
    assert (await diagnose(Cluster([evicted, pod(READY)], workload=deployment(ready=1))))[0].cause == "healthy"


async def test_terminating_pod_does_not_hide_its_replacement():
    old = pod(container(terminated=CRASH), name="old", metadata={"deletionTimestamp": "2026-01-01T00:00:00Z"})
    assert (await diagnose(Cluster([old, pod(READY)], workload=deployment(ready=1))))[0].cause == "healthy"


async def test_old_scheduling_event_does_not_blame_a_running_pod():
    cluster = Cluster([pod(READY)], [warning("FailedScheduling", "0/1 nodes available")], workload=deployment(ready=1))
    assert (await diagnose(cluster))[0].cause == "healthy"


async def test_startup_probe_kill_is_not_oom():
    failing = container(restarts=2, last={"reason": "Error", "exitCode": 137})
    cluster = Cluster([pod(failing, container_spec={"resources": {"limits": {"memory": "1Gi"}}})],
                      [warning("Unhealthy", "Startup probe failed: refused")], workload=deployment())
    assert [item.cause for item in await diagnose(cluster)] == ["liveness_probe_failure"]


async def test_readiness_failure_after_events_expired():
    cluster = Cluster([pod(container(), container_spec={"readinessProbe": {}})], workload=deployment())
    finding = (await diagnose(cluster))[0]
    assert (finding.cause, finding.confidence) == ("readiness_probe_failure", "medium")


async def test_missing_executable_quotes_the_runtime_message():
    last = {"reason": "StartError", "exitCode": 128, "message": 'exec: "serve": executable file not found in $PATH'}
    cluster = Cluster([pod(container(restarts=2, last=last, waiting={"reason": "CrashLoopBackOff", "message": "back-off 20s"}))],
                      workload=deployment())
    assert "executable file not found" in (await diagnose(cluster))[0].summary


async def test_command_that_finishes_is_explained():
    done = container(restarts=4, last={"reason": "Completed", "exitCode": 0}, waiting={"reason": "CrashLoopBackOff"})
    finding = (await diagnose(Cluster([pod(done)], workload=deployment())))[0]
    assert finding.cause == "crash_loop" and "finished normally" in finding.actions[0]


async def test_recovered_crash_is_not_described_as_ongoing():
    finding = (await diagnose(Cluster([pod(container(ready=True, restarts=1, last=CRASH))], logs="ERROR x", workload=deployment(ready=1))))[0]
    assert finding.confidence == "medium" and "is running now" in finding.summary


async def test_bare_pods_that_finished():
    done = pod(container(terminated={"reason": "Completed", "exitCode": 0}), phase="Succeeded")
    assert (await diagnose(Cluster(workload=done), "Pod"))[0].cause == "healthy"
    failed = pod(container(terminated=CRASH), phase="Failed")
    finding = (await diagnose(Cluster(workload=failed, logs="ERROR bad input"), "Pod"))[0]
    assert finding.cause == "crash_loop" and "was not restarted" in finding.summary


READY_SLICE = {"endpoints": [{"conditions": {"ready": True}}]}


@pytest.mark.parametrize(("spec", "slices", "pods", "cause"), [
    ({}, [READY_SLICE], [pod(READY)], "healthy"),
    ({}, [{"endpoints": None}], [], "service_no_endpoints"),
    ({"selector": None}, [READY_SLICE], [], "healthy"),
    ({"selector": None}, [], [], "service_no_endpoints"),
    ({"selector": None, "type": "ExternalName"}, [], [], "unknown"),
])
async def test_service_shapes(spec, slices, pods, cause):
    assert (await diagnose(Cluster(pods, workload=service(**spec), slices=slices), "Service"))[0].cause == cause


async def test_unreadable_endpoints_keep_the_port_finding():
    cluster = Cluster([pod(READY)], workload=service(ports=[{"port": 80, "targetPort": "web"}]), errors={"endpointslices": "Forbidden"})
    finding = (await diagnose(cluster, "Service"))[0]
    assert (finding.cause, finding.confidence) == ("service_port_mismatch", "high")


async def test_invalid_json_is_an_error():
    cluster = Cluster()
    cluster.run = lambda args: _text("not json")
    assert (await diagnose(cluster))[0].cause == "evidence_unavailable"


async def _text(value):
    return CommandResult(text=value)
