"""Signing in. Passwords are hashed with argon2, sessions live in an HttpOnly cookie."""
import hashlib
import os
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.config import settings
from app.store import db

router = APIRouter(prefix="/api/auth")
COOKIE, LASTS = "gh_session", timedelta(hours=12)
_hasher = PasswordHasher()
_NOBODY = _hasher.hash(secrets.token_hex(16))    # so an unknown email takes as long as a wrong password
_failed: dict[str, deque[float]] = defaultdict(deque)


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)


class SignUp(Login):
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(min_length=2, max_length=100)
    bank: str = Field(pattern="^(BCB|DOEL|NEON|OHB|SKY)$")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _attempts(request: Request, email: str) -> tuple[tuple[str, int], ...]:
    """Six wrong tries from one address, sixty from everywhere. So nobody can lock out an officer easily."""
    address = request.headers.get("x-forwarded-for", request.client.host if request.client else "")
    return (f"{email}|{address}", 6), (email, 60)


def _slow_down(keys: tuple[tuple[str, int], ...]) -> None:
    for key, limit in keys:
        recent = _failed[key]
        while recent and time.monotonic() - recent[0] > 300:
            recent.popleft()
        if len(recent) >= limit:
            raise HTTPException(429, "Too many attempts. Please wait a few minutes.")


@router.post("/login")
async def login(body: Login, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    keys = _attempts(request, email)
    _slow_down(keys)
    user = await db.row("SELECT * FROM users WHERE email = %s", email)
    try:
        _hasher.verify(user["password_hash"] if user else _NOBODY, body.password)
    except VerificationError:
        user = None
    if user is None:
        for key, _ in keys:
            _failed[key].append(time.monotonic())
        raise HTTPException(401, "Email or password is wrong.")
    for key, _ in keys:
        _failed.pop(key, None)
    token = secrets.token_urlsafe(32)
    await db.run("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
                 _token_hash(token), user["id"], datetime.now(timezone.utc) + LASTS)
    response.set_cookie(COOKIE, token, max_age=int(LASTS.total_seconds()), httponly=True, samesite="strict",
                        secure=settings.cookie_secure, path="/")
    return await _me(user["id"])


@router.post("/signup", status_code=201)
async def signup(body: SignUp) -> dict:
    """Every new officer waits for the admin, also at a bank that is already approved."""
    email = body.email.strip().lower()
    if "@" not in email:
        raise HTTPException(422, "Please enter a valid email address.")
    made = await db.row(
        "INSERT INTO users (email, name, role, bank, status, password_hash) VALUES (%s, %s, 'OFFICER', %s, 'PENDING', %s)"
        " ON CONFLICT (email) DO NOTHING RETURNING id", email, body.name.strip(), body.bank, _hasher.hash(body.password))
    if made is None:
        raise HTTPException(409, "This email is already registered.")
    await db.run("UPDATE banks SET status = 'PENDING', changed_at = now() WHERE bank = %s AND status = 'NONE'", body.bank)
    return {"status": "PENDING"}


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict:
    await db.run("DELETE FROM sessions WHERE token_hash = %s", _token_hash(request.cookies.get(COOKIE, "")))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


async def _me(user_id: int) -> dict:
    """`access` is what the routes below enforce. The page only shows it."""
    user = await db.row(
        "SELECT u.name, u.email, u.role, u.bank, u.status, b.name AS bank_name, b.status AS bank_status"
        " FROM users u LEFT JOIN banks b USING (bank) WHERE u.id = %s", user_id)
    if user["role"] == "ADMIN":
        access = "OPEN"
    elif user["status"] != "APPROVED" or user["bank_status"] in ("NONE", "PENDING"):
        access = "PENDING"
    else:
        access = "OPEN" if user["bank_status"] == "APPROVED" else "SUSPENDED"
    return {k: user[k] for k in ("name", "email", "role", "bank", "bank_name")} | {"access": access}


async def signed_in(request: Request) -> dict:
    """Read from the database on every request, so a suspension works at once, also for old sessions."""
    session = await db.row("SELECT user_id FROM sessions WHERE token_hash = %s AND expires_at > now()",
                           _token_hash(request.cookies.get(COOKIE, "")))
    if session is None:
        raise HTTPException(401, "Please sign in.")
    return await _me(session["user_id"])


@router.get("/me")
async def me(request: Request) -> dict:
    return await signed_in(request)


async def admin(request: Request) -> dict:
    user = await signed_in(request)
    if user["role"] != "ADMIN":
        raise HTTPException(403, "Only for the service's own team.")
    return user


async def officer(request: Request) -> dict:
    """Every data route of the bank portal depends on this."""
    user = await signed_in(request)
    if user["role"] != "OFFICER":
        raise HTTPException(403, "Only for bank officers.")
    if user["access"] != "OPEN":
        raise HTTPException(403, {"PENDING": "Your sign-up is waiting for approval.",
                                  "SUSPENDED": "Your bank's access is suspended."}[user["access"]])
    return user


async def seed() -> None:
    """One admin and two approved banks, from the environment. For these three the environment decides:
    a password changed there counts from the next start, and its old sessions end."""
    people = [("ADMIN", None, "Service admin")] + [("OFFICER", bank, f"{bank} fraud desk") for bank in ("BCB", "NEON")]
    for role, bank, name in people:
        prefix = bank or "ADMIN"
        email, password = os.getenv(f"{prefix}_EMAIL", "").strip().lower(), os.getenv(f"{prefix}_PASSWORD", "")
        if not email or not password:
            continue
        made = await db.row(
            "INSERT INTO users (email, name, role, bank, status, password_hash) VALUES (%s, %s, %s, %s, 'APPROVED', %s)"
            " ON CONFLICT (email) DO NOTHING RETURNING id", email, name, role, bank, _hasher.hash(password))
        if made and bank:
            await db.run("UPDATE banks SET status = 'APPROVED', changed_at = now() WHERE bank = %s"
                         " AND status IN ('NONE', 'PENDING')", bank)
        if not made:
            await _follow_password(email, role, password)
        if role == "ADMIN":    # there is no other way to become an admin, so nobody else may stay one
            await db.run("DELETE FROM sessions WHERE user_id IN (SELECT id FROM users WHERE role = 'ADMIN' AND email <> %s)", email)
            await db.run("DELETE FROM users WHERE role = 'ADMIN' AND email <> %s", email)


async def _follow_password(email: str, role: str, password: str) -> None:
    user = await db.row("SELECT id, password_hash FROM users WHERE email = %s AND role = %s", email, role)
    if user is None:
        return
    try:
        _hasher.verify(user["password_hash"], password)
    except VerificationError:
        await db.run("UPDATE users SET password_hash = %s WHERE id = %s", _hasher.hash(password), user["id"])
        await db.run("DELETE FROM sessions WHERE user_id = %s", user["id"])
