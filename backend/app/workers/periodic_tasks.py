import logging

from app.workers.celery_app import celery_app
from app.workers.tasks import _scan_markets

logger = logging.getLogger(__name__)

if celery_app is not None:

    @celery_app.task(name="app.workers.periodic_tasks.update_market_cache")
    def update_market_cache():
        from asgiref.sync import async_to_sync

        return async_to_sync(_scan_markets)()

    @celery_app.task(name="app.workers.periodic_tasks.daily_market_scan")
    def daily_market_scan():
        from asgiref.sync import async_to_sync

        return async_to_sync(_scan_markets)()
