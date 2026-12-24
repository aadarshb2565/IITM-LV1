from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Verdict(str, Enum):
    REAL = "REAL"
    FALSE_ALARM = "FALSE_ALARM"
    UNCERTAIN = "UNCERTAIN"


class DiagnosisStatus(str, Enum):
    DIAGNOSED = "DIAGNOSED"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAILED = "FAILED"


class CheckResultStatus(str, Enum):
    SUPPORTS = "SUPPORTS"
    REFUTES = "REFUTES"
    UNAVAILABLE = "UNAVAILABLE"


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FailureDomain(str, Enum):
    PIPELINE_FAILURE = "pipeline_failure"
    SCHEMA_OR_CONTRACT_CHANGE = "schema_or_contract_change"
    SQL_OR_TRANSFORMATION_ERROR = "sql_or_transformation_error"
    SERVICE_DEGRADATION_OR_MISCONFIGURATION = "service_degradation_or_misconfiguration"
    AUTHENTICATION_PERMISSIONS_CONNECTIVITY = "authentication_permissions_connectivity"
    INFRASTRUCTURE_OR_CONFIG_CHANGE = "infrastructure_or_config_change"
    API_FAILURE_RATE_LIMIT_OR_DEPENDENCY = "api_failure_rate_limit_or_dependency"
    BAD_SOURCE_DATA = "bad_source_data"
    FRAMEWORK_OR_APPLICATION_DEFECT = "framework_or_application_defect"
    OTHER = "other"


class AlertSignal(BaseModel):
    source: str = "alertmanager"
    fingerprint: str
    status: str = "firing"
    starts_at: Optional[datetime] = None
    ends_at: Optional[datetime] = None
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    generator_url: Optional[str] = None
    received_at: datetime = Field(default_factory=utc_now)


class IncidentState(str, Enum):
    OPEN = "OPEN"
    INVESTIGATING = "INVESTIGATING"
    DIAGNOSED = "DIAGNOSED"
    CLOSED = "CLOSED"


class Incident(BaseModel):
    incident_id: str
    dedupe_key: str
    state: IncidentState = IncidentState.OPEN
    title: str
    alerts: list[AlertSignal] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    first_seen_at: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    resolved_at: Optional[datetime] = None
    symptom_summary: str = ""


class EvidenceItem(BaseModel):
    evidence_id: str
    source: str
    kind: str
    query: str
    time_range: dict[str, Any] = Field(default_factory=dict)
    value: Any = None
    summary: str
    redacted: bool = True
    collected_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)


class CheckSpec(BaseModel):
    check_type: Literal[
        "metric_baseline",
        "log_pattern",
        "change_correlation",
        "code_diff_correlation",
        "schema_diff",
        "data_stats",
        "freshness",
        "task_run_history",
        "dependency_health",
        "resource_saturation",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    purpose: str = ""
    expected: Optional[Literal["support", "refute", "either"]] = "either"


class CheckResult(BaseModel):
    check_id: str
    hypothesis_id: str
    check_type: str
    status: CheckResultStatus
    source_kind: str
    weight_name: str
    weight_value: float = 0.0
    query: str
    time_range: dict[str, Any] = Field(default_factory=dict)
    value: Any = None
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)
    error: Optional[str] = None


class Hypothesis(BaseModel):
    hypothesis_id: str
    component: str
    failure_domain: FailureDomain
    mechanism: str
    causal_chain: list[str] = Field(default_factory=list)
    disconfirming_check: Optional[str] = None
    checks: list[CheckSpec] = Field(default_factory=list)
    prior: float = 0.0
    source: Literal["llm", "system"] = "llm"
    score: float = 0.0
    confidence: float = 0.0
    rejected: bool = False
    rejection_reason: Optional[str] = None
    evidence_ids: list[str] = Field(default_factory=list)


class TimelineEvent(BaseModel):
    timestamp: Optional[datetime] = None
    source: str
    event: str
    evidence_ids: list[str] = Field(default_factory=list)


class CausalLink(BaseModel):
    cause: str
    effect: str
    mechanism: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence_note: str = ""


class DiagnosisReport(BaseModel):
    schema_version: str = "1.0"
    incident_id: str
    generated_at: datetime = Field(default_factory=utc_now)
    status: DiagnosisStatus
    verdict: Verdict
    severity: Severity
    failure_domains: list[FailureDomain] = Field(default_factory=list)
    title: str
    symptom_summary: str
    timeline: list[TimelineEvent] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    top_hypothesis_id: Optional[str] = None
    confidence: float = 0.0
    confidence_label: str = "uncalibrated evidence score"
    confidence_explanation: str = ""
    causal_chain: list[CausalLink] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    rejected_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    recommended_next_checks: list[str] = Field(default_factory=list)
    limits: dict[str, Any] = Field(default_factory=dict)
    run_metadata: dict[str, Any] = Field(default_factory=dict)


class DetectionResult(BaseModel):
    verdict: Verdict
    severity: Severity
    failure_domains: list[FailureDomain] = Field(default_factory=list)
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)
    downstream_impact: Literal["none", "low", "medium", "high", "unknown"] = "unknown"
    confidence: float = 0.0


class ToolCallRecord(BaseModel):
    call_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    result_summary: str = ""
    error: Optional[str] = None
    duration_ms: int = 0


class LLMCallRecord(BaseModel):
    call_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    purpose: str
    provider: str
    model: str
    prompt_version: str
    prompt_hash: str
    temperature: float
    max_tokens: int
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    latency_ms: int = 0
    status: str = "ok"
    error: Optional[str] = None


class IncidentRun(BaseModel):
    run_id: str
    incident_id: str
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: Optional[datetime] = None
    status: str = "running"
    model: Optional[str] = None
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    sampling: dict[str, Any] = Field(default_factory=dict)
    config_versions: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
    decision_trace: list[dict[str, Any]] = Field(default_factory=list)
    error: Optional[str] = None
