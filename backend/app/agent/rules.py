"""Deterministic root-cause rules over normalized Kubernetes evidence.

Rules read only cluster evidence (never retrieved documentation), and each finding
cites the specific evidence records that triggered it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional

from app.schemas import Evidence, Hypothesis

IMAGE_REASONS = {"ErrImagePull", "ImagePullBackOff", "InvalidImageName", "ErrImageNeverPull"}
CONFIG_REASONS = {"CreateContainerConfigError", "CreateContainerError"}
SUBSUMES_CRASH_LOOP = {"oom_killed", "liveness_probe_failure", "unexplained_kill"}


@dataclass
class Finding:
    cause: str
    summary: str
    confidence: str
    evidence_ids: list[str]
    actions: list[str]
    commands: list[str] = field(default_factory=list)
    hypotheses: list[Hypothesis] = field(default_factory=list)


@dataclass
class Facts:
    """Convenient views over the evidence a rule may need."""

    namespace: str
    workload: str
    controller: Optional[Evidence] = None
    status: Optional[Evidence] = None
    events: Optional[Evidence] = None
    logs: list[Evidence] = field(default_factory=list)
    service: Optional[Evidence] = None

    @classmethod
    def from_evidence(cls, evidence: list[Evidence], namespace: str, workload: str) -> Facts:
        facts = cls(namespace=namespace, workload=workload)
        for item in evidence:
            if item.source == "get_workload" and not item.error:
                facts.controller = item
            elif item.source == "pod_status" and item.data.get("selected"):
                facts.status = item
            elif item.source == "pod_events" and not item.error:
                facts.events = item
            elif item.source == "pod_logs" and not item.error:
                facts.logs.append(item)
            elif item.source == "service_inspect" and not item.error:
                facts.service = item
        return facts

    @property
    def pod(self) -> dict[str, Any]:
        return self.status.data["selected"] if self.status else {}

    @property
    def containers(self) -> list[dict[str, Any]]:
        return self.pod.get("containers", [])

    @property
    def event_list(self) -> list[dict[str, Any]]:
        return self.events.data.get("events", []) if self.events else []

    def ids(self, *items: Optional[Evidence]) -> list[str]:
        return [item.id for item in items if item is not None]

    def describe(self) -> str:
        return f"kubectl describe pod {self.pod.get('name', self.workload)} -n {self.namespace}"

    def warnings(self, reason: str, contains: str = "") -> list[dict[str, Any]]:
        return [
            event for event in self.event_list
            if event["reason"] == reason and contains.lower() in event["message"].lower()
        ]


def _oom(facts: Facts) -> Optional[Finding]:
    for container in facts.containers:
        if "OOMKilled" in (container["reason"], container["last_reason"]):
            limit = container["resources"].get("limits", {}).get("memory")
            reason = f"it exceeded its memory limit ({limit})" if limit else "it has no memory limit, so the node ran out of memory"
            limit = limit or "unset"
            return Finding(
                "oom_killed",
                f"Container '{container['name']}' was OOMKilled: {reason}. "
                f"It has restarted {container['restart_count']} time(s).",
                "high", facts.ids(facts.status),
                ["Measure the container's peak memory under the same workload.",
                 f"Raise the memory limit above the measured peak (currently {limit}) or reduce memory use, "
                 "for example a smaller model, batch size, or context length.",
                 "Watch restartCount and lastState after the change to confirm the fix."],
                [facts.describe(), f"kubectl top pod {facts.pod['name']} -n {facts.namespace} --containers"],
            )
    return None


def _unexplained_kill(facts: Facts) -> Optional[Finding]:
    """Exit code 137 only says that something sent SIGKILL. Name a killer only when the evidence does."""
    if _restart_probe_events(facts):
        return None
    for container in facts.containers:
        if "OOMKilled" in (container["reason"], container["last_reason"]):
            continue
        if 137 not in (container["exit_code"], container["last_exit_code"]):
            continue
        logs = next((item for item in facts.logs if item.data.get("container") == container["name"]), None)
        last_line = (logs.data.get("errors") or logs.data.get("lines") or [""])[-1].strip() if logs else ""
        quote = f" Last log line: \"{last_line}\"" if last_line else ""
        return Finding(
            "unexplained_kill",
            f"Container '{container['name']}' was killed with SIGKILL (exit code 137), but the evidence does not show what killed it.{quote}",
            "low", facts.ids(facts.status, facts.events, logs if last_line else None),
            ["Run the checks listed for each possible cause before changing anything.",
             "Do not raise the memory limit yet: that only helps if memory is confirmed as the cause."],
            [facts.describe(), f"kubectl logs {facts.pod['name']} -n {facts.namespace} -c {container['name']}"],
            _kill_hypotheses(facts, container, last_line),
        )
    return None


def _kill_hypotheses(facts: Facts, container: dict[str, Any], last_line: str) -> list[Hypothesis]:
    limit = container["resources"].get("limits", {}).get("memory")
    probes = [name for name in container["probes"] if name in {"livenessProbe", "startupProbe"}]
    no_event = "No probe failure event was found, though events expire after about an hour." if facts.events else "Pod events could not be read."
    return [
        Hypothesis(
            name="Out of memory", verdict="possible",
            supports=["An out-of-memory kill also exits with code 137."] + ([f"The container has a {limit} memory limit."] if limit else []),
            against=["Kubernetes did not report OOMKilled, which it normally does."],
            check="Look for an oom-kill entry in the node's kernel log at the time of the exit, and compare peak memory with "
                  + (f"the {limit} limit." if limit else "the node's free memory."),
        ),
        Hypothesis(
            name="Failed health check", verdict="possible" if probes else "ruled_out",
            supports=[f"The container has a {' and a '.join(probes)}."] if probes else [],
            against=[no_event] if probes else ["The container has no liveness or startup probe."],
            check="Watch the pod's events during the next restart for a probe failure." if probes else None,
        ),
        Hypothesis(
            name="Killed from inside the container", verdict="possible",
            supports=["A launcher or supervisor that kills its worker can exit with code 137."]
                     + ([f"The log says: \"{last_line}\""] if last_line else []),
            against=[],
            check="Check the start command and any process manager for timeouts or kill signals.",
        ),
    ]


def _image_pull(facts: Facts) -> Optional[Finding]:
    for container in facts.containers:
        if container["reason"] in IMAGE_REASONS:
            # Prefer the detailed "Failed to pull image" event over the short "Error: ImagePullBackOff" ones.
            failures = facts.warnings("Failed", "failed to pull") or facts.warnings("Failed", "pull")
            detail = failures[-1]["message"] if failures else container["message"]
            hint = _pull_hint(detail)
            return Finding(
                "image_pull_error",
                f"Kubernetes cannot pull image '{container['image']}' for container '{container['name']}' "
                f"({container['reason']}). {hint}",
                "high", facts.ids(facts.status, facts.events if failures else None),
                ["Verify the image repository, name, and tag exist in the registry.",
                 "If the registry is private, attach an imagePullSecret with valid credentials.",
                 "Confirm cluster nodes can resolve and reach the registry host."],
                [facts.describe(), f"kubectl get events -n {facts.namespace} --field-selector involvedObject.name={facts.pod['name']}"],
            )
    return None


def _pull_hint(message: str) -> str:
    lowered = message.lower()
    if "no such host" in lowered or "lookup" in lowered:
        return "The registry hostname does not resolve."
    if "unauthorized" in lowered or "denied" in lowered or "authentication" in lowered:
        return "The registry rejected the credentials."
    if "not found" in lowered or "manifest unknown" in lowered:
        return "The image or tag does not exist."
    return "See the pull error in the pod events."


def _config(facts: Facts) -> Optional[Finding]:
    for container in facts.containers:
        if container["reason"] in CONFIG_REASONS:
            return Finding(
                "config_error",
                f"Container '{container['name']}' cannot be created: {container['message'] or container['reason']}.",
                "high", facts.ids(facts.status),
                ["Create the referenced ConfigMap or Secret, or fix the reference in the pod spec.",
                 "Check key names used by env valueFrom and volume items."],
                [facts.describe(), f"kubectl get configmaps,secrets -n {facts.namespace}"],
            )
    return None


def _unschedulable(facts: Facts) -> Optional[Finding]:
    unscheduled = any(
        condition.get("type") == "PodScheduled" and condition.get("status") == "False"
        for condition in facts.pod.get("conditions", [])
    )
    events = facts.warnings("FailedScheduling")
    # FailedScheduling events outlive the problem, so ignore them once the pod has a node.
    if not unscheduled and (not events or facts.pod.get("node")):
        return None
    message = events[-1]["message"] if events else "The pod has not been scheduled."
    return Finding(
        "unschedulable",
        f"Pod {facts.pod['name']} is Pending because the scheduler cannot place it: {message}",
        "high", facts.ids(facts.status, facts.events if events else None),
        ["Compare the pod's resource requests with allocatable node capacity.",
         "Check node taints, tolerations, node selectors, and affinity rules.",
         "Add capacity or reduce requests, then confirm the pod is scheduled."],
        [facts.describe(), "kubectl describe nodes"],
    )


def _volume(facts: Facts) -> Optional[Finding]:
    events = facts.warnings("FailedMount") + facts.warnings("FailedAttachVolume")
    # Mount errors are often retried successfully; they matter only while the containers cannot start.
    if not events or not any(c["state"] == "waiting" and not c["restart_count"] for c in facts.containers):
        return None
    return Finding(
        "volume_mount_error",
        f"Pod {facts.pod['name']} cannot start because a volume cannot be mounted: {events[-1]['message']}",
        "high", facts.ids(facts.status, facts.events),
        ["Create the missing Secret, ConfigMap, or PersistentVolumeClaim, or fix its name in the pod's volumes.",
         "For persistent volumes, check that the claim is Bound and not attached to another node."],
        [facts.describe(), f"kubectl get pvc -n {facts.namespace}"],
    )


def _evicted(facts: Facts) -> Optional[Finding]:
    if facts.pod.get("reason") != "Evicted":
        return None
    return Finding(
        "evicted", f"Pod {facts.pod['name']} was evicted by its node: {facts.pod.get('message') or 'no reason given'}",
        "high", facts.ids(facts.status),
        ["Check the node for memory, disk, or PID pressure.",
         "Set resource requests close to real usage so the pod is less likely to be evicted."],
        [facts.describe(), "kubectl describe nodes"],
    )


def _restart_probe_events(facts: Facts) -> list[dict[str, Any]]:
    """Failures of the two probes that make the kubelet restart a container."""
    return facts.warnings("Unhealthy", "liveness probe failed") + facts.warnings("Unhealthy", "startup probe failed")


def _liveness(facts: Facts) -> Optional[Finding]:
    events = _restart_probe_events(facts)
    if not events or not any(c["restart_count"] for c in facts.containers):
        return None
    return Finding(
        "liveness_probe_failure",
        f"A liveness or startup probe is failing, so the kubelet keeps restarting the container: {events[-1]['message']}",
        "high", facts.ids(facts.status, facts.events),
        ["Check the probe path, port, and timing against the application.",
         "Increase initialDelaySeconds or add a startupProbe if the app starts slowly."],
        [facts.describe()],
    )


def _crash_loop(facts: Facts) -> Optional[Finding]:
    for container in facts.containers:
        exit_code = container["last_exit_code"] if container["last_exit_code"] is not None else container["exit_code"]
        looping = container["reason"] == "CrashLoopBackOff"
        if not looping and exit_code in (None, 0):
            continue
        logs = next((item for item in facts.logs if item.data.get("container") == container["name"]), None)
        last_error = (logs.data.get("errors") or logs.data.get("lines") or [""])[-1].strip() if logs else ""
        # While backing off, the current message only repeats the back-off delay.
        runtime_error = container.get("last_message") or ("" if looping else container["message"])
        if last_error:
            detail = f" Last log line: \"{last_error}\""
        elif runtime_error:
            # For example a missing executable: the container never ran, so it has no logs.
            detail = f" Runtime message: \"{runtime_error}\""
        else:
            detail = " No useful logs from the failed container were available, so the exit reason is not shown."
        code = f"code {exit_code}" if exit_code is not None else "an unknown code"
        restarts = container["restart_count"]
        if container["ready"]:
            state = f"is running now but previously exited with {code} ({restarts} restart(s))."
        elif looping or restarts:
            state = f"keeps exiting with {code} and Kubernetes is backing off restarts ({restarts} so far)."
        else:
            state = f"exited with {code} and was not restarted."
        actions = ["Read the failed container's logs for the startup error.",
                   "Check the container command, arguments, and required environment variables.",
                   "Run the image locally with the same configuration to reproduce."]
        if exit_code == 0:
            actions.insert(0, "Exit code 0 means the command finished normally: run a long-lived process, or use a Job.")
        previous = " --previous" if restarts and container["state"] == "running" else ""
        return Finding(
            "crash_loop", f"Container '{container['name']}' {state}{detail}",
            "high" if last_error and not container["ready"] else "medium", facts.ids(facts.status, logs), actions,
            [f"kubectl logs {facts.pod['name']} -n {facts.namespace} -c {container['name']}{previous}", facts.describe()],
        )
    return None


def _readiness(facts: Facts) -> Optional[Finding]:
    events = facts.warnings("Unhealthy", "readiness probe failed")
    # Events expire after about an hour, so a long-standing failure may only be visible in the status.
    waiting = [c for c in facts.containers if c["state"] == "running" and not c["ready"] and "readinessProbe" in c["probes"]]
    if all(c["ready"] for c in facts.containers) or not (events or waiting):
        return None
    detail = events[-1]["message"] if events else "the probe events have expired, but the container is running and not Ready"
    return Finding(
        "readiness_probe_failure",
        f"The pod is running but not Ready because its readiness probe fails: {detail}. "
        "Services will not send it traffic.",
        "high" if events else "medium", facts.ids(facts.status, facts.events if events else None),
        ["Verify the readiness probe path and port match an endpoint the app serves.",
         "Call the health endpoint from inside the namespace to confirm its response."],
        [facts.describe(), f"kubectl get endpointslices -n {facts.namespace}"],
    )


def _service_port(facts: Facts) -> Optional[Finding]:
    if not facts.service or not facts.service.data.get("mismatched_ports"):
        return None
    port = facts.service.data["mismatched_ports"][0]
    exposed = ", ".join(str(number) for _, number in facts.service.data["container_ports"])
    # A named port must be declared. A numeric one may work undeclared, so that case is only probable.
    named = isinstance(port["target_port"], str)
    effect = "The Service has no usable port." if named else "Connections will be refused unless the app listens there undeclared."
    return Finding(
        "service_port_mismatch",
        f"Service {facts.service.data['name']} forwards port {port['port']} to targetPort {port['target_port']}, "
        f"but the selected containers expose {exposed}. {effect}",
        "high" if named else "medium", facts.ids(facts.service),
        [f"Set the Service targetPort to the container port ({exposed}) or a named container port.",
         "Re-test the Service from a pod in the same namespace."],
        [f"kubectl get service {facts.service.data['name']} -n {facts.namespace} -o yaml"],
    )


def _service_selector(facts: Facts) -> Optional[Finding]:
    if not facts.service or facts.service.data.get("matched_pods"):
        return None
    data = facts.service.data
    # ExternalName Services and Services with manually managed endpoints do not select pods.
    if data.get("type") == "ExternalName" or (not data["selector"] and data.get("ready_endpoints")):
        return None
    problem = f"selector {data['selector']} matches no pods" if data["selector"] else "has no selector and no ready endpoints"
    return Finding(
        "service_no_endpoints",
        f"Service {data['name']} {problem}, so it cannot route traffic.",
        "high", facts.ids(facts.service),
        ["Compare the Service selector with the pod template labels.",
         "Fix the selector or the labels so they match, and check that the workload is not scaled to zero."],
        [f"kubectl get pods -n {facts.namespace} --show-labels"],
    )


def _replicas(facts: Facts) -> Optional[Finding]:
    """Pods that were never created, which pod-level evidence cannot show."""
    if not facts.controller:
        return None
    data = facts.controller.data
    kind = data["kind"].lower()
    describe = [f"kubectl describe {kind} {facts.workload} -n {facts.namespace}"]
    if data["replica_failure"]:
        return Finding(
            "replica_creation_failure", f"Kubernetes cannot create pods for {facts.workload}: {data['replica_failure']}",
            "high", facts.ids(facts.controller),
            ["Check the namespace's ResourceQuota and LimitRange.", "Check admission policies and the pod's service account."],
            [*describe, f"kubectl describe quota -n {facts.namespace}"],
        )
    if facts.status:
        return None
    if data["desired"] == 0:
        reason = "no node matches its scheduling rules" if kind == "daemonset" else "it is scaled to zero replicas"
        return Finding(
            "scaled_to_zero", f"{facts.workload} has no pods because {reason}.", "high", facts.ids(facts.controller),
            ["Check the DaemonSet's node selector and tolerations." if kind == "daemonset"
             else "Scale the workload up if it should be running, and check for an autoscaler that set it to zero."],
            describe,
        )
    return Finding(
        "no_pods", f"{facts.workload} wants {data['desired']} pod(s) but none exist.", "medium", facts.ids(facts.controller),
        ["Inspect the workload's events for pod creation failures."], describe,
    )


def _healthy(facts: Facts) -> Optional[Finding]:
    if facts.service and not facts.status:
        ready = facts.service.data.get("ready_endpoints")
        if not ready:
            return None
        return Finding(
            "healthy", f"No failure detected: Service {facts.service.data['name']} has {ready} ready endpoint(s).",
            "medium", facts.ids(facts.service),
            ["If callers still see errors, check NetworkPolicies, DNS, and the application's own logs."],
            [f"kubectl get endpointslices -n {facts.namespace}"],
        )
    if facts.pod.get("phase") == "Succeeded":
        return Finding("healthy", f"No failure detected: pod {facts.pod['name']} ran to completion.", "high",
                       facts.ids(facts.status), ["Check the logs if the output was not what you expected."], [facts.describe()])
    if not facts.containers or not all(c["ready"] for c in facts.containers):
        return None
    if facts.controller and facts.controller.data["ready"] < facts.controller.data["desired"]:
        return None
    # Pods that are Ready now often logged transient warnings (e.g. probes) while starting.
    warnings = [event for event in facts.event_list if event["type"] == "Warning"]
    note = f" {len(warnings)} earlier warning event(s), such as '{warnings[-1]['reason']}', did not persist." if warnings else ""
    restarts = sum(c["restart_count"] for c in facts.containers)
    history = f"{restarts} earlier container restart(s)" if restarts else "no container restarts"
    return Finding(
        "healthy",
        f"No failure detected: pod {facts.pod['name']} is Ready with {history}.{note}",
        "medium", facts.ids(facts.status, facts.events),
        ["If users still see errors, inspect the Service and application-level metrics.",
         "Re-run the check while the problem is occurring."],
        [f"kubectl get pods -n {facts.namespace} -o wide"],
    )


RULES: list[Callable[[Facts], Optional[Finding]]] = [
    _evicted, _oom, _image_pull, _config, _unschedulable, _volume, _service_port, _service_selector,
    _liveness, _unexplained_kill, _crash_loop, _readiness, _replicas,
]


def evaluate(evidence: list[Evidence], namespace: str, workload: str) -> list[Finding]:
    """All matching findings, most specific first."""
    missing = next((item for item in evidence if item.source in {"get_workload", "pod_status"} and item.error), None)
    if missing:
        return [Finding("evidence_unavailable", f"The workload could not be inspected: {missing.error}", "low",
                        [], ["Check the workload name, kind, and namespace.", "Confirm the service account can read it."],
                        [f"kubectl get all -n {namespace}"])]
    facts = Facts.from_evidence(evidence, namespace, workload)
    # "Healthy" is a conclusion, not an alternative: consider it only when no failure rule matched.
    findings = [finding for rule in RULES if (finding := rule(facts))] or [item for item in [_healthy(facts)] if item]
    # Restarts caused by a kill are the crash loop; listing both would be redundant.
    if any(item.cause in SUBSUMES_CRASH_LOOP for item in findings):
        findings = [item for item in findings if item.cause != "crash_loop"]
    if findings:
        return findings
    return [Finding(
        "unknown", "The available evidence does not identify a single root cause.", "low",
        [item.id for item in evidence if not item.error],
        ["Inspect the returned status and events.", "Collect application logs while the failure occurs."],
        [f"kubectl describe pod {facts.pod.get('name', workload)} -n {namespace}"],
    )]
