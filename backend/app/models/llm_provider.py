"""User-defined LLM provider connections.

A row represents one endpoint the user wants the agents to be able to call:
any OpenAI-compatible API (OpenAI, OpenRouter, Groq, DeepSeek, Together, xAI,
Perplexity, a local Ollama/LM Studio/vLLM server, a company gateway, ...) or a
native Anthropic endpoint. Credentials are stored encrypted (see
``app.services.provider_secrets``) and are never returned by the API.
"""
from sqlalchemy import Boolean, Column, DateTime, String, Text, UniqueConstraint

from app.db_base import Base
from app.models.types import GUID, new_id
from app.models.types import utcnow as _now

PROVIDER_KINDS = ("openai_compatible", "anthropic")
AUTH_STYLES = ("bearer", "header", "query", "none")


class LLMProvider(Base):
    __tablename__ = "llm_providers"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_llm_provider_user_name"),)

    id = Column(GUID, primary_key=True, default=new_id)
    user_id = Column(GUID, nullable=False, index=True)

    # Stable slug used by agents (config.llm_provider) and a display label.
    name = Column(String(32), nullable=False)
    label = Column(String(128), nullable=False)

    kind = Column(String(32), nullable=False, default="openai_compatible")
    base_url = Column(String(512), nullable=False)
    model = Column(String(200), nullable=False)

    auth_style = Column(String(16), nullable=False, default="bearer")
    auth_header = Column(String(64), default="")
    auth_prefix = Column(String(32), default="")

    api_key_enc = Column(Text, default="")
    key_hint = Column(String(8), default="")
    headers_enc = Column(Text, default="")

    enabled = Column(Boolean, default=True, nullable=False)
    is_default = Column(Boolean, default=False, nullable=False)

    last_test_ok = Column(Boolean)
    last_test_error = Column(String(300))
    last_tested_at = Column(DateTime)

    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
