"""Map the existing SSO employee feed and support local WeKnora page lengths."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0003"
down_revision = "0002"


def wiki_sizes(*, widen):
    for table, column, new, nullable in (
        ("t_wiki_page", "slug", 255, False),
        ("t_wiki_page", "title", 512, False),
        ("t_learning_unit", "wiki_slug", 255, True),
    ):
        before, after = (200, new) if widen else (new, 200)
        op.alter_column(table, column, existing_type=sa.String(before),
                        type_=sa.String(after), existing_nullable=nullable)


def upgrade():
    op.add_column("t_employee", sa.Column("one_lvl_prg_cn_name", sa.String(100)))
    op.add_column("t_employee", sa.Column("dir_org_resp_ppl_name", sa.String(100)))
    op.add_column("t_employee", sa.Column("hr_managed", mysql.TINYINT(unsigned=True),
                                         nullable=False, server_default="0"))
    op.create_check_constraint("ck_employee_hr_managed", "t_employee", "hr_managed IN (0,1)")
    # The upstream RabbitMQ writer may already own this table.
    op.create_table(
        "tran_employee_sso",
        sa.Column("emp_num", sa.String(20), primary_key=True),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("one_lvl_org_short", sa.String(100), nullable=False),
        sa.Column("one_lvl_prg_cn_name", sa.String(100)),
        sa.Column("tw_lvl_org_short", sa.String(100)),
        sa.Column("org_perso_scope_txt", sa.String(100)),
        sa.Column("rank", sa.String(10), quote=True, nullable=False),
        sa.Column("ent_date", sa.Date()),
        sa.Column("dir_org_resp_ppl_name", sa.String(100)),
        if_not_exists=True,
    )
    wiki_sizes(widen=True)


def downgrade():
    # Stop before the first implicit DDL commit if any integration data would be lost.
    op.execute("CREATE TEMPORARY TABLE guard_0003 (id INT PRIMARY KEY)")
    op.execute("INSERT INTO guard_0003 VALUES (1)")
    op.execute("""INSERT INTO guard_0003 SELECT 1 FROM DUAL WHERE
        EXISTS (SELECT 1 FROM t_employee WHERE hr_managed=1
                   OR one_lvl_prg_cn_name IS NOT NULL OR dir_org_resp_ppl_name IS NOT NULL)
        OR EXISTS (SELECT 1 FROM t_wiki_page WHERE CHAR_LENGTH(slug)>200 OR CHAR_LENGTH(title)>200)
        OR EXISTS (SELECT 1 FROM t_learning_unit WHERE CHAR_LENGTH(wiki_slug)>200)""")
    op.execute("DROP TEMPORARY TABLE guard_0003")
    wiki_sizes(widen=False)
    # Never drop the upstream tran_employee_sso table.
    op.execute("ALTER TABLE t_employee DROP CHECK ck_employee_hr_managed")
    for name in ("hr_managed", "dir_org_resp_ppl_name", "one_lvl_prg_cn_name"):
        op.drop_column("t_employee", name)
