from app.services.remote_base import RemoteService


class NautilusAdapter(RemoteService):
    name = "nautilus"
    url_setting = "NAUTILUS_URL"
    signal_path = "/api/v1/signal"
    start_path = "/api/v1/start"
    stop_path = "/api/v1/stop"
