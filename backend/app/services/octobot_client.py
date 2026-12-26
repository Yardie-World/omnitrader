from app.services.remote_base import RemoteService


class OctobotClient(RemoteService):
    name = "octobot"
    url_setting = "OCTOBOT_URL"
    signal_path = "/api/v1/signal"
    start_path = "/api/v1/start"
    stop_path = "/api/v1/stop"
