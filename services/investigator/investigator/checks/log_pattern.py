from __future__ import annotations

from datetime import datetime, timedelta, timezone

from investigator.checks.base import CheckContext, evidence_id, make_result
from investigator.models import CheckResultStatus, CheckSpec, EvidenceItem
from investigator.redaction import redact_text


class LogPatternCheck:
    check_type = "log_pattern"
    source_kind = "logs"

    async def run(self, hypothesis_id: str, spec: CheckSpec, ctx: CheckContext):
        params = spec.params
        service = str(params.get("service") or "").strip()
        pattern = str(params.get("pattern") or params.get("query") or "").strip()
        window = int(params.get("window_minutes", 30))
        if not pattern:
            return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                               status=CheckResultStatus.UNAVAILABLE, source_kind=self.source_kind, weight_name="log_error_pattern",
                               weight_value=0.0, query="", summary="Missing log pattern"), []
        start, end, effective = ctx.time_window(window)
        selector = f'{{service="{service}"}}' if service else '{job=~".+"}'
        # Case-insensitive match for plain patterns; allow explicit regex with leading "~".
        if pattern.startswith("~"):
            query = f'{selector} |~ "{pattern[1:].strip()}"'
        else:
            escaped = pattern.replace("\\", "\\\\").replace('"', '\\"')
            query = f'{selector} |~ "(?i){escaped}"'
        data = await ctx.gateway.loki_query_range(query=query, start=start, end=end, limit=100)
        streams = (((data or {}).get("data") or {}).get("data") or {}).get("result") or []
        entries = []
        for s in streams:
            for _, line in s.get("values", []):
                entries.append(redact_text(line)[:500])
        count = len(entries)
        ev = EvidenceItem(
            evidence_id=evidence_id("log", hypothesis_id, query, start, end),
            source="loki",
            kind="log_pattern",
            query=query,
            time_range={"start": start, "end": end, "window_minutes": effective},
            value={"match_count": count, "samples": entries[:5]},
            summary=f"Found {count} log lines matching pattern in window." if count else "No matching log lines found in window.",
        )
        if count > 0:
            status = CheckResultStatus.SUPPORTS
            weight_name = "log_error_pattern"
            weight_value = 0.35
        else:
            # absence is weak refute only when the hypothesis explicitly expects it; default to unavailable-ish neutral
            status = CheckResultStatus.REFUTES if spec.expected == "support" else CheckResultStatus.UNAVAILABLE
            weight_name = "weak_refute" if status == CheckResultStatus.REFUTES else "log_error_pattern"
            weight_value = -0.25 if status == CheckResultStatus.REFUTES else 0.0
        return make_result(check_id=_cid(hypothesis_id, spec), hypothesis_id=hypothesis_id, check_type=self.check_type,
                           status=status, source_kind=self.source_kind, weight_name=weight_name, weight_value=weight_value,
                           query=query, time_range=ev.time_range, value=ev.value, summary=ev.summary, evidence_ids=[ev.evidence_id]), [ev]


def _cid(hypothesis_id: str, spec: CheckSpec) -> str:
    return evidence_id("chk", hypothesis_id, spec.check_type, str(spec.params))
