"""Injector pipeline-repo commit behavior: idempotent reset, real defects, real failures."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from injector import cli


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-c", f"safe.directory={repo}", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )


def _make_repo(tmp_path: Path, *, with_identity: bool = True) -> Path:
    repo = tmp_path / "pipeline_repo"
    repo.mkdir()
    dbt = repo / "dbt" / "models" / "staging"
    dbt.mkdir(parents=True)
    (dbt / "stg_orders.sql").write_text(cli.GOOD_STG_SQL, encoding="utf-8")
    _git(repo, "init", "-q")
    if with_identity:
        _git(repo, "config", "user.email", "bot@example.invalid")
        _git(repo, "config", "user.name", "Test Bot")
    _git(repo, "add", "-A")
    if with_identity:
        _git(repo, "commit", "-q", "-m", "baseline")
    return repo


def test_reset_when_already_clean_does_not_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = _make_repo(tmp_path)
    head = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    monkeypatch.setattr(cli, "PIPELINE_REPO_DIR", str(repo))
    before = _git(repo, "rev-list", "--all", "--count").stdout.strip()

    assert cli._git_repo_commit("Restore baseline staging order projection") == head
    assert _git(repo, "rev-list", "--all", "--count").stdout.strip() == before


def test_inject_then_reset_commits_real_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = _make_repo(tmp_path)
    head = _git(repo, "rev-parse", "--short", "HEAD").stdout.strip()
    monkeypatch.setattr(cli, "PIPELINE_REPO_DIR", str(repo))
    target = repo / "dbt" / "models" / "staging" / "stg_orders.sql"

    target.write_text(cli.BAD_STG_SQL, encoding="utf-8")
    injected_sha = cli._git_repo_commit("Adjust staging order projection")
    assert injected_sha and injected_sha != head
    assert "nonexistent_column" in _git(repo, "show", "HEAD:dbt/models/staging/stg_orders.sql").stdout

    target.write_text(cli.GOOD_STG_SQL, encoding="utf-8")
    restored_sha = cli._git_repo_commit("Restore baseline staging order projection")
    assert restored_sha and restored_sha != injected_sha
    assert restored_sha != head  # a genuine restore commit, not a skipped one
    assert target.read_text(encoding="utf-8") == cli.GOOD_STG_SQL
    assert cli._git_repo_commit("Restore baseline staging order projection") == restored_sha


def test_failing_commit_raises_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    repo = _make_repo(tmp_path, with_identity=False)
    monkeypatch.setattr(cli, "PIPELINE_REPO_DIR", str(repo))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (repo / "dbt" / "models" / "staging" / "stg_orders.sql").write_text(cli.BAD_STG_SQL, encoding="utf-8")

    with pytest.raises(RuntimeError, match="pipeline repo commit failed"):
        cli._git_repo_commit("Adjust staging order projection")
