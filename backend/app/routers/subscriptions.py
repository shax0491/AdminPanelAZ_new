"""Подписки AZ Client: управление (админ) и публичная выдача по токену."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.auth import require_admin, tg_mini_token_allowed
from app.config import get_settings
from app.database import get_db
from app.models import Subscription, User
from app.services import subscriptions as service
from app.services.action_log import log_action
from app.services.feature_guards import get_feature_service
from app.services.ip_restriction import ip_restriction_service
from app.services.profile_delivery import node_relays, relay_addresses, relay_key
from app.services.qr_generator import generate_qr_png

router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])
settings_router = APIRouter(prefix="/settings/subscriptions", tags=["subscriptions"])
public_router = APIRouter(prefix="/sub", tags=["subscriptions"], include_in_schema=False)


AddressOrder = Literal["domain", "ip", "relay"]
AddressMode = Literal["both", "direct", "relay"]
NodeIds = Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=200)]


class SubscriptionItemIn(BaseModel):
    config_id: int
    kind: str = Field(max_length=40)


class SubscriptionAuto(BaseModel):
    client_name: str = Field(min_length=1, max_length=32)
    kinds: list[str] = Field(min_length=1, max_length=len(service.ALL_KINDS))

    @field_validator("kinds")
    @classmethod
    def _known_kinds(cls, value: list[str]) -> list[str]:
        if not service.ALL_KINDS.issuperset(value):
            raise ValueError("Неизвестный вид профиля")
        return value


class NodeAddresses(BaseModel):
    mode: AddressMode | Literal[""] = ""
    without: list[Annotated[str, Field(max_length=255)]] = Field(default=[], max_length=50)


class SubscriptionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    enabled: bool | None = None
    expires_at: datetime | None = None
    items: list[SubscriptionItemIn] | None = Field(default=None, max_length=200)
    auto: SubscriptionAuto | None = None
    excluded_nodes: NodeIds | None = None
    node_order: NodeIds | None = None
    address_order: AddressOrder | Literal[""] | None = None
    address_mode: AddressMode | None = None
    node_addresses: dict[Annotated[int, Field(ge=1)], NodeAddresses] | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        value = " ".join((value or "").split())
        if not value:
            raise ValueError("Укажите название")
        return value

    @field_validator("expires_at")
    @classmethod
    def _naive_utc(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value and value.tzinfo else value


class SubscriptionCreate(SubscriptionPatch):
    name: str = Field(min_length=1, max_length=80)


class SubscriptionSettingsPatch(BaseModel):
    base_url: str | None = Field(default=None, max_length=255)
    update_hours: int | None = Field(default=None, ge=1, le=service.MAX_UPDATE_HOURS)
    address_order: AddressOrder | None = None


def _audit(db: Session, request: Request, admin: User, action: str, details: str) -> None:
    if get_settings().audit_log_enabled:
        log_action(
            db,
            action=action,
            user_id=admin.id,
            username=admin.username,
            remote_addr=ip_restriction_service.get_client_ip(request),
            details=details,
        )


def _values(payload: SubscriptionPatch) -> dict:
    values = payload.model_dump(exclude_unset=True)
    # null осмыслен у срока («бессрочно») и автоподбора («выключен»), остальные поля при null не меняются
    return {key: value for key, value in values.items() if value is not None or key in ("expires_at", "auto")}


@settings_router.get("")
def read_settings(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return service.settings_payload(db)


@settings_router.put("")
def write_settings(
    payload: SubscriptionSettingsPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    result = service.save_settings(db, **payload.model_dump())
    details = f"update_hours={result['update_hours']} address_order={result['address_order']}"
    _audit(db, request, admin, "subscription_settings", details)
    return result


@settings_router.post("/check")
def check_settings(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return service.check_route(db)


@router.get("")
@tg_mini_token_allowed
def list_subscriptions(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return [service.subscription_payload(db, sub) for sub in db.query(Subscription).order_by(Subscription.id).all()]


@router.get("/candidates")
@tg_mini_token_allowed
def list_candidates(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return service.candidates(db)


@router.get("/nodes")
@tg_mini_token_allowed
def list_node_entries(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return service.node_entries(db)


@router.post("", status_code=201)
@tg_mini_token_allowed
def create_subscription(
    payload: SubscriptionCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sub = service.save_subscription(db, None, _values(payload))
    _audit(db, request, admin, "subscription_create", f"id={sub.id} name={sub.name}")
    return service.subscription_payload(db, sub)


@router.patch("/{subscription_id}")
@tg_mini_token_allowed
def update_subscription(
    subscription_id: int,
    payload: SubscriptionPatch,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sub = service.save_subscription(db, service.get_subscription(db, subscription_id), _values(payload))
    _audit(db, request, admin, "subscription_update", f"id={sub.id} name={sub.name}")
    return service.subscription_payload(db, sub)


@router.delete("/{subscription_id}", status_code=204)
@tg_mini_token_allowed
def delete_subscription(
    subscription_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sub = service.get_subscription(db, subscription_id)
    name = sub.name
    db.delete(sub)
    db.commit()
    _audit(db, request, admin, "subscription_delete", f"id={subscription_id} name={name}")


@router.post("/{subscription_id}/rotate")
@tg_mini_token_allowed
def rotate_subscription(
    subscription_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    sub = service.rotate_token(db, service.get_subscription(db, subscription_id))
    _audit(db, request, admin, "subscription_rotate", f"id={sub.id} name={sub.name}")
    return service.subscription_payload(db, sub)


@router.get("/{subscription_id}/qr")
@tg_mini_token_allowed
def subscription_qr(subscription_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    url = service.subscription_url(db, service.get_subscription(db, subscription_id))
    if not url:
        raise HTTPException(status_code=409, detail="Ссылку нечем показать: задайте адрес в настройках или перевыпустите её")
    return Response(generate_qr_png(url), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/{subscription_id}/preview")
@tg_mini_token_allowed
def preview_subscription(subscription_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Что получит приложение прямо сейчас, без ключей."""
    manifest = service.build_manifest(db, service.get_subscription(db, subscription_id))
    relays, known = relay_addresses(db), node_relays(db, 0)
    return {
        "profiles": [
            {key: p[key] for key in ("id", "name", "country", "route")}
            | {
                "addresses": [
                    item | ({"relay": relay_key(item["address"], known)[1]} if item["kind"] == "relay" else {})
                    for item in service.profile_addresses(p, relays)
                ]
            }
            for p in manifest["profiles"]
        ],
        "unavailable": len(manifest["unavailable"]),
    }


@public_router.get(f"/{service.PING_PATH}")
def subscription_ping():
    if not get_feature_service().is_enabled(service.MODULE):
        raise HTTPException(status_code=404, detail="Not found")
    return {"service": service.FORMAT, "version": service.FORMAT_VERSION}


@public_router.get("/{token}")
def read_subscription(token: str, request: Request, db: Session = Depends(get_db)):
    if not get_feature_service().is_enabled(service.MODULE):
        raise HTTPException(status_code=404, detail="Not found")
    service.subscription_rate_limit_service.consume(ip_restriction_service.get_client_ip(request))
    sub = service.find_by_token(db, token)
    service.touch(db, sub, request.headers.get("user-agent", ""))
    manifest = service.build_manifest(db, sub)
    body = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode()
    etag = f'"{hashlib.sha256(body).hexdigest()[:32]}"'
    userinfo = f"upload=0; download={service.used_bytes(db, sub)}; total=0"
    if sub.expires_at:
        userinfo += f"; expire={int(sub.expires_at.replace(tzinfo=timezone.utc).timestamp())}"
    headers = {
        "ETag": etag,
        "Cache-Control": "private, no-cache",
        "Profile-Title": "base64:" + base64.b64encode(sub.name.encode()).decode(),
        "Profile-Update-Interval": str(manifest["update_interval_hours"]),
        "Subscription-Userinfo": userinfo,
        "X-Robots-Tag": "noindex, nofollow, noarchive",
    }
    if service.etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(body, media_type="application/json", headers=headers)
