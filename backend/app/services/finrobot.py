from app.services.remote_base import RemoteService


class FinRobotService(RemoteService):
    name = "finrobot"
    url_setting = "FINROBOT_URL"
    signal_path = "/analyze"
    timeout = 120.0
