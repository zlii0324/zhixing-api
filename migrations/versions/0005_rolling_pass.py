"""Judge each practice by its most recent three valid attempts, including itself."""
from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"


def upgrade():
    op.add_column("t_practice_session", sa.Column("rolling_score", sa.Numeric(5, 1), nullable=True))
    op.add_column("t_practice_session", sa.Column("rolling_count", sa.SmallInteger(), nullable=True))

    # Filtering precedes the sliding window so a failed run or an incomplete
    # vector never displaces a valid attempt. (session_id, run_no, dim_id) is unique.
    # Windowing and grouping prevent MySQL from merging the CTEs into the UPDATE.
    op.execute("""
        WITH published AS (
            SELECT p.id, p.emp_id, p.practice_type, p.process, p.unit_id, p.completed_at,
                   d.dim_id, d.score, d.weight_snapshot,
                   COUNT(*) OVER (PARTITION BY p.id) AS dimension_count
            FROM t_practice_session p
            JOIN t_score_run r ON r.session_id = p.id AND r.run_no = p.current_run_no
            JOIN t_training_score d ON d.session_id = r.session_id AND d.run_no = r.run_no
            WHERE p.status = 'COMPLETED' AND p.completed_at IS NOT NULL
              AND p.total_score IS NOT NULL AND r.status = 'SUCCEEDED'
        ), recent AS (
            SELECT id, weight_snapshot, SUM(score) OVER w AS points, COUNT(*) OVER w AS attempts
            FROM published WHERE dimension_count = 6
            WINDOW w AS (
                PARTITION BY emp_id, practice_type, process, unit_id, dim_id
                ORDER BY completed_at, id ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
            )
        ), totals AS (
            SELECT id, MAX(attempts) AS samples,
                   ROUND(10.0 * SUM(points * weight_snapshot) / MAX(attempts), 0) / 10.0 AS mean_score
            FROM recent GROUP BY id HAVING MIN(attempts) = MAX(attempts)
        )
        UPDATE t_practice_session AS p
        SET rolling_score = (SELECT mean_score FROM totals WHERE totals.id = p.id),
            rolling_count = (SELECT samples FROM totals WHERE totals.id = p.id)
    """)
    op.execute("""
        UPDATE t_practice_session SET pass_status = CASE
            WHEN rolling_score IS NULL THEN NULL
            WHEN pass_line_snapshot IS NULL THEN 'UNCONFIGURED'
            WHEN rolling_score > pass_line_snapshot THEN 'PASS'
            ELSE 'FAIL' END
    """)
    op.execute("UPDATE t_profile_snapshot SET is_stale = 1")


def downgrade():
    # Restore the previous single-attempt rule without changing published scores.
    op.execute("""
        UPDATE t_practice_session SET pass_status = CASE
            WHEN rolling_score IS NULL THEN NULL
            WHEN pass_line_snapshot IS NULL THEN 'UNCONFIGURED'
            WHEN total_score >= pass_line_snapshot THEN 'PASS'
            ELSE 'FAIL' END
    """)
    op.execute("UPDATE t_profile_snapshot SET is_stale = 1")
    op.drop_column("t_practice_session", "rolling_count")
    op.drop_column("t_practice_session", "rolling_score")
