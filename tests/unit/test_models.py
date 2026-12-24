from investigator.models import DiagnosisReport, DiagnosisStatus, FailureDomain, Severity, Verdict


def test_report_schema_minimal():
    r = DiagnosisReport(
        incident_id="inc_1",
        status=DiagnosisStatus.INCONCLUSIVE,
        verdict=Verdict.UNCERTAIN,
        severity=Severity.LOW,
        failure_domains=[FailureDomain.OTHER],
        title="t",
        symptom_summary="s",
    )
    data = r.model_dump()
    assert data["schema_version"] == "1.0"
    assert data["confidence_label"] == "uncalibrated evidence score"
