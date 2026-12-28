"""Startup validation for admin-authored architecture description and config/*.yaml.

Every configuration file is parsed with Pydantic schemas and cross-checked against the
architecture description before the investigator starts. Errors are collected and raised
as one clear message naming the file, section and mismatch.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from investigator.config import Settings

REQUIRED_SECTIONS = (
    "Services",
    "Datasets",
    "Connections",
    "Code and log locations",
    "Conventions",
    "Protected areas",
)
PROMPT_KEYS = ("propose_hypotheses", "refine_hypotheses", "summarize_report", "propose_fix")
HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
BULLET_RE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")
CONNECTION_RE = re.compile(r"^([A-Za-z0-9_.\-]+)\s*->\s*([A-Za-z0-9_.\-]+)\s*:\s*(.+)$")
NAME_RE = re.compile(r"^([A-Za-z0-9_.\-]+)\s*:\s*(.+)$")
TOKEN_RE = re.compile(r"[a-z0-9_]{3,}")


class ConfigValidationError(ValueError):
    """Raised when startup configuration or architecture description is invalid."""

    def __init__(self, issues: list[str]):
        self.issues = list(issues)
        detail = "\n".join(f"  - {issue}" for issue in self.issues)
        super().__init__(f"Startup configuration validation failed ({len(self.issues)} issue(s)):\n{detail}")


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class CodeRepositoryCfg(_StrictModel):
    path: str = Field(min_length=1)
    window_minutes: int = Field(gt=0)


class ServiceCfg(_StrictModel):
    kind: str = Field(min_length=1)
    namespace: str | None = None
    signals: dict[str, list[str]] = Field(default_factory=dict)


class DatasetCfg(_StrictModel):
    kind: str = Field(min_length=1)
    table: str | None = None
    owner: str | None = None


class TopologyCfg(_StrictModel):
    orchestration: dict[str, Any] = Field(default_factory=dict)
    code_repository: CodeRepositoryCfg
    services: dict[str, ServiceCfg] = Field(default_factory=dict)
    datasets: dict[str, DatasetCfg] = Field(default_factory=dict)
    dependencies: list[list[str]] = Field(default_factory=list)


class DetectionCfg(_StrictModel):
    debounce_seconds: float = Field(ge=0)


class UnknownCfg(_StrictModel):
    fixed_score: float
    label: str = Field(min_length=1)


class ThresholdsCfg(_StrictModel):
    min_score_for_diagnosis: float = Field(ge=0, le=1)
    min_margin_over_unknown: float = Field(ge=0, le=1)
    min_independent_sources_for_confident: int = Field(ge=1)
    max_confidence_when_single_source: float = Field(ge=0, le=1)
    inconclusive_below_confidence: float = Field(ge=0, le=1)


class LimitsCfg(_StrictModel):
    max_hypotheses: int = Field(ge=1)
    max_checks_per_hypothesis: int = Field(ge=1)
    max_refinement_rounds: int = Field(ge=0)
    max_tool_calls: int = Field(ge=1)
    max_llm_calls: int = Field(ge=1)
    max_wall_clock_seconds: int = Field(ge=1)
    max_tokens_per_llm_call: int = Field(ge=1)


class ScoringCfg(_StrictModel):
    version: int = Field(ge=1)
    softmax_temperature: float = Field(gt=0)
    detection: DetectionCfg
    unknown: UnknownCfg
    weights: dict[str, float] = Field(min_length=1)
    source_kinds: dict[str, list[str]] = Field(min_length=1)
    thresholds: ThresholdsCfg
    limits: LimitsCfg
    severity_rules: dict[str, Any] = Field(default_factory=dict)


class DomainsCfg(_StrictModel):
    domains: list[str] = Field(min_length=1)
    detection_keywords: dict[str, list[str]] = Field(default_factory=dict)


class LLMCfg(_StrictModel):
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    temperature: float = Field(ge=0)
    max_tokens: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0)
    max_retries: int = Field(ge=0)
    seed: str | None = None
    prompt_versions: dict[str, str]


@dataclass
class ArchitectureDescription:
    path: Path
    text: str
    sections: dict[str, str] = field(default_factory=dict)


@dataclass
class ValidatedConfig:
    topology: dict[str, Any]
    scoring: dict[str, Any]
    domains: dict[str, Any]
    llm: dict[str, Any]
    architecture: ArchitectureDescription


def _parse_sections(text: str, path: Path, issues: list[str]) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line_no, line in enumerate(text.splitlines(), 1):
        m = HEADING_RE.match(line.strip())
        if m:
            name = m.group(1)
            if name in sections:
                issues.append(f"{path}: duplicate section '## {name}' at line {line_no}")
            current = name
            sections.setdefault(name, [])
            continue
        if current is not None:
            sections[current].append(line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def _named_bullets(section_text: str, section: str, path: Path, issues: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for line_no, line in enumerate(section_text.splitlines(), 1):
        m = BULLET_RE.match(line)
        if not m:
            continue
        body = m.group(1).strip().strip("`")
        item = NAME_RE.match(body)
        if not item:
            issues.append(f"{path} [{section}] line {line_no}: expected '- <name>: <description>', got '{body[:80]}'")
            continue
        name, description = item.group(1), item.group(2).strip()
        if name in out:
            issues.append(f"{path} [{section}] line {line_no}: duplicate entry '{name}'")
        out[name] = description
    return out


def _connection_bullets(section_text: str, path: Path, issues: list[str]) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for line_no, line in enumerate(section_text.splitlines(), 1):
        m = BULLET_RE.match(line)
        if not m:
            continue
        body = m.group(1).strip().strip("`")
        item = CONNECTION_RE.match(body)
        if not item:
            issues.append(
                f"{path} [Connections] line {line_no}: expected '- <source> -> <destination>: <description>', got '{body[:80]}'"
            )
            continue
        edge = (item.group(1), item.group(2))
        if edge in out:
            issues.append(f"{path} [Connections] line {line_no}: duplicate connection '{edge[0]} -> {edge[1]}'")
        out.add(edge)
    return out


def _validate_architecture(
    text: str, path: Path, topology: dict[str, Any], issues: list[str]
) -> ArchitectureDescription:
    sections = _parse_sections(text, path, issues)
    missing_sections = []
    for section in REQUIRED_SECTIONS:
        if section not in sections:
            issues.append(f"{path}: missing required section '## {section}'")
            missing_sections.append(section)
        elif not sections[section]:
            issues.append(f"{path} [{section}]: section is empty")
            missing_sections.append(section)

    if missing_sections:
        return ArchitectureDescription(path=path, text=text, sections=sections)

    documented_services = _named_bullets(sections.get("Services", ""), "Services", path, issues)
    documented_datasets = _named_bullets(sections.get("Datasets", ""), "Datasets", path, issues)
    documented_connections = _connection_bullets(sections.get("Connections", ""), path, issues)

    cfg_services = set((topology.get("services") or {}).keys())
    cfg_datasets = set((topology.get("datasets") or {}).keys())
    cfg_connections = {
        (str(edge[0]), str(edge[1]))
        for edge in (topology.get("dependencies") or [])
        if isinstance(edge, list | tuple) and len(edge) == 2
    }

    for label, documented, configured in (
        ("Services", set(documented_services), cfg_services),
        ("Datasets", set(documented_datasets), cfg_datasets),
    ):
        missing = sorted(configured - documented)
        unknown = sorted(documented - configured)
        if missing:
            issues.append(f"{path} [{label}]: undocumented config entries: {', '.join(missing)}")
        if unknown:
            issues.append(f"{path} [{label}]: entries not present in config/topology.yaml: {', '.join(unknown)}")

    missing_edges = sorted(cfg_connections - documented_connections)
    unknown_edges = sorted(documented_connections - cfg_connections)
    if missing_edges:
        issues.append(
            f"{path} [Connections]: undocumented dependencies: "
            + ", ".join(f"{a} -> {b}" for a, b in missing_edges)
        )
    if unknown_edges:
        issues.append(
            f"{path} [Connections]: connections not present in config/topology.yaml: "
            + ", ".join(f"{a} -> {b}" for a, b in unknown_edges)
        )

    repo_path = str((topology.get("code_repository") or {}).get("path") or "").strip()
    if repo_path and repo_path not in sections.get("Code and log locations", ""):
        issues.append(
            f"{path} [Code and log locations]: must document code_repository.path '{repo_path}' from config/topology.yaml"
        )

    for section in ("Conventions", "Protected areas"):
        if section in sections and not any(BULLET_RE.match(line) for line in sections[section].splitlines()):
            issues.append(f"{path} [{section}]: expected at least one '- ' bullet")

    return ArchitectureDescription(path=path, text=text, sections=sections)


def _load_validated(path: Path, model: type[BaseModel], issues: list[str]) -> dict[str, Any] | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except (OSError, UnicodeError, yaml.YAMLError) as e:
        issues.append(f"{path}: cannot read YAML ({type(e).__name__}: {e})")
        return None
    if not isinstance(raw, dict):
        issues.append(f"{path}: YAML root must be a mapping")
        return None
    try:
        model.model_validate(raw)
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"]) or "root"
            issues.append(f"{path}: {loc}: {err['msg']}")
        return None
    return raw


def validate_startup_config(settings: Settings) -> ValidatedConfig:
    """Validate all config files and the architecture description; fail fast with clear errors."""
    issues: list[str] = []
    config_dir = settings.config_dir
    topology = _load_validated(settings.topology_path, TopologyCfg, issues)
    scoring = _load_validated(config_dir / "scoring.yaml", ScoringCfg, issues)
    domains = _load_validated(config_dir / "domains.yaml", DomainsCfg, issues)
    llm = _load_validated(config_dir / "llm.yaml", LLMCfg, issues)

    try:
        arch_text = settings.architecture_path.read_text(encoding="utf-8")
    except OSError as e:
        arch_text = ""
        issues.append(f"{settings.architecture_path}: cannot read architecture description ({type(e).__name__}: {e})")

    if settings.admin_docs_dir is not None and not settings.admin_docs_dir.is_dir():
        issues.append(f"{settings.admin_docs_dir}: ADMIN_DOCS_DIR is set but is not a directory")

    if topology is not None:
        nodes = set((topology.get("services") or {}).keys()) | set((topology.get("datasets") or {}).keys())
        for idx, edge in enumerate(topology.get("dependencies") or [], 1):
            if not isinstance(edge, list | tuple) or len(edge) != 2:
                issues.append(f"{settings.topology_path}: dependencies[{idx}]: expected [source, destination]")
                continue
            for end in edge:
                if str(end) not in nodes:
                    issues.append(f"{settings.topology_path}: dependencies[{idx}]: unknown node '{end}'")

    if scoring is not None:
        weights = set((scoring.get("weights") or {}).keys())
        for kind, names in (scoring.get("source_kinds") or {}).items():
            for name in names or []:
                if name not in weights:
                    issues.append(f"{config_dir / 'scoring.yaml'}: source_kinds.{kind}: undefined weight '{name}'")

    if domains is not None:
        known = set(domains.get("domains") or [])
        if len(known) != len(domains.get("domains") or []):
            issues.append(f"{config_dir / 'domains.yaml'}: domains contains duplicate entries")
        for domain in (domains.get("detection_keywords") or {}).keys():
            if domain not in known:
                issues.append(f"{config_dir / 'domains.yaml'}: detection_keywords: unknown domain '{domain}'")

    if llm is not None:
        versions = llm.get("prompt_versions") or {}
        for key in PROMPT_KEYS:
            version = versions.get(key)
            if not version:
                issues.append(f"{config_dir / 'llm.yaml'}: prompt_versions.{key} is required")
                continue
            prompt_file = settings.prompts_dir / f"{key}_{version}.txt"
            if not prompt_file.is_file():
                issues.append(f"{prompt_file}: prompt file for prompt_versions.{key} is missing")

    architecture = None
    if arch_text and topology is not None:
        architecture = _validate_architecture(arch_text, settings.architecture_path, topology, issues)

    if issues:
        raise ConfigValidationError(issues)
    assert topology is not None and scoring is not None and domains is not None and llm is not None
    assert architecture is not None
    return ValidatedConfig(
        topology=topology, scoring=scoring, domains=domains, llm=llm, architecture=architecture
    )


def select_relevant_docs(docs_dir: Path | None, terms: list[str], *, max_chars: int = 3000) -> str:
    """Select bounded, admin-authored documentation chunks relevant to the incident terms."""
    if docs_dir is None or not docs_dir.is_dir():
        return ""
    query = set(TOKEN_RE.findall(" ".join(terms).lower()))
    if not query:
        return ""
    chunks: list[tuple[int, str, str]] = []
    for path in sorted(docs_dir.rglob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        parts = re.split(r"(?=^## )", text, flags=re.MULTILINE)
        for idx, part in enumerate(parts):
            body = part.strip()
            if not body:
                continue
            score = len(query & set(TOKEN_RE.findall(body.lower())))
            if score > 0:
                chunks.append((score, f"{path}#{idx}", body))
    chunks.sort(key=lambda x: (-x[0], x[1]))
    selected: list[str] = []
    used = 0
    for _score, label, body in chunks:
        piece = f"--- {label} ---\n{body[:1200]}"
        if used + len(piece) > max_chars:
            continue
        selected.append(piece)
        used += len(piece)
        if len(selected) >= 3:
            break
    if not selected:
        return ""
    return "begin_admin_docs\n" + "\n".join(selected) + "\nend_admin_docs"
