"""Align the default dimension and generation labels with the process coach."""
from alembic import op
import sqlalchemy as sa


revision = "0004"
down_revision = "0003"


# Keep the original primary keys, including for old practice and Wiki references.
LABELS = (
    ("D01", "安全意识", "识别风险并准确报告", "工程方法", "CP控制点识别、FMEA、5M1E、5Why等方法论"),
    ("D02", "质量意识", "区分合格、待检与异常状态", "产品知识", "锂电池工作原理、电化学势、SEI膜等产品基础"),
    ("D03", "标准作业", "确认作业指导书的适用范围和版本", "体系流程", "8D、IATF16949、QC七大手法、LPA等体系"),
    ("D04", "问题分析", "区分事实、假设与验证结果", "设备原理", "卷绕机结构、张力/纠偏、CCD/XRAY等设备"),
    ("D05", "沟通协作", "明确交接事项、负责人和截止时间", "工艺基础", "Overhang/GAP/张力/纠偏等工艺特性"),
    ("D06", "持续改进", "记录改进动作和验证结果", "生产管理", "SOP、异常处置、TPM、首件检验等生产管理"),
)


def _rename(*, reverse):
    dims = sa.table("t_score_dimension", sa.column("dim_id", sa.String), sa.column("dim_name", sa.String),
                    sa.column("suggestion", sa.Text), sa.column("version", sa.Integer),
                    sa.column("updated_at", sa.DateTime))
    # DISTINCT prevents MySQL from merging this derived table into the UPDATE.
    # A target label already in use by a custom dimension must stay untouched.
    taken = sa.select(dims.c.dim_name).distinct().subquery()
    for key, before, old_note, after, new_note in LABELS:
        if reverse:
            before, old_note, after, new_note = after, new_note, before, old_note
        op.execute(
            sa.update(dims)
            .where(dims.c.dim_id == key, dims.c.dim_name == before,
                   ~sa.exists(sa.select(taken.c.dim_name).where(taken.c.dim_name == after)))
            .values(dim_name=after, version=dims.c.version + 1, updated_at=sa.func.current_timestamp(),
                    suggestion=sa.case((dims.c.suggestion == old_note, new_note), else_=dims.c.suggestion))
        )

    # A display-only rename must not invalidate pending jobs pinned to app.version.
    app = sa.table("t_app", sa.column("id", sa.String), sa.column("scene", sa.String),
                   sa.column("name", sa.String), sa.column("updated_at", sa.DateTime))
    old_name, new_name = ("AI 出题", "题库生成") if reverse else ("题库生成", "AI 出题")
    op.execute(
        sa.update(app)
        .where(app.c.id == "APP4", app.c.scene == "GENERATION", app.c.name == old_name)
        .values(name=new_name, updated_at=sa.func.current_timestamp())
    )


def upgrade():
    _rename(reverse=False)


def downgrade():
    _rename(reverse=True)
