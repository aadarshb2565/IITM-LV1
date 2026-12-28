from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(UTC)


class Verdict(str, Enum):
    REAL = "REAL"
    FALSE_ALARM = "FALSE_ALARM"
    UNCERTAIN = "UNCERTAIN"


class DiagnosisStatus(str, Enum):
    DIAGNOSED = "DIAGNOSED"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAILED = "FAILED"


class ApprovalStatus(str, Enum):
    AWAITING_HUMAN_APPROVAL = "AWAITING_HUMAN_APPROVAL"
    NOT_APPLICABLE = "NOT_APPLICABLE"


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
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    generator_url: str | None = None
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
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    resolved_at: datetime | None = None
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
    expected: Literal["support", "refute", "either"] | None = "either"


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
    error: str | None = None


class Hypothesis(BaseModel):
    hypothesis_id: str
    component: str
    failure_domain: FailureDomain
    mechanism: str
    causal_chain: list[str] = Field(default_factory=list)
    disconfirming_check: str | None = None
    checks: list[CheckSpec] = Field(default_factory=list)
    prior: float = 0.0
    source: Literal["llm", "system"] = "llm"
    score: float = 0.0
    confidence: float = 0.0
    rejected: bool = False
    rejection_reason: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class TimelineEvent(BaseModel):
    timestamp: datetime | None = None
    source: str
    event: str
    evidence_ids: list[str] = Field(default_factory=list)


class CausalLink(BaseModel):
    cause: str
    effect: str
    mechanism: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence_note: str = ""


class RemediationKind(str, Enum):
    PROPOSED_FIX = "PROPOSED_FIX"
    FURTHER_INVESTIGATION = "FURTHER_INVESTIGATION"


class ProposedChange(BaseModel):
    summary: str
    change_type: Literal["code_revert", "config_change", "manual_step", "investigation"] = "investigation"
    target: str = "unknown"
    diff: str | None = None
    steps: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    protected: bool = False


class FixProposedChange(BaseModel):
    change_type: Literal["code_revert", "config_change", "manual_step", "investigation"]
    target: str
    diff: str | None = None
    summary: str
    steps: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    protected: bool = False
    risks: list[str] = Field(default_factory=list)


class FixProposal(BaseModel):
    summary: str
    proposed_changes: list[FixProposedChange] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    impact_if_no_action: str = ""
    validation_before: list[str] = Field(default_factory=list)
    validation_after: list[str] = Field(default_factory=list)
    validation_success: list[str] = Field(default_factory=list)
    rollback_steps: list[str] = Field(default_factory=list)
    rollback_irreversible: list[str] = Field(default_factory=list)
    confidence_note: str = ""


class ImpactAssessment(BaseModel):
    affected_pipelines: list[str] = Field(default_factory=list)
    affected_models: list[str] = Field(default_factory=list)
    downstream_users: list[str] = Field(default_factory=list)
    impact_if_no_action: str = "Unknown."
    unknowns: list[str] = Field(default_factory=list)


class ValidationPlan(BaseModel):
    before_apply: list[str] = Field(default_factory=list)
    after_apply: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


class RollbackPlan(BaseModel):
    steps: list[str] = Field(default_factory=list)
    irreversible_risks: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)


class RemediationRecommendation(BaseModel):
    kind: RemediationKind
    summary: str
    proposed_changes: list[ProposedChange] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    impact: ImpactAssessment = Field(default_factory=ImpactAssessment)
    validation: ValidationPlan = Field(default_factory=ValidationPlan)
    rollback: RollbackPlan = Field(default_factory=RollbackPlan)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    confidence_note: str = ""


class ApprovalPackage(BaseModel):
    status: ApprovalStatus = ApprovalStatus.AWAITING_HUMAN_APPROVAL
    action_requested: str
    recommendation_kind: RemediationKind
    diagnosis_summary: str
    proposed_fix_summary: str
    risks: list[str] = Field(default_factory=list)
    impact_summary: str
    validation_summary: str
    rollback_summary: str
    evidence_ids: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)
    export_note: str = "This package is for human review only. No changes have been applied."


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
    top_hypothesis_id: str | None = None
    confidence: float = 0.0
    confidence_label: str = "uncalibrated evidence score"
    confidence_explanation: str = ""
    causal_chain: list[CausalLink] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    rejected_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    recommended_next_checks: list[str] = Field(default_factory=list)
    remediation: RemediationRecommendation | None = None
    approval_package: ApprovalPackage | None = None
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
    error: str | None = None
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
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int = 0
    status: str = "ok"
    error: str | None = None


class IncidentRun(BaseModel):
    run_id: str
    incident_id: str
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    status: str = "running"
    model: str | None = None
    prompt_versions: dict[str, str] = Field(default_factory=dict)
    sampling: dict[str, Any] = Field(default_factory=dict)
    config_versions: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    llm_calls: list[LLMCallRecord] = Field(default_factory=list)
    decision_trace: list[dict[str, Any]] = Field(default_factory=list)
    llm_fallback: bool = False
    llm_fallback_reason: str | None = None
    error: str | None = None
