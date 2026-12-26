"""Seed OmniTrader AI with an admin user and a starter agent fleet.

    python -m scripts.seed_db

The admin password is taken from ``OMNITRADER_ADMIN_PASSWORD`` when set;
otherwise a random password is generated and printed once at creation time.
"""
from __future__ import annotations

import asyncio
import os
import secrets
import string

from sqlalchemy import select

from app.database import AsyncSessionLocal, init_models
from app.models.agent import Agent
from app.models.user import User
from app.utils.security import hash_password

ADMIN_USERNAME = "admin"

SAMPLE_AGENTS = [
    ("Ensemble Alpha", "ensemble", {"symbol": "AAPL", "min_confidence": 0.3}),
    ("TradingAgents Research", "tradingagents", {"tickers": ["AAPL", "NVDA"]}),
    ("Qlib Factor Engine", "qlib", {"symbol": "SPY"}),
    ("Crypto Momentum", "ensemble", {"symbol": "BTC/USDT"}),
    ("Forex Ensemble", "ensemble", {"symbol": "EURUSD"}),
]


def _generate_password() -> str:
    alphabet = string.ascii_letters + string.digits
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(24))
        if any(ch.isalpha() for ch in password) and any(ch.isdigit() for ch in password):
            return password


async def seed() -> None:
    await init_models()
    generated_password: str | None = None
    created_admin = False
    async with AsyncSessionLocal() as db:
        existing = await db.execute(select(User).where(User.username == ADMIN_USERNAME))
        admin = existing.scalar_one_or_none()
        if admin is None:
            env_password = os.getenv("OMNITRADER_ADMIN_PASSWORD", "")
            password = env_password or _generate_password()
            if not env_password:
                generated_password = password
            admin = User(
                username=ADMIN_USERNAME,
                email="admin@omnitrader.ai",
                hashed_password=hash_password(password),
                full_name="Administrator",
                is_superuser=True,
                is_active=True,
            )
            db.add(admin)
            await db.flush()
            created_admin = True
            print(f"Created admin user ({ADMIN_USERNAME}).")
            if generated_password:
                print(f"Generated admin password: {generated_password}")
                print("Store it now; it will not be shown again.")
            else:
                print("Admin password taken from OMNITRADER_ADMIN_PASSWORD.")
        else:
            print("Admin user already exists.")

        have = await db.execute(select(Agent).where(Agent.user_id == admin.id))
        if have.scalars().first() is None:
            for name, agent_type, config in SAMPLE_AGENTS:
                db.add(Agent(user_id=admin.id, name=name, agent_type=agent_type, config=config, status="idle"))
            print(f"Seeded {len(SAMPLE_AGENTS)} starter agents.")
        else:
            print("Agents already present.")

        await db.commit()

    print("\nSeed complete.")
    if created_admin:
        print(f"   Login: {ADMIN_USERNAME}")
        if generated_password:
            print(f"   Password: {generated_password}")
            print("   Change this password immediately after first login.")
        else:
            print("   Password: (value of OMNITRADER_ADMIN_PASSWORD)")


if __name__ == "__main__":
    asyncio.run(seed())
