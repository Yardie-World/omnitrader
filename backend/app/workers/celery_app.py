from app.config import get_settings

settings = get_settings()

try:  # Celery is optional; the platform runs without a broker.
    from celery import Celery

    celery_app = Celery(
        "omnitrader",
        broker=settings.CELERY_BROKER_URL,
        backend=settings.CELERY_RESULT_BACKEND,
        include=["app.workers.tasks", "app.workers.periodic_tasks"],
    )
    celery_app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_track_started=True,
        task_time_limit=3600,
        worker_prefetch_multiplier=1,
    )
    celery_app.conf.beat_schedule = {
        "update_market_cache": {
            "task": "app.workers.periodic_tasks.update_market_cache",
            "schedule": 300.0,
        },
        "daily_scan": {
            "task": "app.workers.periodic_tasks.daily_market_scan",
            "schedule": 86400.0,
        },
        "retrain_models": {
            "task": "app.workers.tasks.retrain_models",
            "schedule": 7 * 86400.0,
        },
        "drift_check": {
            "task": "app.workers.tasks.drift_check",
            "schedule": 86400.0,
        },
    }
except Exception:  # pragma: no cover
    celery_app = None
