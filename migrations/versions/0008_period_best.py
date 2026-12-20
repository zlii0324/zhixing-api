"""Backfill the best complete attempt through each historical publication."""
from alembic import op


revision = "0008"
down_revision = "0007"


def _recalculate(*, best):
    # Use the target's frozen calendar, even when an earlier practice was
    # published under another setting. The window also prevents MySQL from
    # merging the source of this update into the table being updated.
    limit = "" if best else "AND src.seq_no >= dst.seq_no - 2"
    aggregate = "MAX(points)" if best else "AVG(points)"
    samples = "1" if best else "COUNT(*)"
    op.execute(f"""
        WITH facts AS (
            SELECT p.id, p.emp_id, p.completed_at, p.current_run_no,
                   CASE WHEN p.practice_type = 'PROCESS' THEN CONCAT('P:', p.process)
                        WHEN TRIM(u.dim_id) <> '' THEN CONCAT('D:', u.dim_id)
                        ELSE CONCAT('U:', p.unit_id) END AS scope_code,
                   CONVERT_TZ(p.completed_at, '+00:00', '+08:00') AS local_time,
                   CASE JSON_VALUE(p.config_snapshot, '$.score_period')
                       WHEN 'YEAR' THEN 12 WHEN 'HALF_YEAR' THEN 6
                       WHEN 'QUARTER' THEN 3 ELSE 1 END AS span_months
            FROM t_practice_session p
            LEFT JOIN t_learning_unit u ON u.id = p.unit_id
            JOIN t_score_run r ON r.session_id = p.id AND r.run_no = p.current_run_no
            JOIN (
                SELECT session_id, run_no FROM t_training_score
                GROUP BY session_id, run_no HAVING COUNT(*) = 6
            ) AS complete ON complete.session_id = p.id AND complete.run_no = p.current_run_no
            WHERE p.status = 'COMPLETED' AND p.completed_at IS NOT NULL
              AND p.total_score IS NOT NULL AND r.status = 'SUCCEEDED'
        ), chronology AS (
            SELECT id, emp_id, scope_code, current_run_no, span_months,
                   YEAR(local_time) AS local_year, MONTH(local_time) - 1 AS month_index,
                   ROW_NUMBER() OVER (
                       PARTITION BY emp_id, scope_code, YEAR(local_time) ORDER BY completed_at, id
                   ) AS seq_no
            FROM facts
        ), candidates AS (
            SELECT dst.id AS target_id, src.id AS source_id,
                   SUM(d.score * w.weight_snapshot) AS points
            FROM chronology dst
            JOIN chronology src ON src.emp_id = dst.emp_id AND src.scope_code = dst.scope_code
                 AND src.local_year = dst.local_year AND src.seq_no <= dst.seq_no {limit}
                 AND FLOOR(src.month_index / dst.span_months) = FLOOR(dst.month_index / dst.span_months)
            JOIN t_training_score w ON w.session_id = dst.id AND w.run_no = dst.current_run_no
            JOIN t_training_score d ON d.session_id = src.id AND d.run_no = src.current_run_no
                 AND d.dim_id = w.dim_id
            GROUP BY dst.id, src.id HAVING COUNT(*) = 6
        ), totals AS (
            SELECT target_id, ROUND({aggregate}, 1) AS result_score, {samples} AS samples
            FROM candidates GROUP BY target_id
        )
        UPDATE t_practice_session AS p
        SET rolling_score = (SELECT result_score FROM totals WHERE totals.target_id = p.id),
            rolling_count = (SELECT samples FROM totals WHERE totals.target_id = p.id)
    """)
    op.execute("""
        UPDATE t_practice_session SET pass_status = CASE
            WHEN rolling_score IS NULL THEN NULL
            WHEN pass_line_snapshot IS NULL THEN 'UNCONFIGURED'
            WHEN rolling_score > pass_line_snapshot THEN 'PASS'
            ELSE 'FAIL' END
    """)
    op.execute("UPDATE t_profile_snapshot SET is_stale = 1")


def upgrade():
    _recalculate(best=True)


def downgrade():
    _recalculate(best=False)
