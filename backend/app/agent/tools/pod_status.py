"""Pod selection and normalized container status."""

from __future__ import annotations

from typing import Any


def label_selector(workload: dict[str, Any]) -> str:
    """Selector for Deployments, StatefulSets, DaemonSets (matchLabels) and Services (plain map)."""
    spec = workload.get("spec", {})
    selector = spec.get("selector") or {}
    if workload.get("kind") == "Service":
        return ",".join(f"{key}={value}" for key, value in sorted(selector.items()))
    terms = [f"{key}={value}" for key, value in sorted((selector.get("matchLabels") or {}).items())]
    for rule in selector.get("matchExpressions") or []:
        key, operator, values = rule.get("key"), rule.get("operator"), ",".join(rule.get("values") or [])
        terms.append({"In": f"{key} in ({values})", "NotIn": f"{key} notin ({values})",
                      "Exists": f"{key}", "DoesNotExist": f"!{key}"}[operator])
    return ",".join(terms)


def normalize_workload(kind: str, workload: dict[str, Any]) -> dict[str, Any]:
    """Replica counts and failing conditions of a Deployment, StatefulSet, or DaemonSet."""
    spec, status = workload.get("spec", {}), workload.get("status", {})
    if kind == "DaemonSet":
        desired, ready = status.get("desiredNumberScheduled", 0), status.get("numberReady", 0)
    else:
        desired, ready = spec.get("replicas", 1), status.get("readyReplicas", 0)
    failure = next((item for item in status.get("conditions") or []
                    if item.get("type") == "ReplicaFailure" and item.get("status") == "True"), {})
    return {"kind": kind, "desired": desired, "ready": ready, "replica_failure": (failure.get("message") or "")[:400]}


def summarize_workload(summary: dict[str, Any]) -> str:
    text = f"{summary['kind']}: {summary['ready']} of {summary['desired']} desired replicas ready"
    return f"{text}\nReplicaFailure: {summary['replica_failure']}" if summary["replica_failure"] else text


def normalize_pod(pod: dict[str, Any]) -> dict[str, Any]:
    metadata, spec, status = pod.get("metadata", {}), pod.get("spec", {}), pod.get("status", {})
    main = spec.get("containers") or []
    specs = {item.get("name"): item for item in [*(spec.get("initContainers") or []), *main]}
    # Init containers matter only until they finish; a failing one blocks every main container.
    init = [item for item in status.get("initContainerStatuses") or []
            if (item.get("state") or {}).get("terminated", {}).get("exitCode") != 0]
    containers = []
    for item in init + (status.get("containerStatuses") or [{"name": item.get("name")} for item in main]):
        container_spec = specs.get(item.get("name"), {})
        state = item.get("state", {})
        state_name = next(iter(state), "unknown")
        last = item.get("lastState", {}).get("terminated", {})
        containers.append({
            "name": item.get("name"),
            "image": item.get("image") or container_spec.get("image"),
            "ready": bool(item.get("ready", False)),
            "started": item.get("started"),
            "restart_count": item.get("restartCount", 0),
            "state": state_name,
            "reason": state.get(state_name, {}).get("reason"),
            "message": (state.get(state_name, {}).get("message") or "")[:400],
            "exit_code": state.get(state_name, {}).get("exitCode"),
            "last_reason": last.get("reason"),
            "last_exit_code": last.get("exitCode"),
            "last_message": (last.get("message") or "").strip()[:400],
            "ports": [
                {"name": port.get("name"), "container_port": port.get("containerPort")}
                for port in container_spec.get("ports", [])
            ],
            "resources": container_spec.get("resources", {}),
            "probes": [name for name in ("livenessProbe", "readinessProbe", "startupProbe") if name in container_spec],
        })
    return {
        "name": metadata.get("name", "unknown"),
        "phase": status.get("phase", "Unknown"),
        "reason": status.get("reason"),
        "message": (status.get("message") or "")[:400],
        "terminating": bool(metadata.get("deletionTimestamp")),
        "node": spec.get("nodeName"),
        "labels": metadata.get("labels", {}),
        "conditions": [
            {key: condition.get(key) for key in ("type", "status", "reason", "message") if condition.get(key)}
            for condition in status.get("conditions", [])
        ],
        "containers": containers,
    }


def active_pods(pods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ignore finished, evicted, and terminating leftovers while replacement pods exist."""
    active = [pod for pod in pods if pod["phase"] not in {"Failed", "Succeeded"} and not pod["terminating"]]
    return active or pods


def pod_health(pod: dict[str, Any]) -> tuple[int, int]:
    """Sort key: unready pods first, then pods with the most restarts."""
    containers = pod["containers"]
    ready = int(bool(containers) and all(item["ready"] for item in containers))
    return ready, -sum(item["restart_count"] for item in containers)


def summarize_pod(pod: dict[str, Any]) -> str:
    lines = [f"Pod {pod['name']}: phase={pod['phase']}"]
    if pod["reason"]:
        lines.append(f"Reason: {pod['reason']}: {pod['message']}")
    if pod["terminating"]:
        lines.append("The pod is terminating.")
    for condition in pod["conditions"]:
        if condition.get("status") == "False" and condition.get("reason"):
            lines.append(f"Condition {condition['type']}=False reason={condition['reason']}: {condition.get('message', '')}".rstrip(": "))
    for item in pod["containers"]:
        line = f"Container {item['name']}: state={item['state']}, ready={str(item['ready']).lower()}, restartCount={item['restart_count']}"
        if item["reason"]:
            line += f", reason={item['reason']}"
        if item["exit_code"] is not None:
            line += f", exitCode={item['exit_code']}"
        if item["last_reason"]:
            line += f", lastTerminationReason={item['last_reason']} (exitCode={item['last_exit_code']})"
        limit = item["resources"].get("limits", {}).get("memory")
        if limit:
            line += f", memoryLimit={limit}"
        lines.append(line)
        if item["message"]:
            lines.append(f"  message: {item['message']}")
    return "\n".join(lines)
