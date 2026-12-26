"""Tests for Genie Distance Sync bonus feature (multi-city party, ETA alignment, split ledger, edge cases)."""

from __future__ import annotations


def _tok(client, diet="veg", allergens=None, city="Bengaluru", budget=None) -> str:
    return client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    ).json()["token"]


def _first_safe_dish(client, token: str, city: str) -> str:
    h = {"Authorization": f"Bearer {token}"}
    rests = client.get(f"/api/restaurants?city={city}&only_open=true", headers=h).json()["restaurants"]
    for r in rests:
        dishes = client.get(f"/api/restaurants/{r['id']}/menu", headers=h).json()["dishes"]
        if dishes:
            return dishes[0]["id"]
    raise AssertionError(f"No safe dish found in {city}")


def test_distance_sync_multi_city_eta_alignment_and_ledger(client) -> None:
    host_tok = _tok(client, diet="veg", city="Bengaluru")
    friend_tok = _tok(client, diet="jain", allergens=["peanut"], city="Mumbai")
    hh = {"Authorization": f"Bearer {host_tok}"}
    fh = {"Authorization": f"Bearer {friend_tok}"}

    # Host creates session with HTML-injection title/nickname -> sanitized
    created = client.post(
        "/api/sync/sessions",
        headers=hh,
        json={"title": "<script>alert(1)</script>Party", "display_name": "<b>Host</b>"},
    ).json()
    code = created["invite_code"]
    assert "<script>" not in created["title"]
    assert "<b>" not in created["participants"][0]["display_name"]

    # Guessed / invalid link -> 404
    assert client.get("/api/sync/sessions/nonexistent-code-xyz", headers=fh).status_code == 404

    # Friend joins from Mumbai
    joined = client.post(
        f"/api/sync/sessions/{code}/join",
        headers=fh,
        json={"display_name": "Riya", "city": "Mumbai", "address": "Bandra West"},
    )
    assert joined.status_code == 200

    # Host adds Bengaluru dish, friend adds Mumbai dish
    d_blr = _first_safe_dish(client, host_tok, "Bengaluru")
    d_mum = _first_safe_dish(client, friend_tok, "Mumbai")
    assert client.post(f"/api/sync/sessions/{code}/items", headers=hh, json={"dish_id": d_blr, "quantity": 1}).status_code == 200
    assert client.post(f"/api/sync/sessions/{code}/items", headers=fh, json={"dish_id": d_mum, "quantity": 1}).status_code == 200

    # Friend cannot add Bengaluru dish to Mumbai leg -> CITY_MISMATCH (400)
    assert client.post(f"/api/sync/sessions/{code}/items", headers=fh, json={"dish_id": d_blr, "quantity": 1}).status_code == 400

    # Check ETA alignment + split ledger (5% GST + ₹30 fee per leg)
    snap = client.get(f"/api/sync/sessions/{code}", headers=hh).json()
    assert snap["eta_target_minutes_estimate"] > 0
    assert len(snap["ledger"]) == 2
    for leg in snap["ledger"]:
        assert leg["delivery_fee_paise"] == 3000
        assert leg["total_paise"] == leg["subtotal_paise"] + leg["gst_5pct_paise"] + leg["delivery_fee_paise"]
        assert leg["upi_link"].startswith("upi://pay?")

    # ETA-aligned restaurant suggestions endpoint works
    sug = client.get(f"/api/sync/sessions/{code}/eta-suggestions", headers=hh)
    assert sug.status_code == 200
    assert len(sug.json()["suggestions"]) == 2

    # Payment label cannot be "verified"
    assert client.post(f"/api/sync/sessions/{code}/payment", headers=fh, json={"status": "verified"}).status_code == 422
    assert client.post(f"/api/sync/sessions/{code}/payment", headers=fh, json={"status": "self_marked_paid"}).status_code == 200

    # Host cannot place before all approve
    assert client.post(f"/api/sync/sessions/{code}/place", headers=hh, json={"user_confirmed": True}).status_code == 409

    # Both approve -> edit clears approvals!
    client.post(f"/api/sync/sessions/{code}/approve", headers=hh)
    client.post(f"/api/sync/sessions/{code}/approve", headers=fh)
    # Friend edits cart -> approvals reset
    client.post(f"/api/sync/sessions/{code}/items", headers=fh, json={"dish_id": d_mum, "quantity": 1})
    assert client.get(f"/api/sync/sessions/{code}", headers=hh).json()["all_approved"] is False

    # Re-approve -> host previews & places
    client.post(f"/api/sync/sessions/{code}/approve", headers=hh)
    client.post(f"/api/sync/sessions/{code}/approve", headers=fh)
    assert client.post(f"/api/sync/sessions/{code}/preview", headers=fh).status_code == 403  # host only
    assert client.post(f"/api/sync/sessions/{code}/preview", headers=hh).status_code == 200

    placed = client.post(
        f"/api/sync/sessions/{code}/place",
        headers=hh,
        json={"user_confirmed": True, "second_confirmed": True},
    )
    assert placed.status_code == 200
    assert placed.json()["status"] == "PLACED"
    assert all(p["order_id"] is not None for p in placed.json()["participants"])
