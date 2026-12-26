from app.services.remote_base import RemoteService


class JesseClient(RemoteService):
    name = "jesse"
    url_setting = "JESSE_URL"
    signal_path = "/api/v1/signal"
    start_path = "/api/v1/start"
    stop_path = "/api/v1/stop"
