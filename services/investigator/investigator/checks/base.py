from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from investigator.connectors.gateway_client import GatewayClient
from investigator.engine.topology import TopologyGraph
from investigator.models import CheckResult, CheckResultStatus, CheckSpec, EvidenceItem


@dataclass
class CheckContext:
    gateway: GatewayClient
    topology: TopologyGraph
    incident_id: str
    now_iso: str
    symptom_text: str
    evidence_sink: Any  # async callable(EvidenceItem) -> None
    window_start_iso: str | None = None  # generic baseline boundary (e.g. last operational reset)

    def time_window(self, max_window_minutes: int) -> tuple[str, str, int]:
        """Return (start_iso, end_iso, effective_minutes) bounded by the baseline boundary.

        When a boundary is known, historical evidence from an earlier baseline is excluded so
        that unrelated past incidents cannot spuriously support a new hypothesis.
        """
        now = datetime.now(timezone.utc)
        start = now - timedelta(minutes=max_window_minutes)
        if self.window_start_iso:
            try:
                boundary = datetime.fromisoformat(self.window_start_iso.replace("Z", "+00:00"))
                if boundary.tzinfo is None:
                    boundary = boundary.replace(tzinfo=timezone.utc)
                start = max(start, boundary)
            except Exception:
                pass
        effective = max(1, int((now - start).total_seconds() // 60))
        return start.isoformat(), now.isoformat(), effective


class Check(Protocol):
    check_type: str
    source_kind: str

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext) -> tuple[CheckResult, list[EvidenceItem]]: ...


def evidence_id(prefix: str, *parts: str) -> str:
    import hashlib
    raw = "|".join([prefix, *parts])
    return f"ev_{prefix}_{hashlib.sha1(raw.encode()).hexdigest()[:12]}"


def make_result(
    *,
    check_id: str,
    hypothesis_id: str,
    check_type: str,
    status: CheckResultStatus,
    source_kind: str,
    weight_name: str,
    weight_value: float,
    query: str,
    time_range: dict[str, Any] | None = None,
    value: Any = None,
    summary: str,
    evidence_ids: list[str] | None = None,
    error: str | None = None,
) -> CheckResult:
    return CheckResult(
        check_id=check_id,
        hypothesis_id=hypothesis_id,
        check_type=check_type,
        status=status,
        source_kind=source_kind,
        weight_name=weight_name,
        weight_value=weight_value,
        query=query,
        time_range=time_range or {},
        value=value,
        summary=summary,
        evidence_ids=evidence_ids or [],
        error=error,
    )
