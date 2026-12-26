import asyncio
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.models.audit_log import AuditLog
from app.models.user import User
from app.utils.security import (
    client_ip_from_request,
    create_access_token,
    decode_token,
    hash_password,
    validate_password_strength,
    validate_username,
    verify_password,
)

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token")

# --- brute-force lockout (in-memory, per username+IP) --------------------- #
MAX_FAILS = 5
FAIL_WINDOW = 15 * 60
_failed: dict[str, list[float]] = defaultdict(list)

# Fixed-cost bcrypt target used when the username does not exist: a login
# attempt always pays the same ~250 ms verification cost so response timing
# cannot reveal which usernames are registered (CWE-208).
_DUMMY_HASH = "$2b$12$xSJqugbcjVjsPHtheKNXlecqua1eSLV1Z36GwyK6iQLFsFacp6BzG"


def _lock_key(username: str, request: Request) -> str:
    ip = client_ip_from_request(request)
    return f"{username.lower()}:{ip}"


def _is_locked(key: str) -> bool:
    now = time.time()
    _failed[key] = [t for t in _failed[key] if now - t < FAIL_WINDOW]
    return len(_failed[key]) >= MAX_FAILS


def _record_failure(key: str) -> None:
    _failed[key].append(time.time())
    # Prevent unbounded growth from rotating usernames/IPs (CWE-770).
    if len(_failed) > 5000:
        now = time.time()
        for k in list(_failed.keys()):
            _failed[k] = [t for t in _failed[k] if now - t < FAIL_WINDOW]
            if not _failed[k]:
                _failed.pop(k, None)


class RegisterBody(BaseModel):
    username: str = Field(..., min_length=3, max_length=32)
    # Aligned with the users.email column (varchar(128), migration 001): a
    # longer value would raise a DB truncation error and surface as a 500.
    email: EmailStr = Field(..., max_length=128)
    password: str = Field(..., min_length=1, max_length=128)
    full_name: str | None = Field(default=None, max_length=128)


class LoginBody(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


async def get_current_user(token: str = Depends(oauth2_scheme)) -> User:
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid token")
    except (JWTError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token")

    # Look the user up in a short-lived session so read-only endpoints do not pin
    # a pooled DB connection for the whole (possibly slow) request. Column
    # attributes stay loaded after the session closes (expire_on_commit=False).
    async with AsyncSessionLocal() as db:
        user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive")
    return user


async def get_current_superuser(user: User = Depends(get_current_user)) -> User:
    if not user.is_superuser:
        raise HTTPException(status_code=403, detail="Superuser privileges required")
    return user


def _audit(db: AsyncSession, user: User, action: str, request: Request | None = None) -> AuditLog:
    return AuditLog(
        user_id=user.id,
        action=action,
        resource="user",
        resource_id=str(user.id),
        ip_address=client_ip_from_request(request) if request is not None else None,
    )


@router.post("/register")
async def register(body: RegisterBody, request: Request, db: AsyncSession = Depends(get_db)):
    if not validate_username(body.username):
        raise HTTPException(status_code=400, detail="Username must be 3-32 chars: letters, digits, . _ -")
    ok, msg = validate_password_strength(body.password)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)

    if (await db.execute(select(User).where(User.username == body.username))).scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Username already exists")
    if (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    # bcrypt (cost 12) is ~250 ms of CPU; run it on a worker thread so a
    # registration cannot stall every other request on the event loop.
    hashed = await asyncio.to_thread(hash_password, body.password)
    user = User(username=body.username, email=body.email, hashed_password=hashed, full_name=body.full_name)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=400, detail="Username or email already exists")
    await db.refresh(user)

    db.add(_audit(db, user, "register", request))
    await db.commit()

    token = create_access_token({"sub": str(user.id)})
    return {"id": str(user.id), "username": user.username, "email": user.email, "access_token": token, "token_type": "bearer"}


async def _authenticate(body_username: str, body_password: str, request: Request, db: AsyncSession) -> User:
    if not body_username or len(body_username) > 64 or len((body_password or "").encode("utf-8")) > 72:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    key = _lock_key(body_username, request)
    if _is_locked(key):
        raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.")
    user = (await db.execute(select(User).where(User.username == body_username))).scalar_one_or_none()
    # The bcrypt check always runs (against the stored hash, or a fixed dummy
    # hash for a missing account) and always on a worker thread, so the event
    # loop is never blocked and the response time does not depend on whether
    # the username exists.
    hashed = user.hashed_password if user is not None else _DUMMY_HASH
    verified = await asyncio.to_thread(verify_password, body_password, hashed)
    if not user or not verified or not user.is_active:
        _record_failure(key)
        raise HTTPException(status_code=401, detail="Invalid credentials")
    _failed.pop(key, None)
    return user


@router.post("/token")
async def login_form(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    user = await _authenticate(form_data.username, form_data.password, request, db)
    token = create_access_token({"sub": str(user.id)})
    db.add(_audit(db, user, "login", request))
    await db.commit()
    return {"access_token": token, "token_type": "bearer"}


@router.post("/login")
async def login_json(body: LoginBody, request: Request, db: AsyncSession = Depends(get_db)):
    user = await _authenticate(body.username, body.password, request, db)
    token = create_access_token({"sub": str(user.id)})
    db.add(_audit(db, user, "login", request))
    await db.commit()
    return {"access_token": token, "token_type": "bearer"}


@router.get("/me")
async def get_me(user: User = Depends(get_current_user)):
    return {
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
        "preferences": user.preferences or {},
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }