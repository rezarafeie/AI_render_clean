"""Every new account is reported to the admin on Telegram by the editor's own bot, and the person gets a welcome email with the link to the
guided first video. Both are sent in the background; a failure is only logged and never touches the signup itself."""
from __future__ import annotations

import asyncio
import datetime
import html
import logging
import os

import httpx

log = logging.getLogger(__name__)

ADMIN_CHAT = os.environ.get("EDITOR_SIGNUP_ALERT_CHAT", "100554898")
SOURCES = {"otp": "کد یک‌بارمصرف (سایت)", "password": "ایمیل و رمز", "hub": "از طریق هاب"}
_tasks: set[asyncio.Task] = set()


def fire(**info) -> None:
    """Schedules the message; returns at once. info: source, user_id, name, email, phone, email_verified, phone_verified, ip, agent."""
    if os.environ.get("EDITOR_SIGNUP_ALERT", "1") == "0":
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_send(info))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _total() -> int | None:
    try:
        from sqlalchemy import func, select

        from . import auth
        from .models import UserModel
        if not auth.USE_DB:
            return None
        async with auth._db_sessions()() as session:
            return int(await session.scalar(select(func.count()).select_from(UserModel)) or 0)
    except Exception:
        return None


def _phone(phone: str | None) -> str:
    if not phone:
        return "—"
    try:
        from .authx_core import local_phone
        return local_phone(phone)
    except Exception:
        return phone


def text(info: dict, total: int | None = None) -> str:
    e = lambda v: html.escape(str(v)) if v not in (None, "") else "—"
    tick = lambda ok: "✅" if ok else "⏳ تأیید نشده"
    try:
        from zoneinfo import ZoneInfo
        now = datetime.datetime.now(ZoneInfo("Asia/Tehran"))
    except Exception:
        now = datetime.datetime.utcnow()
    lines = [
        "🆕 <b>ثبت‌نام جدید در ادیتور</b>",
        "",
        f"👤 نام: {e(info.get('name'))}",
        f"📧 ایمیل: {e(info.get('email'))} {tick(info.get('email_verified'))}",
        f"📱 موبایل: {e(_phone(info.get('phone')))}" + (f" {tick(info.get('phone_verified'))}" if info.get("phone") else ""),
        f"🆔 شناسه کاربر: <code>{e(info.get('user_id'))}</code>",
        f"🔑 روش ثبت‌نام: {e(SOURCES.get(str(info.get('source')), info.get('source')))}",
        f"🕒 زمان: {now:%Y-%m-%d %H:%M} (تهران)",
    ]
    if info.get("ip"):
        lines.append(f"🌐 IP: <code>{e(info.get('ip'))}</code>")
    if info.get("agent"):
        lines.append(f"💻 دستگاه: {e(str(info.get('agent'))[:180])}")
    if total:
        lines.append(f"\n👥 تعداد کل کاربران: {total:,}")
    return "\n".join(lines)


BASE_URL = os.environ.get("EDITOR_WELCOME_BASE_URL", "https://editor.rafiei.co").rstrip("/")
BOT_URL = "https://t.me/editorgptbot"


def _grant() -> int:
    try:
        from . import credits
        return int(credits.settings()["initial_grant"])
    except Exception:
        return 0


def _fa_digits(value: str) -> str:
    return value.translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def welcome_html(name: str, grant: int) -> str:
    safe = html.escape((name or "").strip()[:60])
    hello = f"سلام {safe} عزیز،" if safe else "سلام،"
    guide = BASE_URL + "/studio?guide=1"
    gift = (f'<div style="background:#ecfdf3;border-radius:12px;padding:14px 16px;margin:0 0 20px;color:#14532d;font-size:14px;line-height:1.9">'
            f'🎁 هدیهٔ شروع تو: <b>{_fa_digits(f"{grant:,}")}</b> اعتبار، برای ساخت اولین ویدیوهات.</div>') if grant > 0 else ""
    rows = "".join(
        f'<tr><td style="padding:8px 0;font-size:20px;width:34px;vertical-align:top">{icon}</td>'
        f'<td style="padding:8px 0;font-size:14px;line-height:1.8;color:#333"><b>{title}</b><br><span style="color:#666">{text}</span></td></tr>'
        for icon, title, text in [
            ("🎬", "تدوین ویدیوی صحبتی", "ویدیوی خودت رو بده؛ ریلز با زیرنویس و موسیقی تحویل بگیر."),
            ("✨", "موشن‌گرافیک از یک متن", "فقط چند جمله بنویس؛ ویدیوی متحرک با صدای گوینده بگیر."),
            ("🛍️", "ریلز تبلیغاتی از لینک محصول", "لینک محصول رو بده؛ ویدیوی تبلیغاتی آماده بگیر."),
            ("🌐", "زیرنویس و دوبله", "برای هر ویدیو زیرنویس یا دوبلهٔ فارسی بساز."),
        ])
    return (
        '<div dir="rtl" style="background:#f4f4f5;padding:24px 12px;font-family:Tahoma,Arial,sans-serif">'
        '<div style="max-width:520px;margin:0 auto;background:#fff;border-radius:18px;padding:30px 26px;text-align:right">'
        '<h1 style="margin:0 0 6px;font-size:21px;color:#111">به ادیتور جی‌پی‌تی خوش اومدی 👋</h1>'
        f'<p style="margin:0 0 16px;color:#333;font-size:15px;line-height:1.9">{hello}<br>'
        'از اینکه به ما پیوستی خوشحالیم. اینجا با چند کلیک، ویدیوی حرفه‌ای برای اینستاگرام و شبکه‌های اجتماعی می‌سازی؛ بدون نیاز به بلد بودن تدوین.</p>'
        f'{gift}'
        '<p style="margin:0 0 12px;color:#333;font-size:15px;line-height:1.9">برای شروع، آموزش قدم‌به‌قدم رو باز کن. توی ۳ دقیقه اولین ویدیوت رو می‌سازی و یاد می‌گیری سیستم چطور کار می‌کنه:</p>'
        f'<div style="text-align:center;margin:22px 0 26px"><a href="{guide}" style="display:inline-block;background:#111;color:#fff;text-decoration:none;'
        'padding:14px 28px;border-radius:999px;font-size:15px;font-weight:700">ساخت اولین ویدیو (آموزش قدم‌به‌قدم)</a></div>'
        '<p style="margin:0 0 4px;color:#111;font-size:15px;font-weight:700">چه چیزهایی می‌تونی بسازی؟</p>'
        f'<table role="presentation" style="width:100%;border-collapse:collapse;margin:0 0 18px">{rows}</table>'
        '<div style="background:#f4f4f5;border-radius:12px;padding:14px 16px;margin:0 0 20px;font-size:14px;line-height:1.9;color:#333">'
        f'📲 ربات تلگرام ادیتور رو هم وصل کن تا ویدیوهای آماده توی تلگرام برات بیان: <a href="{BOT_URL}" style="color:#2563eb">@editorgptbot</a></div>'
        f'<p style="margin:0;color:#888;font-size:12.5px;line-height:1.8">هر وقت خواستی، آموزش از «تنظیمات ← آموزش» هم در دسترسه.<br>'
        f'<a href="{BASE_URL}" style="color:#888">{BASE_URL.replace("https://", "")}</a></p>'
        '</div></div>')


def welcome_text(name: str, grant: int) -> str:
    lines = [f"سلام {name.strip()} عزیز،" if (name or "").strip() else "سلام،", "", "به ادیتور جی‌پی‌تی خوش اومدی!"]
    if grant > 0:
        lines.append(f"هدیهٔ شروع تو: {_fa_digits(f'{grant:,}')} اعتبار.")
    lines += ["", "برای ساخت اولین ویدیو، آموزش قدم‌به‌قدم رو باز کن:", BASE_URL + "/studio?guide=1", "",
              f"ربات تلگرام ادیتور: {BOT_URL}"]
    return "\n".join(lines)


async def _welcome(info: dict) -> None:
    address = str(info.get("email") or "").strip()
    if os.environ.get("EDITOR_WELCOME_EMAIL", "1") == "0" or "@" not in address or address.endswith(("@example.com", ".local")):
        return
    try:
        from . import email as email_sender
        if not email_sender.smtp_is_configured():
            return
        grant = _grant()
        name = str(info.get("name") or "")
        await asyncio.to_thread(email_sender.send_email, address, "به ادیتور جی‌پی‌تی خوش اومدی 👋 اولین ویدیوت رو بساز",
                                welcome_text(name, grant), html_body=welcome_html(name, grant), from_name="ادیتور جی‌پی‌تی")
    except Exception as exc:
        log.warning("welcome email not sent (%s)", type(exc).__name__)


async def _send(info: dict) -> None:
    await asyncio.gather(_notify(info), _welcome(info))


async def _notify(info: dict) -> None:
    try:
        payload = {"chat_id": ADMIN_CHAT, "text": text(info, await _total()), "parse_mode": "HTML", "disable_web_page_preview": True}
        relay = os.environ.get("EDITOR_TELEGRAM_BOT_RELAY_URL")
        token = os.environ.get("EDITOR_TELEGRAM_BOT_TOKEN", "")
        async with httpx.AsyncClient(timeout=25) as client:
            if relay:
                response = await client.post(relay, headers={"x-relay-secret": os.environ.get("EDITOR_TELEGRAM_RELAY_SECRET", "")},
                                             json={"method": "sendMessage", "payload": payload})
            elif token:
                response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
            else:
                return
        try:
            refused = response.json().get("ok") is False
        except Exception:
            refused = False
        if response.status_code >= 400 or refused:
            log.warning("signup alert not delivered: HTTP %s %s", response.status_code, response.text[:200])
    except Exception:
        log.exception("signup alert failed")
