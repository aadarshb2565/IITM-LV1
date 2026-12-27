"""Export the versioned DiagnosisReport JSON Schema artifact."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from investigator.models import DiagnosisReport

OUT = Path("docs/diagnosis_report.schema.json")


def main() -> int:
    schema = DiagnosisReport.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "Incident Intelligence Diagnosis Report"
    schema["description"] = "Schema-validated diagnosis, remediation recommendation, and approval package. Confidence is an uncalibrated evidence score. No changes are applied by the agent."
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(schema, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
