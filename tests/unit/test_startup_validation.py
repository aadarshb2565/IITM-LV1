from __future__ import annotations

import asyncio
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from investigator.config import Settings, load_settings
from investigator.engine.pipeline import InvestigatorEngine
from investigator.llm.client import LLMClient
from investigator.llm.provider import prompt_hash
from investigator.startup_validation import (
    ConfigValidationError,
    select_relevant_docs,
    validate_startup_config,
)

REPO = Path(__file__).resolve().parents[2]


def _settings(root: Path) -> Settings:
    return replace(
        load_settings(),
        config_dir=root / "config",
        prompts_dir=root / "prompts",
        topology_path=root / "config" / "topology.yaml",
        architecture_path=root / "config" / "architecture.md",
        admin_docs_dir=None,
        investigator_db=str(root / "data" / "incidents.db"),
    )


def _copy_config(tmp_path: Path) -> Path:
    root = tmp_path / "install"
    (root / "config").mkdir(parents=True)
    (root / "prompts").mkdir()
    for name in ("topology.yaml", "architecture.md"):
        shutil.copy(REPO / "demo" / "config" / name, root / "config" / name)
    for name in ("scoring.yaml", "domains.yaml", "llm.yaml"):
        shutil.copy(REPO / "config" / name, root / "config" / name)
    for p in (REPO / "prompts").glob("*.txt"):
        shutil.copy(p, root / "prompts" / p.name)
    return root


def test_product_blank_templates_validate_without_demo():
    result = validate_startup_config(_settings(REPO))
    assert result.topology["services"] == {}
    assert result.topology["datasets"] == {}
    assert result.topology["dependencies"] == []
    assert "Protected areas" in result.architecture.sections


def test_repo_config_and_architecture_validate():
    result = validate_startup_config(_settings(REPO))
    assert result.architecture.path.name == "architecture.md"
    assert set(result.architecture.sections) >= {
        "Services",
        "Datasets",
        "Connections",
        "Code and log locations",
        "Conventions",
        "Protected areas",
    }
    assert result.topology["code_repository"]["path"] in result.architecture.sections["Code and log locations"]
    engine = InvestigatorEngine(_settings(REPO))
    assert "Protected areas" in engine.architecture


def test_missing_architecture_file_fails_with_clear_error(tmp_path: Path):
    root = _copy_config(tmp_path)
    (root / "config" / "architecture.md").unlink()
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    assert "architecture.md" in str(exc.value)
    assert "cannot read" in str(exc.value)


def test_architecture_service_and_dataset_mismatch(tmp_path: Path):
    root = _copy_config(tmp_path)
    arch = root / "config" / "architecture.md"
    text = arch.read_text(encoding="utf-8")
    text = text.replace("- source_api: HTTP API", "- ghost_service: HTTP API")
    text = text.replace("- raw_orders: raw.orders", "- ghost_table: raw.orders")
    arch.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    joined = " ".join(exc.value.issues)
    assert "[Services]" in joined
    assert "source_api" in joined and "ghost_service" in joined
    assert "[Datasets]" in joined and "raw_orders" in joined and "ghost_table" in joined


def test_architecture_connection_mismatch(tmp_path: Path):
    root = _copy_config(tmp_path)
    arch = root / "config" / "architecture.md"
    text = arch.read_text(encoding="utf-8")
    text = text.replace("- source_api -> landing_zone:", "- source_api -> ghost_node:")
    arch.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    joined = " ".join(exc.value.issues)
    assert "[Connections]" in joined
    assert "source_api -> landing_zone" in joined
    assert "source_api -> ghost_node" in joined


def test_architecture_missing_required_section(tmp_path: Path):
    root = _copy_config(tmp_path)
    arch = root / "config" / "architecture.md"
    text = arch.read_text(encoding="utf-8")
    text = text.split("## Protected areas")[0]
    arch.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    assert "missing required section '## Protected areas'" in " ".join(exc.value.issues)


def test_config_cross_validation_errors(tmp_path: Path):
    root = _copy_config(tmp_path)
    scoring = root / "config" / "scoring.yaml"
    scoring.write_text(
        scoring.read_text(encoding="utf-8").replace(
            "metrics: [metric_anomaly,", "metrics: [undefined_weight,"
        ),
        encoding="utf-8",
    )
    domains = root / "config" / "domains.yaml"
    domains.write_text(
        domains.read_text(encoding="utf-8")
        + "  unknown_domain: [\"something\"]\n",
        encoding="utf-8",
    )
    topology = root / "config" / "topology.yaml"
    topology.write_text(
        topology.read_text(encoding="utf-8").replace(
            "- [source_api, landing_zone]", "- [source_api, missing_node]"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    joined = " ".join(exc.value.issues)
    assert "undefined weight 'undefined_weight'" in joined
    assert "unknown domain 'unknown_domain'" in joined
    assert "unknown node 'missing_node'" in joined


def test_missing_prompt_file_fails_startup(tmp_path: Path):
    root = _copy_config(tmp_path)
    (root / "prompts" / "refine_hypotheses_v1.txt").unlink()
    with pytest.raises(ConfigValidationError) as exc:
        validate_startup_config(_settings(root))
    assert "refine_hypotheses_v1.txt" in str(exc.value)


class _CaptureProvider:
    name = "capture"
    model = "capture-model"

    def __init__(self) -> None:
        self.systems: list[str] = []

    async def complete(self, *, system: str, user: str, max_tokens: int, temperature: float):
        self.systems.append(system)
        from investigator.llm.provider import LLMResponse

        if "You are summarizing" in system:
            return LLMResponse(text='{"summary": "ok"}', model=self.model, provider=self.name)
        if "Propose refinements" in system:
            return LLMResponse(text="{}", model=self.model, provider=self.name)
        return LLMResponse(text='{"hypotheses": []}', model=self.model, provider=self.name)


def test_architecture_and_admin_docs_in_system_prompts():
    provider = _CaptureProvider()
    arch = "## Services\n- alpha_service: example\n"
    docs = "begin_admin_docs\n--- notes.md#0 ---\nrunbook guidance\nend_admin_docs"
    client = LLMClient(
        provider,
        str(REPO / "prompts"),
        {"propose_hypotheses": "v1", "refine_hypotheses": "v1", "summarize_report": "v1"},
        max_tokens=100,
        temperature=0.0,
        architecture=arch,
        admin_docs=docs,
    )

    async def run() -> None:
        await client.propose(context="{}")
        await client.refine(context="{}")
        await client.summarize(context="{}")

    asyncio.run(run())
    assert len(provider.systems) == 3
    for system in provider.systems:
        assert "begin_admin_architecture" in system
        assert "- alpha_service: example" in system
        assert "runbook guidance" in system
    assert len({prompt_hash(s, "{}") for s in provider.systems}) == 3


def test_select_relevant_docs_filters_and_caps():
    docs_dir = Path("/tmp/opencode/step_a_docs_test")
    if docs_dir.exists():
        shutil.rmtree(docs_dir)
    docs_dir.mkdir(parents=True)
    (docs_dir / "a.md").write_text("# A\n## relevant\nGarbage collector pause on worker nodes.", encoding="utf-8")
    (docs_dir / "b.md").write_text("# B\n## unrelated\nKitchen menu planning.", encoding="utf-8")
    selected = select_relevant_docs(docs_dir, ["garbage collector pause"], max_chars=500)
    assert "Garbage collector pause" in selected
    assert "Kitchen menu" not in selected
    assert select_relevant_docs(None, ["garbage"]) == ""
