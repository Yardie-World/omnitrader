"""Portable column helpers shared by all ORM models.

Identifiers are stored as fixed-width strings (UUID4) so the same schema works
identically on SQLite and Postgres/TimescaleDB, and string comparisons in
routers never need dialect-specific casting.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import String


def new_id() -> str:
    return str(uuid.uuid4())


# Fixed-width string identifier column type.
GUID = String(36)


def utcnow() -> datetime:
    return datetime.utcnow()


__all__ = ["new_id", "GUID", "utcnow"]
