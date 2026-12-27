"""Direct-style sign-in and profile API (all under /auth). Errors are `{"detail": "<Persian text ready to show>"}`."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from . import auth, authx
from .auth_routes import _token_response, get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


def _ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    return forwarded or (request.client.host if request.client else "0.0.0.0")


def _fail(exc: authx.AuthxError) -> JSONResponse:
    return JSONResponse({"detail": exc.message, "error": exc.message}, status_code=exc.status, headers={"cache-control": "no-store"})


def _ok(data: dict, status: int = 200) -> JSONResponse:
    return JSONResponse(data, status_code=status, headers={"cache-control": "no-store"})


class IdBody(BaseModel):
    id: str


class SendBody(BaseModel):
    purpose: str = "login"
    id: str = ""
    email: str = ""
    phone: str = ""
    name: str = ""


class CodeBody(BaseModel):
    id: str
    code: str


class SignupCodeBody(BaseModel):
    email: str
    phone: str
    name: str = ""
    code: str


class PasswordBody(BaseModel):
    id: str
    password: str


@router.post("/lookup")
async def lookup(body: IdBody, request: Request):
    try:
        return _ok(await authx.lookup(body.id, _ip(request)))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/otp/send")
async def otp_send(body: SendBody, request: Request):
    try:
        if body.purpose == "signup":
            return _ok(await authx.send_signup_code(body.email, body.phone, body.name, _ip(request)))
        return _ok(await authx.send_login_code(body.id, _ip(request)))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/otp/login")
async def otp_login(body: CodeBody, request: Request):
    try:
        return _token_response(await authx.login_with_code(body.id, body.code), request)
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/otp/signup")
async def otp_signup(body: SignupCodeBody, request: Request):
    try:
        meta = {"ip": _ip(request), "agent": request.headers.get("user-agent", "")}
        return _token_response(await authx.signup_with_code(body.email, body.phone, body.name, body.code, meta), request)
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/password")
async def password_login(body: PasswordBody, request: Request):
    try:
        return _token_response(await authx.login_with_password(body.id, body.password), request)
    except authx.AuthxError as exc:
        return _fail(exc)


# ---- profile -------------------------------------------------------------------------------------------------

@router.get("/me")
async def me(user: auth.User = Depends(get_current_user)):
    if not auth.USE_DB:
        return user.public_dict()
    try:
        return _ok(await authx.get_profile(user.id))
    except authx.AuthxError as exc:
        return _fail(exc)


class NameBody(BaseModel):
    name: str


class EmailBody(BaseModel):
    email: str


class EmailCodeBody(BaseModel):
    email: str
    code: str


class PhoneBody(BaseModel):
    phone: str


class PhoneCodeBody(BaseModel):
    phone: str
    code: str


class PasswordChangeBody(BaseModel):
    current: str = ""
    password: str


@router.post("/me/name")
async def me_name(body: NameBody, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.set_name(user.id, body.name))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/avatar")
async def me_avatar(request: Request, user: auth.User = Depends(get_current_user)):
    try:
        length = int(request.headers.get("content-length") or 0)
        if length > authx.AVATAR_MAX + 1024:
            raise authx.AuthxError(413, "عکس بزرگ است (حداکثر ۲ مگابایت).")
        return _ok(await authx.set_avatar(user.id, await request.body()))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.delete("/me/avatar")
async def me_avatar_delete(user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.clear_avatar(user.id))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/email/send")
async def me_email_send(body: EmailBody, request: Request, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.send_email_change(user.id, body.email, _ip(request)))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/email")
async def me_email(body: EmailCodeBody, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.confirm_email_change(user.id, body.email, body.code))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/phone/send")
async def me_phone_send(body: PhoneBody, request: Request, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.send_phone_change(user.id, body.phone, _ip(request)))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/phone")
async def me_phone(body: PhoneCodeBody, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.confirm_phone_change(user.id, body.phone, body.code))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.post("/me/password")
async def me_password(body: PasswordChangeBody, user: auth.User = Depends(get_current_user)):
    try:
        return _ok(await authx.change_password(user.id, body.current, body.password))
    except authx.AuthxError as exc:
        return _fail(exc)


@router.get("/avatar/{user_id}/{filename}")
async def avatar(user_id: str, filename: str):
    path = authx.avatar_path(user_id, filename)
    if path is None:
        return JSONResponse({"detail": "not found"}, status_code=404)
    return FileResponse(path, headers={"cache-control": "public, max-age=31536000, immutable"})
