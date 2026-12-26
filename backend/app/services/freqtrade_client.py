from app.services.remote_base import RemoteService


class FreqtradeClient(RemoteService):
    name = "freqai"
    url_setting = "FREQTRADE_URL"
    signal_path = "/api/v1/freqai/prediction"
    start_path = "/api/v1/start"
    stop_path = "/api/v1/stop"
