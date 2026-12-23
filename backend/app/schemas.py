"""Validated API and workflow data models."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, Field, StringConstraints, field_validator

DNS_LABEL = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
WorkloadKind = Literal["Deployment", "StatefulSet", "DaemonSet", "Pod", "Service"]


class Workload(BaseModel):
    kind: WorkloadKind
    name: str = Field(min_length=1, max_length=253, pattern=r"^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$")


class DiagnoseRequest(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=2000)]
    namespace: str = Field(min_length=1, max_length=63)
    workload: Workload

    @field_validator("namespace")
    @classmethod
    def valid_namespace(cls, value: str) -> str:
        if not DNS_LABEL.match(value):
            raise ValueError("namespace must be a lowercase Kubernetes name")
        return value


class Evidence(BaseModel):
    """One bounded, normalized observation that a diagnosis may cite."""

    id: str
    source: str
    title: str
    detail: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None


class Alternative(BaseModel):
    cause: str
    summary: str
    evidence_ids: list[str]


class Hypothesis(BaseModel):
    """One possible cause of a failure whose evidence does not settle the question."""

    name: str
    verdict: Literal["possible", "ruled_out"]
    supports: list[str]
    against: list[str]
    check: Optional[str] = None  # what would confirm or exclude it


class Diagnosis(BaseModel):
    cause: str
    summary: str
    confidence: Literal["high", "medium", "low"]
    evidence_ids: list[str]
    suggested_actions: list[str]
    commands: list[str] = Field(default_factory=list)
    alternatives: list[Alternative] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    explanation: Optional[str] = None  # written by the optional model; everything above comes from rules


class DiagnosticResult(BaseModel):
    request_id: str
    status: Literal["completed"] = "completed"
    mode: Literal["demo", "cluster"]
    duration_ms: float
    diagnosis: Diagnosis
    evidence: list[Evidence]
