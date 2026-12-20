"""Install the CELL catalog. Preserve old identities, practice history and Wiki bindings."""
import json
from pathlib import Path

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"


def _groups():
    path = Path(__file__).resolve().parents[2] / "app" / "data" / "cell_0009.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _process_rows(rows):
    # Use the immutable migration catalog for offline SQL as well as online upgrades.
    source = sa.union_all(*[
        sa.select(sa.literal(code).label("code"), sa.literal(name).label("name"),
                  sa.literal(parent).label("parent_code"), sa.literal(int(parent is not None)).label("is_leaf"),
                  sa.literal(order).label("sort_order"))
        for code, name, parent, order in rows
    ]).subquery("catalog")
    table = sa.table("t_process", *(sa.column(key, sa.Integer if key in {"is_leaf", "sort_order", "status"} else sa.String) for key in (
        "code", "name", "parent_code", "is_leaf", "sort_order", "status", "created_at", "updated_at")))
    # Fail on a code collision with a different business meaning rather than
    # silently reassigning historical scores to the new process.
    same = sa.and_(table.c.code == source.c.code, table.c.name == source.c.name,
                   table.c.is_leaf == source.c.is_leaf)
    op.execute(table.insert().from_select(list(table.c.keys()),
        sa.select(source, sa.literal(1), sa.func.current_timestamp(), sa.func.current_timestamp())
        .select_from(source.outerjoin(table, same)).where(table.c.code.is_(None))))
    for code, name, parent, order in rows:
        op.execute(table.update().where(table.c.code == code, table.c.name == name)
                   .values(parent_code=parent, sort_order=order, status=1, updated_at=sa.func.current_timestamp()))


def _legacy(status):
    op.execute(f"""
        UPDATE t_process SET status = {status}, updated_at = CURRENT_TIMESTAMP
        WHERE (code = 'MAIN' AND name = '电芯制造' AND is_leaf = 0)
           OR (parent_code = 'MAIN' AND is_leaf = 1
               AND ((code = 'P02' AND name = '装配') OR (code = 'P03' AND name = '成品检验')))
    """)


def upgrade():
    groups = _groups()
    _process_rows([(g["code"], g["name"], None, i) for i, g in enumerate(groups, 1)])
    leaves = [(code, name, g["code"], i) for g in groups
              for i, (code, name) in enumerate(g["children"], 1)]
    # Some legacy catalogs marked coating as a category above Wiki units.
    # A live process child would require an explicit mapping, so retain the
    # collision check in that case. Wiki units and scores stay bound to P01.
    op.execute("""
        UPDATE t_process SET is_leaf = 1, parent_code = 'CELL_FRONT', updated_at = CURRENT_TIMESTAMP
        WHERE code = 'P01' AND name = '涂布' AND is_leaf = 0
          AND NOT EXISTS (
              SELECT 1 FROM (SELECT DISTINCT parent_code FROM t_process WHERE status = 1) AS parents
              WHERE parents.parent_code = 'P01'
          )
    """)
    _process_rows(leaves)
    _legacy(0)
    # Grant department scopes only to newly created entry modules. Retain
    # existing scope restrictions, including the original P01 Wiki module.
    codes = ", ".join(f"'{code}'" for code, *_ in leaves)
    op.execute(f"""
        INSERT INTO t_module
            (name, category, process, is_practice_entry, sort_order, is_enabled, created_at, updated_at)
        SELECT p.name, 'PROCESS', p.code, 1, g.sort_order * 100 + p.sort_order, 1,
               CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM t_process p JOIN t_process g ON g.code = p.parent_code
        LEFT JOIN t_module old ON old.process = p.code AND old.is_practice_entry = 1 AND old.is_enabled = 1
        WHERE p.code IN ({codes}) AND old.id IS NULL
        ORDER BY g.sort_order, p.sort_order
    """)
    op.execute(f"""
        INSERT INTO t_module_scope (module_id, dept_id, created_at, updated_at)
        SELECT m.id, d.id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
        FROM t_module m JOIN t_process p ON p.code = m.process
        CROSS JOIN t_department d
        LEFT JOIN t_module_scope scope ON scope.module_id = m.id
        WHERE m.process IN ({codes}) AND m.is_enabled = 1 AND m.is_practice_entry = 1
          AND m.name = p.name AND scope.module_id IS NULL
          AND d.code IN ('ME', 'PE', 'PRD', 'QA')
    """)
    op.execute("UPDATE t_profile_snapshot SET is_stale = 1")


def downgrade():
    # Soft-disable new codes, since the new leaves may already have results.
    groups = _groups()
    codes = [g["code"] for g in groups] + [code for g in groups for code, _ in g["children"] if code != "P01"]
    table = sa.table("t_process", sa.column("code", sa.String), sa.column("status", sa.Integer), sa.column("updated_at"))
    op.execute(table.update().where(table.c.code.in_(codes))
               .values(status=0, updated_at=sa.func.current_timestamp()))
    _legacy(1)
    op.execute("""
        UPDATE t_process SET parent_code = 'MAIN', sort_order = 1, updated_at = CURRENT_TIMESTAMP
        WHERE code = 'P01' AND name = '涂布' AND parent_code = 'CELL_FRONT'
          AND EXISTS (SELECT 1 FROM (SELECT DISTINCT code FROM t_process WHERE code = 'MAIN') AS legacy)
    """)
    op.execute("UPDATE t_profile_snapshot SET is_stale = 1")
