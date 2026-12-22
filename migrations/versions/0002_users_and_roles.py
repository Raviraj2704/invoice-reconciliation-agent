"""users, roles, and who uploaded or decided each invoice

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("username", sa.Text, nullable=False, unique=True),
        sa.Column("full_name", sa.Text, nullable=False),
        sa.Column("password_hash", sa.Text, nullable=False),
        sa.Column("role", sa.Text, nullable=False),
        sa.Column("is_active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.CheckConstraint("role IN ('reviewer', 'admin')", name="ck_users_role"),
    )
    op.add_column("invoices", sa.Column("uploaded_by_user_id", sa.Integer, sa.ForeignKey("users.id")))
    op.add_column("decisions", sa.Column("decided_by_user_id", sa.Integer, sa.ForeignKey("users.id")))
    op.add_column("audit_log", sa.Column("actor_user_id", sa.Integer, sa.ForeignKey("users.id")))


def downgrade():
    op.drop_column("audit_log", "actor_user_id")
    op.drop_column("decisions", "decided_by_user_id")
    op.drop_column("invoices", "uploaded_by_user_id")
    op.drop_table("users")