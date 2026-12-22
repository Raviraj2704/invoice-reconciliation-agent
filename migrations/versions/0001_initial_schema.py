"""initial schema

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

MONEY = sa.Numeric(14, 2)
NOW = sa.text("now()")


def upgrade():
    op.create_table(
        "vendors",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.Text, nullable=False, unique=True),
        sa.Column("email", sa.Text),
    )
    op.create_table(
        "purchase_orders",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("po_number", sa.Text, nullable=False, unique=True),
        sa.Column("vendor_id", sa.Integer, sa.ForeignKey("vendors.id"), nullable=False),
        sa.Column("order_date", sa.Date),
    )
    op.create_table(
        "po_lines",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("po_id", sa.Integer, sa.ForeignKey("purchase_orders.id"), nullable=False),
        sa.Column("item", sa.Text, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
    )
    op.create_table(
        "delivery_receipts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("po_id", sa.Integer, sa.ForeignKey("purchase_orders.id"), nullable=False),
        sa.Column("received_date", sa.Date),
    )
    op.create_table(
        "receipt_lines",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("receipt_id", sa.Integer, sa.ForeignKey("delivery_receipts.id"), nullable=False),
        sa.Column("item", sa.Text, nullable=False),
        sa.Column("quantity_received", sa.Integer, nullable=False),
    )
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_number", sa.Text, nullable=False),
        sa.Column("vendor_id", sa.Integer, sa.ForeignKey("vendors.id")),
        sa.Column("po_number", sa.Text),
        sa.Column("invoice_date", sa.Date),
        sa.Column("tax", MONEY),
        sa.Column("total", MONEY),
        sa.Column("source_file", sa.Text),
        sa.UniqueConstraint("vendor_id", "invoice_number", name="uq_invoice_per_vendor"),
    )
    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("item", sa.Text, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
    )
    op.create_table(
        "decisions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("flags", sa.Text),
        sa.Column("explanation", sa.Text),
        sa.Column("decided_by", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer),
        sa.Column("step", sa.Text),
        sa.Column("detail", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=NOW),
    )


def downgrade():
    for table in ("audit_log", "decisions", "invoice_lines", "invoices",
                  "receipt_lines", "delivery_receipts", "po_lines",
                  "purchase_orders", "vendors"):
        op.drop_table(table)