from app.services.remote_base import RemoteService


class VibeTradingService(RemoteService):
    name = "vibe_trading"
    url_setting = "VIBE_TRADING_URL"
    signal_path = "/signal"
