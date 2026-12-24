from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from investigator.config import load_settings
from investigator.engine.pipeline import InvestigatorEngine

settings = load_settings()
engine = InvestigatorEngine(settings)
app = FastAPI(title="Incident Investigator", version="0.1.0")


@app.on_event("startup")
async def startup() -> None:
    await engine.init()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/webhook/alertmanager")
async def alertmanager_webhook(request: Request) -> dict[str, Any]:
    payload = await request.json()
    return await engine.handle_alertmanager(payload)


@app.get("/incidents")
async def list_incidents() -> dict[str, Any]:
    items = await engine.store.list_incidents(limit=200)
    return {"items": items, "count": len(items)}


@app.get("/incidents/{incident_id}")
async def get_incident(incident_id: str) -> dict[str, Any]:
    inc = await engine.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="incident not found")
    runs = await engine.store.list_runs_for_incident(incident_id)
    evidence = await engine.store.list_evidence(incident_id)
    return {"incident": inc, "runs": runs, "evidence_count": len(evidence)}


@app.get("/incidents/{incident_id}/report")
async def get_report(incident_id: str) -> JSONResponse:
    path = settings.reports_dir / incident_id / "report.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="report not found")
    return JSONResponse(json.loads(path.read_text(encoding="utf-8")))


@app.get("/incidents/{incident_id}/report.md")
async def get_report_md(incident_id: str) -> HTMLResponse:
    path = settings.reports_dir / incident_id / "report.md"
    if not path.exists():
        raise HTTPException(status_code=404, detail="report not found")
    return HTMLResponse(f"<pre>{_esc(path.read_text(encoding='utf-8'))}</pre>")


@app.get("/incidents/{incident_id}/trace")
async def get_trace(incident_id: str) -> JSONResponse:
    path = settings.reports_dir / incident_id / "trace.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="trace not found")
    return JSONResponse(json.loads(path.read_text(encoding="utf-8")))


@app.get("/incidents/{incident_id}/audit")
async def get_audit(incident_id: str) -> dict[str, Any]:
    items = await engine.store.list_audit(incident_id=incident_id, limit=2000)
    return {"items": items, "count": len(items)}


@app.post("/incidents/{incident_id}/run")
async def run_incident(incident_id: str) -> dict[str, Any]:
    report = await engine.run_investigation(incident_id)
    return {"status": "ok", "incident_id": incident_id, "report_status": report.status.value, "confidence": report.confidence}


@app.get("/", response_class=HTMLResponse)
async def ui_index() -> str:
    incidents = await engine.store.list_incidents(limit=100)
    rows = []
    for inc in incidents:
        iid = inc.get("incident_id")
        title = _esc(str(inc.get("title", "")))
        state = _esc(str(inc.get("state", "")))
        updated = _esc(str(inc.get("updated_at", "")))
        rows.append(f"<tr><td><a href='/ui/incidents/{iid}'>{_esc(iid)}</a></td><td>{title}</td><td>{state}</td><td>{updated}</td></tr>")
    body = "\n".join(rows) or "<tr><td colspan='4'>No incidents yet</td></tr>"
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Incident Intelligence</title>
    <style>body{{font-family:system-ui,Arial,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem}} table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #ddd;padding:8px;vertical-align:top}} th{{background:#f6f8fa}}</style>
    </head><body>
    <h1>Incident Intelligence</h1>
    <p>Read-only advisor. Shows incidents, evidence, hypotheses, confidence, and traces.</p>
    <table><thead><tr><th>Incident</th><th>Title</th><th>State</th><th>Updated</th></tr></thead><tbody>{body}</tbody></table>
    </body></html>"""


@app.get("/ui/incidents/{incident_id}", response_class=HTMLResponse)
async def ui_incident(incident_id: str) -> str:
    inc = await engine.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="incident not found")
    report_path = settings.reports_dir / incident_id / "report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else None
    trace_path = settings.reports_dir / incident_id / "trace.json"
    trace = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.exists() else None
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>{_esc(incident_id)}</title>
    <style>body{{font-family:system-ui,Arial,sans-serif;max-width:1200px;margin:2rem auto;padding:0 1rem}} pre{{white-space:pre-wrap;background:#f6f8fa;padding:1rem;border-radius:8px;overflow:auto}} .grid{{display:grid;grid-template-columns:1fr 1fr;gap:1rem}} .card{{border:1px solid #ddd;border-radius:8px;padding:1rem}} a{{color:#0b5fff}}</style>
    </head><body>
    <p><a href='/'>Back</a></p>
    <h1>Incident {_esc(incident_id)}</h1>
    <div class='grid'>
      <div class='card'><h2>Incident</h2><pre>{_esc(json.dumps(inc, indent=2, default=str))}</pre></div>
      <div class='card'><h2>Links</h2>
        <ul>
          <li><a href='/incidents/{_esc(incident_id)}/report'>report.json</a></li>
          <li><a href='/incidents/{_esc(incident_id)}/trace'>trace.json</a></li>
          <li><a href='/incidents/{_esc(incident_id)}/audit'>audit</a></li>
        </ul>
      </div>
    </div>
    <h2>Diagnosis Report</h2>
    <pre>{_esc(json.dumps(report, indent=2, default=str) if report else 'No report yet.')}</pre>
    <h2>Reasoning Trace</h2>
    <pre>{_esc(json.dumps(trace, indent=2, default=str) if trace else 'No trace yet.')}</pre>
    </body></html>"""


def _esc(s: str) -> str:
    import html
    return html.escape(s)
