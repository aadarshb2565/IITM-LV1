from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    gateway_url: str = _env("GATEWAY_URL", "http://gateway:8090")
    gateway_token: str = _env("GATEWAY_TOKEN", "")
    api_auth_token: str = _env("API_AUTH_TOKEN", "")
    webhook_token: str = _env("WEBHOOK_TOKEN", "")
    llm_provider: str = _env("LLM_PROVIDER", "mock")
    llm_model: str = _env("LLM_MODEL", "mock-deterministic")
    llm_temperature: float = float(_env("LLM_TEMPERATURE", "0"))
    llm_max_tokens: int = int(_env("LLM_MAX_TOKENS", "2000"))
    llm_seed: str = _env("LLM_SEED", "")
    anthropic_api_key: str = _env("ANTHROPIC_API_KEY", "")
    investigator_db: str = _env("INVESTIGATOR_DB", "/data/incidents.db")
    config_dir: Path = Path(_env("CONFIG_DIR", "/config"))
    prompts_dir: Path = Path(_env("PROMPTS_DIR", "/prompts"))
    knowledge_dir: Path = Path(_env("KNOWLEDGE_DIR", "/knowledge"))
    reports_dir: Path = Path(_env("REPORTS_DIR", "/reports/out"))
    pipeline_repo: Path = Path(_env("PIPELINE_REPO", "/opt/pipeline_repo"))
    topology_path: Path = Path(_env("TOPOLOGY_PATH", "/config/topology.yaml"))
    architecture_path: Path = Path(_env("ARCHITECTURE_PATH", "/config/architecture.md"))
    admin_docs_dir: Path | None = Path(_env("ADMIN_DOCS_DIR")) if _env("ADMIN_DOCS_DIR") else None
    log_level: str = _env("LOG_LEVEL", "INFO")


def load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"YAML root must be mapping: {path}")
    return data


def load_settings() -> Settings:
    return Settings()
