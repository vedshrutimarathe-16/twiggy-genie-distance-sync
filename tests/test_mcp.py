"""Streamable HTTP /mcp tests: no 307, 401/403, CORS preflight, 8 tools, R001/D0001 smoke."""

from __future__ import annotations

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _mcp_rpc(client, path: str, token: str, method: str, params: dict | None = None, req_id: int = 1):
    return client.post(
        path,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
        follow_redirects=False,
    )


def test_mcp_auth_origin_cors_and_no_redirect(client) -> None:
    # Missing token -> 401 (no 307 on either /mcp or /mcp/)
    for path in ("/mcp", "/mcp/"):
        r = client.post(path, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, follow_redirects=False)
        assert r.status_code == 401

    # Untrusted Origin -> 403
    bad_orig = client.post("/mcp", headers={"Origin": "https://attacker.example"}, follow_redirects=False)
    assert bad_orig.status_code == 403

    # Valid CORS preflight
    opt = client.options(
        "/mcp",
        headers={
            "Origin": "http://localhost:8000",
            "Access-Control-Request-Method": "POST",
        },
        follow_redirects=False,
    )
    assert opt.status_code in (200, 204)
    assert opt.headers.get("access-control-allow-origin") == "http://localhost:8000"


def test_mcp_8_tools_no_user_id_and_r001_d0001_smoke(client) -> None:
    tok = client.post(
        "/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru"}
    ).json()["token"]

    # List tools
    lst = _mcp_rpc(client, "/mcp", tok, "tools/list")
    assert lst.status_code == 200
    tools = lst.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == EXPECTED_TOOLS
    for t in tools:
        props = t.get("inputSchema", {}).get("properties", {})
        assert "user_id" not in props

    # Smoke: get_menu R001
    gm = _mcp_rpc(client, "/mcp/", tok, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": "R001"}}, req_id=2)
    assert gm.status_code == 200
    assert "D0001" in str(gm.json())

    # Smoke: add_to_cart D0001
    atc = _mcp_rpc(client, "/mcp", tok, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "quantity": 1}}, req_id=3)
    assert atc.status_code == 200
    assert "Mysore Masala Dosa" in str(atc.json())
