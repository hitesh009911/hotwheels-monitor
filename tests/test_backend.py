import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import monitor
import web_dashboard


def test_alerts_allowed():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "alerts_config.json"
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 12, 0)) is True

        p.write_text(json.dumps({"enabled": False}))
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 12, 0)) is False

        p.write_text(json.dumps({"enabled": True, "schedule_enabled": True, "sleep_from": "23:00", "sleep_to": "07:00"}))
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 23, 30)) is False
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 6, 59)) is False
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 7, 0)) is True
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 14, 0)) is True

        p.write_text(json.dumps({"enabled": True, "schedule_enabled": True, "sleep_from": "01:00", "sleep_to": "05:00"}))
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 2, 0)) is False
        assert monitor.alerts_allowed(p, datetime(2026, 1, 1, 6, 0)) is True


def test_snapshot_roundtrip_with_commas():
    prods = {
        "a": {"name": "Hot Wheels Glow Set", "price": "₹2,999", "in_stock": True},
        "b": {"name": "Hot Wheels Quick Chat", "price": "₹167", "in_stock": False},
    }
    text = monitor.format_snapshot_section("Mysuru", prods)
    cars = web_dashboard.parse_snapshot(text.splitlines())
    assert len(cars) == 2
    by_name = {c["name"]: c for c in cars}
    assert by_name["Hot Wheels Glow Set"]["price"] == "₹2999"
    assert by_name["Hot Wheels Glow Set"]["status"] == "IN STOCK"
    assert by_name["Hot Wheels Quick Chat"]["price"] == "₹167"
    assert by_name["Hot Wheels Quick Chat"]["status"] == "OUT OF STOCK"


def test_api_key_guard():
    prev = os.environ.pop("API_KEY", None)
    try:
        assert web_dashboard.is_authorized({}) is True
        os.environ["API_KEY"] = "secret123"
        assert web_dashboard.is_authorized({}) is False
        assert web_dashboard.is_authorized({"X-API-Key": "wrong"}) is False
        assert web_dashboard.is_authorized({"X-API-Key": "secret123"}) is True
    finally:
        if prev is None:
            os.environ.pop("API_KEY", None)
        else:
            os.environ["API_KEY"] = prev


def test_load_config_from_env():
    prev = os.environ.get("CONFIG_YAML")
    os.environ["CONFIG_YAML"] = """
addresses:
  - name: "Mysuru"
    lat: 12.2958
    lon: 76.6394
alerts:
  telegram:
    enabled: false
"""
    try:
        cfg = monitor.load_config()
        assert cfg["addresses"][0]["name"] == "Mysuru"
        assert web_dashboard.load_cfg()["addresses"][0]["lat"] == 12.2958
    finally:
        if prev is None:
            os.environ.pop("CONFIG_YAML", None)
        else:
            os.environ["CONFIG_YAML"] = prev


if __name__ == "__main__":
    test_alerts_allowed()
    test_snapshot_roundtrip_with_commas()
    test_api_key_guard()
    test_load_config_from_env()
    print("All backend checks passed")
