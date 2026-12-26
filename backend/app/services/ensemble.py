from app.services.base import BaseService


class EnsembleService(BaseService):
    """Flagship engine: weighted blend of every sleeve with risk control."""

    name = "ensemble"
    remote = False

    async def get_signal(self, symbol: str, config: dict | None = None):
        config = config or {}
        result = await super().get_signal(symbol, config)
        # Gate by confidence: only expose actionable signals above threshold.
        min_conf = float(config.get("min_confidence", 0.0))
        if result.get("confidence", 0.0) < min_conf:
            result["action"] = "HOLD"
            result["gated"] = True
        result["source"] = self.name
        return result


class FinRLService(BaseService):
    """Reinforcement-learning sleeve (local proxy when no trained policy)."""

    name = "finrl"
    remote = False
