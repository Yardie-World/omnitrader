"""initial schema

Revision ID: 001
Revises:
Create Date: 2026-09-08

Portable across SQLite and Postgres/TimescaleDB: string UUIDs and JSON columns.
"""
from alembic import op
import sqlalchemy as sa

revision = "001"
down_revision = None
branch_labels = None
depends_on = None

ID = sa.String(36)


def _id():
    return sa.Column("id", ID, primary_key=True)


def upgrade() -> None:
    op.create_table(
        "users",
        _id(),
        sa.Column("username", sa.String(64), unique=True, nullable=False, index=True),
        sa.Column("email", sa.String(128), unique=True, nullable=False),
        sa.Column("hashed_password", sa.String(256), nullable=False),
        sa.Column("full_name", sa.String(128)),
        sa.Column("is_active", sa.Boolean, server_default=sa.true()),
        sa.Column("is_superuser", sa.Boolean, server_default=sa.false()),
        sa.Column("preferences", sa.JSON),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
    )

    op.create_table(
        "positions",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("asset", sa.String(32), nullable=False, index=True),
        sa.Column("asset_class", sa.String(16), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Float, nullable=False),
        sa.Column("entry_price", sa.Float, nullable=False),
        sa.Column("current_price", sa.Float),
        sa.Column("unrealized_pnl", sa.Float, server_default="0"),
        sa.Column("realized_pnl", sa.Float, server_default="0"),
        sa.Column("stop_loss", sa.Float),
        sa.Column("take_profit", sa.Float),
        sa.Column("leverage", sa.Float, server_default="1"),
        sa.Column("exchange", sa.String(64)),
        sa.Column("agent_id", sa.String(64)),
        sa.Column("extra_data", sa.JSON),
        sa.Column("is_open", sa.Boolean, server_default=sa.true()),
        sa.Column("opened_at", sa.DateTime),
        sa.Column("closed_at", sa.DateTime),
    )

    op.create_table(
        "trades",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("position_id", ID, nullable=False, index=True),
        sa.Column("asset", sa.String(32), nullable=False),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Float, nullable=False),
        sa.Column("price", sa.Float, nullable=False),
        sa.Column("fee", sa.Float, server_default="0"),
        sa.Column("pnl", sa.Float, server_default="0"),
        sa.Column("exchange", sa.String(64)),
        sa.Column("executed_at", sa.DateTime),
    )

    op.create_table(
        "backtests",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("engine", sa.String(64), nullable=False),
        sa.Column("strategy", sa.String(128), nullable=False),
        sa.Column("start_date", sa.String(32), nullable=False),
        sa.Column("end_date", sa.String(32), nullable=False),
        sa.Column("initial_capital", sa.Float, nullable=False),
        sa.Column("assets", sa.JSON),
        sa.Column("params", sa.JSON),
        sa.Column("result", sa.JSON),
        sa.Column("status", sa.String(32), server_default="pending"),
        sa.Column("created_at", sa.DateTime),
        sa.Column("completed_at", sa.DateTime),
    )

    op.create_table(
        "agents",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("agent_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), server_default="idle"),
        sa.Column("config", sa.JSON),
        sa.Column("performance", sa.JSON),
        sa.Column("last_signal", sa.JSON),
        sa.Column("last_run", sa.DateTime),
        sa.Column("total_trades", sa.Integer, server_default="0"),
        sa.Column("win_rate", sa.Float),
        sa.Column("sharpe", sa.Float),
        sa.Column("max_drawdown", sa.Float),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
    )

    op.create_table(
        "signals",
        _id(),
        sa.Column("user_id", ID, index=True),
        sa.Column("agent_id", ID, index=True),
        sa.Column("symbol", sa.String(32), nullable=False, index=True),
        sa.Column("asset_class", sa.String(32), server_default="stock"),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("confidence", sa.Float, server_default="0"),
        sa.Column("score", sa.Float, server_default="0"),
        sa.Column("price", sa.Float, server_default="0"),
        sa.Column("components", sa.JSON),
        sa.Column("source", sa.String(48), server_default="ensemble"),
        sa.Column("created_at", sa.DateTime),
    )

    op.create_table(
        "orders",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("client_order_id", sa.String(64), index=True),
        sa.Column("broker_order_id", sa.String(64), index=True),
        sa.Column("broker", sa.String(32), server_default="paper"),
        sa.Column("symbol", sa.String(32), nullable=False, index=True),
        sa.Column("asset_class", sa.String(16), server_default="stock"),
        sa.Column("side", sa.String(8), nullable=False),
        sa.Column("order_type", sa.String(16), server_default="market"),
        sa.Column("quantity", sa.Float, nullable=False),
        sa.Column("limit_price", sa.Float),
        sa.Column("filled_quantity", sa.Float, server_default="0"),
        sa.Column("avg_fill_price", sa.Float, server_default="0"),
        sa.Column("status", sa.String(24), server_default="new"),
        sa.Column("reason", sa.String(256)),
        sa.Column("raw", sa.JSON),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
    )

    op.create_table(
        "system_state",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON),
        sa.Column("updated_at", sa.DateTime),
    )

    op.create_table(
        "sentiment_analyses",
        _id(),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("asset", sa.String(32), nullable=False, index=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("text", sa.String(1000)),
        sa.Column("label", sa.String(32)),
        sa.Column("score", sa.Float),
        sa.Column("compound", sa.Float),
        sa.Column("extra_data", sa.JSON),
        sa.Column("created_at", sa.DateTime),
    )

    op.create_table(
        "market_data_cache",
        _id(),
        sa.Column("symbol", sa.String(32), nullable=False, index=True),
        sa.Column("asset_class", sa.String(32), nullable=False),
        sa.Column("interval", sa.String(10), nullable=False),
        sa.Column("data", sa.JSON, nullable=False),
        sa.Column("fetched_at", sa.DateTime),
    )

    op.create_table(
        "audit_logs",
        _id(),
        sa.Column("user_id", ID, index=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("resource", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(64)),
        sa.Column("details", sa.JSON),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("user_agent", sa.String(256)),
        sa.Column("created_at", sa.DateTime),
    )


def downgrade() -> None:
    for table in (
        "audit_logs",
        "market_data_cache",
        "system_state",
        "sentiment_analyses",
        "orders",
        "signals",
        "agents",
        "backtests",
        "trades",
        "positions",
        "users",
    ):
        op.drop_table(table)
