"""Use departments and ranks for training assignments in the MySQL demo.

Before upgrading an existing 0001 database, stop API and worker writes and
take a full, restorable backup (including alembic_version). MySQL DDL commits
implicitly. On failure restore that backup before retrying. Run offline SQL
in a single connection that stops at the first error, without --force.
Existing score snapshots and their input digests are immutable.
"""
from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0002"
down_revision = "0001"

_DEPARTMENTS = "('PE','ME','QA','PRD')"
_WITH_DEPARTMENT = ("t_pass_line", "t_standard_item", "t_question_bank", "t_practice_session")
_WITH_RANK = ("t_employee", "t_pass_line", "t_standard_item", "t_practice_session")
_NEW_RANK = "CASE WHEN job_rank BETWEEN 1 AND 3 THEN job_rank + 6 ELSE job_rank END"
_PENDING = "job_type='QUESTION_GENERATE' AND status IN ('RUNNING','QUEUED','RETRY')"


def _upgrade_checks():
    """Only the original demo hierarchy can be converted without an explicit mapping."""
    yield "unknown_department_layout", """
        (SELECT COUNT(*) FROM t_department) NOT IN (0, 3)
        OR EXISTS (SELECT 1 FROM t_department WHERE status <> 1 OR NOT (
          (id=10 AND code='DEP-A' AND name='制造一部' AND parent_id IS NULL) OR
          (id=11 AND code='DEP-A-1' AND name='装配班组' AND COALESCE(parent_id,0)=10) OR
          (id=20 AND code='DEP-B' AND name='质量管理部' AND parent_id IS NULL)))"""
    yield "orphaned_configuration", """
        NOT EXISTS (SELECT 1 FROM t_department) AND (
          EXISTS (SELECT 1 FROM t_pass_line) OR EXISTS (SELECT 1 FROM t_standard_item)
          OR EXISTS (SELECT 1 FROM t_question_bank) OR EXISTS (SELECT 1 FROM t_module)
          OR EXISTS (SELECT 1 FROM t_score_dimension) OR EXISTS (SELECT 1 FROM t_document_tag))"""
    yield "unmapped_department_grant", """
        EXISTS (SELECT 1 FROM t_account_grant WHERE scope_key <> 'GLOBAL'
                AND NOT (account_id='U2' AND scope_key='D:10'))"""
    yield "unmapped_employee_or_position", f"""
        EXISTS (SELECT 1 FROM t_employee
                WHERE role_code IS NULL OR role_code NOT IN {_DEPARTMENTS} OR job_rank IS NULL
                   OR COALESCE(position,'') <> '')"""
    for table in _WITH_RANK:
        yield f"unknown_rank_{table}", f"""
            EXISTS (SELECT 1 FROM {table} WHERE job_rank NOT IN (1,2,3,7,8,9,10))"""
    yield "duplicate_rank_after_conversion", f"""
        EXISTS (SELECT 1 FROM t_pass_line GROUP BY role_code, {_NEW_RANK} HAVING COUNT(*) > 1)"""
    for table in _WITH_DEPARTMENT:
        wildcard = "AND role_code <> '*'" if table == "t_question_bank" else ""
        yield f"unknown_department_{table}", f"""
            EXISTS (SELECT 1 FROM {table} WHERE role_code NOT IN {_DEPARTMENTS} {wildcard})"""
    yield "unknown_weight_keys", """
        EXISTS (SELECT 1 FROM t_score_dimension WHERE JSON_TYPE(role_weights) <> 'OBJECT'
          OR JSON_LENGTH(role_weights) <> 4
          OR JSON_CONTAINS_PATH(role_weights,'all','$.ME','$.PE','$.QA','$.PRD') <> 1)"""
    yield "unknown_module_scope", """
        EXISTS (SELECT 1 FROM t_department) AND (
          (SELECT COUNT(*) FROM t_module_scope WHERE role_code='*'
            AND (module_id,dept_id) IN ((1,10),(1,11),(2,10),(2,11),(3,10),(3,11),(3,20),(4,20))) <> 8
          OR EXISTS (SELECT 1 FROM t_module_scope
            WHERE NOT (role_code='*' AND (module_id,dept_id) IN
               ((1,10),(1,11),(2,10),(2,11),(3,10),(3,11),(3,20),(4,20)))
              AND NOT (module_id=1 AND dept_id=10 AND role_code='ME'))
          OR EXISTS (SELECT 1 FROM t_module WHERE
                (id=1 AND COALESCE(process,'') <> 'P01') OR (id=2 AND COALESCE(process,'') <> 'P02')
                OR (id=3 AND category <> 'GENERAL') OR (id=4 AND COALESCE(process,'') <> 'P03')))"""
    yield "unknown_tag_department", """
        EXISTS (SELECT 1 FROM t_document_tag WHERE department NOT IN ('DEP-A','DEP-A-1','DEP-B'))"""
    yield "unknown_generation_scope", f"""
        EXISTS (SELECT 1 FROM t_job WHERE {_PENDING} AND JSON_CONTAINS_PATH(payload,'one','$.role')=1
          AND (JSON_CONTAINS_PATH(payload,'one','$.dept_code')=1
            OR (JSON_TYPE(JSON_EXTRACT(payload,'$.role')) <> 'NULL'
              AND JSON_UNQUOTE(JSON_EXTRACT(payload,'$.role')) NOT IN {_DEPARTMENTS})))"""


def _check_query(checks):
    cases = "\n".join(f"WHEN {condition} THEN '{issue}'" for issue, condition in checks)
    return f"SELECT CASE {cases} ELSE NULL END"


def check_data(connection, checks=None):
    query = _check_query(_upgrade_checks() if checks is None else checks)
    issue = connection.scalar(sa.text(query))
    if issue:
        raise RuntimeError(f"0002 迁移已停止（{issue}），请核对备份及旧库映射。")


def _guard(checks):
    # Use the same preflight for the launcher, online execution and generated SQL.
    if not context.is_offline_mode():
        check_data(op.get_bind(), checks)
        return
    query = _check_query(checks)
    # A duplicate primary key aborts even when the MySQL client disables strict mode.
    op.execute("CREATE TEMPORARY TABLE migration_0002_guard (issue VARCHAR(64) PRIMARY KEY)")
    op.execute(f"SET @migration_0002_error = ({query})")
    op.execute("""INSERT INTO migration_0002_guard (issue)
                  SELECT @migration_0002_error FROM DUAL WHERE @migration_0002_error IS NOT NULL
                  UNION ALL SELECT @migration_0002_error FROM DUAL WHERE @migration_0002_error IS NOT NULL""")
    op.execute("DROP TEMPORARY TABLE migration_0002_guard")


def _convert_demo():
    # A fresh database has no departments yet. The application seeds it after migration.
    op.execute("""UPDATE t_department SET parent_id=NULL,
                  code=CASE id WHEN 10 THEN 'ME' WHEN 11 THEN 'PE' WHEN 20 THEN 'QA' END,
                  name=CASE id WHEN 10 THEN 'ME' WHEN 11 THEN 'PE' WHEN 20 THEN 'QA' END,
                  version=version+1, updated_at=UTC_TIMESTAMP(3)""")
    op.execute("""INSERT INTO t_department (id,code,name,status,version,created_at,updated_at)
                  SELECT 21,'PRD','PRD',1,1,UTC_TIMESTAMP(3),UTC_TIMESTAMP(3) FROM t_department WHERE id=10""")
    op.execute("""UPDATE t_employee SET dept_id=(SELECT id FROM t_department WHERE code=t_employee.role_code),
                  version=version+1, process_version=process_version+1, updated_at=UTC_TIMESTAMP(3)""")
    op.execute("""UPDATE t_document_tag SET department=CASE department
                  WHEN 'DEP-A' THEN 'ME' WHEN 'DEP-A-1' THEN 'PE' WHEN 'DEP-B' THEN 'QA' END""")
    op.execute("""UPDATE t_module SET name='通识学习' WHERE id=3 AND name='岗位通识'""")

    # In 0001 the explicit ME grant duplicates the wildcard grant. The old QA
    # employees learnt P01/P02, while PRD employees were assigned P03.
    op.execute("DELETE FROM t_module_scope WHERE module_id=1 AND dept_id=10 AND role_code='ME'")
    op.execute("UPDATE t_module_scope SET dept_id=21 WHERE module_id=4 AND dept_id=20")
    op.execute("""INSERT INTO t_module_scope (module_id,dept_id,role_code,created_at,updated_at)
                  SELECT id,CASE WHEN id=3 THEN 21 ELSE 20 END,'*',UTC_TIMESTAMP(3),UTC_TIMESTAMP(3)
                  FROM t_module WHERE id IN (1,2,3)""")

    op.execute("UPDATE t_question_bank SET role_code=NULL WHERE role_code='*'")
    op.execute(f"""UPDATE t_job SET payload=JSON_REMOVE(
                     JSON_SET(payload,'$.dept_code',JSON_EXTRACT(payload,'$.role')),'$.role')
                   WHERE {_PENDING} AND JSON_CONTAINS_PATH(payload,'one','$.role')=1""")
    # Keep edited labels and all existing thresholds, including valid ranks 7..10.
    op.execute("""UPDATE t_pass_line SET level_name=CONCAT('L',job_rank+6)
                  WHERE job_rank BETWEEN 1 AND 3 AND level_name=CONCAT('L',job_rank)""")
    for table in _WITH_RANK:
        op.execute(f"UPDATE {table} SET job_rank=job_rank+6 WHERE job_rank BETWEEN 1 AND 3")
    op.execute("""INSERT INTO t_pass_line
                  (role_code,job_rank,pass_line,level_name,is_enabled,version,created_at,updated_at)
                  SELECT d.code,r.job_rank,40+5*r.job_rank,CONCAT('L',r.job_rank),1,1,
                         UTC_TIMESTAMP(3),UTC_TIMESTAMP(3)
                  FROM t_department d CROSS JOIN t_job_rank r
                  LEFT JOIN t_pass_line p ON p.role_code=d.code AND p.job_rank=r.job_rank
                  WHERE p.role_code IS NULL""")


def _module_key(legacy):
    # Preserve both FK-supporting indexes through one atomic MySQL ALTER.
    change = "ADD COLUMN role_code VARCHAR(20) NOT NULL" if legacy else "DROP COLUMN role_code"
    primary = "module_id,dept_id,role_code" if legacy else "module_id,dept_id"
    secondary = "dept_id,role_code,module_id" if legacy else "dept_id,module_id"
    op.execute(f"""ALTER TABLE t_module_scope DROP PRIMARY KEY, DROP INDEX ix_module_scope_1,
                   {change}, ADD PRIMARY KEY ({primary}), ADD INDEX ix_module_scope_1 ({secondary})""")


def upgrade():
    _guard(_upgrade_checks())
    ranks = op.create_table(
        "t_job_rank",
        sa.Column("job_rank", mysql.TINYINT(unsigned=True), nullable=False, primary_key=True, autoincrement=False),
        sa.CheckConstraint("job_rank BETWEEN 7 AND 10", name="ck_job_rank_range"),
    )
    op.bulk_insert(ranks, [{"job_rank": n} for n in range(7, 11)])
    op.create_table(
        "t_demo_data",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.JSON(none_as_null=True), nullable=False),
    )
    _convert_demo()
    op.create_check_constraint("ck_department_fixed", "t_department",
                               f"code IN {_DEPARTMENTS} AND name=code AND parent_id IS NULL")
    op.create_foreign_key("fk_document_tag_department", "t_document_tag", "t_department", ["department"], ["code"])
    _module_key(legacy=False)
    op.execute("""ALTER TABLE t_employee DROP INDEX ix_employee_2, DROP COLUMN role_code,
                  DROP COLUMN position, MODIFY COLUMN job_rank TINYINT UNSIGNED NOT NULL,
                  ADD INDEX ix_employee_2 (dept_id,job_rank)""")
    op.execute("ALTER TABLE t_score_dimension RENAME COLUMN role_weights TO dept_weights")
    for table in _WITH_DEPARTMENT:
        nullable = table in ("t_question_bank", "t_practice_session")
        op.alter_column(table, "role_code", new_column_name="dept_code", existing_type=sa.String(20),
                        type_=sa.String(50), existing_nullable=nullable)
        op.create_foreign_key(f"fk_{table}_department", table, "t_department", ["dept_code"], ["code"])
    for table in _WITH_RANK:
        op.create_foreign_key(f"fk_{table}_rank", table, "t_job_rank", ["job_rank"], ["job_rank"])


def downgrade():
    # A populated system cannot recover the old department hierarchy and removed
    # employee fields from its new schema. Restore the complete backup instead.
    _guard([("restore_0001_backup", "EXISTS (SELECT 1 FROM t_department) OR EXISTS (SELECT 1 FROM t_demo_data)")])
    for table in _WITH_RANK:
        op.drop_constraint(f"fk_{table}_rank", table, type_="foreignkey")
    for table in _WITH_DEPARTMENT:
        op.drop_constraint(f"fk_{table}_department", table, type_="foreignkey")
        op.alter_column(table, "dept_code", new_column_name="role_code", existing_type=sa.String(50),
                        type_=sa.String(20), existing_nullable=table in ("t_question_bank", "t_practice_session"))
    op.execute("ALTER TABLE t_score_dimension RENAME COLUMN dept_weights TO role_weights")
    op.execute("""ALTER TABLE t_employee DROP INDEX ix_employee_2,
                  ADD COLUMN role_code VARCHAR(20) NULL, ADD COLUMN position VARCHAR(100) NULL,
                  MODIFY COLUMN job_rank TINYINT UNSIGNED NULL, ADD INDEX ix_employee_2 (role_code,job_rank)""")
    op.drop_constraint("fk_document_tag_department", "t_document_tag", type_="foreignkey")
    _module_key(legacy=True)
    op.execute("ALTER TABLE t_department DROP CHECK ck_department_fixed")
    op.drop_table("t_demo_data")
    op.drop_table("t_job_rank")
