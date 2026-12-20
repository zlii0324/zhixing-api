"""Configure a global calendar period without rewriting published attempts."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision = "0007"
down_revision = "0006"


def upgrade():
    config = op.create_table(
        "t_scoring_period",
        sa.Column("id", mysql.TINYINT(unsigned=True), primary_key=True, autoincrement=False),
        sa.Column("period", sa.String(10), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.CheckConstraint("id = 1", name="ck_scoring_period_singleton"),
        sa.CheckConstraint("period IN ('MONTH','QUARTER','HALF_YEAR','YEAR')", name="ck_scoring_period_value"),
        sa.CheckConstraint("version > 0", name="ck_scoring_period_version"),
    )
    op.bulk_insert(config, [{"id": 1, "period": "MONTH", "version": 1}])


def downgrade():
    op.drop_table("t_scoring_period")
