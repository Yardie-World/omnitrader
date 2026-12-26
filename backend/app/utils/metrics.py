from prometheus_client import Counter, Histogram, Gauge

request_counter = Counter('http_requests_total', 'Total HTTP requests', ['method', 'endpoint'])
request_duration = Histogram(
    'http_request_duration_seconds',
    'HTTP request duration',
    ['method', 'endpoint'],
    # Buckets tuned so slow endpoints (the 200s-class regression) are obvious.
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60),
)
active_agents = Gauge('active_agents', 'Number of active agents')
trade_counter = Counter('trades_total', 'Total trades executed', ['asset', 'side'])
# Keyed market-data provider failures/timeouts (drives cooldown + alerting).
provider_failures = Counter('provider_failures_total', 'Keyed provider failures (timeout/error)', ['provider'])
orders_total = Counter('orders_placed_total', 'Orders placed via the execution API', ['broker', 'status'])


def track_request(method: str, endpoint: str) -> None:
    request_counter.labels(method=method, endpoint=endpoint).inc()


def track_request_duration(method: str, endpoint: str, duration: float) -> None:
    request_duration.labels(method=method, endpoint=endpoint).observe(duration)


def track_trade(asset: str, side: str) -> None:
    trade_counter.labels(asset=asset, side=side).inc()


def track_provider_failure(provider: str) -> None:
    provider_failures.labels(provider=provider).inc()


def track_order(broker: str, status: str) -> None:
    orders_total.labels(broker=broker, status=status).inc()
