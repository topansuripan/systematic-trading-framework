"""TestClient integration tests for the /live routes.

Default mode is paper and NOT auto-started. Switching to real WITHOUT the typed
confirmation (and without the env gate + keys) is rejected. Kill flattens+stops.
No network; the paper runner uses InternalPaperBroker fed by the latest parquet.
"""

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_live_status_default_paper_not_running():
    r = client.get("/live/status")
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "paper"
    assert body["running"] is False
    assert "position" in body
    assert "equity" in body
    assert "realized_pnl_today" in body
    assert "caps" in body
    assert body["caps"]["max_concurrent"] == 1


def test_live_mode_switch_to_real_without_confirmation_rejected():
    r = client.post("/live/mode", json={"mode": "real"})
    assert r.status_code in (400, 403)
    # mode must stay paper
    assert client.get("/live/status").json()["mode"] == "paper"


def test_live_mode_switch_to_real_with_wrong_confirmation_rejected():
    r = client.post("/live/mode", json={"mode": "real", "confirm": "yes please"})
    assert r.status_code in (400, 403)
    assert client.get("/live/status").json()["mode"] == "paper"


def test_live_mode_real_rejected_even_with_correct_phrase_when_env_off():
    # Correct phrase but env LIVE_ALLOW_REAL is off (default) → still rejected.
    r = client.post("/live/mode", json={"mode": "real", "confirm": "ENABLE REAL TRADING"})
    assert r.status_code in (400, 403)
    assert client.get("/live/status").json()["mode"] == "paper"


def test_live_mode_paper_accepted():
    r = client.post("/live/mode", json={"mode": "paper"})
    assert r.status_code == 200
    assert client.get("/live/status").json()["mode"] == "paper"


def test_live_start_then_stop_paper():
    s = client.post("/live/start")
    assert s.status_code == 200
    assert client.get("/live/status").json()["running"] is True
    st = client.post("/live/stop")
    assert st.status_code == 200
    assert client.get("/live/status").json()["running"] is False


def test_live_positions_and_trades_endpoints():
    p = client.get("/live/positions")
    assert p.status_code == 200
    assert isinstance(p.json(), list)
    t = client.get("/live/trades")
    assert t.status_code == 200
    assert isinstance(t.json(), list)


def test_live_put_risk_caps():
    r = client.put("/live/risk-caps", json={
        "per_trade_risk_pct": 0.02,
        "max_position_notional": 2500.0,
        "daily_loss_limit_pct": 0.05,
    })
    assert r.status_code == 200
    caps = client.get("/live/status").json()["caps"]
    assert caps["per_trade_risk_pct"] == 0.02
    assert caps["max_position_notional"] == 2500.0
    assert caps["daily_loss_limit_pct"] == 0.05
    # max_concurrent untouched
    assert caps["max_concurrent"] == 1


def test_live_kill_flattens_and_stops():
    client.post("/live/start")
    r = client.post("/live/kill")
    assert r.status_code == 200
    status = client.get("/live/status").json()
    assert status["running"] is False
    assert status["position"] == 0.0
