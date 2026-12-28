from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from investigator.config import load_settings
from investigator.engine.pipeline import InvestigatorEngine

settings = load_settings()
engine = InvestigatorEngine(settings)
app = FastAPI(title="Incident Investigator", version="0.1.0")

STATIC_DIR = Path(__file__).resolve().parents[1] / "ui" / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _load_json(name: str, incident_id: str) -> Any | None:
    """Read a report/trace JSON file from our own reports directory (path traversal safe)."""
    if "/" in incident_id or "\\" in incident_id or incident_id in {".", ".."}:
        raise HTTPException(status_code=400, detail="invalid incident id")
    path = (settings.reports_dir / incident_id / name).resolve()
    root = settings.reports_dir.resolve()
    if root not in path.parents:
        raise HTTPException(status_code=400, detail="invalid incident id")
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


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


@app.get("/api/overview")
async def ui_overview() -> dict[str, Any]:
    """Incident list enriched with current report summaries for the UI dashboard."""
    items = await engine.store.list_incidents(limit=200)
    enriched = []
    for inc in items:
        iid = str(inc.get("incident_id", ""))
        report = _load_json("report.json", iid) if iid else None
        if report:
            top = next((h for h in (report.get("hypotheses") or []) if h.get("hypothesis_id") == report.get("top_hypothesis_id")), None)
            meta = report.get("run_metadata") or {}
            fallback = bool(meta.get("llm_fallback", False))
            fallback_reason = meta.get("llm_fallback_reason")
            if "llm_fallback" not in meta and iid:
                trace = _load_json("trace.json", iid) or {}
                fallback = any(c.get("purpose") == "propose_hypotheses_fallback" for c in (trace.get("llm_calls") or []))
            enriched.append({
                **inc,
                "report": {
                    "title": report.get("title"),
                    "status": report.get("status"),
                    "verdict": report.get("verdict"),
                    "severity": report.get("severity"),
                    "confidence": report.get("confidence"),
                    "failure_domains": report.get("failure_domains"),
                    "generated_at": report.get("generated_at"),
                    "top_hypothesis_id": report.get("top_hypothesis_id"),
                    "top_component": top.get("component") if top else None,
                    "top": {"component": top.get("component"), "failure_domain": top.get("failure_domain")} if top else None,
                    "approval_package": report.get("approval_package"),
                    "llm_fallback": fallback,
                    "llm_fallback_reason": fallback_reason,
                },
            })
        else:
            enriched.append({**inc, "report": None})
    return {"items": enriched, "count": len(enriched)}


@app.get("/incidents/{incident_id}")
async def get_incident(incident_id: str) -> dict[str, Any]:
    inc = await engine.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="incident not found")
    runs = await engine.store.list_runs_for_incident(incident_id)
    evidence = await engine.store.list_evidence(incident_id)
    return {"incident": inc, "runs": runs, "evidence_count": len(evidence)}


@app.get("/incidents/{incident_id}/overview")
async def get_incident_overview(incident_id: str) -> dict[str, Any]:
    inc = await engine.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(status_code=404, detail="incident not found")
    report = _load_json("report.json", incident_id)
    return {
        "incident": inc,
        "report": report,
        "remediation": report.get("remediation") if report else None,
        "approval_package": report.get("approval_package") if report else None,
        "trace": _load_json("trace.json", incident_id),
        "audit": await engine.store.list_audit(incident_id=incident_id, limit=2000),
    }


@app.get("/incidents/{incident_id}/approval-package")
async def get_approval_package(incident_id: str) -> JSONResponse:
    package = _load_json("approval_package.json", incident_id)
    if package is None:
        report = _load_json("report.json", incident_id) or {}
        package = report.get("approval_package")
    if package is None:
        raise HTTPException(status_code=404, detail="approval package not found")
    return JSONResponse(package, headers={"Content-Disposition": f'attachment; filename="approval_{incident_id}.json"'})


@app.get("/incidents/{incident_id}/approval-package.md")
async def get_approval_package_md(incident_id: str) -> PlainTextResponse:
    path = (settings.reports_dir / incident_id / "approval_package.md").resolve()
    if not path.exists() or settings.reports_dir.resolve() not in path.parents:
        raise HTTPException(status_code=404, detail="approval package not found")
    return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="approval_{incident_id}.md"'})


@app.get("/incidents/{incident_id}/report")
async def get_report(incident_id: str) -> JSONResponse:
    report = _load_json("report.json", incident_id)
    if report is None:
        raise HTTPException(status_code=404, detail="report not found")
    return JSONResponse(report)


@app.get("/incidents/{incident_id}/report.md")
async def get_report_md(incident_id: str) -> HTMLResponse:
    path = (settings.reports_dir / incident_id / "report.md").resolve()
    if not path.exists() or settings.reports_dir.resolve() not in path.parents:
        raise HTTPException(status_code=404, detail="report not found")
    return HTMLResponse(f"<pre>{_esc(path.read_text(encoding='utf-8'))}</pre>")


@app.get("/incidents/{incident_id}/trace")
async def get_trace(incident_id: str) -> JSONResponse:
    trace = _load_json("trace.json", incident_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="trace not found")
    return JSONResponse(trace)


@app.get("/incidents/{incident_id}/audit")
async def get_audit(incident_id: str) -> dict[str, Any]:
    items = await engine.store.list_audit(incident_id=incident_id, limit=2000)
    return {"items": items, "count": len(items)}


@app.post("/incidents/{incident_id}/run")
async def run_incident(incident_id: str) -> dict[str, Any]:
    report = await engine.run_investigation(incident_id)
    return {"status": "ok", "incident_id": incident_id, "report_status": report.status.value, "confidence": report.confidence}


@app.get("/", response_class=HTMLResponse)
@app.get("/ui/incidents/{incident_id}", response_class=HTMLResponse)
async def ui_index(incident_id: str | None = None) -> FileResponse:
    path = STATIC_DIR / "index.html"
    if not path.exists():
        raise HTTPException(status_code=500, detail="UI assets missing")
    return FileResponse(path, media_type="text/html")


def _esc(s: str) -> str:
    import html
    return html.escape(s)
