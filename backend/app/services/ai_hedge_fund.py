from app.services.base import BaseService


class AIHedgeFundService(BaseService):
    """AI hedge-fund style value + momentum sleeve.

    Always runs the built-in local engine. (``USE_EXTERNAL_AGENTS`` +
    ``AI_HEDGE_FUND_PATH`` only affect agents that implement an ``_external``
    runner, e.g. TradingAgents; this sleeve does not shell out.)
    """

    name = "ai_hedge_fund"
    remote = True
