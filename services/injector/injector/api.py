"""HTTP control surface for the fault injector (platform network only).

Used by the evaluation harness running inside the tools container so no Docker socket
is needed inside containers. This service holds the demo write credentials and is never
reachable from the investigator network.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from injector.cli import SCENARIOS

app = FastAPI(title="Demo Fault Injector", version="0.1.0")


class InjectRequest(BaseModel):
    scenario: str


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/reset")
async def reset() -> dict[str, str]:
    SCENARIOS["reset"]()
    return {"status": "reset"}


@app.post("/inject")
async def inject(body: InjectRequest) -> dict[str, str]:
    fn = SCENARIOS.get(body.scenario)
    if not fn or body.scenario == "reset":
        raise HTTPException(status_code=400, detail="unknown scenario")
    fn()
    return {"status": "injected", "scenario": body.scenario}
