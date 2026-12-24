from investigator.engine.topology import TopologyGraph


def test_neighborhood_and_blast_radius():
    cfg = {
        "services": {"source_api": {"kind": "http_api"}, "serving_api": {"kind": "http_api"}},
        "datasets": {"raw_orders": {"kind": "table", "table": "raw.orders"}, "mart_orders_daily": {"kind": "table", "table": "marts.mart_orders_daily"}},
        "dependencies": [["source_api", "raw_orders"], ["raw_orders", "mart_orders_daily"], ["mart_orders_daily", "serving_api"]],
    }
    g = TopologyGraph.from_config(cfg)
    assert "raw_orders" in g.neighborhood(["source_api"], max_depth=2)
    br = g.blast_radius("source_api")
    assert "serving_api" in br["downstream"]
    assert br["impact"] in {"medium", "high"}
