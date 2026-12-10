"""Pure helpers of the Direct-style sign-in: one «email or mobile» identifier, standard phone form, code hashing.

Nothing here touches the network, the database or Redis, so every rule can be tested alone.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Optional, TypedDict

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# Country calling codes for which a zero typed right after the code is dropped (+44 07700… is +44 7700…).
COUNTRY_CODES = sorted({
    "1", "7", "20", "27", "30", "31", "32", "33", "34", "36", "39", "40", "41", "43", "44", "45", "46", "47", "48", "49",
    "51", "52", "53", "54", "55", "56", "57", "58", "60", "61", "62", "63", "64", "65", "66", "81", "82", "84", "86", "90",
    "91", "92", "93", "94", "95", "98",
    "212", "213", "216", "218", "220", "233", "234", "249", "251", "254", "255", "256", "263", "351", "352", "353", "354",
    "355", "357", "358", "359", "370", "371", "372", "373", "374", "375", "376", "377", "380", "381", "385", "386", "387", "389",
    "420", "421", "852", "853", "855", "856", "880", "886", "960", "961", "962", "963", "964", "965", "966", "967", "968",
    "970", "971", "972", "973", "974", "975", "976", "977", "992", "993", "994", "995", "996", "998",
}, key=lambda code: -len(code))

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


class Parsed(TypedDict, total=False):
    kind: str
    email: str
    phone: str
    iran: bool


def to_latin_digits(text: str) -> str:
    return (text or "").translate(_DIGITS)


def parse_id(raw: str) -> Optional[Parsed]:
    """«09120784457», «+98 912…», «۰۹۱۲…», «A@B.co» → one canonical form; None when it is neither."""
    text = to_latin_digits(str(raw or "")).strip()
    if not text:
        return None
    if "@" in text:
        if len(text) > 200 or not EMAIL_RE.match(text):
            return None
        return {"kind": "email", "email": text.lower()}
    phone = re.sub(r"[\s\-().]", "", text)
    if phone.startswith("00"):
        phone = "+" + phone[2:]
    if phone.startswith("+98"):
        rest = phone[3:].lstrip("0")
        phone = "+98" + rest
        if re.fullmatch(r"\+989\d{9}", phone):
            return {"kind": "phone", "phone": phone, "iran": True}
        return None
    m = re.fullmatch(r"980*(9\d{9})", phone)          # 98912…, 9809120784457
    if m:
        return {"kind": "phone", "phone": "+98" + m.group(1), "iran": True}
    if phone.startswith("+"):
        digits = phone[1:]
        if not digits.isdigit():
            return None
        for code in COUNTRY_CODES:
            if digits.startswith(code):
                rest = digits[len(code):]
                if rest.startswith("0"):
                    digits = code + rest.lstrip("0")
                break
        phone = "+" + digits
        if re.fullmatch(r"\+[1-9]\d{7,14}", phone):
            return {"kind": "phone", "phone": phone, "iran": phone.startswith("+98")}
        return None
    if re.fullmatch(r"9\d{9}", phone):
        phone = "0" + phone
    if re.fullmatch(r"09\d{9}", phone):
        return {"kind": "phone", "phone": "+98" + phone[1:], "iran": True}
    return None


def local_phone(phone: str) -> str:
    """+989120784457 → 09120784457 (Iranian numbers are shown the local way); others stay as stored."""
    if re.fullmatch(r"\+989\d{9}", phone or ""):
        return "0" + phone[3:]
    return phone or ""


def mask_email(email: str) -> str:
    name, _, domain = (email or "").partition("@")
    return f"{name[:2]}{'•' * max(2, min(6, len(name) - 2))}@{domain}"


def clean_code(raw: str) -> str:
    return re.sub(r"\D", "", to_latin_digits(str(raw or "")))


def new_code() -> str:
    return str(10000 + secrets.randbelow(90000))


def code_hash(secret: str, target: str, code: str) -> str:
    return hmac.new(secret.encode(), f"{target}:{code}".encode(), hashlib.sha256).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def sniff_image(data: bytes) -> Optional[str]:
    """The kind of an uploaded picture, from its bytes (never from the declared type): jpg / png / webp, else None."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None
