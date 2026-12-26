"""AI provider connections and LLM reasoning endpoints.

Users can connect any OpenAI-compatible endpoint or a native Anthropic endpoint:
the provider registry stores base URL, model, auth style and an encrypted API
key. Presets exist for convenience; ``custom`` is a first-class option.
"""
from __future__ import annotations

import json
import logging
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.llm_provider import LLMProvider
from app.models.types import utcnow
from app.models.user import User
from app.routers.auth import get_current_user
from app.services.llm_client import LLMClient, ProviderConfig
from app.services.llm_providers import (
    AUTH_STYLES,
    KINDS,
    clean_api_key,
    get_catalog,
    private_endpoint_override,
    resolve_client,
    row_to_config,
    safe_error,
    serialize_row,
    slugify,
    validate_auth_fields,
    validate_base_url,
    validate_headers,
    validate_model,
    validate_name,
)
from app.services.local_engine import analyze_symbol
from app.services.provider_secrets import (
    SecretDecryptError,
    decrypt_secret,
    encrypt_secret,
    secret_hint,
)

logger = logging.getLogger(__name__)
router = APIRouter()


# --------------------------------------------------------------------------- #
# Schemas
# --------------------------------------------------------------------------- #
class ProviderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=128)
    name: Optional[str] = Field(default=None, max_length=32)
    kind: str = "openai_compatible"
    base_url: str = Field(min_length=1, max_length=512)
    model: str = Field(min_length=1, max_length=200)
    auth_style: str = "bearer"
    auth_header: str = Field(default="", max_length=64)
    auth_prefix: str = Field(default="", max_length=32)
    api_key: Optional[str] = Field(default=None, max_length=4096)
    extra_headers: Dict[str, str] = Field(default_factory=dict, max_length=20)
    enabled: bool = True
    is_default: bool = False


class ProviderPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Optional[str] = Field(default=None, min_length=1, max_length=128)
    kind: Optional[str] = None
    base_url: Optional[str] = Field(default=None, max_length=512)
    model: Optional[str] = Field(default=None, max_length=200)
    auth_style: Optional[str] = None
    auth_header: Optional[str] = Field(default=None, max_length=64)
    auth_prefix: Optional[str] = Field(default=None, max_length=32)
    api_key: Optional[str] = Field(default=None, max_length=4096)
    extra_headers: Optional[Dict[str, str]] = Field(default=None, max_length=20)
    enabled: Optional[bool] = None
    is_default: Optional[bool] = None


class AdHocPayload(ProviderPayload):
    provider_id: Optional[str] = None


class AnalyzeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(..., min_length=1, max_length=20, pattern=r"^[A-Za-z0-9][A-Za-z0-9./=\-]{0,19}$")
    horizon: str = Field(default="5d", max_length=8)
    provider: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=200)


def _bad_request(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _checked_common(
    kind: str,
    base_url: str,
    model: str,
    auth_style: str,
    *,
    allow_private: Optional[bool] = None,
) -> tuple[str, str, str]:
    if kind not in KINDS:
        raise _bad_request(f"kind must be one of {KINDS}")
    if auth_style not in AUTH_STYLES:
        raise _bad_request(f"auth_style must be one of {AUTH_STYLES}")
    try:
        return validate_base_url(base_url, allow_private=allow_private), validate_model(model), kind
    except ValueError as exc:
        raise _bad_request(str(exc))


async def _owned(db: AsyncSession, user: User, provider_id: str) -> LLMProvider:
    row = (
        await db.execute(
            select(LLMProvider).where(LLMProvider.id == provider_id, LLMProvider.user_id == user.id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Provider not found")
    return row


async def _clear_defaults(db: AsyncSession, user: User) -> None:
    await db.execute(update(LLMProvider).where(LLMProvider.user_id == user.id).values(is_default=False))


async def _ensure_default(db: AsyncSession, user: User) -> None:
    has_default = (
        await db.execute(
            select(LLMProvider.id).where(
                LLMProvider.user_id == user.id,
                LLMProvider.enabled.is_(True),
                LLMProvider.is_default.is_(True),
            ).limit(1)
        )
    ).first()
    if has_default:
        return
    candidate = (
        await db.execute(
            select(LLMProvider)
            .where(LLMProvider.user_id == user.id, LLMProvider.enabled.is_(True))
            .order_by(LLMProvider.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()
    if candidate:
        candidate.is_default = True


def _build_config(
    *,
    name: str,
    kind: str,
    base_url: str,
    model: str,
    api_key: str,
    auth_style: str,
    auth_header: str,
    auth_prefix: str,
    headers: Dict[str, str],
    allow_private: Optional[bool] = None,
) -> ProviderConfig:
    return ProviderConfig(
        name=name,
        kind=kind,
        base_url=base_url,
        model=model,
        api_key=api_key,
        auth_style=auth_style,
        auth_header=auth_header,
        auth_prefix=auth_prefix,
        extra_headers=headers,
        allow_private=allow_private,
    )


# --------------------------------------------------------------------------- #
# Catalog and status
# --------------------------------------------------------------------------- #
@router.get("/catalog")
async def catalog(user: User = Depends(get_current_user)):
    return {"providers": get_catalog()}


@router.get("/status")
async def llm_status(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(LLMProvider)
            .where(LLMProvider.user_id == user.id)
            .order_by(LLMProvider.is_default.desc(), LLMProvider.label)
        )
    ).scalars().all()
    default = next((r for r in rows if r.is_default and r.enabled), None)
    env_client = LLMClient()

    return {
        "provider": default.name if default else env_client.provider,
        "model": default.model if default else env_client.model,
        "available": bool(default) or env_client.available,
        "source": "saved" if default else "env",
        "env": {
            "provider": env_client.provider,
            "model": env_client.model,
            "available": env_client.available,
        },
        "providers": [
            {
                "id": str(r.id),
                "name": r.name,
                "label": r.label,
                "enabled": bool(r.enabled),
                "is_default": bool(r.is_default),
                "has_key": bool(r.api_key_enc),
            }
            for r in rows
        ],
    }


# --------------------------------------------------------------------------- #
# Provider CRUD
# --------------------------------------------------------------------------- #
@router.get("/providers")
async def list_providers(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    rows = (
        await db.execute(
            select(LLMProvider)
            .where(LLMProvider.user_id == user.id)
            .order_by(LLMProvider.is_default.desc(), LLMProvider.label)
        )
    ).scalars().all()
    env_client = LLMClient()
    return {
        "providers": [serialize_row(r) for r in rows],
        "env": {
            "provider": env_client.provider,
            "model": env_client.model,
            "available": env_client.available,
        },
    }


@router.post("/providers", status_code=201)
async def create_provider(
    body: ProviderPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        name = validate_name(body.name or slugify(body.label))
        base_url, model, kind = _checked_common(
            body.kind,
            body.base_url,
            body.model,
            body.auth_style,
            allow_private=private_endpoint_override(user),
        )
        headers = validate_headers(body.extra_headers)
        key = clean_api_key(body.api_key)
        auth_header, auth_prefix = validate_auth_fields(body.auth_style, body.auth_header, body.auth_prefix)
    except ValueError as exc:
        raise _bad_request(str(exc))

    exists = (
        await db.execute(
            select(LLMProvider.id).where(LLMProvider.user_id == user.id, LLMProvider.name == name)
        )
    ).first()
    if exists:
        raise HTTPException(409, f"A provider named '{name}' already exists")

    count = len((await db.execute(select(LLMProvider.id).where(LLMProvider.user_id == user.id))).all())
    make_default = bool(body.is_default) or count == 0
    if make_default:
        await _clear_defaults(db, user)

    row = LLMProvider(
        user_id=user.id,
        name=name,
        label=body.label.strip(),
        kind=kind,
        base_url=base_url,
        model=model,
        auth_style=body.auth_style,
        auth_header=auth_header,
        auth_prefix=auth_prefix,
        api_key_enc=encrypt_secret(key),
        key_hint=secret_hint(key),
        headers_enc=encrypt_secret(json.dumps(headers)) if headers else "",
        enabled=bool(body.enabled),
        is_default=make_default,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, f"A provider named '{name}' already exists")
    await db.refresh(row)
    return serialize_row(row)


@router.patch("/providers/{provider_id}")
async def update_provider(
    provider_id: str,
    body: ProviderPatch,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _owned(db, user, provider_id)
    provided = body.model_fields_set

    try:
        if "kind" in provided:
            if body.kind not in KINDS:
                raise ValueError(f"kind must be one of {KINDS}")
            row.kind = body.kind
        if "base_url" in provided:
            row.base_url = validate_base_url(
                body.base_url or "", allow_private=private_endpoint_override(user)
            )
        if "model" in provided:
            row.model = validate_model(body.model or "")
        if "auth_style" in provided:
            if body.auth_style not in AUTH_STYLES:
                raise ValueError(f"auth_style must be one of {AUTH_STYLES}")
            row.auth_style = body.auth_style
        if "auth_header" in provided:
            row.auth_header = (body.auth_header or "").strip()
        if "auth_prefix" in provided:
            row.auth_prefix = body.auth_prefix or ""
        # Validate the *resulting* auth fields so the style and header stay
        # consistent regardless of which subset of fields this PATCH sends.
        header_value, prefix_value = validate_auth_fields(row.auth_style, row.auth_header, row.auth_prefix)
        row.auth_header = header_value
        row.auth_prefix = prefix_value
        if "extra_headers" in provided:
            headers = validate_headers(body.extra_headers or {})
            row.headers_enc = encrypt_secret(json.dumps(headers)) if headers else ""
        if "label" in provided and body.label:
            row.label = body.label.strip()
        if "enabled" in provided and body.enabled is not None:
            row.enabled = bool(body.enabled)
        if "api_key" in provided:
            key = clean_api_key(body.api_key)
            row.api_key_enc = encrypt_secret(key)
            row.key_hint = secret_hint(key)
            row.last_test_ok = None
            row.last_test_error = None
    except ValueError as exc:
        raise _bad_request(str(exc))

    if "is_default" in provided and body.is_default:
        await _clear_defaults(db, user)
        row.is_default = True
        row.enabled = True
    elif "is_default" in provided and body.is_default is False:
        row.is_default = False

    # A disabled provider must not stay the default: otherwise the default
    # points at a dead endpoint and promoting another row leaves two defaults.
    if not row.enabled and row.is_default:
        row.is_default = False

    await db.commit()
    await db.refresh(row)
    await _ensure_default(db, user)
    await db.commit()
    return serialize_row(row)


@router.delete("/providers/{provider_id}")
async def delete_provider(
    provider_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _owned(db, user, provider_id)
    was_default = bool(row.is_default)
    await db.delete(row)
    await db.commit()
    if was_default:
        await _ensure_default(db, user)
        await db.commit()
    return {"status": "deleted", "id": provider_id}


@router.post("/providers/{provider_id}/default")
async def make_default(
    provider_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _owned(db, user, provider_id)
    await _clear_defaults(db, user)
    row.is_default = True
    row.enabled = True
    await db.commit()
    await db.refresh(row)
    return serialize_row(row)


# --------------------------------------------------------------------------- #
# Testing and model discovery
# --------------------------------------------------------------------------- #
@router.post("/providers/{provider_id}/test")
async def test_provider(
    provider_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _owned(db, user, provider_id)
    try:
        cfg = row_to_config(row, allow_private=private_endpoint_override(user))
    except SecretDecryptError as exc:
        raise HTTPException(409, f"{exc}. Re-enter the API key for '{row.name}'.")

    client = LLMClient(config=cfg)
    try:
        result = await client.test_connection()
        row.last_test_ok = True
        row.last_test_error = None
    except Exception as exc:  # provider errors are user-facing, not 500s
        message = safe_error(exc, cfg.api_key)
        row.last_test_ok = False
        row.last_test_error = message
        result = {"ok": False, "error": message}
    row.last_tested_at = utcnow()
    await db.commit()
    return result


def _adhoc_config(
    body: AdHocPayload,
    stored: Optional[LLMProvider],
    *,
    allow_private: Optional[bool] = None,
) -> tuple[ProviderConfig, str]:
    base_url, model, kind = _checked_common(
        body.kind,
        body.base_url,
        body.model,
        body.auth_style,
        allow_private=allow_private,
    )
    try:
        headers = validate_headers(body.extra_headers)
        key = clean_api_key(body.api_key)
        auth_header, auth_prefix = validate_auth_fields(body.auth_style, body.auth_header, body.auth_prefix)
    except ValueError as exc:
        raise _bad_request(str(exc))

    if stored is not None:
        if not key and stored.api_key_enc:
            key = decrypt_secret(stored.api_key_enc)
        if not headers and stored.headers_enc:
            try:
                headers = validate_headers(json.loads(decrypt_secret(stored.headers_enc)))
            except SecretDecryptError:
                raise
            except (ValueError, json.JSONDecodeError) as exc:
                raise SecretDecryptError("Stored extra headers are invalid; re-enter them") from exc

    if body.auth_style != "none" and not key:
        raise _bad_request("API key is required for this auth style")

    cfg = _build_config(
        name=slugify(body.label),
        kind=kind,
        base_url=base_url,
        model=model,
        api_key=key,
        auth_style=body.auth_style,
        auth_header=auth_header,
        auth_prefix=auth_prefix,
        headers=headers,
        allow_private=allow_private,
    )
    return cfg, key


@router.post("/test")
async def test_adhoc(
    body: AdHocPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stored = await _owned(db, user, body.provider_id) if body.provider_id else None
    try:
        cfg, key = _adhoc_config(body, stored, allow_private=private_endpoint_override(user))
    except SecretDecryptError as exc:
        raise HTTPException(409, f"{exc}. Re-enter the API key.")

    try:
        return await LLMClient(config=cfg).test_connection()
    except Exception as exc:
        return {"ok": False, "error": safe_error(exc, key)}


@router.post("/probe")
async def probe_models(
    body: AdHocPayload,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stored = await _owned(db, user, body.provider_id) if body.provider_id else None
    try:
        cfg, key = _adhoc_config(body, stored, allow_private=private_endpoint_override(user))
    except SecretDecryptError as exc:
        raise HTTPException(409, f"{exc}. Re-enter the API key.")

    try:
        models = await LLMClient(config=cfg).list_models()
        return {"models": models, "count": len(models)}
    except Exception as exc:
        return {"models": [], "count": 0, "error": safe_error(exc, key)}


@router.get("/providers/{provider_id}/models")
async def provider_models(
    provider_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    row = await _owned(db, user, provider_id)
    try:
        cfg = row_to_config(row, allow_private=private_endpoint_override(user))
    except SecretDecryptError as exc:
        raise HTTPException(409, f"{exc}. Re-enter the API key for '{row.name}'.")

    try:
        models = await LLMClient(config=cfg).list_models()
        return {"models": models, "count": len(models)}
    except Exception as exc:
        return {"models": [], "count": 0, "error": safe_error(exc, cfg.api_key)}


# --------------------------------------------------------------------------- #
# Reasoning
# --------------------------------------------------------------------------- #
def _macro_response_block(analysis: dict) -> dict:
    macro = analysis.get("macro_research") if isinstance(analysis, dict) else None
    if isinstance(macro, dict):
        return macro
    return {
        "available": False,
        "status": "macro_data_unavailable",
        "regime": "unknown",
        "regime_score": 0.0,
        "regime_confidence": 0.0,
        "bias": 0.0,
        "bias_confidence": 0.0,
        "bias_profile": "unknown",
        "drivers": [],
        "coverage": {},
        "provenance": {},
        "insufficient_reason": "macro_research_missing",
    }


@router.post("/analyze")
async def llm_analyze(
    body: AnalyzeBody,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        client, source = await resolve_client(
            db, user.id, body.provider, allow_private=private_endpoint_override(user)
        )
    except SecretDecryptError as exc:
        raise HTTPException(409, f"{exc}. Re-enter the API key.")
    except LookupError:
        raise HTTPException(404, f"Provider '{body.provider}' not found")

    if body.model:
        client.model = body.model
    if not client.available:
        hint = (
            f"No API key for provider '{source}'"
            if source != "env"
            else "No LLM provider configured. Add one under Settings -> AI Providers, or set an API key in .env."
        )
        raise HTTPException(400, hint)

    analysis = await analyze_symbol(body.symbol, {})
    try:
        result = await client.analyze_symbol(body.symbol.upper(), analysis)
    except Exception as exc:
        raise HTTPException(502, f"LLM request failed: {safe_error(exc, client.api_key)}")

    macro_block = _macro_response_block(analysis)
    return {
        "symbol": body.symbol.upper(),
        "provider": result.get("provider"),
        "model": result.get("model"),
        "source": source,
        "decision": result.get("parsed"),
        "engine_signal": {
            "action": analysis.get("action"),
            "confidence": analysis.get("confidence"),
            "score": analysis.get("score"),
            "macro_score": analysis.get("macro_score", 0.0),
            "macro_delta": analysis.get("macro_delta", 0.0),
            "macro_applied": analysis.get("macro_applied", False),
            "macro_weight": analysis.get("macro_weight", 0.0),
        },
        "macro_research": macro_block,
    }
