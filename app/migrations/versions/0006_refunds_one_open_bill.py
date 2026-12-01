"""refunds, one open bill per table

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-01 02:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel  # noqa: F401


revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OPEN = sa.text("status = 'open'")


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        # New enum values (PostgreSQL 12+ allows this inside a transaction, as long as the
        # same transaction doesn't use them, and nothing below does).
        op.execute("ALTER TYPE orderstatus ADD VALUE IF NOT EXISTS 'refunded'")
        op.execute("ALTER TYPE auditkind ADD VALUE IF NOT EXISTS 'refund'")

    with op.batch_alter_table('order', schema=None) as batch_op:
        batch_op.add_column(sa.Column('refunded_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True))
        batch_op.add_column(sa.Column('refunded_by', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('refund_reason', sqlmodel.sql.sqltypes.AutoString(), nullable=False,
                                      server_default=''))
        batch_op.create_foreign_key('fk_order_refunded_by_user', 'user', ['refunded_by'], ['id'])
        if bind.dialect.name != "postgresql":  # SQLite stores enums as VARCHAR(longest value)
            batch_op.alter_column('status', existing_type=sa.VARCHAR(length=4),
                                  type_=sa.Enum('open', 'paid', 'void', 'refunded', name='orderstatus'),
                                  existing_nullable=False)

    # Before the unique index: if a table somehow already has two open bills (possible before
    # this guard), keep the oldest on the table and move the others to the takeaway/delivery
    # list with a note. Nothing is deleted; staff can still finish or void them.
    dupes = bind.execute(sa.text(
        'SELECT id, table_id FROM "order" WHERE status = \'open\' AND table_id IS NOT NULL ORDER BY table_id, id'
    )).all()
    seen: set[int] = set()
    for order_id, table_id in dupes:
        if table_id in seen:
            bind.execute(sa.text('UPDATE "order" SET table_id = NULL, note = :note WHERE id = :id'),
                         {"id": order_id, "note": f"Was a second open bill on table id {table_id}"})
        seen.add(table_id)

    with op.batch_alter_table('order', schema=None) as batch_op:
        batch_op.create_index('uq_order_open_table', ['table_id'], unique=True, sqlite_where=OPEN,
                              postgresql_where=OPEN)


def downgrade() -> None:
    with op.batch_alter_table('order', schema=None) as batch_op:
        batch_op.drop_index('uq_order_open_table')
        batch_op.drop_constraint('fk_order_refunded_by_user', type_='foreignkey')
        batch_op.drop_column('refund_reason')
        batch_op.drop_column('refunded_by')
        batch_op.drop_column('refunded_at')
    # PostgreSQL can't drop enum values; 'refunded' and 'refund' stay unused.
