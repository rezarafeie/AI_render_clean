"""The purchase page (Settings → credits → buy): packages, payment methods, the payer's details from the profile, checkout and history.

The browser sends only a package id and a method: the price comes from the server's package table, the name/email/mobile from the account.
A payment is accepted only in credits.settle_order (server-to-server payments-get, status verified|paid and the exact amount)."""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app import credits

log = logging.getLogger(__name__)
router = APIRouter(prefix="/studio/billing", tags=["billing"])
PUBLIC_URL = "https://editor.rafiei.co"
_sweeper: asyncio.Task | None = None


def _user(request: Request) -> str:
    return str(request.state.user.id)


def ensure_sweeper() -> None:
    """Every 10 minutes settle the recent pending orders (for payments whose browser return and webhook were both lost). One loop per process."""
    global _sweeper
    if _sweeper is not None and not _sweeper.done():
        return

    async def loop():
        while True:
            try:
                await credits.settle_pending()
            except Exception:
                log.warning("pending order sweep failed", exc_info=True)
            await asyncio.sleep(600)
    try:
        _sweeper = asyncio.get_running_loop().create_task(loop())
    except RuntimeError:
        _sweeper = None


async def _payer(user_id: str) -> dict:
    """Name, email and Iranian mobile of the account (never from the request)."""
    from app import auth
    try:
        user = await auth.db_get_user_by_id(user_id) if auth.USE_DB else None
    except Exception:
        user = None
    if user is None:
        return {"name": "", "email": "", "mobile": None}
    return {"name": (user.name or "").strip()[:120], "email": user.email or "", "mobile": credits.norm_mobile(user.phone) if user.phone else None}


def _customer(user_id: str, payer: dict) -> dict:
    words = payer["name"].split()
    customer = {"user_id": user_id, "name": payer["name"], "email": payer["email"],
                "metadata": {"platform": "editorgpt", "country_code": "+98", "source": "credits"}}
    if words:
        customer["first_name"] = words[0]
    if len(words) > 1:
        customer["last_name"] = " ".join(words[1:])
    if payer["mobile"]:
        customer["phone"] = payer["mobile"]
    return {k: v for k, v in customer.items() if v not in ("", None)}


async def _settle_quietly(order_id: str) -> None:
    try:
        await credits.settle_order(order_id)
    except Exception:
        log.warning("settling order %s from the purchase page failed", order_id, exc_info=True)


@router.get("")
async def billing_me(request: Request):
    from app import rafieipay
    ensure_sweeper()
    user = _user(request)
    state, packages, orders, payer = await asyncio.gather(credits.account(user), credits.packages(active_only=True), credits.orders(user, limit=20), _payer(user))
    pending = [o["id"] for o in orders if o["status"] == "pending" and o["gateway"] == "rafieipay" and o["gateway_ref"]][:3]
    for order_id in pending:                        # checked in the background (Rafiei Pay can be slow): a finished payment shows as paid on the next visit
        asyncio.get_running_loop().create_task(_settle_quietly(order_id))
    titles = {p["id"]: p["title"] for p in packages}
    for order in orders:
        order["title"] = titles.get(order.get("package_id") or "", "")
    return {**state, "exhausted": bool(state["tracked"] and not state["unlimited"] and state["balance"] <= 0),
            "packages": packages, "checkout": rafieipay.enabled(), "gateways": credits.active_gateways(),
            "payer": {"name": payer["name"], "email": payer["email"], "mobile": payer["mobile"]}, "orders": orders}


class CheckoutBody(BaseModel):
    package_id: str = Field(min_length=1, max_length=32)
    gateway: str = Field(default="", max_length=16)


@router.post("/checkout")
async def checkout(request: Request, body: CheckoutBody):
    from app import rafieipay
    if not rafieipay.enabled():
        raise HTTPException(503, "پرداخت فعلاً در دسترس نیست.")
    user = _user(request)
    method = next((g for g in credits.active_gateways() if g["id"] == body.gateway), None)
    if method is None:
        raise HTTPException(400, "این روش پرداخت وجود ندارد.")
    package = next((p for p in await credits.packages(active_only=True) if p["id"] == body.package_id), None)
    if package is None or int(package["price"]) <= 0:
        raise HTTPException(400, "این بسته قابل خرید نیست.")
    payer = await _payer(user)
    if method.get("needsMobile") and not payer["mobile"]:
        raise HTTPException(400, "برای اسنپ‌پی، اول شمارهٔ موبایل ایرانت را در تنظیمات اضافه کن.")
    if method.get("max") and int(package["price"]) > int(method["max"]):
        raise HTTPException(400, "مبلغ این بسته از سقف اسنپ‌پی بیشتر است؛ روش دیگری انتخاب کن.")
    order = await credits.create_order(user, package["id"])
    try:
        started = await credits.start_payment(order["id"], user, PUBLIC_URL, gateway=body.gateway, customer=_customer(user, payer), mobile=payer["mobile"])
    except (rafieipay.PayError, ValueError) as exc:
        log.warning("checkout of order %s failed: %s", order["id"], str(exc)[:300])
        await credits.fail_order(order["id"], str(exc))
        name = credits.GATEWAYS.get(body.gateway, {}).get("name", "")
        raise HTTPException(502, f"درگاه {name} الان جواب نمی‌دهد. روش پرداخت دیگری را امتحان کن." if body.gateway
                            else "درگاه پرداخت جواب نداد. چند دقیقهٔ دیگر دوباره امتحان کن.")
    return {"url": started["payment_url"], "orderId": order["id"]}
