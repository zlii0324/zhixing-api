from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.mysql import DATETIME, MEDIUMTEXT, TINYINT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.clock import utc_now


class Base(DeclarativeBase):
    pass


class Stamp:
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DATETIME(fsp=3), default=utc_now, onupdate=utc_now
    )


# A1 组织、员工和授权


class JobRank(Base):
    __tablename__ = "t_job_rank"
    job_rank: Mapped[int] = mapped_column(TINYINT(unsigned=True), primary_key=True, autoincrement=False)
    __table_args__ = (CheckConstraint("job_rank BETWEEN 7 AND 10", name="ck_job_rank_range"),)


class DemoData(Base):
    """Historical migration 0002 compatibility. Production does not populate this table."""
    __tablename__ = "t_demo_data"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict | list | str] = mapped_column(JSON(none_as_null=True))


class Department(Stamp, Base):
    __tablename__ = "t_department"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("t_department.id")
    )
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("code", name="uk_department_1"),
        CheckConstraint("code IN ('PE','ME','QA','PRD') AND name=code AND parent_id IS NULL",
                        name="ck_department_fixed"),
        Index("ix_department_2", "parent_id", "status"),
    )


class Employee(Stamp, Base):
    __tablename__ = "t_employee"
    emp_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    dept_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("t_department.id"))
    job_rank: Mapped[int] = mapped_column(TINYINT(unsigned=True), ForeignKey("t_job_rank.job_rank"))
    one_lvl_org_short: Mapped[str | None] = mapped_column(String(100))
    one_lvl_prg_cn_name: Mapped[str | None] = mapped_column(String(100))
    dir_org_resp_ppl_name: Mapped[str | None] = mapped_column(String(100))
    hr_managed: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0, server_default="0")
    tw_lvl_org_short: Mapped[str | None] = mapped_column(String(100))
    org_perso_scope_txt: Mapped[str | None] = mapped_column(String(100))
    ent_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    version: Mapped[int] = mapped_column(Integer, default=1)
    process_version: Mapped[int] = mapped_column(Integer, default=1)
    profile_revision: Mapped[int] = mapped_column(BigInteger, default=0)
    __table_args__ = (
        Index("ix_employee_1", "dept_id", "status", "emp_id"),
        Index("ix_employee_2", "dept_id", "job_rank"),
        CheckConstraint("status IN (0,1)", name="ck_employee_3"),
        CheckConstraint("hr_managed IN (0,1)", name="ck_employee_hr_managed"),
    )


class SsoEmployee(Base):
    """Nine HR fields supplied upstream. Training data and permissions stay local."""
    __tablename__ = "tran_employee_sso"
    emp_num: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(50))
    one_lvl_org_short: Mapped[str] = mapped_column(String(100))
    one_lvl_prg_cn_name: Mapped[str | None] = mapped_column(String(100))
    tw_lvl_org_short: Mapped[str | None] = mapped_column(String(100))
    org_perso_scope_txt: Mapped[str | None] = mapped_column(String(100))
    rank: Mapped[str] = mapped_column("rank", String(10), quote=True)
    ent_date: Mapped[date | None] = mapped_column(Date)
    dir_org_resp_ppl_name: Mapped[str | None] = mapped_column(String(100))


class Account(Stamp, Base):
    __tablename__ = "t_account"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    username: Mapped[str] = mapped_column(String(100))
    emp_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("t_employee.emp_id")
    )
    iam_subject: Mapped[str | None] = mapped_column(String(150))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    auth_version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("username", name="uk_account_1"),
        UniqueConstraint("iam_subject", name="uk_account_2"),
    )


class AccountGrant(Stamp, Base):
    __tablename__ = "t_account_grant"
    account_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("t_account.id"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(String(80), primary_key=True)
    scope_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    __table_args__ = (Index("ix_account_grant_1", "permission", "scope_key"),)


class Process(Stamp, Base):
    __tablename__ = "t_process"
    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_code: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("t_process.code")
    )
    is_leaf: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    __table_args__ = (Index("ix_process_1", "parent_code", "status", "sort_order"),)


class EmployeeProcess(Stamp, Base):
    __tablename__ = "t_employee_process"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    process: Mapped[str] = mapped_column(String(50), ForeignKey("t_process.code"))
    is_enabled: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    __table_args__ = (
        UniqueConstraint("emp_id", "process", name="uk_employee_process_1"),
        Index("ix_employee_process_2", "process", "is_enabled", "emp_id"),
    )


# A2 培养标准、评分维度、应用配置


class ScoreDimension(Stamp, Base):
    __tablename__ = "t_score_dimension"
    dim_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    dim_name: Mapped[str] = mapped_column(String(50))
    suggestion: Mapped[str | None] = mapped_column(Text)
    dept_weights: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("dim_name", name="uk_score_dimension_1"),
        Index("ix_score_dimension_2", "status", "sort_order"),
    )


class PassLine(Stamp, Base):
    __tablename__ = "t_pass_line"
    dept_code: Mapped[str] = mapped_column(String(50), ForeignKey("t_department.code"), primary_key=True)
    job_rank: Mapped[int] = mapped_column(TINYINT(unsigned=True), ForeignKey("t_job_rank.job_rank"), primary_key=True)
    pass_line: Mapped[Decimal] = mapped_column(Numeric(5, 1))
    level_name: Mapped[str | None] = mapped_column(String(20))
    is_enabled: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        CheckConstraint("pass_line BETWEEN 0 AND 100", name="ck_pass_line_1"),
    )


class StandardItem(Stamp, Base):
    __tablename__ = "t_standard_item"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    scope_type: Mapped[str] = mapped_column(String(12))
    dept_code: Mapped[str] = mapped_column(String(50), ForeignKey("t_department.code"))
    job_rank: Mapped[int] = mapped_column(TINYINT(unsigned=True), ForeignKey("t_job_rank.job_rank"))
    dim_id: Mapped[str | None] = mapped_column(
        String(10), ForeignKey("t_score_dimension.dim_id")
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        Index("ix_standard_item_1", "dept_code", "job_rank", "status", "sort_order"),
        CheckConstraint(
            "scope_type IN ('GENERAL','PROCESS')", name="ck_standard_item_2"
        ),
    )


class ProcessStandard(Stamp, Base):
    __tablename__ = "t_process_standard"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    process: Mapped[str] = mapped_column(String(50), ForeignKey("t_process.code"))
    standard_item_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("t_standard_item.id")
    )
    target: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    __table_args__ = (
        UniqueConstraint("process", "standard_item_id", name="uk_process_standard_1"),
    )


class ScoringPeriod(Base):
    """One organization-wide calendar for practice scoring and completion."""
    __tablename__ = "t_scoring_period"
    id: Mapped[int] = mapped_column(TINYINT(unsigned=True), primary_key=True, autoincrement=False)
    period: Mapped[str] = mapped_column(String(10), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_scoring_period_singleton"),
        CheckConstraint("period IN ('MONTH','QUARTER','HALF_YEAR','YEAR')", name="ck_scoring_period_value"),
        CheckConstraint("version > 0", name="ck_scoring_period_version"),
    )


class AppConfig(Stamp, Base):
    __tablename__ = "t_app"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    scene: Mapped[str] = mapped_column(String(30))
    provider_alias: Mapped[str] = mapped_column(String(80))
    secret_ref: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    archived: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    active_scene: Mapped[str | None] = mapped_column(
        String(30),
        Computed("CASE WHEN status = 1 AND archived = 0 THEN scene ELSE NULL END"),
    )
    __table_args__ = (
        UniqueConstraint("active_scene", name="uk_app_1"),
        Index("ix_app_2", "scene", "status"),
    )


# A3 课程、Wiki 与学习进度


class Module(Stamp, Base):
    __tablename__ = "t_module"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(20))
    process: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("t_process.code")
    )
    is_practice_entry: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_enabled: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    entry_process: Mapped[str | None] = mapped_column(
        String(50),
        Computed(
            "CASE WHEN is_practice_entry = 1 AND is_enabled = 1 THEN process ELSE NULL END"
        ),
    )
    __table_args__ = (
        Index("ix_module_1", "category", "is_enabled", "sort_order"),
        Index("ix_module_2", "process", "is_enabled"),
        UniqueConstraint("entry_process", name="uk_module_3"),
        CheckConstraint(
            "(category = 'GENERAL' AND process IS NULL AND is_practice_entry = 0) OR (category = 'PROCESS' AND process IS NOT NULL)",
            name="ck_module_4",
        ),
    )


class ModuleScope(Stamp, Base):
    __tablename__ = "t_module_scope"
    module_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("t_module.id"), primary_key=True
    )
    dept_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("t_department.id"), primary_key=True
    )
    __table_args__ = (Index("ix_module_scope_1", "dept_id", "module_id"),)


class WikiPage(Stamp, Base):
    __tablename__ = "t_wiki_page"
    kb_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    slug: Mapped[str] = mapped_column(String(255), primary_key=True)
    title: Mapped[str] = mapped_column(String(512))
    page_type: Mapped[str | None] = mapped_column(String(50))
    content: Mapped[str | None] = mapped_column(MEDIUMTEXT)
    synced_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    source_revision: Mapped[str | None] = mapped_column(String(150))
    source_updated_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    is_enabled: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    __table_args__ = (
        Index("ix_wiki_page_1", "kb_id", "page_type"),
        CheckConstraint("is_enabled IN (0,1)", name="ck_wiki_page_enabled"),
    )


class LearningUnit(Stamp, Base):
    __tablename__ = "t_learning_unit"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    module_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("t_module.id"))
    unit_type: Mapped[str] = mapped_column(String(20))
    slug: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200))
    dim_id: Mapped[str | None] = mapped_column(
        String(10), ForeignKey("t_score_dimension.dim_id")
    )
    content: Mapped[str | None] = mapped_column(MEDIUMTEXT)
    wiki_kb_id: Mapped[str | None] = mapped_column(String(50))
    wiki_slug: Mapped[str | None] = mapped_column(String(255))
    file_name: Mapped[str | None] = mapped_column(String(200))
    file_ext: Mapped[str | None] = mapped_column(String(10))
    file_key: Mapped[str | None] = mapped_column(String(500))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    is_mandatory: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    is_enabled: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=1)
    __table_args__ = (
        UniqueConstraint("module_id", "slug", name="uk_learning_unit_1"),
        UniqueConstraint("module_id", "id", name="uk_learning_unit_2"),
        Index("ix_learning_unit_3", "module_id", "is_enabled", "sort_order"),
        Index("ix_learning_unit_4", "module_id", "unit_type", "sort_order"),
        Index("ix_learning_unit_5", "wiki_kb_id", "wiki_slug"),
        Index("ix_learning_unit_6", "dim_id", "is_enabled"),
        CheckConstraint(
            "sort_order >= 0 AND is_mandatory IN (0,1) AND is_enabled IN (0,1)",
            name="ck_learning_unit_7",
        ),
        CheckConstraint(
            "(wiki_kb_id IS NULL AND wiki_slug IS NULL) OR (wiki_kb_id IS NOT NULL AND wiki_slug IS NOT NULL)",
            name="ck_learning_unit_8",
        ),
        CheckConstraint(
            "(unit_type = 'WIKI' AND wiki_slug IS NOT NULL) OR (unit_type = 'FILE' AND file_key IS NOT NULL) OR (unit_type = 'TEXT' AND content IS NOT NULL)",
            name="ck_learning_unit_9",
        ),
    )


class LearningProgress(Stamp, Base):
    __tablename__ = "t_learning_progress"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    unit_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("t_learning_unit.id"))
    status: Mapped[str] = mapped_column(String(20), default="NOT_STARTED")
    progress: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    started_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    learned_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        UniqueConstraint("emp_id", "unit_id", name="uk_learning_progress_1"),
        Index("ix_learning_progress_2", "emp_id", "status"),
        Index("ix_learning_progress_3", "unit_id", "status"),
        Index("ix_learning_progress_4", "learned_at", "emp_id"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="ck_learning_progress_5"),
        CheckConstraint(
            "(status = 'NOT_STARTED' AND progress = 0 AND completed_at IS NULL) OR (status = 'IN_PROGRESS' AND progress < 100 AND completed_at IS NULL) OR (status = 'COMPLETED' AND progress = 100 AND completed_at IS NOT NULL)",
            name="ck_learning_progress_6",
        ),
    )


class LearningEvent(Stamp, Base):
    __tablename__ = "t_learning_event"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    progress_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("t_learning_progress.id")
    )
    progress_version: Mapped[int] = mapped_column(Integer)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    unit_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("t_learning_unit.id"))
    progress: Mapped[int] = mapped_column(TINYINT(unsigned=True))
    occurred_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    __table_args__ = (
        UniqueConstraint("progress_id", "progress_version", name="uk_learning_event_1"),
        Index("ix_learning_event_2", "occurred_at", "emp_id"),
        Index("ix_learning_event_3", "emp_id", "occurred_at"),
    )


# A4 题库、陪练、答题与评分版本


class QuestionBank(Stamp, Base):
    __tablename__ = "t_question_bank"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    process: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("t_process.code")
    )
    dim_id: Mapped[str | None] = mapped_column(
        String(10), ForeignKey("t_score_dimension.dim_id")
    )
    dept_code: Mapped[str | None] = mapped_column(String(50), ForeignKey("t_department.code"))
    direction: Mapped[str] = mapped_column(String(50))
    question_text: Mapped[str] = mapped_column(MEDIUMTEXT)
    reference_points: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    sources: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")
    archived: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    generation_job_id: Mapped[str | None] = mapped_column(String(50))
    __table_args__ = (
        UniqueConstraint("fingerprint", name="uk_question_bank_1"),
        Index("ix_question_bank_2", "process", "status", "archived", "dim_id"),
        Index("ix_question_bank_3", "updated_at", "id"),
    )


class PracticeSession(Stamp, Base):
    __tablename__ = "t_practice_session"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    module_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("t_module.id"))
    unit_id: Mapped[int | None] = mapped_column(BigInteger)
    process: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("t_process.code")
    )
    practice_type: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="IN_PROGRESS")
    dept_code: Mapped[str | None] = mapped_column(String(50), ForeignKey("t_department.code"))
    job_rank: Mapped[int | None] = mapped_column(TINYINT(unsigned=True), ForeignKey("t_job_rank.job_rank"))
    pass_line_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    config_snapshot: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    total_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    rolling_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    rolling_count: Mapped[int | None] = mapped_column(SmallInteger)
    pass_status: Mapped[str | None] = mapped_column(String(20))
    current_run_no: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    cancelled_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    external_ref: Mapped[str | None] = mapped_column(String(100))
    version: Mapped[int] = mapped_column(Integer, default=1)
    active_scope: Mapped[str | None] = mapped_column(
        String(80),
        Computed(
            "CASE WHEN status IN ('IN_PROGRESS','SCORING') THEN "
            "CASE WHEN practice_type = 'PROCESS' THEN CONCAT('P:',process) "
            "ELSE CONCAT('U:',unit_id) END ELSE NULL END"
        ),
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["module_id", "unit_id"],
            ["t_learning_unit.module_id", "t_learning_unit.id"],
            name="fk_practice_session_1",
        ),
        UniqueConstraint("emp_id", "active_scope", name="uk_practice_session_2"),
        Index("ix_practice_session_3", "emp_id", "completed_at", "id"),
        Index("ix_practice_session_4", "emp_id", "process", "status"),
        Index("ix_practice_session_5", "module_id", "unit_id"),
        Index("ix_practice_session_6", "status", "started_at"),
        Index("ix_practice_session_7", "completed_at", "id"),
        CheckConstraint(
            "(practice_type = 'UNIT' AND unit_id IS NOT NULL AND process IS NULL) OR (practice_type = 'PROCESS' AND unit_id IS NULL AND process IS NOT NULL)",
            name="ck_practice_session_8",
        ),
        CheckConstraint(
            "total_score IS NULL OR total_score BETWEEN 0 AND 100",
            name="ck_practice_session_9",
        ),
    )


class QuestionRecord(Stamp, Base):
    __tablename__ = "t_question_record"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    session_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("t_practice_session.id")
    )
    bank_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("t_question_bank.id")
    )
    question_index: Mapped[int] = mapped_column(TINYINT(unsigned=True))
    direction: Mapped[str | None] = mapped_column(String(50))
    question_text: Mapped[str] = mapped_column(MEDIUMTEXT)
    reference_snapshot: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    user_text: Mapped[str | None] = mapped_column(MEDIUMTEXT)
    mcp_sources: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    answered_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    answer_key: Mapped[str | None] = mapped_column(String(100))
    __table_args__ = (
        UniqueConstraint("session_id", "question_index", name="uk_question_record_1"),
        UniqueConstraint("session_id", "answer_key", name="uk_question_record_2"),
        CheckConstraint("question_index BETWEEN 1 AND 8", name="ck_question_record_3"),
    )


class ScoreRun(Stamp, Base):
    __tablename__ = "t_score_run"
    session_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("t_practice_session.id"), primary_key=True
    )
    run_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="PENDING")
    requested_by: Mapped[str] = mapped_column(String(100))
    config_snapshot: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    input_digest: Mapped[str] = mapped_column(String(64))
    result_digest: Mapped[str | None] = mapped_column(String(64))
    error_code: Mapped[str | None] = mapped_column(String(60))
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    __table_args__ = (
        Index("ix_score_run_1", "status", "created_at"),
        CheckConstraint("run_no > 0", name="ck_score_run_2"),
    )


class AnswerGrade(Stamp, Base):
    __tablename__ = "t_answer_grade"
    session_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    run_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    question_index: Mapped[int] = mapped_column(
        TINYINT(unsigned=True), primary_key=True
    )
    score: Mapped[Decimal] = mapped_column(Numeric(5, 1))
    hit_points: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    missed_points: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    suggestion: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "run_no"],
            ["t_score_run.session_id", "t_score_run.run_no"],
            name="fk_answer_grade_1",
        ),
        ForeignKeyConstraint(
            ["session_id", "question_index"],
            ["t_question_record.session_id", "t_question_record.question_index"],
            name="fk_answer_grade_2",
        ),
        CheckConstraint("score BETWEEN 0 AND 100", name="ck_answer_grade_3"),
    )


class TrainingScore(Stamp, Base):
    __tablename__ = "t_training_score"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(50))
    run_no: Mapped[int] = mapped_column(Integer)
    dim_id: Mapped[str] = mapped_column(
        String(10), ForeignKey("t_score_dimension.dim_id")
    )
    dim_name_snapshot: Mapped[str] = mapped_column(String(50))
    sort_order: Mapped[int] = mapped_column(Integer)
    score: Mapped[Decimal] = mapped_column(Numeric(5, 1))
    weight_snapshot: Mapped[Decimal] = mapped_column(Numeric(7, 6))
    hit_points: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    missed_points: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    suggestion: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "run_no"],
            ["t_score_run.session_id", "t_score_run.run_no"],
            name="fk_training_score_1",
        ),
        UniqueConstraint("session_id", "run_no", "dim_id", name="uk_training_score_2"),
        Index("ix_training_score_3", "dim_id"),
        CheckConstraint(
            "weight_snapshot BETWEEN 0 AND 1 AND score BETWEEN 0 AND 100",
            name="ck_training_score_4",
        ),
    )


class PracticeReport(Stamp, Base):
    __tablename__ = "t_practice_report"
    session_id: Mapped[str] = mapped_column(String(50), primary_key=True)
    run_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    report_html: Mapped[str | None] = mapped_column(MEDIUMTEXT)
    dim_scores: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    direction_scores: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    weak_directions: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    learning_resources: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    summary: Mapped[str | None] = mapped_column(Text)
    overall_suggestion: Mapped[str | None] = mapped_column(Text)
    generated_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(
            ["session_id", "run_no"],
            ["t_score_run.session_id", "t_score_run.run_no"],
            name="fk_practice_report_1",
        ),
    )


# A5 文档同步、教学会话、每日卡片及画像


class DocumentBatch(Stamp, Base):
    __tablename__ = "t_document_batch"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    kb_id: Mapped[str] = mapped_column(String(50))
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="BUILDING")
    cursor_value: Mapped[str | None] = mapped_column(String(255))
    source_revision: Mapped[str | None] = mapped_column(String(150))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    synced_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    active_kb: Mapped[str | None] = mapped_column(
        String(50), Computed("CASE WHEN status = 'ACTIVE' THEN kb_id ELSE NULL END")
    )
    __table_args__ = (
        UniqueConstraint("kb_id", "id", name="uk_document_batch_1"),
        UniqueConstraint("active_kb", name="uk_document_batch_2"),
        Index("ix_document_batch_3", "kb_id", "status"),
    )


class DocumentTag(Stamp, Base):
    __tablename__ = "t_document_tag"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(50))
    kb_id: Mapped[str] = mapped_column(String(50))
    weknora_knowledge_id: Mapped[str] = mapped_column(String(50))
    department: Mapped[str] = mapped_column(String(50), ForeignKey("t_department.code"))
    process: Mapped[str] = mapped_column(String(50))
    knowledge_module: Mapped[str] = mapped_column(String(50))
    title: Mapped[str | None] = mapped_column(String(200))
    synced_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    __table_args__ = (
        ForeignKeyConstraint(
            ["kb_id", "batch_id"],
            ["t_document_batch.kb_id", "t_document_batch.id"],
            name="fk_document_tag_1",
        ),
        UniqueConstraint(
            "batch_id",
            "weknora_knowledge_id",
            "department",
            "process",
            "knowledge_module",
            name="uk_document_tag_2",
        ),
        Index(
            "ix_document_tag_3", "batch_id", "department", "process", "knowledge_module"
        ),
        Index("ix_document_tag_4", "kb_id", "weknora_knowledge_id"),
    )


class AiSession(Stamp, Base):
    __tablename__ = "t_ai_session"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    app_id: Mapped[str] = mapped_column(String(50), ForeignKey("t_app.id"))
    external_ref: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), default="OPEN")
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3))
    __table_args__ = (Index("ix_ai_session_1", "emp_id", "status", "expires_at"),)


class AiTurn(Stamp, Base):
    __tablename__ = "t_ai_turn"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(50), ForeignKey("t_ai_session.id"))
    turn_no: Mapped[int] = mapped_column(Integer)
    user_text: Mapped[str] = mapped_column(Text)
    answer_text: Mapped[str | None] = mapped_column(MEDIUMTEXT)
    sources: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(20), default="STREAMING")
    error_code: Mapped[str | None] = mapped_column(String(60))
    finished_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    live_session: Mapped[str | None] = mapped_column(
        String(50),
        Computed("CASE WHEN status = 'STREAMING' THEN session_id ELSE NULL END"),
    )
    __table_args__ = (
        UniqueConstraint("session_id", "turn_no", name="uk_ai_turn_1"),
        UniqueConstraint("live_session", name="uk_ai_turn_2"),
    )


class DailyCard(Stamp, Base):
    __tablename__ = "t_daily_card"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    emp_id: Mapped[str] = mapped_column(String(20), ForeignKey("t_employee.emp_id"))
    card_date: Mapped[date] = mapped_column(Date)
    scope_digest: Mapped[str] = mapped_column(String(64))
    title: Mapped[str | None] = mapped_column(String(200))
    content: Mapped[str | None] = mapped_column(Text)
    resources: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(20), default="GENERATING")
    lease_until: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    owner_token: Mapped[str | None] = mapped_column(String(50))
    generated_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    __table_args__ = (
        UniqueConstraint("emp_id", "card_date", "scope_digest", name="uk_daily_card_1"),
    )


class ProfileSnapshot(Stamp, Base):
    __tablename__ = "t_profile_snapshot"
    emp_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("t_employee.emp_id"), primary_key=True
    )
    scope_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    algorithm_version: Mapped[str] = mapped_column(String(20), primary_key=True)
    payload: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    sample_count: Mapped[int] = mapped_column(Integer, default=0)
    profile_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 1))
    last_completed_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    source_version: Mapped[int] = mapped_column(BigInteger)
    is_stale: Mapped[int] = mapped_column(TINYINT(unsigned=True), default=0)
    as_of: Mapped[datetime] = mapped_column(DATETIME(fsp=3))
    __table_args__ = (
        Index("ix_profile_snapshot_1", "scope_key", "algorithm_version", "is_stale"),
        Index("ix_profile_snapshot_2", "scope_key", "profile_score", "emp_id"),
    )


# A6 任务、幂等、导入与审计


class Job(Stamp, Base):
    __tablename__ = "t_job"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(40))
    dedupe_key: Mapped[str] = mapped_column(String(180))
    payload: Mapped[dict | list] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(String(20), default="QUEUED")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), default=utc_now)
    lease_until: Mapped[datetime | None] = mapped_column(DATETIME(fsp=3))
    owner_token: Mapped[str | None] = mapped_column(String(50))
    cursor_value: Mapped[str | None] = mapped_column(String(255))
    result: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(60))
    __table_args__ = (
        UniqueConstraint("job_type", "dedupe_key", name="uk_job_1"),
        Index("ix_job_2", "status", "available_at", "id"),
        Index("ix_job_3", "status", "lease_until"),
    )


class Idempotency(Stamp, Base):
    __tablename__ = "t_idempotency"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    subject: Mapped[str] = mapped_column(String(100))
    operation: Mapped[str] = mapped_column(String(100))
    request_key: Mapped[str] = mapped_column(String(128))
    request_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    response: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    result_ref: Mapped[str | None] = mapped_column(String(150))
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3))
    __table_args__ = (
        UniqueConstraint(
            "subject", "operation", "request_key", name="uk_idempotency_1"
        ),
        Index("ix_idempotency_2", "expires_at"),
    )


class ImportBatch(Stamp, Base):
    __tablename__ = "t_import_batch"
    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(50))
    file_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    total: Mapped[int] = mapped_column(Integer, default=0)
    created_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, default=0)
    unchanged_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (Index("ix_import_batch_1", "actor_id", "kind", "created_at"),)


class Audit(Stamp, Base):
    __tablename__ = "t_audit"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(150))
    outcome: Mapped[str] = mapped_column(String(30))
    change_summary: Mapped[dict | list | None] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (
        Index("ix_audit_1", "actor_id", "created_at"),
        Index("ix_audit_2", "target", "created_at"),
        Index("ix_audit_3", "request_id"),
    )


class AuthTicket(Base):
    """仅保存随机登录码或会话凭据的摘要。"""
    __tablename__ = "t_auth_ticket"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    audience: Mapped[str] = mapped_column(String(12))
    subject: Mapped[str] = mapped_column(String(50))
    auth_version: Mapped[int] = mapped_column(Integer)
    expires_at: Mapped[datetime] = mapped_column(DATETIME(fsp=3), index=True)
