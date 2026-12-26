"""Pydantic schemas for REST API, MCP server, and Genie Distance Sync."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]
OrderStatus = Literal[
    "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
]


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=6, max_length=200)
    name: str = Field(default="Twiggy User", min_length=1, max_length=80)
    city: str = Field(default="Bengaluru", max_length=60)
    address: str = Field(default="MG Road, Central", max_length=200)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = Field(default=None, gt=0, description="Budget in rupees")


class LoginRequest(BaseModel):
    email: str
    password: str


class EvalTokenRequest(BaseModel):
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = Field(default=None, gt=0, description="Budget in rupees")


class EvalTokenResponse(BaseModel):
    token: str
    user_id: str
    city: str
    diet: DietType
    allergens: list[str]
    budget: int | None = None
    warnings: list[str] = Field(default_factory=list)


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=60)
    diet: DietType | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, gt=0, description="Budget in rupees")


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    override_warnings: bool = False


class UpdateCartItemRequest(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PreviewOrderRequest(BaseModel):
    address: str | None = None


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    user_confirmed: bool = False
    second_confirmed: bool = False
    idempotency_key: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


# --- Genie Distance Sync models ---
class SyncCreateRequest(BaseModel):
    title: str = Field(default="Video Call Dinner", min_length=1, max_length=80)
    display_name: str = Field(default="Host", min_length=1, max_length=40)
    city: str | None = None
    address: str | None = None
    ttl_minutes: int = Field(default=180, ge=10, le=1440)


class SyncJoinRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=40)
    city: str = Field(min_length=2, max_length=60)
    address: str = Field(min_length=3, max_length=200)
    diet: DietType | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, gt=0)


class SyncAddDishRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=20)


class SyncPaymentStatusRequest(BaseModel):
    status: Literal["requested", "self_marked_paid"]


class SyncHostPlaceRequest(BaseModel):
    user_confirmed: bool = False
    second_confirmed: bool = False
