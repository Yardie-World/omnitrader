import logging
import os

import structlog

from app.config import get_settings
from app.utils.security import mask_secret


class _RedactFilter(logging.Filter):
    """Scrub API keys / bearer tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = mask_secret(record.msg)
            # Lazy ``%``-style arguments are interpolated later, so they must be
            # scrubbed too (otherwise ``log.info("key=%s", secret)`` leaks it).
            if record.args:
                if isinstance(record.args, dict):
                    record.args = {
                        k: (mask_secret(v) if isinstance(v, str) else v)
                        for k, v in record.args.items()
                    }
                elif isinstance(record.args, tuple):
                    record.args = tuple(
                        mask_secret(a) if isinstance(a, str) else a for a in record.args
                    )
        except Exception:
            pass
        return True


def setup_logging() -> None:
    settings = get_settings()
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    timestamper = structlog.processors.TimeStamper(fmt="iso")
    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            structlog.stdlib.add_logger_name,
            structlog.stdlib.add_log_level,
            structlog.stdlib.PositionalArgumentsFormatter(),
            timestamper,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.UnicodeDecoder(),
            structlog.processors.JSONRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(_RedactFilter())

    # Keep third-party libraries from flooding the logs.
    for noisy in ("aiosqlite", "asyncio", "httpx", "httpcore", "sqlalchemy.engine", "celery"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
