"""FastAPI application entrypoint wiring REST API, SSE Agent, Distance Sync, /mcp, and Web UI."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import BaseRoute
from starlette.types import Receive, Scope, Send

from app.agent import GenieAgent
from app.clock import Clock
from app.config import Settings
from app.dataset import seed_database
from app.db import Database
from app.distance_sync import DistanceSyncService
from app.llm import OpenRouterProvider
from app.mcp_server import create_mcp_app
from app.models import (
    AddToCartRequest,
    ChatRequest,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    PlaceOrderRequest,
    PreviewOrderRequest,
    ProfileUpdateRequest,
    SignupRequest,
    SyncAddDishRequest,
    SyncCreateRequest,
    SyncHostPlaceRequest,
    SyncJoinRequest,
    SyncPaymentStatusRequest,
    UpdateCartItemRequest,
)
from app.security import extract_bearer_token, is_origin_allowed
from app.service import ServiceError, TwiggyService

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    auto_seed: bool = True,
) -> FastAPI:
    cfg = settings or Settings()
    db = Database(cfg.database_path)
    service = TwiggyService(db=db, settings=cfg, clock=clock)
    openrouter = OpenRouterProvider(cfg)
    agent = GenieAgent(service=service, openrouter=openrouter)
    sync_service = DistanceSyncService(core=service)
    mcp_server, mcp_asgi = create_mcp_app(service=service, settings=cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if auto_seed:
            seed_database(db, cfg)
        async with mcp_server.session_manager.run():
            yield

    app = FastAPI(
        title="Twiggy Genie",
        version="1.0.0",
        description="Original Twiggy Genie + Genie Distance Sync API, MCP server, and Genie Agent.",
        lifespan=lifespan,
    )

    # Expose internals for tests and inspection.
    app.state.settings = cfg
    app.state.db = db
    app.state.service = service
    app.state.sync_service = sync_service
    app.state.agent = agent
    app.state.mcp_server = mcp_server

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Mcp-Session-Id", "Last-Event-ID"],
    )

    @app.middleware("http")
    async def origin_guard_middleware(request: Request, call_next: Any) -> Any:
        # /mcp handles its own Origin check + 403; enforce same policy on /api/*.
        if request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if not is_origin_allowed(origin, cfg.allowed_origins):
                return JSONResponse(
                    {"error": "FORBIDDEN_ORIGIN", "message": f"Origin {origin!r} is not allowed."},
                    status_code=403,
                )
        return await call_next(request)

    @app.exception_handler(ServiceError)
    async def service_error_handler(_request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            {"error": exc.code, "message": exc.message},
            status_code=exc.status_code,
        )

    def current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        token = extract_bearer_token(authorization)
        return service.authenticate_token(token)

    # ------------------------------------------------------------------
    # Health & Static UI
    # ------------------------------------------------------------------
    @app.get("/health")
    def health() -> dict[str, Any]:
        with db.connection() as conn:
            restaurants = int(conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0])
            dishes = int(conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0])
            orders = int(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0])
        return {
            "status": "ok",
            "restaurants": restaurants,
            "dishes": dishes,
            "orders": orders,
            "llm_provider": cfg.llm_provider,
            "openrouter_configured": openrouter.configured,
            "bonus_feature": "Genie Distance Sync",
        }

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    # Serve /mcp and /mcp/ directly as raw ASGI with NO 307 redirect.
    class _McpRoute(BaseRoute):
        def matches(self, scope: Scope) -> tuple[Any, dict[str, Any]]:
            from starlette.routing import Match

            if scope["type"] == "http" and scope.get("path") in ("/mcp", "/mcp/"):
                return Match.FULL, {}
            return Match.NONE, {}

        async def handle(self, scope: Scope, receive: Receive, send: Send) -> None:
            await mcp_asgi(scope, receive, send)

    app.router.routes.insert(0, _McpRoute())

    # ------------------------------------------------------------------
    # Auth & Profile
    # ------------------------------------------------------------------
    @app.post("/api/auth/signup")
    def signup(body: SignupRequest) -> dict[str, Any]:
        return service.signup(
            email=body.email,
            password=body.password,
            name=body.name,
            city=body.city,
            address=body.address,
            diet=body.diet,
            allergens=body.allergens,
            budget=body.budget,
        )

    @app.post("/api/auth/login")
    def login(body: LoginRequest) -> dict[str, Any]:
        return service.login(email=body.email, password=body.password)

    @app.post("/api/eval/token", response_model=EvalTokenResponse)
    def eval_token(body: EvalTokenRequest) -> dict[str, Any]:
        return service.create_eval_token(
            diet=body.diet,
            allergens=body.allergens,
            city=body.city,
            budget=body.budget,
        )

    @app.get("/api/profile")
    def get_profile(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"user": user}

    @app.patch("/api/profile")
    def update_profile(
        body: ProfileUpdateRequest, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return service.update_profile(
            user_id=user["id"],
            name=body.name,
            address=body.address,
            city=body.city,
            diet=body.diet,
            allergens=body.allergens,
            budget=body.budget,
        )

    # ------------------------------------------------------------------
    # Discovery & Menus
    # ------------------------------------------------------------------
    @app.get("/api/restaurants")
    def list_restaurants(
        user: dict[str, Any] = Depends(current_user),
        query: str | None = None,
        city: str | None = None,
        cuisine: str | None = None,
        min_rating: float | None = None,
        max_price_band: int | None = None,
        max_eta_minutes: int | None = None,
        only_open: bool = False,
        diet: str | None = None,
        exclude_allergens: list[str] | None = Query(default=None),
        max_dish_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        limit: int = 15,
    ) -> dict[str, Any]:
        return service.search_restaurants(
            user=user,
            query=query,
            city=city,
            cuisine=cuisine,
            min_rating=min_rating,
            max_price_band=max_price_band,
            max_eta_minutes=max_eta_minutes,
            only_open=only_open,
            diet=diet,
            exclude_allergens=exclude_allergens,
            max_dish_price=max_dish_price,
            min_spice=min_spice,
            max_spice=max_spice,
            limit=limit,
        )

    @app.get("/api/restaurants/{restaurant_id}/menu")
    def get_menu(
        restaurant_id: str,
        user: dict[str, Any] = Depends(current_user),
        include_unsafe: bool = False,
        diet: str | None = None,
        exclude_allergens: list[str] | None = Query(default=None),
        max_price: int | None = None,
        min_spice: int | None = None,
        max_spice: int | None = None,
        query: str | None = None,
    ) -> dict[str, Any]:
        return service.get_menu(
            user=user,
            restaurant_id=restaurant_id,
            include_unsafe=include_unsafe,
            diet=diet,
            exclude_allergens=exclude_allergens,
            max_price=max_price,
            min_spice=min_spice,
            max_spice=max_spice,
            query=query,
        )

    # ------------------------------------------------------------------
    # Cart & Orders
    # ------------------------------------------------------------------
    @app.get("/api/cart")
    def get_cart(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return service.view_cart(user)

    @app.post("/api/cart/items")
    def add_cart_item(
        body: AddToCartRequest, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return service.add_to_cart(user=user, dish_id=body.dish_id, quantity=body.quantity)

    @app.patch("/api/cart/items/{dish_id}")
    def patch_cart_item(
        dish_id: str,
        body: UpdateCartItemRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return service.update_cart_item(user=user, dish_id=dish_id, quantity=body.quantity)

    @app.delete("/api/cart")
    def delete_cart(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return service.clear_cart(user)

    @app.post("/api/orders/preview")
    def preview_order(
        body: PreviewOrderRequest | None = None,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return service.preview_order(user=user, address=body.address if body else None)

    @app.post("/api/orders")
    def place_order(
        body: PlaceOrderRequest, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return service.place_order(
            user=user,
            confirmation_id=body.confirmation_id,
            user_confirmed=body.user_confirmed,
            second_confirmed=body.second_confirmed,
            idempotency_key=body.idempotency_key,
        )

    @app.get("/api/orders")
    def list_orders(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return {"orders": service.list_orders(user)}

    @app.get("/api/orders/{order_id}")
    def track_order(order_id: str, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return service.track_order(user, order_id)

    @app.post("/api/orders/{order_id}/advance")
    def advance_order(
        order_id: str,
        status: str = Query(...),
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return service.advance_order(user, order_id, status)

    @app.post("/api/orders/{order_id}/cancel")
    def cancel_order(order_id: str, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return service.cancel_order(user, order_id)

    # ------------------------------------------------------------------
    # Genie Streaming Agent (SSE)
    # ------------------------------------------------------------------
    @app.post("/api/agent/chat")
    async def agent_chat_stream(
        body: ChatRequest, user: dict[str, Any] = Depends(current_user)
    ) -> StreamingResponse:
        use_llm = cfg.llm_provider == "openrouter" and openrouter.configured

        async def event_stream() -> AsyncIterator[str]:
            async for event in agent.stream_turn(
                user=user, message=body.message, use_llm_phrasing=use_llm
            ):
                yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------
    # Bonus Feature: Genie Distance Sync
    # ------------------------------------------------------------------
    @app.post("/api/sync/sessions")
    def sync_create(
        body: SyncCreateRequest, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return sync_service.create_session(
            host_user=user,
            title=body.title,
            display_name=body.display_name,
            city=body.city,
            address=body.address,
            ttl_minutes=body.ttl_minutes,
        )

    @app.get("/api/sync/sessions/{invite_code}")
    def sync_get(
        invite_code: str, _user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return sync_service.get_session(invite_code)

    @app.post("/api/sync/sessions/{invite_code}/join")
    def sync_join(
        invite_code: str,
        body: SyncJoinRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return sync_service.join_session(
            user=user,
            invite_code=invite_code,
            display_name=body.display_name,
            city=body.city,
            address=body.address,
            diet=body.diet,
            allergens=body.allergens,
            budget=body.budget,
        )

    @app.post("/api/sync/sessions/{invite_code}/items")
    def sync_add_item(
        invite_code: str,
        body: SyncAddDishRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return sync_service.add_dish_for_participant(
            user=user,
            invite_code=invite_code,
            dish_id=body.dish_id,
            quantity=body.quantity,
        )

    @app.post("/api/sync/sessions/{invite_code}/approve")
    def sync_approve(
        invite_code: str, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return sync_service.approve_participant(user=user, invite_code=invite_code)

    @app.post("/api/sync/sessions/{invite_code}/payment")
    def sync_payment(
        invite_code: str,
        body: SyncPaymentStatusRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return sync_service.mark_payment(user=user, invite_code=invite_code, status=body.status)

    @app.post("/api/sync/sessions/{invite_code}/leave")
    def sync_leave(
        invite_code: str, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return sync_service.leave_session(user=user, invite_code=invite_code)

    @app.get("/api/sync/sessions/{invite_code}/eta-suggestions")
    def sync_eta_suggestions(
        invite_code: str,
        target_eta: int | None = Query(default=None, ge=10, le=120),
        _user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return sync_service.suggest_aligned_restaurants(
            invite_code=invite_code, target_eta=target_eta
        )

    @app.post("/api/sync/sessions/{invite_code}/preview")
    def sync_preview(
        invite_code: str, user: dict[str, Any] = Depends(current_user)
    ) -> dict[str, Any]:
        return sync_service.host_preview(host_user=user, invite_code=invite_code)

    @app.post("/api/sync/sessions/{invite_code}/place")
    def sync_place(
        invite_code: str,
        body: SyncHostPlaceRequest,
        user: dict[str, Any] = Depends(current_user),
    ) -> dict[str, Any]:
        return sync_service.host_place_orders(
            host_user=user,
            invite_code=invite_code,
            user_confirmed=body.user_confirmed,
            second_confirmed=body.second_confirmed,
        )

    return app


app = create_app()
