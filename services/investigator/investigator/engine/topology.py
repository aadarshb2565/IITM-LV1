from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class TopologyGraph:
    services: dict[str, dict[str, Any]] = field(default_factory=dict)
    datasets: dict[str, dict[str, Any]] = field(default_factory=dict)
    edges_out: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    edges_in: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    raw_cfg: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "TopologyGraph":
        g = cls()
        g.raw_cfg = dict(cfg)
        g.services = dict(cfg.get("services") or {})
        g.datasets = dict(cfg.get("datasets") or {})
        for edge in cfg.get("dependencies") or []:
            if not isinstance(edge, (list, tuple)) or len(edge) != 2:
                continue
            src, dst = str(edge[0]), str(edge[1])
            g.edges_out[src].append(dst)
            g.edges_in[dst].append(src)
        return g

    def node_exists(self, name: str) -> bool:
        return name in self.services or name in self.datasets

    def node_meta(self, name: str) -> dict[str, Any]:
        if name in self.services:
            return {"kind": "service", **self.services[name]}
        if name in self.datasets:
            return {"kind": "dataset", **self.datasets[name]}
        return {"kind": "unknown"}

    def upstream(self, name: str, max_depth: int = 4) -> list[str]:
        return self._walk(name, self.edges_in, max_depth)

    def downstream(self, name: str, max_depth: int = 4) -> list[str]:
        return self._walk(name, self.edges_out, max_depth)

    def neighborhood(self, seeds: list[str], max_depth: int = 3) -> list[str]:
        seen: set[str] = set()
        q: deque[tuple[str, int]] = deque()
        for s in seeds:
            if self.node_exists(s):
                seen.add(s)
                q.append((s, 0))
        while q:
            node, depth = q.popleft()
            if depth >= max_depth:
                continue
            for nxt in self.edges_in.get(node, []) + self.edges_out.get(node, []):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append((nxt, depth + 1))
        return sorted(seen)

    def blast_radius(self, name: str, max_depth: int = 4) -> dict[str, Any]:
        downstream = self.downstream(name, max_depth=max_depth)
        impacted_services = [n for n in downstream if n in self.services]
        impacted_datasets = [n for n in downstream if n in self.datasets]
        # crude impact heuristic: serving/api nodes or many datasets downstream
        impact = "none"
        if any("serving" in n or self.services.get(n, {}).get("kind") == "http_api" and "source" not in n for n in impacted_services):
            impact = "high"
        elif len(impacted_datasets) >= 2 or impacted_services:
            impact = "medium"
        elif impacted_datasets:
            impact = "low"
        return {
            "seed": name,
            "downstream": downstream,
            "impacted_services": impacted_services,
            "impacted_datasets": impacted_datasets,
            "impact": impact,
        }

    def _walk(self, name: str, edges: dict[str, list[str]], max_depth: int) -> list[str]:
        seen: set[str] = set()
        q: deque[tuple[str, int]] = deque([(name, 0)])
        while q:
            node, depth = q.popleft()
            if depth >= max_depth:
                continue
            for nxt in edges.get(node, []):
                if nxt not in seen and nxt != name:
                    seen.add(nxt)
                    q.append((nxt, depth + 1))
        return sorted(seen)

    def nodes(self) -> list[str]:
        return sorted(set(self.services) | set(self.datasets))

    def signals(self) -> dict[str, dict[str, list[str]]]:
        return {node: dict(meta.get("signals") or {}) for node, meta in self.services.items()}

    def log_service(self, node: str) -> str | None:
        for sig in (self.services.get(node, {}).get("signals") or {}).get("logs", []) or []:
            text = str(sig)
            if "service=" in text:
                return text.split("service=", 1)[1].split(",", 1)[0].strip().strip('"')
        return None

    def setting(self, section: str, key: str, default: Any = None) -> Any:
        return (self.raw_cfg.get(section) or {}).get(key, default)

    def candidate_components_for_symptom(self, symptom_text: str) -> list[str]:
        # Generic matching: token overlap against node names and metadata.
        # Returns all nodes if nothing matches, so the system can still investigate.
        tokens = {t.lower() for t in _tokenize(symptom_text) if len(t) >= 3}
        if not tokens:
            return self.nodes()
        scored: list[tuple[int, str]] = []
        for name in self.nodes():
            meta = self.node_meta(name)
            hay = " ".join([name, str(meta.get("kind", "")), str(meta.get("table", "")), str(meta.get("owner", ""))]).lower()
            score = sum(1 for t in tokens if t in hay)
            if score:
                scored.append((score, name))
        scored.sort(reverse=True)
        return [name for _, name in scored[:8]] or self.nodes()[:8]


def _tokenize(text: str) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    for ch in text.lower():
        if ch.isalnum() or ch in "._-":
            cur.append(ch)
        else:
            if cur:
                out.append("".join(cur))
                cur = []
    if cur:
        out.append("".join(cur))
    return out
