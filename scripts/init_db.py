"""Initialise the database schema (create all tables)."""
import asyncio
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

from app.database import init_models  # noqa: E402


def main() -> None:
    asyncio.run(init_models())
    print("Database initialised.")


if __name__ == "__main__":
    main()
