"""Share rolling pass results across chapters of the same general direction."""
from alembic import op


revision = "0006"
down_revision = "0005"


def _recalculate(*, by_direction):
    # Retain 0005's validity, time ordering, weight and rounding rules. The
    # direction belongs to the learning unit, distinct from the six score axes.
    # A missing direction falls back to the individual chapter even on upgrade.
    direction = "CASE WHEN TRIM(u.dim_id) <> '' THEN u.dim_id END" if by_direction else "NULL"
    op.execute(f"""
        WITH published AS (
            SELECT p.id, p.emp_id, p.unit_id, p.completed_at, {direction} AS direction_id,
                   d.dim_id, d.score, d.weight_snapshot,
                   COUNT(*) OVER (PARTITION BY p.id) AS dimension_count
            FROM t_practice_session p
            LEFT JOIN t_learning_unit u ON u.id = p.unit_id
            JOIN t_score_run r ON r.session_id = p.id AND r.run_no = p.current_run_no
            JOIN t_training_score d ON d.session_id = r.session_id AND d.run_no = r.run_no
            WHERE p.practice_type = 'UNIT' AND p.status = 'COMPLETED'
              AND p.completed_at IS NOT NULL AND p.total_score IS NOT NULL AND r.status = 'SUCCEEDED'
        ), recent AS (
            SELECT id, weight_snapshot, SUM(score) OVER w AS points, COUNT(*) OVER w AS attempts
            FROM published WHERE dimension_count = 6
            WINDOW w AS (
                PARTITION BY emp_id, direction_id, CASE WHEN direction_id IS NULL THEN unit_id END, dim_id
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
        WHERE p.practice_type = 'UNIT'
    """)
    op.execute("""
        UPDATE t_practice_session SET pass_status = CASE
            WHEN rolling_score IS NULL THEN NULL
            WHEN pass_line_snapshot IS NULL THEN 'UNCONFIGURED'
            WHEN rolling_score > pass_line_snapshot THEN 'PASS'
            ELSE 'FAIL' END
        WHERE practice_type = 'UNIT'
    """)
    op.execute("""
        UPDATE t_profile_snapshot SET is_stale = 1
        WHERE emp_id IN (SELECT emp_id FROM t_practice_session WHERE practice_type = 'UNIT')
    """)


def upgrade():
    _recalculate(by_direction=True)


def downgrade():
    _recalculate(by_direction=False)
