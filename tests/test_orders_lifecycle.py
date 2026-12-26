"""Cart rules, confirmation binding, >₹2,000 double confirm, idempotent retry, lifecycle, and cancel rules."""

from __future__ import annotations


def _token(client, diet="nonveg", allergens=None, city="Bengaluru", budget=None) -> str:
    res = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    return res.json()["token"]


def test_single_restaurant_cart_and_diet_block(client) -> None:
    veg_tok = _token(client, diet="veg")
    headers = {"Authorization": f"Bearer {veg_tok}"}

    # D0001 is veg at R001 -> OK
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001"}).status_code == 200

    # D0002 is nonveg at R001 -> blocked
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002"}).status_code == 400

    # Adding from another open restaurant (R002 -> D0026..D0050) -> 409 single-restaurant rule
    r2_veg = client.get("/api/restaurants/R002/menu", headers=headers).json()["dishes"][0]["id"]
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": r2_veg}).status_code == 409


def test_confirmation_binding_invalidation_and_idempotent_retry(client) -> None:
    tok = _token(client, diet="veg")
    headers = {"Authorization": f"Bearer {tok}"}

    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    prev = client.post("/api/orders/preview", headers=headers).json()
    cid = prev["confirmation_id"]

    # Must not place without explicit user_confirmed=True
    assert client.post("/api/orders", headers=headers, json={"confirmation_id": cid, "user_confirmed": False}).status_code == 400

    # Mutating cart invalidates previous confirmation
    client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 2})
    assert client.post("/api/orders", headers=headers, json={"confirmation_id": cid, "user_confirmed": True}).status_code == 404

    # Fresh preview -> place -> idempotent replay returns same order
    prev2 = client.post("/api/orders/preview", headers=headers).json()
    first = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": prev2["confirmation_id"], "user_confirmed": True, "idempotency_key": "idem-1"},
    )
    assert first.status_code == 200
    assert first.json()["idempotent_replay"] is False
    replay = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": prev2["confirmation_id"], "user_confirmed": True, "idempotency_key": "idem-1"},
    )
    assert replay.status_code == 200
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["order"]["id"] == first.json()["order"]["id"]


def test_double_confirmation_above_2000_and_lifecycle_cancel(client) -> None:
    tok = _token(client, diet="veg")
    headers = {"Authorization": f"Bearer {tok}"}

    # 8 x ₹343 = ₹2,744 > ₹2,000
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 8})
    prev = client.post("/api/orders/preview", headers=headers).json()
    assert prev["requires_double_confirm"] is True

    # Missing second confirmation -> 409
    assert (
        client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_id": prev["confirmation_id"], "user_confirmed": True, "second_confirmed": False},
        ).status_code
        == 409
    )

    # With second confirmation -> PLACED
    placed = client.post(
        "/api/orders",
        headers=headers,
        json={"confirmation_id": prev["confirmation_id"], "user_confirmed": True, "second_confirmed": True},
    )
    assert placed.status_code == 200
    oid = placed.json()["order"]["id"]

    # Advance PLACED -> ACCEPTED -> PREPARING; cancel blocked in PREPARING
    assert client.post(f"/api/orders/{oid}/advance?status=ACCEPTED", headers=headers).status_code == 200
    assert client.post(f"/api/orders/{oid}/advance?status=PREPARING", headers=headers).status_code == 200
    assert client.post(f"/api/orders/{oid}/cancel", headers=headers).status_code == 409
    assert client.post(f"/api/orders/{oid}/advance?status=OUT_FOR_DELIVERY", headers=headers).status_code == 200
    assert client.post(f"/api/orders/{oid}/advance?status=DELIVERED", headers=headers).status_code == 200

    # New order cancelled in PLACED -> OK
    client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 1})
    p2 = client.post("/api/orders/preview", headers=headers).json()
    o2 = client.post("/api/orders", headers=headers, json={"confirmation_id": p2["confirmation_id"], "user_confirmed": True}).json()["order"]["id"]
    assert client.post(f"/api/orders/{o2}/cancel", headers=headers).json()["status"] == "CANCELLED"
