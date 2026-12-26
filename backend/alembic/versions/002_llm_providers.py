"""llm provider registry

Adds ``llm_providers``: user-defined AI endpoints (any OpenAI-compatible API or
native Anthropic) with encrypted credentials.

Revision ID: 002
Revises: 001
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None

ID = sa.String(36)


def upgrade() -> None:
    op.create_table(
        "llm_providers",
        sa.Column("id", ID, primary_key=True),
        sa.Column("user_id", ID, nullable=False, index=True),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("label", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False, server_default="openai_compatible"),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("auth_style", sa.String(16), nullable=False, server_default="bearer"),
        sa.Column("auth_header", sa.String(64)),
        sa.Column("auth_prefix", sa.String(32)),
        sa.Column("api_key_enc", sa.Text),
        sa.Column("key_hint", sa.String(8)),
        sa.Column("headers_enc", sa.Text),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("last_test_ok", sa.Boolean),
        sa.Column("last_test_error", sa.String(300)),
        sa.Column("last_tested_at", sa.DateTime),
        sa.Column("created_at", sa.DateTime),
        sa.Column("updated_at", sa.DateTime),
        sa.UniqueConstraint("user_id", "name", name="uq_llm_provider_user_name"),
    )


def downgrade() -> None:
    op.drop_table("llm_providers")
