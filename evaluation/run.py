from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import yaml

from evaluation.baselines import run_baseline

INVESTIGATOR_URL = os.environ.get("INVESTIGATOR_URL", "http://investigator:8088")
INJECTOR_URL = os.environ.get("INJECTOR_URL", "http://injector:8092")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090")
AIRFLOW_URL = os.environ.get("AIRFLOW_URL", "http://airflow-webserver:8088")
API_AUTH_TOKEN = os.environ.get("API_AUTH_TOKEN", "")


def _auth_headers() -> dict[str, str]:
    """Auth headers for investigator API calls (empty when auth is disabled)."""
    h: dict[str, str] = {}
    if API_AUTH_TOKEN:
        h["Authorization"] = f"Bearer {API_AUTH_TOKEN}"
    return h


def load_scenarios(path: str) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as f:
        return (yaml.safe_load(f) or {}).get("scenarios", [])


def wait_for_health(url: str, timeout_s: int = 180) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if requests.get(url, timeout=5).ok:
                return
        except Exception:
            pass
        time.sleep(3)
    raise RuntimeError(f"Timeout waiting for {url}")


def inject(scenario: str) -> None:
    r = requests.post(f"{INJECTOR_URL}/inject", json={"scenario": scenario}, timeout=300)
    r.raise_for_status()


def reset() -> None:
    # Injector restores baseline and waits for its recovery DAG run to finish.
    r = requests.post(f"{INJECTOR_URL}/reset", timeout=240)
    r.raise_for_status()


def wait_for_baseline(timeout_s: int = 360) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            alerts = requests.get(f"{PROMETHEUS_URL}/api/v1/alerts", timeout=5).json()
            active = [a for a in (alerts.get("data") or {}).get("alerts", []) if a.get("state") in {"firing", "pending"}]
            failures = requests.get(f"{PROMETHEUS_URL}/api/v1/query",
                                    params={"query": "increase(airflow_task_failures_total[2m])"}, timeout=5).json()
            fail_rows = (failures.get("data") or {}).get("result") or []
            recent_failures = any(float(r["value"][1]) > 0 for r in fail_rows)
            fresh = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": "pipeline_mart_freshness_minutes"}, timeout=5).json()
            rows = (fresh.get("data") or {}).get("result") or []
            values = [float(r["value"][1]) for r in rows if r.get("metric", {}).get("table", "").startswith("marts.")]
            if not active and not recent_failures and values and max(values) < 60:
                return True
        except Exception:
            pass
        time.sleep(3)
    return False


def list_incidents() -> list[dict[str, Any]]:
    r = requests.get(f"{INVESTIGATOR_URL}/incidents", timeout=10, headers=_auth_headers())
    r.raise_for_status()
    return r.json().get("items", [])


def get_report(incident_id: str) -> dict[str, Any] | None:
    r = requests.get(f"{INVESTIGATOR_URL}/incidents/{incident_id}/report", timeout=10, headers=_auth_headers())
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


TERMINAL_STATUSES = {"DIAGNOSED", "INCONCLUSIVE", "FAILED"}


def wait_for_new_report(
    since_epoch: float,
    *,
    alert: str | None = None,
    timeout_s: int = 240,
    poll_s: float = 4.0,
) -> tuple[dict[str, Any] | None, float]:
    """Wait for a terminal report generated after injection without filtering on expected outcome."""
    t0 = time.time()
    deadline = t0 + timeout_s
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(since_epoch - 2))
    while True:
        matches = []
        for inc in list_incidents():
            report = get_report(inc.get("incident_id"))
            if not report or str(report.get("generated_at") or "") < cutoff:
                continue
            if alert and f"alert={alert}" not in str(report.get("symptom_summary") or ""):
                continue
            status = report.get("status")
            if status and status not in TERMINAL_STATUSES:
                continue
            matches.append(report)
        if matches:
            return max(matches, key=lambda x: x.get("generated_at") or ""), round(time.time() - t0, 2)
        if time.time() >= deadline:
            return None, round(time.time() - t0, 2)
        time.sleep(poll_s)


def score_report(
    report: dict[str, Any] | None,
    expected: dict[str, Any],
    *,
    status_override: str | None = None,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    if report is None:
        detail = f"timeout waiting for report after {timeout_s}s" if timeout_s is not None else "timeout waiting for report"
        return {
            "verdict_ok": False,
            "domain_ok": False,
            "component_ok": False,
            "correct_abstention": False,
            "confident_but_wrong": False,
            "status": "timeout",
            "outcome": "timeout",
            "error": detail,
        }
    status = status_override or report.get("status")
    verdict = report.get("verdict")
    domains = report.get("failure_domains") or []
    if isinstance(domains, str):
        domains = [domains]
    if isinstance(domains, list) and domains and isinstance(domains[0], dict):
        domains = [d.get("failure_domain") or d.get("value") for d in domains]
    top = None
    if "hypotheses" in report:
        for h in report.get("hypotheses") or []:
            if h.get("hypothesis_id") == report.get("top_hypothesis_id"):
                top = h
                break
    top_component = (top or {}).get("component") or (report.get("output") or {}).get("component")
    expected_domains = set(expected.get("domains") or [])
    domain_val = (report.get("output") or {}).get("failure_domain")
    top_domain = (top or {}).get("failure_domain")
    domain_set = set(domains) | ({domain_val} if domain_val else set()) | ({top_domain} if top_domain else set())
    domain_ok = bool(domain_set & expected_domains) if expected_domains else True
    component_ok = (top_component == expected.get("component")) if expected.get("component") else True
    inconclusive = status == "INCONCLUSIVE"
    expected_inconclusive = bool(expected.get("inconclusive"))
    verdict_ok = verdict == expected.get("verdict")
    confidence = float(report.get("confidence") or 0.0)

    error_text: str | None = None
    if status == "FAILED":
        outcome = "error"
        error_text = str(report.get("error") or report.get("summary") or "report status FAILED")
    else:
        mismatches: list[str] = []
        if not verdict_ok:
            mismatches.append(f"verdict expected={expected.get('verdict')} actual={verdict}")
        if expected_inconclusive and not inconclusive:
            mismatches.append(f"expected INCONCLUSIVE status, got {status}")
        if not domain_ok:
            mismatches.append(f"domain expected={sorted(expected_domains)} actual={sorted(d for d in domain_set if d)}")
        if not component_ok:
            mismatches.append(f"component expected={expected.get('component')} actual={top_component}")
        if mismatches:
            outcome = "wrong_prediction"
            error_text = "; ".join(mismatches)
        else:
            outcome = "ok"

    return {
        "incident_id": report.get("incident_id"),
        "verdict_expected": expected.get("verdict"),
        "verdict_actual": verdict,
        "verdict_ok": verdict_ok,
        "domain_ok": domain_ok,
        "component_ok": component_ok,
        "inconclusive_expected": expected_inconclusive,
        "inconclusive_actual": inconclusive,
        "correct_abstention": bool(inconclusive and expected_inconclusive),
        "false_alarm_rate_hit": bool(expected.get("verdict") == "REAL" and verdict == "FALSE_ALARM"),
        "confident_but_wrong": bool(not inconclusive and not verdict_ok and confidence >= 0.7),
        "confidence": confidence,
        "top_component": top_component,
        "status": status,
        "outcome": outcome,
        "error": error_text,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = max(1, len(rows))
    buckets: dict[str, dict[str, int]] = {}
    for r in rows:
        c = float(r.get("confidence") or 0.0)
        b = "0.0-0.4" if c < 0.4 else "0.4-0.6" if c < 0.6 else "0.6-0.8" if c < 0.8 else "0.8-1.0"
        d = buckets.setdefault(b, {"count": 0, "correct": 0})
        d["count"] += 1
        if r.get("verdict_ok"):
            d["correct"] += 1
    latencies = [r["latency_s"] for r in rows if r.get("latency_s") is not None]
    return {
        "n": len(rows),
        "verdict_accuracy": round(sum(1 for r in rows if r.get("verdict_ok")) / n, 4),
        "false_alarm_rate": round(sum(1 for r in rows if r.get("false_alarm_rate_hit")) / n, 4),
        "domain_accuracy": round(sum(1 for r in rows if r.get("domain_ok")) / n, 4),
        "component_accuracy": round(sum(1 for r in rows if r.get("component_ok")) / n, 4),
        "correct_abstentions": sum(1 for r in rows if r.get("correct_abstention")),
        "confident_but_wrong": sum(1 for r in rows if r.get("confident_but_wrong")),
        "wrong_predictions": sum(1 for r in rows if r.get("outcome") == "wrong_prediction"),
        "errors": sum(1 for r in rows if r.get("outcome") == "error"),
        "timeouts": sum(1 for r in rows if r.get("outcome") == "timeout"),
        "mean_latency_s": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "calibration_buckets": buckets,
    }


def render_markdown(summary: dict[str, Any], meta: dict[str, Any]) -> str:
    lines = [
        "# Evaluation Results (Real Run)",
        "",
        f"- Generated: `{meta['generated_at']}`",
        f"- Provider: `{meta['provider']}` / model `{meta['model']}` / temperature `{meta['temperature']}` / seed `{meta['seed']}`",
        f"- Prompt versions: `{meta['prompt_versions']}`",
        f"- Scoring config version: `{meta['scoring_version']}`",
        f"- Repeats per scenario: `{meta['repeats']}`, total runs: `{summary['total_runs']}`",
        f"- Split: tuning={meta['tuning_scenarios']}, held_out={meta['held_out_scenarios']}",
        "",
        "Confidence values are **uncalibrated evidence scores** computed by deterministic code (not by the LLM).",
        "",
        "| Method | Verdict acc | False-alarm rate | Domain acc | Component acc | Correct abstentions | Confident-but-wrong | Wrong | Errors | Timeouts | Mean latency (s) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for method in ["A_logs_prompt", "B_retrieval_prompt", "C_full_agent"]:
        m = summary["by_method"][method]
        lat = m.get("mean_latency_s")
        lines.append(
            f"| {method} | {m['verdict_accuracy']:.3f} | {m['false_alarm_rate']:.3f} | {m['domain_accuracy']:.3f} | "
            f"{m['component_accuracy']:.3f} | {m['correct_abstentions']} | {m['confident_but_wrong']} | "
            f"{m.get('wrong_predictions', 0)} | {m.get('errors', 0)} | {m.get('timeouts', 0)} | "
            f"{lat if lat is not None else 'n/a'} |"
        )
    lines += [
        "",
        "## Results by split",
        "",
        "| Split | Method | N | Verdict acc | Domain acc | Component acc | Correct abstentions | Confident-but-wrong | Wrong | Errors | Timeouts |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for split in ["tuning", "held_out"]:
        for method in ["A_logs_prompt", "B_retrieval_prompt", "C_full_agent"]:
            m = summary["by_split"][split][method]
            lines.append(
                f"| {split} | {method} | {m['n']} | {m['verdict_accuracy']:.3f} | {m['domain_accuracy']:.3f} | "
                f"{m['component_accuracy']:.3f} | {m['correct_abstentions']} | {m['confident_but_wrong']} | "
                f"{m.get('wrong_predictions', 0)} | {m.get('errors', 0)} | {m.get('timeouts', 0)} |"
            )
    lines += [
        "",
        "## Per-scenario (full agent C)",
        "",
        "| Scenario | Split | Expected verdict | Actual verdict | Status | Outcome | Conf | Verdict OK | Domain OK | Component OK | Detail |",
        "|---|---|---|---|---|---|---:|---|---|---|---|",
    ]
    for r in summary["per_scenario_C"]:
        lines.append(
            f"| {r['scenario']} | {r['split']} | {r['expected']} | {r['actual']} | {r['status']} | {r.get('outcome', '')} | "
            f"{r['confidence']:.3f} | {r['verdict_ok']} | {r['domain_ok']} | {r['component_ok']} | {r.get('error') or ''} |"
        )
    lines += ["", "## Failures and limitations", ""]
    if summary["failures"]:
        for f in summary["failures"]:
            detail = f.get("error") or ""
            lines.append(
                f"- `{f['scenario']}` ({f['method']}, `{f.get('outcome', 'error')}`): "
                f"expected {f['expected']}, got {f['actual']} (status={f['status']}, conf={f['confidence']})"
                + (f" — {detail}" if detail else "")
            )
    else:
        lines.append("- No scoring failures in this run.")
    lines += [
        "",
        "- Hidden/held-out scenarios were never used for tuning hypotheses, prompts, or weights.",
        "- With `LLM_PROVIDER=mock`, A and B use a labelled deterministic offline stub; C uses the config-driven mock proposer plus real typed checks and deterministic scoring.",
        "- GCP faults are local simulations (fake-gcs / toxiproxy).",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", default="config/evaluation.yaml", help="evaluation config file")
    p.add_argument("--repeats", type=int, default=int(os.environ.get("EVAL_REPEATS", "1")))
    p.add_argument("--scenarios-file", default=None)
    p.add_argument("--only", default="", help="comma-separated scenario names")
    args = p.parse_args()

    eval_cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8")) or {}
    scenarios_file = args.scenarios_file or os.environ.get("EVAL_SCENARIOS") or eval_cfg.get("scenarios_file", "evaluation/scenarios.yaml")
    baseline_wait = int(eval_cfg.get("baseline_wait_seconds", 25))
    report_timeout = int(eval_cfg.get("report_timeout_seconds", 240))

    wait_for_health(f"{INVESTIGATOR_URL}/health")
    wait_for_health(f"{INJECTOR_URL}/health")
    scenarios = load_scenarios(scenarios_file)
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        scenarios = [s for s in scenarios if s["name"] in wanted]

    out_dir = Path(os.environ.get("EVAL_RESULTS_DIR") or eval_cfg.get("results_dir", "reports/eval"))
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = yaml.safe_load(Path("config/scoring.yaml").read_text(encoding="utf-8"))
    meta = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": os.environ.get("LLM_PROVIDER", "mock"),
        "model": os.environ.get("LLM_MODEL", "mock-deterministic"),
        "temperature": float(os.environ.get("LLM_TEMPERATURE", "0")),
        "seed": os.environ.get("LLM_SEED") or "API has no seed parameter / not set",
        "prompt_versions": yaml.safe_load(Path("config/llm.yaml").read_text(encoding="utf-8")).get("prompt_versions", {}),
        "scoring_version": cfg.get("version"),
        "repeats": args.repeats,
        "tuning_scenarios": [s["name"] for s in scenarios if s.get("split", "tuning") == "tuning"],
        "held_out_scenarios": [s["name"] for s in scenarios if s.get("split") == "held_out"],
    }
    rows: dict[str, list[dict[str, Any]]] = {k: [] for k in ["A_logs_prompt", "B_retrieval_prompt", "C_full_agent"]}
    per_scenario_C: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    total_runs = 0

    for s in scenarios:
        name = s["name"]
        split = s.get("split", "tuning")
        for rep in range(args.repeats):
            total_runs += 1
            print(f"\n=== {name} (split={split}, repeat={rep+1}/{args.repeats}) ===", flush=True)
            try:
                reset()
                baseline_ok = wait_for_baseline()
                since = time.time()
                inject(s["inject"])
                # Wait for the alert to become visible to baseline collectors.
                time.sleep(baseline_wait)
                for baseline, key in [("A", "A_logs_prompt"), ("B", "B_retrieval_prompt")]:
                    t0 = time.time()
                    try:
                        bres = run_baseline(baseline)
                        # Baseline stores its answer under "output"; normalize to report shape.
                        b_report = {
                            "verdict": bres["output"]["verdict"],
                            "failure_domains": [bres["output"]["failure_domain"]],
                            "output": bres["output"],
                            "confidence": bres["confidence"],
                        }
                        sc = score_report(b_report, s["expected"])
                        sc["latency_s"] = round(time.time() - t0, 2)
                        sc["scenario"] = name
                        sc["split"] = split
                        sc["repeat"] = rep + 1
                        rows[key].append(sc)
                        if sc["outcome"] != "ok":
                            failures.append({
                                "scenario": name,
                                "method": key,
                                "expected": s["expected"].get("verdict"),
                                "actual": sc.get("verdict_actual"),
                                "status": sc.get("status"),
                                "outcome": sc.get("outcome"),
                                "confidence": sc.get("confidence"),
                                "error": sc.get("error"),
                            })
                    except Exception as e:
                        sc = {"scenario": name, "split": split, "repeat": rep + 1, "outcome": "error", "status": "error", "error": f"{type(e).__name__}: {e}", "verdict_ok": False}
                        rows[key].append(sc)
                        failures.append({"scenario": name, "method": key, "expected": s["expected"].get("verdict"), "actual": "ERROR", "status": "error", "outcome": "error", "confidence": 0.0, "error": f"{type(e).__name__}: {e}"})
                report, latency = wait_for_new_report(
                    since,
                    alert=s.get("expected_alert"),
                    timeout_s=report_timeout,
                )
                sc = score_report(report, s["expected"], timeout_s=report_timeout)
                sc.update({"scenario": name, "split": split, "repeat": rep + 1, "latency_s": latency, "baseline_ok": baseline_ok})
                rows["C_full_agent"].append(sc)
                per_scenario_C.append({
                    "scenario": name,
                    "split": split,
                    "expected": s["expected"].get("verdict"),
                    "actual": sc.get("verdict_actual"),
                    "status": sc.get("status", "error"),
                    "outcome": sc.get("outcome", "error"),
                    "confidence": float(sc.get("confidence") or 0.0),
                    "verdict_ok": sc.get("verdict_ok"),
                    "domain_ok": sc.get("domain_ok"),
                    "component_ok": sc.get("component_ok"),
                    "error": sc.get("error"),
                })
                if sc["outcome"] != "ok":
                    failures.append({
                        "scenario": name,
                        "method": "C_full_agent",
                        "expected": s["expected"].get("verdict"),
                        "actual": sc.get("verdict_actual"),
                        "status": sc.get("status"),
                        "outcome": sc.get("outcome"),
                        "confidence": sc.get("confidence"),
                        "error": sc.get("error"),
                    })
                (out_dir / f"{name}_r{rep+1}.json").write_text(json.dumps({
                    "scenario": s, "split": split, "repeat": rep + 1, "baseline_ok": baseline_ok,
                    "agent_report": report, "scores": {k: rows[k][-1] for k in rows},
                }, indent=2, default=str), encoding="utf-8")
                print(json.dumps({k: rows[k][-1] for k in rows}, indent=2))
            except Exception as e:
                print(f"ERROR in {name}: {e}")
                err_row = {"scenario": name, "split": split, "repeat": rep + 1, "outcome": "error", "status": "error", "error": f"{type(e).__name__}: {e}", "verdict_ok": False, "domain_ok": False, "component_ok": False}
                rows["C_full_agent"].append(err_row)
                per_scenario_C.append({"scenario": name, "split": split, "expected": s["expected"].get("verdict"), "actual": "ERROR", "status": "error", "outcome": "error", "confidence": 0.0, "verdict_ok": False, "domain_ok": False, "component_ok": False, "error": f"{type(e).__name__}: {e}"})
                failures.append({"scenario": name, "method": "harness", "expected": s["expected"].get("verdict"), "actual": str(e), "status": "error", "outcome": "error", "confidence": 0.0, "error": f"{type(e).__name__}: {e}"})
            finally:
                try:
                    reset()
                except Exception:
                    pass

    summary = {
        "total_runs": total_runs,
        "by_method": {k: aggregate(v) for k, v in rows.items()},
        "by_split": {
            split: {k: aggregate([r for r in v if r.get("split") == split]) for k, v in rows.items()}
            for split in ["tuning", "held_out"]
        },
        "per_scenario_C": per_scenario_C,
        "failures": failures,
        "meta": meta,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    (out_dir / "RESULTS.md").write_text(render_markdown(summary, meta), encoding="utf-8")
    print("\n=== SUMMARY ===")
    print(json.dumps(summary["by_method"], indent=2))


if __name__ == "__main__":
    main()
