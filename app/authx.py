"""Direct-style sign-in service: one «email or mobile» field, one-time codes (SMS / email), signup by code, profile edits.

State that must expire (codes, cool-downs, hourly caps) lives in Redis; people live in the `users` table. A code is never stored,
only HMAC-SHA256(secret, "<target>:<code>"). Sending fails closed: when the SMS or the email did not go out, no code is saved.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Optional

import bcrypt
from sqlalchemy import select, update

from app import auth
from app import authx_core as core
from app import email as email_sender
from app.config import settings
from app.models import UserModel

log = logging.getLogger(__name__)

CODE_TTL = 300
RESEND_AFTER = 60
PER_TARGET_HOURLY = 5
PER_IP_HOURLY = 30
LOOKUPS_PER_HOUR = 60
MAX_TRIES = 5


class AuthxError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------------------------- Redis

_redis = None


def redis_client():
    global _redis
    if _redis is None:
        from redis.asyncio import from_url
        if not settings.REDIS_URL:
            raise AuthxError(503, "سرویس ورود آمادهٔ کار نیست.")
        _redis = from_url(settings.REDIS_URL, decode_responses=True)
    return _redis


def _secret() -> str:
    return settings.OTP_HASH_SECRET or auth.jwt_secret()


async def _bump(key: str, limit: int, ttl: int) -> bool:
    """Count one use of `key`; False when it was already at `limit` within `ttl` seconds."""
    r = redis_client()
    n = await r.incr(key)
    if n == 1:
        await r.expire(key, ttl)
    return n <= limit


# ---------------------------------------------------------------------------------------------- delivery

def sms_ready() -> bool:
    return bool(settings.KAVENEGAR_API_KEY.strip() and settings.KAVENEGAR_VERIFY_TEMPLATE.strip())


def email_ready() -> bool:
    return email_sender.smtp_is_configured()


async def _send_sms(phone: str, code: str) -> None:
    import httpx
    receptor = core.local_phone(phone)
    url = f"https://api.kavenegar.com/v1/{settings.KAVENEGAR_API_KEY.strip()}/verify/lookup.json"
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(url, data={"receptor": receptor, "template": settings.KAVENEGAR_VERIFY_TEMPLATE.strip(), "token": code, "type": "sms"})
        ok = r.status_code == 200 and (r.json().get("return") or {}).get("status") == 200
    except Exception as exc:                          # the key never reaches a log line: it is part of the URL, so print only the type
        log.warning("sms code not sent (%s)", type(exc).__name__)
        ok = False
    if not ok:
        raise AuthxError(502, "پیامک فرستاده نشد. چند دقیقهٔ دیگر دوباره امتحان کن.")


def _mail_html(name: str, code: str) -> str:
    safe = re.sub(r'[<>&"]', "", name or "")
    hello = f"سلام {safe}،" if safe else "سلام،"
    return (
        '<div dir="rtl" style="background:#f4f4f5;padding:24px;font-family:Tahoma,Arial,sans-serif">'
        '<div style="max-width:420px;margin:0 auto;background:#fff;border-radius:16px;padding:28px;text-align:right">'
        '<h2 style="margin:0 0 14px;font-size:18px">کد تأیید ادیتور جی‌پی‌تی</h2>'
        f'<p style="margin:0 0 6px;color:#333">{hello}</p>'
        '<p style="margin:0 0 18px;color:#555;font-size:14px">برای ادامه، این کد را در ادیتور جی‌پی‌تی وارد کن. کد تا ۵ دقیقه معتبر است.</p>'
        f'<div dir="ltr" style="background:#f4f4f5;border-radius:12px;padding:16px;text-align:center;font-size:32px;font-weight:700;letter-spacing:10px">{code}</div>'
        '<p style="margin:18px 0 0;color:#888;font-size:12px">اگر این درخواست از طرف تو نبوده، این ایمیل را نادیده بگیر.</p>'
        '</div></div>')


async def _send_email(address: str, name: str, code: str) -> None:
    text = f"کد تأیید ادیتور جی‌پی‌تی: {code}\nاین کد تا ۵ دقیقه معتبر است."
    try:
        await asyncio.to_thread(email_sender.send_email, address, f"کد تأیید شما: {code}", text,
                                html_body=_mail_html(name, code), from_name="ادیتور جی‌پی‌تی")
    except Exception as exc:
        log.warning("email code not sent (%s)", type(exc).__name__)
        raise AuthxError(502, "ایمیل فرستاده نشد. چند دقیقهٔ دیگر دوباره امتحان کن.")


async def issue_code(*, target: str, channel: str, dest: str, name: str, ip: str) -> None:
    """Send a fresh code to `dest` over `channel` ("sms" | "email") and remember its hash under `target`."""
    r = redis_client()
    if not await _bump(f"authx:ip:{ip}", PER_IP_HOURLY, 3600):
        raise AuthxError(429, "درخواست کد زیاد بود؛ کمی بعد دوباره امتحان کن.")
    if await r.exists(f"authx:cd:{target}"):
        raise AuthxError(429, "کد را تازه فرستادیم؛ یک دقیقه صبر کن.")
    if not await _bump(f"authx:hr:{target}", PER_TARGET_HOURLY, 3600):
        raise AuthxError(429, "درخواست کد زیاد بود؛ کمی بعد دوباره امتحان کن.")
    code = core.new_code()
    if channel == "sms":
        await _send_sms(dest, code)
    else:
        await _send_email(dest, name, code)
    await r.set(f"authx:otp:{target}", json.dumps({"h": core.code_hash(_secret(), target, code), "tries": 0}), ex=CODE_TTL)
    await r.set(f"authx:cd:{target}", "1", ex=RESEND_AFTER)


async def check_code(target: str, code: str) -> None:
    r = redis_client()
    key = f"authx:otp:{target}"
    raw = await r.get(key)
    if not raw:
        raise AuthxError(400, "کد منقضی شده؛ دوباره بفرست.")
    data = json.loads(raw)
    clean = core.clean_code(code)
    if len(clean) != 5 or not core.same(core.code_hash(_secret(), target, clean), data["h"]):
        data["tries"] = int(data.get("tries", 0)) + 1
        if data["tries"] >= MAX_TRIES:
            await r.delete(key)
        else:
            ttl = await r.ttl(key)
            await r.set(key, json.dumps(data), ex=max(1, ttl if ttl and ttl > 0 else CODE_TTL))
        raise AuthxError(400, "کد درست نیست.")
    await r.delete(key)                                  # one use


# ---------------------------------------------------------------------------------------------- people

def _sessions():
    return auth._db_sessions()()


def _need_db() -> None:
    if not auth.USE_DB:
        raise AuthxError(503, "سرویس ورود آمادهٔ کار نیست.")


async def _by_email(session, email: str) -> Optional[UserModel]:
    return await session.scalar(select(UserModel).where(UserModel.email == email))


async def _by_phone(session, phone: str, *, verified_only: bool = False) -> Optional[UserModel]:
    """The account that holds this number (a number is unique). An unproven one is proven by the first SMS sign-in."""
    q = select(UserModel).where(UserModel.phone == phone)
    if verified_only:
        q = q.where(UserModel.phone_verified.is_(True))
    return await session.scalar(q)


async def _phone_free_for(session, phone: str, user_id: Optional[int]) -> None:
    """The number may go to `user_id` unless a different account holds it with proof. A number nobody proved is released."""
    owner = await session.scalar(select(UserModel).where(UserModel.phone == phone))
    if owner is None or (user_id is not None and owner.id == user_id):
        return
    if owner.phone_verified:
        raise AuthxError(409, "این شماره به حساب دیگری وصل است؛ با همین شماره وارد شو.")
    owner.phone = None
    await session.flush()


async def find_account(parsed: dict) -> Optional[UserModel]:
    async with _sessions() as session:
        if parsed["kind"] == "email":
            return await _by_email(session, parsed["email"])
        return await _by_phone(session, parsed["phone"])


def _login_route(parsed: dict, row: UserModel) -> tuple[str, str, str]:
    """(channel, destination, shown-to-the-user) for a sign-in code to this account."""
    if parsed["kind"] == "phone" and parsed.get("iran") and sms_ready():
        return "sms", row.phone or parsed["phone"], core.local_phone(row.phone or parsed["phone"])
    if not email_ready() and row.phone and row.phone_verified and sms_ready():
        return "sms", row.phone, core.local_phone(row.phone)
    return "email", row.email, core.mask_email(row.email)


async def lookup(raw_id: str, ip: str) -> dict:
    _need_db()
    if not await _bump(f"authx:lk:{ip}", LOOKUPS_PER_HOUR, 3600):
        raise AuthxError(429, "تعداد تلاش‌ها زیاد شد؛ کمی بعد دوباره امتحان کن.")
    parsed = core.parse_id(raw_id)
    if not parsed:
        raise AuthxError(400, "ایمیل یا شمارهٔ موبایل درست نیست. شمارهٔ خارج از ایران را با کد کشور بنویس (مثل +44…).")
    row = await find_account(parsed)
    base = {"kind": parsed["kind"], "iran": bool(parsed.get("iran"))}
    if row is None:
        return {**base, "exists": False}
    channel, _dest, shown = _login_route(parsed, row)
    return {**base, "exists": True, "name": (row.name or "")[:60] or None, "password": not row.random_password,
            "otp": channel, "sentTo": shown}


async def send_login_code(raw_id: str, ip: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw_id)
    if not parsed:
        raise AuthxError(400, "ایمیل یا شمارهٔ موبایل درست نیست.")
    row = await find_account(parsed)
    if row is None:
        raise AuthxError(404, "حسابی با این مشخصات نیست.")
    channel, dest, shown = _login_route(parsed, row)
    _need_channel(channel)
    await issue_code(target=_target(parsed), channel=channel, dest=dest, name=row.name, ip=ip)
    return {"ok": True, "otp": channel, "sentTo": shown}


def _target(parsed: dict) -> str:
    return parsed["email"] if parsed["kind"] == "email" else parsed["phone"]


def _need_channel(channel: str) -> None:
    if channel == "sms" and not sms_ready():
        raise AuthxError(503, "ارسال پیامک هنوز راه‌اندازی نشده است.")
    if channel == "email" and not email_ready():
        raise AuthxError(503, "ارسال ایمیل هنوز راه‌اندازی نشده است.")


async def _issue_session(session, row: UserModel) -> dict:
    user = auth._db_user(row)
    access = auth._create_access_token(user.id, user.email, user.name)
    refresh = auth._create_refresh_token(user.id)
    row.refresh_tokens = [*(row.refresh_tokens or []), refresh][-10:]
    await session.commit()
    return {"access_token": access, "refresh_token": refresh, "user": user.public_dict()}


async def login_with_code(raw_id: str, code: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw_id)
    if not parsed:
        raise AuthxError(400, "کد درست نیست.")
    await check_code(_target(parsed), code)
    async with _sessions() as session:
        row = (await _by_email(session, parsed["email"])) if parsed["kind"] == "email" else (await _by_phone(session, parsed["phone"]))
        if row is None or not row.is_active:
            raise AuthxError(404, "حسابی با این مشخصات نیست.")
        if parsed["kind"] == "email":
            row.email_verified = True
        else:
            row.phone_verified = True
        return await _issue_session(session, row)


async def login_with_password(raw_id: str, password: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw_id)
    bad = AuthxError(401, "رمز یا مشخصات اشتباه است.")
    if not parsed or not password:
        raise bad
    async with _sessions() as session:
        row = (await _by_email(session, parsed["email"])) if parsed["kind"] == "email" else (await _by_phone(session, parsed["phone"]))
        if row is None or not row.is_active:
            raise bad
        if not bcrypt.checkpw(password.encode(), row.password_hash.encode()):
            raise AuthxError(401, "رمز اشتباه است.")
        return await _issue_session(session, row)


def _signup_channel(parsed_phone: Optional[dict], email_exists: bool) -> str:
    """A fresh email with an Iranian number proves the number by SMS; anything else proves the email."""
    if parsed_phone and parsed_phone.get("iran") and not email_exists and sms_ready():
        return "sms"
    return "email"


async def send_signup_code(email: str, phone: str, name: str, ip: str) -> dict:
    _need_db()
    pe = core.parse_id(email)
    pp = core.parse_id(phone)
    if not pe or pe["kind"] != "email":
        raise AuthxError(400, "ایمیل درست نیست.")
    if not pp or pp["kind"] != "phone":
        raise AuthxError(400, "شمارهٔ موبایل درست نیست. شمارهٔ خارج از ایران را با کد کشور بنویس (مثل +44…).")
    async with _sessions() as session:
        existing = await _by_email(session, pe["email"])
        owner = await session.scalar(select(UserModel).where(UserModel.phone == pp["phone"], UserModel.phone_verified.is_(True)))
        if owner is not None and (existing is None or owner.id != existing.id):
            raise AuthxError(409, "این شماره به حساب دیگری وصل است؛ با همین شماره وارد شو.")
    channel = _signup_channel(pp, existing is not None)
    _need_channel(channel)
    if channel == "sms":
        await issue_code(target=pp["phone"], channel="sms", dest=pp["phone"], name=name, ip=ip)
        return {"ok": True, "otp": "sms", "sentTo": core.local_phone(pp["phone"]), "existing": False}
    await issue_code(target=pe["email"], channel="email", dest=pe["email"], name=name, ip=ip)
    return {"ok": True, "otp": "email", "sentTo": pe["email"], "existing": existing is not None}


async def signup_with_code(email: str, phone: str, name: str, code: str, meta: Optional[dict] = None) -> dict:
    _need_db()
    pe = core.parse_id(email)
    pp = core.parse_id(phone)
    if not pe or pe["kind"] != "email" or not pp or pp["kind"] != "phone":
        raise AuthxError(400, "اطلاعات درست نیست.")
    name = (name or "").strip()[:80]
    async with _sessions() as session:
        existing = await _by_email(session, pe["email"])
        channel = _signup_channel(pp, existing is not None)
        await _phone_free_for(session, pp["phone"], existing.id if existing else None)
        await check_code(pp["phone"] if channel == "sms" else pe["email"], code)
        if existing is not None:
            if not existing.is_active:
                raise AuthxError(401, "این حساب غیرفعال است.")
            existing.email_verified = existing.email_verified or channel == "email"
            if existing.phone != pp["phone"]:
                existing.phone = pp["phone"]
                existing.phone_verified = channel == "sms"
            elif channel == "sms":
                existing.phone_verified = True
            return await _issue_session(session, existing)
        row = UserModel(
            email=pe["email"], name=name or pe["email"].split("@")[0], created_at=str(time.time()),
            password_hash=bcrypt.hashpw(secrets.token_hex(24).encode(), bcrypt.gensalt()).decode(), random_password=True,
            phone=pp["phone"], phone_verified=channel == "sms", email_verified=channel == "email",
        )
        session.add(row)
        await session.flush()
        report = {"source": "otp", "user_id": row.id, "name": row.name, "email": row.email, "phone": row.phone,
                  "email_verified": row.email_verified, "phone_verified": row.phone_verified, **(meta or {})}
        result = await _issue_session(session, row)
    from . import signup_alert
    signup_alert.fire(**report)
    return result


# ---------------------------------------------------------------------------------------------- profile

def avatar_url(row: UserModel) -> Optional[str]:
    return f"/api/auth/avatar/{row.id}/{row.avatar}" if row.avatar else None


def profile(row: UserModel) -> dict:
    return {"id": str(row.id), "email": row.email, "emailVerified": bool(row.email_verified), "name": row.name,
            "phone": core.local_phone(row.phone) if row.phone else None, "phoneVerified": bool(row.phone_verified),
            "image": avatar_url(row), "password": not row.random_password}


async def _row(session, user_id: str) -> UserModel:
    row = await session.get(UserModel, int(user_id))
    if row is None:
        raise AuthxError(401, "دوباره وارد شو.")
    return row


async def get_profile(user_id: str) -> dict:
    _need_db()
    async with _sessions() as session:
        return profile(await _row(session, user_id))


async def set_name(user_id: str, name: str) -> dict:
    _need_db()
    name = (name or "").strip()[:80]
    if not name:
        raise AuthxError(400, "نام را بنویس.")
    async with _sessions() as session:
        row = await _row(session, user_id)
        row.name = name
        await session.commit()
        return profile(row)


AVATAR_MAX = 2 * 1024 * 1024


def _avatar_dir(user_id: str) -> Path:
    return Path(settings.JOBS_DIR) / "avatars" / str(int(user_id))


def avatar_path(user_id: str, filename: str) -> Optional[Path]:
    if not re.fullmatch(r"[0-9a-f]{16}\.(?:jpg|png|webp)", filename or "") or not str(user_id).isdecimal():
        return None
    path = _avatar_dir(user_id) / filename
    return path if path.is_file() else None


def _drop_avatar_files(user_id: str, keep: str = "") -> None:
    folder = _avatar_dir(user_id)
    if folder.is_dir():
        for item in folder.iterdir():
            if item.name != keep:
                item.unlink(missing_ok=True)


async def set_avatar(user_id: str, data: bytes) -> dict:
    _need_db()
    if len(data) > AVATAR_MAX:
        raise AuthxError(413, "عکس بزرگ است (حداکثر ۲ مگابایت).")
    kind = core.sniff_image(data)
    if not kind:
        raise AuthxError(400, "فقط عکس JPG، PNG یا WebP.")
    name = f"{secrets.token_hex(8)}.{kind}"
    folder = _avatar_dir(user_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(data)
    async with _sessions() as session:
        row = await _row(session, user_id)
        row.avatar = name
        await session.commit()
    _drop_avatar_files(user_id, keep=name)
    return {"image": f"/api/auth/avatar/{int(user_id)}/{name}"}


async def clear_avatar(user_id: str) -> dict:
    _need_db()
    async with _sessions() as session:
        row = await _row(session, user_id)
        row.avatar = None
        await session.commit()
    _drop_avatar_files(user_id)
    return {"image": None}


def _change_target(user_id: str, value: str) -> str:
    return f"chg:{user_id}:{value}"


async def send_email_change(user_id: str, raw: str, ip: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw)
    if not parsed or parsed["kind"] != "email":
        raise AuthxError(400, "ایمیل درست نیست.")
    async with _sessions() as session:
        row = await _row(session, user_id)
        if parsed["email"] == row.email:
            raise AuthxError(400, "این همان ایمیل فعلی است.")
        other = await _by_email(session, parsed["email"])
        if other is not None:
            raise AuthxError(409, "این ایمیل مال حساب دیگری است.")
        name = row.name
    _need_channel("email")
    await issue_code(target=_change_target(user_id, parsed["email"]), channel="email", dest=parsed["email"], name=name, ip=ip)
    return {"ok": True, "sentTo": parsed["email"]}


async def confirm_email_change(user_id: str, raw: str, code: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw)
    if not parsed or parsed["kind"] != "email":
        raise AuthxError(400, "ایمیل درست نیست.")
    await check_code(_change_target(user_id, parsed["email"]), code)
    async with _sessions() as session:
        row = await _row(session, user_id)
        other = await _by_email(session, parsed["email"])
        if other is not None and other.id != row.id:
            raise AuthxError(409, "این ایمیل مال حساب دیگری است.")
        row.email = parsed["email"]
        row.email_verified = True
        await session.commit()
        return profile(row)


async def send_phone_change(user_id: str, raw: str, ip: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw)
    if not parsed or parsed["kind"] != "phone":
        raise AuthxError(400, "شمارهٔ موبایل درست نیست. شمارهٔ خارج از ایران را با کد کشور بنویس (مثل +44…).")
    async with _sessions() as session:
        row = await _row(session, user_id)
        owner = await session.scalar(select(UserModel).where(UserModel.phone == parsed["phone"], UserModel.phone_verified.is_(True)))
        if owner is not None and owner.id != row.id:
            raise AuthxError(409, "این شماره به حساب دیگری وصل است.")
        email, name = row.email, row.name
    channel = "sms" if parsed["iran"] and sms_ready() else "email"
    _need_channel(channel)
    target = _change_target(user_id, parsed["phone"])
    if channel == "sms":
        await issue_code(target=target, channel="sms", dest=parsed["phone"], name=name, ip=ip)
        return {"ok": True, "otp": "sms", "sentTo": core.local_phone(parsed["phone"])}
    await issue_code(target=target, channel="email", dest=email, name=name, ip=ip)
    return {"ok": True, "otp": "email", "sentTo": core.mask_email(email)}


async def confirm_phone_change(user_id: str, raw: str, code: str) -> dict:
    _need_db()
    parsed = core.parse_id(raw)
    if not parsed or parsed["kind"] != "phone":
        raise AuthxError(400, "شمارهٔ موبایل درست نیست.")
    await check_code(_change_target(user_id, parsed["phone"]), code)
    async with _sessions() as session:
        row = await _row(session, user_id)
        await _phone_free_for(session, parsed["phone"], row.id)
        row.phone = parsed["phone"]
        row.phone_verified = bool(parsed["iran"] and sms_ready())        # a code that went to the email proves the email, not the number
        await session.commit()
        return profile(row)


async def change_password(user_id: str, current: str, new: str) -> dict:
    _need_db()
    new = new or ""
    if len(new) < 8 or len(new) > 128:
        raise AuthxError(400, "رمز باید حداقل ۸ و حداکثر ۱۲۸ کاراکتر باشد.")
    async with _sessions() as session:
        row = await _row(session, user_id)
        if not row.random_password:
            if not current or not bcrypt.checkpw(current.encode(), row.password_hash.encode()):
                raise AuthxError(400, "رمز فعلی درست نیست.")
        row.password_hash = bcrypt.hashpw(new.encode(), bcrypt.gensalt()).decode()
        row.random_password = False
        await session.commit()
        return profile(row)
