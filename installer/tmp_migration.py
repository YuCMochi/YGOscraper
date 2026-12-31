
import json, os, sys, tempfile, pathlib
sys.path.insert(0, os.getcwd())
from fastapi.testclient import TestClient
import server
rec = pathlib.Path(tempfile.gettempdir(), "legacy.json")
if sys.argv[1] == "old":
    c = TestClient(server.app)
    c.put("/api/settings", json={"default_shipping_cost": 75, "min_purchase_limit": 0, "global_exclude_keywords": ["卡套"], "global_exclude_seller": []}).raise_for_status()
    n = c.post("/api/projects").json()["name"]
    cart = c.get(f"/api/projects/{n}/cart").json()
    cart["shopping_cart"] = [{"card_name_zh": "青眼白龍", "required_amount": 2, "passcode": "89631139", "cid": 4007, "target_card_numbers": [{"card_number": "SD25-JP001", "rarity_id": "1", "pack_name": "ストラク"}]}]
    c.post(f"/api/projects/{n}/cart", json=cart).raise_for_status()
    rec.write_text(json.dumps([n, c.get(f"/api/projects/{n}/cart").json(), c.get("/api/settings").json()]))
else:
    n, cart, settings = json.loads(rec.read_text())
    with TestClient(server.app) as c:
        assert c.get("/api/migration").json() == {"error": None}
        assert [p["id"] for p in c.get("/api/projects").json()] == [n]
        assert c.get(f"/api/projects/{n}/cart").json() == cart
        assert c.get("/api/settings").json() == settings
    assert (pathlib.Path("data") / n / "cart.json").exists()
    print("migration ok", n)
