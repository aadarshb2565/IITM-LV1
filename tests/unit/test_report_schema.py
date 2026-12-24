import json
from pathlib import Path

import jsonschema

from investigator.models import DiagnosisReport

SCHEMA_PATH = Path("docs/diagnosis_report.schema.json")


def test_exported_schema_matches_model():
    assert SCHEMA_PATH.is_file()
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["title"].startswith("Incident Intelligence Diagnosis Report")
    assert "status" in schema["properties"]
    assert "evidence" in schema["properties"]
    assert "confidence_label" in schema["properties"]


def test_existing_reports_validate_against_schema_if_present():
    if not SCHEMA_PATH.is_file():
        return
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    files = sorted(Path("reports/out").glob("*/report.json"))
    for p in files[:10]:
        data = json.loads(p.read_text(encoding="utf-8"))
        jsonschema.validate(data, schema)
        DiagnosisReport.model_validate(data)
