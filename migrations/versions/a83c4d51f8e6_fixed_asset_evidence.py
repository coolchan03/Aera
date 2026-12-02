"""Add nonposting fixed asset tax evidence and component links.

Revision ID: a83c4d51f8e6
Revises: a82b3c40e7d5
"""
import sqlalchemy as sa
from alembic import op

revision = 'a83c4d51f8e6'
down_revision = 'a82b3c40e7d5'
branch_labels = None
depends_on = None


def upgrade():
    present = set(sa.inspect(op.get_bind()).get_table_names())
    if 'fixed_asset_tax_records' not in present:
        op.create_table('fixed_asset_tax_records',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('asset_id', sa.Integer(), sa.ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('year', sa.Integer(), nullable=False),
            sa.Column('jurisdiction', sa.String(6), nullable=False),
            sa.Column('series_id', sa.String(36), nullable=False),
            sa.Column('record_id', sa.String(36), nullable=False, unique=True),
            sa.Column('revision', sa.Integer(), nullable=False),
            sa.Column('withdrawn', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('classification', sa.String(14), nullable=False),
            sa.Column('classification_reason', sa.Text(), nullable=False),
            sa.Column('business_use_units', sa.Integer(), nullable=False),
            sa.Column('opening_cents', sa.BigInteger(), nullable=False),
            sa.Column('increase_cents', sa.BigInteger(), nullable=False),
            sa.Column('decrease_cents', sa.BigInteger(), nullable=False),
            sa.Column('depreciation_cents', sa.BigInteger(), nullable=False),
            sa.Column('source_reference', sa.Text(), nullable=False),
            sa.Column('adjustment_explanation', sa.Text(), nullable=False),
            sa.Column('correction_reason', sa.Text(), nullable=False),
            sa.Column('asset_snapshot', sa.JSON(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint('asset_id', 'year', 'jurisdiction', 'revision', name='uq_asset_tax_revision'),
            sa.UniqueConstraint('series_id', 'revision', name='uq_asset_tax_series_revision'),
            sa.CheckConstraint('year BETWEEN 1900 AND 2199 AND revision >= 1', name='ck_asset_tax_year_revision'),
            sa.CheckConstraint("classification IN ('depreciable','nondepreciable')", name='ck_asset_tax_class'),
            sa.CheckConstraint('business_use_units BETWEEN 0 AND 10000', name='ck_asset_tax_business_use'),
            sa.CheckConstraint('opening_cents >= 0 AND increase_cents >= 0 AND decrease_cents >= 0 '
                'AND depreciation_cents >= 0 AND opening_cents + increase_cents <= 999999999999999 '
                'AND decrease_cents + depreciation_cents <= opening_cents + increase_cents', name='ck_asset_tax_amounts'),
            sa.CheckConstraint("depreciation_cents = 0 OR (classification = 'depreciable' AND business_use_units > 0)",
                name='ck_asset_tax_depreciable'))
        op.create_index('ix_fixed_asset_tax_records_asset_id', 'fixed_asset_tax_records', ['asset_id'])
    if 'fixed_asset_component_links' not in present:
        op.create_table('fixed_asset_component_links',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('record_id', sa.String(36), nullable=False, unique=True),
            sa.Column('parent_asset_id', sa.Integer(), sa.ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('component_asset_id', sa.Integer(), sa.ForeignKey('fixed_assets.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('active_component_id', sa.Integer(), nullable=True, unique=True),
            sa.Column('note', sa.Text(), nullable=False),
            sa.Column('parent_snapshot', sa.JSON(), nullable=False),
            sa.Column('component_snapshot', sa.JSON(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column('retired_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('retirement_reason', sa.Text(), nullable=True),
            sa.CheckConstraint('parent_asset_id <> component_asset_id', name='ck_asset_component_distinct'),
            sa.CheckConstraint('(active_component_id IS NOT NULL AND active_component_id = component_asset_id '
                'AND retired_at IS NULL AND retirement_reason IS NULL) OR '
                '(active_component_id IS NULL AND retired_at IS NOT NULL AND retirement_reason IS NOT NULL)',
                name='ck_asset_component_active'))
        op.create_index('ix_fixed_asset_component_links_parent_asset_id', 'fixed_asset_component_links', ['parent_asset_id'])
        op.create_index('ix_fixed_asset_component_links_component_asset_id', 'fixed_asset_component_links', ['component_asset_id'])


def downgrade():
    conn = op.get_bind()
    present = set(sa.inspect(conn).get_table_names())
    tables = ('fixed_asset_component_links', 'fixed_asset_tax_records')
    for table in tables:
        if table in present and conn.execute(sa.text(f'SELECT COUNT(*) FROM {table}')).scalar_one():
            raise RuntimeError('Fixed asset evidence exists. Restore the pre-migration backup instead.')
    for table in tables:
        if table in present:
            op.drop_table(table)
