"""Release 1.0: agent queues, agent replies, articles, feedback, refresh tokens, dedup.

Author: Jacob Wills-Brennan
Revision ID: 0002_release_1_0
Revises: 0001_alpha_schema
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_release_1_0"
down_revision: str | None = "0001_alpha_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("display_name", sa.String(100), nullable=True))
        batch.add_column(
            sa.Column("queues", sa.JSON(), nullable=False, server_default=sa.text("'[]'"))
        )

    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("title", sa.String(120), nullable=True))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("messages") as batch:
        batch.add_column(sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("author_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("client_request_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("reply_to_id", sa.String(36), nullable=True))
        batch.add_column(
            sa.Column("escalated", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("escalation_reason", sa.String(100), nullable=True))
        batch.add_column(sa.Column("ticket_id", sa.String(36), nullable=True))
        batch.add_column(sa.Column("intent", sa.String(50), nullable=True))
        batch.add_column(sa.Column("generated_by", sa.String(20), nullable=True))
        batch.add_column(sa.Column("latency_ms", sa.Float(), nullable=True))
        batch.create_foreign_key("fk_messages_author_id_users", "users", ["author_id"], ["id"])
        batch.create_foreign_key(
            "fk_messages_reply_to_id_messages", "messages", ["reply_to_id"], ["id"]
        )
        batch.create_unique_constraint("uq_messages_client_request_id", ["client_request_id"])

    with op.batch_alter_table("tickets") as batch:
        batch.add_column(
            sa.Column("queue", sa.String(20), nullable=False, server_default="general")
        )
        batch.add_column(
            sa.Column("priority", sa.String(10), nullable=False, server_default="normal")
        )
        batch.add_column(sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_tickets_queue", "tickets", ["queue"])
    # Added to the models late in the Alpha, so some Alpha databases already have them.
    op.create_index("ix_tickets_status", "tickets", ["status"], if_not_exists=True)
    op.create_index("ix_tickets_created_at", "tickets", ["created_at"], if_not_exists=True)

    op.create_table(
        "articles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("questions", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("supersedes_id", sa.String(36), sa.ForeignKey("articles.id"), nullable=True),
        sa.Column("created_by_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("approved_by_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_articles_status", "articles", ["status"])

    op.create_table(
        "feedback",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("message_id", sa.String(36), sa.ForeignKey("messages.id"), nullable=False),
        sa.Column("customer_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("rating", sa.String(20), nullable=False),
        sa.Column("comment", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("message_id", name="uq_feedback_message_id"),
    )
    op.create_index("ix_feedback_message_id", "feedback", ["message_id"])

    op.create_table(
        "refresh_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_index("ix_refresh_tokens_token_hash", "refresh_tokens", ["token_hash"], unique=True)


def downgrade() -> None:
    op.drop_table("refresh_tokens")
    op.drop_table("feedback")
    op.drop_table("articles")
    op.drop_index("ix_tickets_queue", "tickets")
    with op.batch_alter_table("tickets") as batch:
        batch.drop_column("resolved_at")
        batch.drop_column("priority")
        batch.drop_column("queue")
    with op.batch_alter_table("messages") as batch:
        batch.drop_constraint("uq_messages_client_request_id", type_="unique")
        batch.drop_constraint("fk_messages_reply_to_id_messages", type_="foreignkey")
        batch.drop_constraint("fk_messages_author_id_users", type_="foreignkey")
        for column in (
            "latency_ms",
            "generated_by",
            "intent",
            "ticket_id",
            "escalation_reason",
            "escalated",
            "reply_to_id",
            "client_request_id",
            "author_id",
            "sequence",
        ):
            batch.drop_column(column)
    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("updated_at")
        batch.drop_column("title")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("queues")
        batch.drop_column("display_name")
