"""Integration tests for api.main FastAPI app via TestClient."""

import os
import shutil

import pytest
import yaml
from fastapi.testclient import TestClient

from api.main import STRATEGIES_DIR, app

client = TestClient(app)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_1H = os.path.join(REPO_ROOT, "data", "raw", "BTC_USDT_USDT_1h.parquet")


@pytest.fixture
def temp_strategy():
    """Create a throwaway strategy dir under strategies/ and clean it up.

    Avoids mutating tracked strategy configs when exercising PUT.
    """
    name = "_api_test_strategy"
    sdir = os.path.join(STRATEGIES_DIR, name)
    os.makedirs(sdir, exist_ok=True)
    cfg = {
        "name": name,
        "description": "temp",
        "pairs": ["BTC/USDT:USDT"],
        "timeframe": "1h",
        "params": {"band_mult": 2.0},
    }
    with open(os.path.join(sdir, "config.yaml"), "w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False)
    try:
        yield name
    finally:
        shutil.rmtree(sdir, ignore_errors=True)


def test_list_strategies_includes_vwap_reclaim():
    r = client.get("/strategies")
    assert r.status_code == 200
    data = r.json()
    names = [s["name"] for s in data]
    assert "vwap_reclaim" in names
    s = next(s for s in data if s["name"] == "vwap_reclaim")
    assert "description" in s and "timeframe" in s and "pairs" in s
    assert s["timeframe"] == "15m"


def test_get_strategy_config():
    r = client.get("/strategies/vwap_reclaim/config")
    assert r.status_code == 200
    cfg = r.json()
    assert cfg["name"] == "vwap_reclaim"
    assert "params" in cfg


def test_get_strategy_config_missing_404():
    r = client.get("/strategies/does_not_exist/config")
    assert r.status_code == 404


def test_put_strategy_config_round_trip(temp_strategy):
    name = temp_strategy
    original = client.get(f"/strategies/{name}/config").json()
    modified = dict(original)
    modified["description"] = "TEST EDIT"
    pr = client.put(f"/strategies/{name}/config", json={"config": modified})
    assert pr.status_code == 200
    again = client.get(f"/strategies/{name}/config").json()
    assert again["description"] == "TEST EDIT"
    assert again["params"] == original["params"]


def test_put_strategy_config_missing_404():
    r = client.put(
        "/strategies/does_not_exist/config", json={"config": {"name": "x"}}
    )
    assert r.status_code == 404


def test_data_status():
    r = client.get("/data/status")
    assert r.status_code == 200
    data = r.json()
    tfs = {d["timeframe"] for d in data}
    assert {"15m", "1h", "4h"}.issubset(tfs)
    for d in data:
        assert "exists" in d
        if d["exists"]:
            assert d["rows"] is not None
            assert d["first_timestamp"] is not None
            assert d["last_timestamp"] is not None


def test_reports_list_and_detail():
    r = client.get("/reports/vwap_reclaim")
    assert r.status_code == 200
    timestamps = r.json()
    assert isinstance(timestamps, list)
    if timestamps:
        ts = timestamps[0]
        d = client.get(f"/reports/vwap_reclaim/{ts}")
        assert d.status_code == 200
        body = d.json()
        assert "summary" in body and "trades" in body and "equity" in body
        assert "metrics" in body["summary"]
        assert isinstance(body["trades"], list)
        assert isinstance(body["equity"], list)


def test_charts_vwap_on_real_data_or_skip():
    if not os.path.exists(REAL_1H):
        pytest.skip("real 1h data file not present")
    r = client.get("/charts/vwap", params={"timeframe": "1h", "start": "2025-01-01", "end": "2025-01-07"})
    assert r.status_code == 200
    body = r.json()
    assert "time" in body and "vwap" in body
    assert len(body["time"]) == len(body["vwap"])
    assert len(body["time"]) > 0


def test_presets_crud_endpoints():
    preset = {
        "name": "endpoint_test",
        "strategy": "vwap_reclaim",
        "timeframe": "1h",
        "date_range": {"days": 30},
        "params": {"band_mult": 2.0},
    }
    # create
    c = client.post("/presets", json=preset)
    assert c.status_code == 200
    # list
    lst = client.get("/presets")
    assert lst.status_code == 200
    assert any(p["name"] == "endpoint_test" for p in lst.json())
    # get one
    g = client.get("/presets/endpoint_test")
    assert g.status_code == 200
    assert g.json()["strategy"] == "vwap_reclaim"
    # delete
    d = client.delete("/presets/endpoint_test")
    assert d.status_code == 200
    assert client.get("/presets/endpoint_test").status_code == 404


def test_post_backtest_returns_job_id():
    body = {"strategy": "vwap_reclaim", "mode": "backtest", "quick_test": True, "days": 5}
    r = client.post("/backtests", json=body)
    assert r.status_code == 200
    jid = r.json()["job_id"]
    assert jid
    # get job state
    g = client.get(f"/backtests/{jid}")
    assert g.status_code == 200
    assert g.json()["status"] in ("queued", "running", "done", "error")


def test_get_backtest_unknown_404():
    r = client.get("/backtests/nope-not-real")
    assert r.status_code == 404


def test_live_status_is_paper_mode():
    # Phase 5 replaced the stub: /live/status now returns the real (paper) state.
    r = client.get("/live/status")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "paper"
    assert body["running"] is False
