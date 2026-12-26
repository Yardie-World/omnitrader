import os
from pathlib import Path

# Configure a throwaway SQLite database *before* the app is imported.
TEST_DB = Path(__file__).resolve().parent / "test_omnitrader.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB.as_posix()}"
os.environ["ENABLE_LIVE_DATA"] = "false"
os.environ["SECRET_KEY"] = "test-secret-key-for-pytest-only-not-production"
os.environ["ENVIRONMENT"] = "test"
os.environ["ENABLE_CELERY"] = "false"
os.environ["MARKET_DATA_DB_CACHE"] = "false"
os.environ["RATE_LIMIT_ENABLED"] = "false"

import pytest  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _cleanup_db():
    yield
    try:
        TEST_DB.unlink(missing_ok=True)
    except Exception:
        pass
