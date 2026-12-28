from pathlib import Path

from investigator.knowledge.bm25 import BM25, load_chunks, retrieve_for_snapshot


def test_bm25_loads_knowledge_and_filters_to_neighborhood():
    root = Path("demo/knowledge")
    chunks = load_chunks(root)
    assert len(chunks) >= 5
    hits = retrieve_for_snapshot(root, "transformation SQL missing column commit", ["dbt_runner", "stg_orders"], top_k=3)
    assert hits
    assert all("chunk_id" in h and h["score"] > 0 and "text" in h for h in hits)
    assert any("transformation" in h["path"].lower() or "defect" in h["path"].lower() for h in hits)


def test_bm25_ranking_and_reviewed_flag():
    chunks = load_chunks("demo/knowledge")
    bm = BM25(chunks)
    hits = bm.search("human reviewed incident contract rename source_api", top_k=5)
    assert hits
    assert any(h.reviewed for h, _ in hits)
    scores = [s for _, s in hits]
    assert scores == sorted(scores, reverse=True)
