from app.services.remote_base import RemoteService


class HummingbotClient(RemoteService):
    name = "hummingbot"
    url_setting = "HUMMINGBOT_URL"
    signal_path = "/api/v1/signal"
    start_path = "/api/v1/start"
    stop_path = "/api/v1/stop"
