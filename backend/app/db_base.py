"""Declarative base, isolated from the async engine so tooling (Alembic,
scripts, tests) can import models without creating a database engine.
"""
from sqlalchemy.orm import declarative_base

Base = declarative_base()

__all__ = ["Base"]
