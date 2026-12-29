"""products, order lines, quotes, bed state, thumbnails

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10

Every change is an added table or an added column, done with plain ``ALTER TABLE ... ADD
COLUMN``. No table is rebuilt: with foreign keys on, SQLite's ``DROP TABLE`` runs the
``ON DELETE`` actions of the tables that reference it, so a batch "move and copy" of ``jobs``
would silently clear ``print_runs.job_id``.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import print_farm_os.db.models

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("sku", sa.String(length=48), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("file_id", sa.Integer(), nullable=True),
        sa.Column("parts_per_plate", sa.Integer(), nullable=False),
        sa.Column("print_time_min", sa.Float(), nullable=True),
        sa.Column("filament_g", sa.Float(), nullable=True),
        sa.Column("materials", sa.JSON(), nullable=False),
        sa.Column("printer_models", sa.JSON(), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
        sa.Column("created_at", print_farm_os.db.models.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["print_files.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sku"),
    )
    op.create_table(
        "order_lines",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Float(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    # SQLite accepts a REFERENCES clause on an added column whose default is NULL.
    op.execute(
        "ALTER TABLE jobs ADD COLUMN order_line_id INTEGER "
        "REFERENCES order_lines (id) ON DELETE SET NULL"
    )
    op.add_column(
        "jobs",
        sa.Column("parts_per_plate", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.add_column("orders", sa.Column("tax_pct", sa.Float(), nullable=True))
    op.add_column(
        "orders",
        sa.Column("valid_until", print_farm_os.db.models.UTCDateTime(), nullable=True),
    )
    op.add_column("print_files", sa.Column("thumbnail", sa.Boolean(), nullable=True))
    op.add_column(
        "printers",
        sa.Column("bed_clear", sa.Boolean(), server_default=sa.text("1"), nullable=False),
    )
    # A printer that has printed before has never had its plate confirmed as removed.
    op.execute(
        "UPDATE printers SET bed_clear = 0 WHERE id IN (SELECT DISTINCT printer_id FROM print_runs)"
    )


def downgrade() -> None:
    raise NotImplementedError(
        "Print Farm OS does not downgrade its schema. To go back, restore the backup that was "
        "written to the data directory's backups folder before this migration ran."
    )
