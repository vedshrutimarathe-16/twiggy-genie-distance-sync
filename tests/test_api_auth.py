"""Auth, /api/eval/token contract, 401/403 Origin checks, and strict user isolation."""

from __future__ import annotations


def test_health_seeded(client) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    data = res.json()
    assert data["restaurants"] == 120
    assert data["dishes"] == 3000


def test_eval_token_contract_and_isolation(client) -> None:
    r1 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut", "sesame"], "city": "Bengaluru", "budget": 500},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["token"].startswith("twg_")
    assert d1["diet"] == "veg"
    assert d1["allergens"] == ["peanut"]
    assert any("sesame" in w for w in d1["warnings"])

    r2 = client.post(
        "/api/eval/token",
        json={"diet": "jain", "allergens": [], "city": "Mumbai", "budget": 400},
    )
    assert r2.status_code == 200
    assert r2.json()["token"] != d1["token"]
    assert r2.json()["user_id"] != d1["user_id"]


def test_missing_and_invalid_token_return_401(client) -> None:
    assert client.get("/api/cart").status_code == 401
    assert client.get("/api/cart", headers={"Authorization": "Bearer fake"}).status_code == 401
    assert client.get("/api/restaurants").status_code == 401


def test_untrusted_origin_returns_403(client) -> None:
    res = client.post(
        "/api/eval/token",
        headers={"Origin": "https://evil.example.com"},
        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
    )
    assert res.status_code == 403


def test_signup_login_and_user_isolation(client) -> None:
    s1 = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "secretpassword", "city": "Bengaluru", "diet": "veg"},
    )
    assert s1.status_code == 200
    tok_a = s1.json()["token"]

    login = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "secretpassword"})
    assert login.status_code == 200

    bad = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "wrongpassword"})
    assert bad.status_code == 401

    s2 = client.post(
        "/api/auth/signup",
        json={"email": "bob@example.com", "password": "secretpassword", "city": "Bengaluru", "diet": "nonveg"},
    )
    tok_b = s2.json()["token"]

    # Alice adds D0001 (veg Mysore Masala Dosa at R001)
    add = client.post("/api/cart/items", headers={"Authorization": f"Bearer {tok_a}"}, json={"dish_id": "D0001", "quantity": 1})
    assert add.status_code == 200

    # Bob's cart must still be empty
    bob_cart = client.get("/api/cart", headers={"Authorization": f"Bearer {tok_b}"})
    assert bob_cart.status_code == 200
    assert bob_cart.json()["item_count"] == 0

    # Alice previews & places order; Bob cannot track or cancel Alice's order
    prev = client.post("/api/orders/preview", headers={"Authorization": f"Bearer {tok_a}"}).json()
    ord_res = client.post(
        "/api/orders",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"confirmation_id": prev["confirmation_id"], "user_confirmed": True},
    )
    assert ord_res.status_code == 200
    oid = ord_res.json()["order"]["id"]
    assert client.get(f"/api/orders/{oid}", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404
    assert client.post(f"/api/orders/{oid}/cancel", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404
