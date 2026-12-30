import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import monitor
import stores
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


def test_parse_coordinates():
    r = web_dashboard.parse_coordinates("12.28858, 76.64815")
    assert r["lat"] == 12.28858 and r["lon"] == 76.64815 and r["warning"] == ""

    r2 = web_dashboard.parse_coordinates("12.28858 76.64815")
    assert r2["lat"] == 12.28858 and r2["lon"] == 76.64815

    r3 = web_dashboard.parse_coordinates("https://www.google.com/maps/place/Mysuru/@12.2958104,76.6393805,17z")
    assert r3["lat"] == 12.29581 and r3["lon"] == 76.639381 and r3["warning"] == ""

    r4 = web_dashboard.parse_coordinates("https://maps.google.com/?q=12.28858,76.64815")
    assert r4["lat"] == 12.28858 and r4["lon"] == 76.64815

    # Swapped lon, lat triggers non-blocking India warning
    swapped = web_dashboard.parse_coordinates("76.64815, 12.28858")
    assert swapped["warning"] != ""

    for bad in ("", "0, 0", "95, 76", "https://maps.app.goo.gl/abc123", "Chamundipuram Mysuru"):
        try:
            web_dashboard.parse_coordinates(bad)
            raise AssertionError(f"should have rejected: {bad!r}")
        except ValueError:
            pass


def test_address_crud_and_snapshot_state():
    orig_addr = web_dashboard.ADDRESSES_FILE
    orig_snap = web_dashboard.SNAPSHOTS_JSON
    orig_store_snaps = web_dashboard.STORE_SNAPSHOTS_FILE
    orig_legacy = web_dashboard.SNAPSHOT_FILE
    orig_links = web_dashboard.LINKS_FILE
    orig_log = web_dashboard.LOG_FILE
    orig_cfg = web_dashboard.CONFIG_FILE
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        web_dashboard.ADDRESSES_FILE = d / "addresses.json"
        web_dashboard.SNAPSHOTS_JSON = d / "snapshots.json"
        web_dashboard.STORE_SNAPSHOTS_FILE = d / "store_snapshots.json"
        web_dashboard.SNAPSHOT_FILE = d / "stock_snapshot.txt"
        web_dashboard.LINKS_FILE = d / "links.json"
        web_dashboard.LOG_FILE = d / "monitor.log"
        web_dashboard.CONFIG_FILE = d / "config.yaml"
        try:
            a1, w1 = web_dashboard.add_address("Home", "12.28858, 76.64815")
            a2, _ = web_dashboard.add_address("Home", "12.29581, 76.63938")
            assert a1["id"] == "home" and w1 == ""
            assert a2["id"] == "home-2"

            web_dashboard.save_snapshot_entry(a1["id"], {
                "location": a1["name"],
                "updated_at": "2026-12-30 16:00:00",
                "store_state": "OPEN",
                "cars": [{
                    "platform": "blinkit",
                    "id": "123",
                    "name": "Hot Wheels Porsche",
                    "price": "₹179",
                    "status": "IN STOCK",
                    "url": "https://blinkit.com/prn/x/prid/123",
                }],
            })
            state = web_dashboard.parse_state()
            assert len(state["addresses"]) == 2
            assert len(state["cars"]) == 1
            assert state["cars"][0]["platform"] == "blinkit"
            assert state["cars"][0]["url"] == "https://blinkit.com/prn/x/prid/123"

            assert web_dashboard.delete_address(a1["id"]) is True
            assert web_dashboard.delete_address(a1["id"]) is False
            state2 = web_dashboard.parse_state()
            assert len(state2["addresses"]) == 1
            assert len(state2["cars"]) == 0
        finally:
            web_dashboard.ADDRESSES_FILE = orig_addr
            web_dashboard.SNAPSHOTS_JSON = orig_snap
            web_dashboard.STORE_SNAPSHOTS_FILE = orig_store_snaps
            web_dashboard.SNAPSHOT_FILE = orig_legacy
            web_dashboard.LINKS_FILE = orig_links
            web_dashboard.LOG_FILE = orig_log
            web_dashboard.CONFIG_FILE = orig_cfg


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


def test_store_normalizers():
    shopify_store = {"id": "funcorp", "name": "FunCorp", "category": "collector", "base_url": "https://funcorp.in"}
    s1 = stores.normalize_shopify_item(shopify_store, {
        "id": 42,
        "title": "Hot Wheels Porsche 911",
        "vendor": "Hot Wheels",
        "price": "179.00",
        "available": True,
        "url": "/products/hw-porsche?_pos=1&_psq=hot",
    })
    assert s1 and s1["status"] == "IN STOCK" and s1["price"] == "₹179"
    assert s1["url"] == "https://funcorp.in/products/hw-porsche"
    assert s1["platform"] == "funcorp" and s1["location"] == "Pan-India"

    s2 = stores.normalize_shopify_item(shopify_store, {
        "id": 43,
        "title": "Lego Star Wars Set",
        "vendor": "Lego",
        "price": "999.00",
        "available": True,
    })
    assert s2 is None

    mb_store = {"id": "mini-bees", "name": "Mini Bees & Wheels", "category": "collector", "base_url": "https://minibeesandwheels.com"}
    m1 = stores.normalize_minibees_item(mb_store, {
        "id": 295,
        "name": "HotWheels Enzo Ferrari",
        "brand_name": "Hot Wheels",
        "slug": "hotwheels-enzo-ferrari",
        "price": "1699.00",
        "stock": 5,
    })
    assert m1 and m1["status"] == "IN STOCK" and m1["price"] == "₹1699"
    assert m1["url"] == "https://minibeesandwheels.com/product.php?slug=hotwheels-enzo-ferrari"

    m2 = stores.normalize_minibees_item(mb_store, {
        "id": 296,
        "name": "HotWheels Skyline",
        "brand_name": "Hot Wheels",
        "slug": "hw-skyline",
        "price": "1499.00",
        "stock": 0,
    })
    assert m2 and m2["status"] == "OUT OF STOCK"

    bb_store = {"id": "bigbasket-bbnow", "name": "BigBasket (bbnow)", "category": "quick_commerce", "base_url": "https://bbnow.bigbasket.com"}
    b1 = stores.normalize_bbnow_item(bb_store, {
        "id": "40380198",
        "desc": "Drop Tops 1:64 2019 Audi R8 Spyder",
        "brand": {"name": "Hot Wheels"},
        "pricing": {"discount": {"mrp": "179", "prim_price": {"sp": "179"}}},
        "availability": {"avail_status": "001", "button": "Add", "not_for_sale": False},
        "absolute_url": "/pd/40380198/hw-r8/",
    })
    assert b1 and b1["status"] == "IN STOCK" and b1["price"] == "₹179"
    assert b1["name"].startswith("Hot Wheels ")
    assert b1["url"] == "https://bbnow.bigbasket.com/pd/40380198/hw-r8/"

    kad_store = {"id": "karzanddolls", "name": "KarzandDolls", "category": "collector", "base_url": "https://www.karzanddolls.com"}
    k1 = stores.normalize_karzanddolls_item(kad_store, {
        "id": 11841,
        "pro_name": "HOT WHEELS MAINLINE 2026 Q CASE 72 PCS BOX",
        "slug": "hot-wheels-mainline-2026-q-case-72-pcs-box",
        "pid": "E5N41nnLMq",
        "dis_price": 12888,
        "in_stock": 1,
    })
    assert k1 and k1["status"] == "IN STOCK" and k1["price"] == "₹12888"
    assert k1["url"] == "https://www.karzanddolls.com/details/hot-wheels-mainline-2026-q-case-72-pcs-box?pid=E5N41nnLMq"

    fc_store = {"id": "firstcry", "name": "FirstCry", "category": "retail", "base_url": "https://www.firstcry.com"}
    fc_items = stores.parse_firstcry_html(fc_store, '<div class="list_block lft " data-outstock="false"><div class="li_inner_block" aria-label="Hot Wheels Ferrari"><a href="//www.firstcry.com/hot-wheels/hw/24961454/product-detail"></a><span class="r1 B14_42"><a aria-label="Sale price RS 775.03">775.03</a></span></div></div>')
    assert len(fc_items) == 1 and fc_items[0]["status"] == "IN STOCK" and fc_items[0]["price"] == "₹775"

    tti_store = {"id": "top-toys-india", "name": "Top Toys India", "category": "collector", "base_url": "https://www.toptoysindia.com"}
    tti_items = stores.parse_toptoys_html(tti_store, '<div class="product listing-single-product"><a href="/hw-raptor/pid-123"><div class="mobile-product-name">Hot Wheels Ford Raptor</div><span class="amount">1,399</span><div class="add-to-cart">Add</div></a></div>')
    assert len(tti_items) == 1 and tti_items[0]["status"] == "IN STOCK" and tti_items[0]["price"] == "₹1399"

    ham_store = {"id": "hamleys", "name": "Hamleys", "category": "retail", "base_url": "https://hamleys.in"}
    ham_html = '<script type="application/ld+json">[{"@type":"CollectionPage","mainEntity":{"itemListElement":[{"item":{"@type":"Product","name":"Hot Wheels\nCity Hauler","url":"https://hamleys.in/p/1","image":"https://cdn.fynd.com/1.webp","offers":{"price":"2811","availability":"https://schema.org/InStock"}}}]}}]</script>'
    ham_items = stores.parse_hamleys_ldjson(ham_store, ham_html)
    assert len(ham_items) == 1 and ham_items[0]["status"] == "IN STOCK" and ham_items[0]["price"] == "₹2811"
    assert ham_items[0]["image"] == "https://cdn.fynd.com/1.webp"


def test_cors_defaults_and_legacy_delete():
    prev = os.environ.pop("ALLOWED_ORIGINS", None)
    try:
        assert web_dashboard.allowed_origin("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
        assert web_dashboard.allowed_origin("http://localhost:5173") == "http://localhost:5173"
        assert web_dashboard.allowed_origin("https://evil.example") == ""
    finally:
        if prev is not None:
            os.environ["ALLOWED_ORIGINS"] = prev

    orig_snap_txt = web_dashboard.SNAPSHOT_FILE
    orig_addr = web_dashboard.ADDRESSES_FILE
    orig_snaps = web_dashboard.SNAPSHOTS_JSON
    orig_store_snaps = web_dashboard.STORE_SNAPSHOTS_FILE
    orig_mon_snap = monitor.SNAPSHOT_FILE
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        web_dashboard.SNAPSHOT_FILE = d / "stock_snapshot.txt"
        monitor.SNAPSHOT_FILE = d / "stock_snapshot.txt"
        web_dashboard.ADDRESSES_FILE = d / "addresses.json"
        web_dashboard.SNAPSHOTS_JSON = d / "snapshots.json"
        web_dashboard.STORE_SNAPSHOTS_FILE = d / "store_snapshots.json"
        try:
            monitor.save_snapshot("Home", {"a": {"name": "HW Car A", "price": "₹179", "in_stock": True}})
            monitor.save_snapshot("Office", {"b": {"name": "HW Car B", "price": "₹199", "in_stock": True}})
            home, _ = web_dashboard.add_address("Home", "12.28858, 76.64815")
            assert web_dashboard.delete_address(home["id"]) is True
            remaining = web_dashboard.SNAPSHOT_FILE.read_text(encoding="utf-8")
            assert "HW Car A" not in remaining and "HW Car B" in remaining
        finally:
            web_dashboard.SNAPSHOT_FILE = orig_snap_txt
            monitor.SNAPSHOT_FILE = orig_mon_snap
            web_dashboard.ADDRESSES_FILE = orig_addr
            web_dashboard.SNAPSHOTS_JSON = orig_snaps
            web_dashboard.STORE_SNAPSHOTS_FILE = orig_store_snaps


def test_save_ingested_snapshot():
    orig_snaps = web_dashboard.SNAPSHOTS_JSON
    orig_links = web_dashboard.LINKS_FILE
    orig_log = web_dashboard.LOG_FILE
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        web_dashboard.SNAPSHOTS_JSON = d / "snapshots.json"
        web_dashboard.LINKS_FILE = d / "links.json"
        web_dashboard.LOG_FILE = d / "monitor.log"
        try:
            res = web_dashboard.save_ingested_snapshot({
                "location": "Mysuru",
                "cars": [{"name": "HW Porsche", "price": "₹179", "status": "IN STOCK", "url": "https://blinkit.com/prn/x/prid/1"}],
                "links": {"HW Porsche": "https://blinkit.com/prn/x/prid/1"},
            })
            assert res == {"location": "Mysuru", "listed": 1, "in_stock": 1}
            stored = json.loads(web_dashboard.SNAPSHOTS_JSON.read_text(encoding="utf-8"))
            assert stored["mysuru"]["cars"][0]["platform"] == "blinkit"
        finally:
            web_dashboard.SNAPSHOTS_JSON = orig_snaps
            web_dashboard.LINKS_FILE = orig_links
            web_dashboard.LOG_FILE = orig_log


if __name__ == "__main__":
    test_alerts_allowed()
    test_snapshot_roundtrip_with_commas()
    test_parse_coordinates()
    test_address_crud_and_snapshot_state()
    test_api_key_guard()
    test_load_config_from_env()
    test_store_normalizers()
    test_cors_defaults_and_legacy_delete()
    test_save_ingested_snapshot()
    print("All backend checks passed")
