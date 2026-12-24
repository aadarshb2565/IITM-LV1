from __future__ import annotations

from investigator.checks.base import Check, CheckContext
from investigator.checks.change_correlation import ChangeCorrelationCheck
from investigator.checks.code_diff_correlation import CodeDiffCorrelationCheck
from investigator.checks.data_stats import DataStatsCheck
from investigator.checks.dependency_health import DependencyHealthCheck
from investigator.checks.freshness import FreshnessCheck
from investigator.checks.log_pattern import LogPatternCheck
from investigator.checks.metric_baseline import MetricBaselineCheck
from investigator.checks.resource_saturation import ResourceSaturationCheck
from investigator.checks.schema_diff import SchemaDiffCheck
from investigator.checks.task_run_history import TaskRunHistoryCheck
from investigator.models import CheckResult, CheckResultStatus, CheckSpec, EvidenceItem


class CheckRegistry:
    def __init__(self) -> None:
        self._checks: dict[str, Check] = {
            c.check_type: c
            for c in [
                MetricBaselineCheck(),
                LogPatternCheck(),
                ChangeCorrelationCheck(),
                CodeDiffCorrelationCheck(),
                SchemaDiffCheck(),
                DataStatsCheck(),
                FreshnessCheck(),
                TaskRunHistoryCheck(),
                DependencyHealthCheck(),
                ResourceSaturationCheck(),
            ]
        }

    def get(self, check_type: str) -> Check | None:
        return self._checks.get(check_type)

    def allowed_types(self) -> list[str]:
        return sorted(self._checks.keys())

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext) -> tuple[CheckResult, list[EvidenceItem]]:
        check = self.get(spec.check_type)
        if not check:
            return CheckResult(
                check_id=f"chk_unknown_{spec.check_type}",
                hypothesis_id=hypothesis_id,
                check_type=spec.check_type,
                status=CheckResultStatus.UNAVAILABLE,
                source_kind="unknown",
                weight_name="unknown",
                weight_value=0.0,
                query="",
                summary=f"Unknown check type: {spec.check_type}",
                error="unknown_check_type",
            ), []
        try:
            return await check.run(hypothesis_id, spec, ctx)
        except Exception as e:
            return CheckResult(
                check_id=f"chk_err_{spec.check_type}",
                hypothesis_id=hypothesis_id,
                check_type=spec.check_type,
                status=CheckResultStatus.UNAVAILABLE,
                source_kind=getattr(check, "source_kind", "unknown"),
                weight_name=spec.check_type,
                weight_value=0.0,
                query=str(spec.params),
                summary=f"Check execution failed: {type(e).__name__}",
                error=f"{type(e).__name__}: {e}",
            ), []
