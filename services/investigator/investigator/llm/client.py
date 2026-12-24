from __future__ import annotations

import json
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from investigator.llm.provider import LLMProvider, extract_json, get_provider, prompt_hash
from investigator.models import CheckSpec, FailureDomain, Hypothesis, LLMCallRecord


class HypothesisOut(BaseModel):
    hypothesis_id: str
    component: str
    failure_domain: FailureDomain
    mechanism: str
    causal_chain: list[str] = []
    disconfirming_check: str | None = None
    checks: list[CheckSpec] = []


class ProposeResponse(BaseModel):
    hypotheses: list[HypothesisOut]


class RefineAddCheck(BaseModel):
    hypothesis_id: str
    check: CheckSpec


class RefineReject(BaseModel):
    hypothesis_id: str
    reason: str


class RefineResponse(BaseModel):
    add_hypotheses: list[HypothesisOut] = []
    add_checks: list[RefineAddCheck] = []
    reject: list[RefineReject] = []
    missing_evidence: list[str] = []


class LLMClient:
    def __init__(self, provider: LLMProvider, prompts_dir: str, prompt_versions: dict[str, str], *, max_tokens: int, temperature: float):
        self.provider = provider
        self.prompts_dir = prompts_dir
        self.prompt_versions = prompt_versions
        self.max_tokens = max_tokens
        self.temperature = temperature

    def _load_prompt(self, name: str) -> tuple[str, str]:
        version = self.prompt_versions.get(name, "v1")
        path = f"{self.prompts_dir}/{name}_{version}.txt"
        with open(path, "r", encoding="utf-8") as f:
            return f.read(), version

    async def propose(self, *, context: str, purpose: str = "propose_hypotheses") -> tuple[list[Hypothesis], LLMCallRecord, dict[str, Any]]:
        system, version = self._load_prompt("propose_hypotheses")
        user = context
        return await self._call_structured(purpose=purpose, system=system, user=user, version=version, schema=ProposeResponse, adapt=self._adapt_propose)

    async def refine(self, *, context: str, purpose: str = "refine_hypotheses") -> tuple[RefineResponse, LLMCallRecord, dict[str, Any]]:
        system, version = self._load_prompt("refine_hypotheses")
        user = context
        parsed, rec, raw = await self._call_structured(purpose=purpose, system=system, user=user, version=version, schema=RefineResponse, adapt=lambda x: x)
        return parsed, rec, raw

    async def _call_structured(self, *, purpose: str, system: str, user: str, version: str, schema, adapt):
        t0 = time.time()
        err = None
        raw_text = ""
        parsed_obj: Any = None
        model = self.provider.model
        in_tok = out_tok = None
        try:
            resp = await self.provider.complete(system=system, user=user, max_tokens=self.max_tokens, temperature=self.temperature)
            raw_text = resp.text
            model = resp.model
            in_tok = resp.input_tokens
            out_tok = resp.output_tokens
            obj = extract_json(raw_text)
            parsed = schema.model_validate(obj)
            parsed_obj = adapt(parsed)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            parsed_obj = None
        rec = LLMCallRecord(
            call_id=f"llm_{int(t0*1000)}",
            purpose=purpose,
            provider=self.provider.name,
            model=model,
            prompt_version=version,
            prompt_hash=prompt_hash(system, user),
            temperature=self.temperature,
            max_tokens=self.max_tokens,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=int((time.time() - t0) * 1000),
            status="error" if err else "ok",
            error=err,
        )
        raw = {"text": raw_text[:8000], "error": err}
        if err:
            raise RuntimeError(err)
        return parsed_obj, rec, raw

    def _adapt_propose(self, parsed: ProposeResponse) -> list[Hypothesis]:
        out: list[Hypothesis] = []
        for h in parsed.hypotheses:
            out.append(Hypothesis(
                hypothesis_id=h.hypothesis_id,
                component=h.component,
                failure_domain=h.failure_domain,
                mechanism=h.mechanism,
                causal_chain=h.causal_chain,
                disconfirming_check=h.disconfirming_check,
                checks=h.checks,
                source="llm",
            ))
        return out
