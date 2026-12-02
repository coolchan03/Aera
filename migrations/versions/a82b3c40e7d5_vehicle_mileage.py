"""Add nonposting vehicle mileage evidence and existing expense links.

Revision ID: a82b3c40e7d5
Revises: a81b2f39d6c4
"""
import sqlalchemy as sa
from alembic import op

revision = 'a82b3c40e7d5'
down_revision = 'a81b2f39d6c4'
branch_labels = None
depends_on = None


def upgrade():
    # Initial installs may have the latest ORM schema already. The upstream
    # migration chain follows this table-presence convention for new tables.
    present = set(sa.inspect(op.get_bind()).get_table_names())
    if 'vehicles' not in present:
        op.create_table('vehicles',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('record_id', sa.String(36), nullable=False, unique=True),
            sa.Column('name', sa.String(200), nullable=False),
            sa.Column('description', sa.Text(), nullable=False),
            sa.Column('active', sa.Boolean(), server_default=sa.true(), nullable=False),
            sa.Column('revision', sa.Integer(), server_default='1', nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    if 'vehicle_trips' not in present:
        op.create_table('vehicle_trips',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('record_id', sa.String(36), nullable=False, unique=True),
            sa.Column('vehicle_id', sa.Integer(), sa.ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('trip_date', sa.Date(), nullable=False),
            sa.Column('start_units', sa.Integer(), nullable=False),
            sa.Column('end_units', sa.Integer(), nullable=False),
            sa.Column('category', sa.String(12), nullable=False),
            sa.Column('purpose', sa.Text(), nullable=False),
            sa.Column('origin', sa.String(200), nullable=False),
            sa.Column('destination', sa.String(200), nullable=False),
            sa.Column('revision', sa.Integer(), server_default='1', nullable=False),
            sa.Column('voided', sa.Boolean(), server_default=sa.false(), nullable=False),
            sa.Column('void_reason', sa.Text()),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint('start_units >= 0 AND end_units > start_units AND end_units <= 999999999', name='ck_vehicle_trip_odometer'),
            sa.CheckConstraint("category IN ('business','personal','commuting','other')", name='ck_vehicle_trip_category'),
            sa.CheckConstraint('revision >= 1', name='ck_vehicle_trip_revision'))
        op.create_index('ix_vehicle_trips_vehicle_id', 'vehicle_trips', ['vehicle_id'])
        op.create_index('ix_vehicle_trips_trip_date', 'vehicle_trips', ['trip_date'])
    if 'vehicle_annual_odometers' not in present:
        op.create_table('vehicle_annual_odometers',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('vehicle_id', sa.Integer(), sa.ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('year', sa.Integer(), nullable=False),
            sa.Column('opening_units', sa.Integer(), nullable=False),
            sa.Column('closing_units', sa.Integer(), nullable=False),
            sa.Column('revision', sa.Integer(), server_default='1', nullable=False),
            sa.UniqueConstraint('vehicle_id','year',name='uq_vehicle_annual_year'),
            sa.CheckConstraint('year >= 1900 AND year <= 2199', name='ck_vehicle_annual_year'),
            sa.CheckConstraint('opening_units >= 0 AND closing_units >= opening_units AND closing_units <= 999999999', name='ck_vehicle_annual_odometer'),
            sa.CheckConstraint('revision >= 1', name='ck_vehicle_annual_revision'))
        op.create_index('ix_vehicle_annual_odometers_vehicle_id','vehicle_annual_odometers',['vehicle_id'])
    if 'vehicle_expense_links' not in present:
        op.create_table('vehicle_expense_links',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('vehicle_id', sa.Integer(), sa.ForeignKey('vehicles.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('record_id', sa.String(36), nullable=False, unique=True),
            sa.Column('source_line_id', sa.Integer(), nullable=False),
            sa.Column('claimed_line_id', sa.Integer(), nullable=True, unique=True),
            sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('source_transaction_id', sa.Integer(), nullable=False),
            sa.Column('source_date', sa.Date(), nullable=False),
            sa.Column('source_hash', sa.String(64), nullable=False),
            sa.Column('source_amount', sa.Numeric(15,2), nullable=False),
            sa.Column('category', sa.String(20), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint('(claimed_line_id IS NOT NULL AND claimed_line_id = source_line_id AND revoked_at IS NULL) OR (claimed_line_id IS NULL AND revoked_at IS NOT NULL)', name='ck_vehicle_expense_claim'),
            sa.CheckConstraint("category IN ('fuel','maintenance','insurance','registration','interest','parking_tolls','lease','other')",name='ck_vehicle_expense_category'))
        op.create_index('ix_vehicle_expense_links_vehicle_id','vehicle_expense_links',['vehicle_id'])
        op.create_index('ix_vehicle_expense_links_source_date','vehicle_expense_links',['source_date'])


def downgrade():
    # A downgrade is deliberately refused if it would destroy user evidence.
    tables=('vehicle_expense_links','vehicle_annual_odometers','vehicle_trips','vehicles')
    conn=op.get_bind()
    present=set(sa.inspect(conn).get_table_names())
    for table in tables:
        if table in present and conn.execute(sa.text(f'SELECT COUNT(*) FROM {table}')).scalar_one():
            raise RuntimeError('Vehicle evidence exists. Restore the pre-migration backup instead of downgrading.')
    for table in tables:
        if table in present:
            op.drop_table(table)
