"""Initial schema for the dedicated MySQL database."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "0001"
down_revision = None


def upgrade():
    op.create_table('t_app',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('scene', sa.String(length=30), nullable=False),
    sa.Column('provider_alias', sa.String(length=80), nullable=False),
    sa.Column('secret_ref', sa.String(length=255), nullable=True),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('archived', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active_scene', sa.String(length=30), sa.Computed('CASE WHEN status = 1 AND archived = 0 THEN scene ELSE NULL END', ), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('active_scene', name='uk_app_1')
    )
    op.create_index('ix_app_2', 't_app', ['scene', 'status'], unique=False)
    op.create_table('t_audit',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('request_id', sa.String(length=64), nullable=False),
    sa.Column('actor_id', sa.String(length=100), nullable=False),
    sa.Column('action', sa.String(length=80), nullable=False),
    sa.Column('target', sa.String(length=150), nullable=False),
    sa.Column('outcome', sa.String(length=30), nullable=False),
    sa.Column('change_summary', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_audit_1', 't_audit', ['actor_id', 'created_at'], unique=False)
    op.create_index('ix_audit_2', 't_audit', ['target', 'created_at'], unique=False)
    op.create_index('ix_audit_3', 't_audit', ['request_id'], unique=False)
    op.create_table('t_auth_ticket',
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('audience', sa.String(length=12), nullable=False),
    sa.Column('subject', sa.String(length=50), nullable=False),
    sa.Column('auth_version', sa.Integer(), nullable=False),
    sa.Column('expires_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('digest')
    )
    op.create_index(op.f('ix_t_auth_ticket_expires_at'), 't_auth_ticket', ['expires_at'], unique=False)
    op.create_table('t_department',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('code', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('parent_id', sa.BigInteger(), nullable=True),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['parent_id'], ['t_department.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code', name='uk_department_1')
    )
    op.create_index('ix_department_2', 't_department', ['parent_id', 'status'], unique=False)
    op.create_table('t_document_batch',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('kb_id', sa.String(length=50), nullable=False),
    sa.Column('mode', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('cursor_value', sa.String(length=255), nullable=True),
    sa.Column('source_revision', sa.String(length=150), nullable=True),
    sa.Column('row_count', sa.Integer(), nullable=False),
    sa.Column('synced_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('active_kb', sa.String(length=50), sa.Computed("CASE WHEN status = 'ACTIVE' THEN kb_id ELSE NULL END", ), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('active_kb', name='uk_document_batch_2'),
    sa.UniqueConstraint('kb_id', 'id', name='uk_document_batch_1')
    )
    op.create_index('ix_document_batch_3', 't_document_batch', ['kb_id', 'status'], unique=False)
    op.create_table('t_idempotency',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('subject', sa.String(length=100), nullable=False),
    sa.Column('operation', sa.String(length=100), nullable=False),
    sa.Column('request_key', sa.String(length=128), nullable=False),
    sa.Column('request_digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('response', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('result_ref', sa.String(length=150), nullable=True),
    sa.Column('expires_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('subject', 'operation', 'request_key', name='uk_idempotency_1')
    )
    op.create_index('ix_idempotency_2', 't_idempotency', ['expires_at'], unique=False)
    op.create_table('t_import_batch',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('actor_id', sa.String(length=50), nullable=False),
    sa.Column('file_digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('total', sa.Integer(), nullable=False),
    sa.Column('created_count', sa.Integer(), nullable=False),
    sa.Column('updated_count', sa.Integer(), nullable=False),
    sa.Column('unchanged_count', sa.Integer(), nullable=False),
    sa.Column('failed_count', sa.Integer(), nullable=False),
    sa.Column('errors', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_import_batch_1', 't_import_batch', ['actor_id', 'kind', 'created_at'], unique=False)
    op.create_table('t_job',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('job_type', sa.String(length=40), nullable=False),
    sa.Column('dedupe_key', sa.String(length=180), nullable=False),
    sa.Column('payload', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('available_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('lease_until', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('owner_token', sa.String(length=50), nullable=True),
    sa.Column('cursor_value', sa.String(length=255), nullable=True),
    sa.Column('result', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('error_code', sa.String(length=60), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('job_type', 'dedupe_key', name='uk_job_1')
    )
    op.create_index('ix_job_2', 't_job', ['status', 'available_at', 'id'], unique=False)
    op.create_index('ix_job_3', 't_job', ['status', 'lease_until'], unique=False)
    op.create_table('t_pass_line',
    sa.Column('role_code', sa.String(length=20), nullable=False),
    sa.Column('job_rank', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('pass_line', sa.Numeric(precision=5, scale=1), nullable=False),
    sa.Column('level_name', sa.String(length=20), nullable=True),
    sa.Column('is_enabled', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('pass_line BETWEEN 0 AND 100', name='ck_pass_line_1'),
    sa.PrimaryKeyConstraint('role_code', 'job_rank')
    )
    op.create_table('t_process',
    sa.Column('code', sa.String(length=50), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('parent_code', sa.String(length=50), nullable=True),
    sa.Column('is_leaf', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['parent_code'], ['t_process.code'], ),
    sa.PrimaryKeyConstraint('code')
    )
    op.create_index('ix_process_1', 't_process', ['parent_code', 'status', 'sort_order'], unique=False)
    op.create_table('t_score_dimension',
    sa.Column('dim_id', sa.String(length=10), nullable=False),
    sa.Column('dim_name', sa.String(length=50), nullable=False),
    sa.Column('suggestion', sa.Text(), nullable=True),
    sa.Column('role_weights', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.PrimaryKeyConstraint('dim_id'),
    sa.UniqueConstraint('dim_name', name='uk_score_dimension_1')
    )
    op.create_index('ix_score_dimension_2', 't_score_dimension', ['status', 'sort_order'], unique=False)
    op.create_table('t_wiki_page',
    sa.Column('kb_id', sa.String(length=50), nullable=False),
    sa.Column('slug', sa.String(length=200), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('page_type', sa.String(length=50), nullable=True),
    sa.Column('content', mysql.MEDIUMTEXT(), nullable=True),
    sa.Column('synced_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('source_revision', sa.String(length=150), nullable=True),
    sa.Column('source_updated_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('is_enabled', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('is_enabled IN (0,1)', name='ck_wiki_page_enabled'),
    sa.PrimaryKeyConstraint('kb_id', 'slug')
    )
    op.create_index('ix_wiki_page_1', 't_wiki_page', ['kb_id', 'page_type'], unique=False)
    op.create_table('t_document_tag',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('batch_id', sa.String(length=50), nullable=False),
    sa.Column('kb_id', sa.String(length=50), nullable=False),
    sa.Column('weknora_knowledge_id', sa.String(length=50), nullable=False),
    sa.Column('department', sa.String(length=50), nullable=False),
    sa.Column('process', sa.String(length=50), nullable=False),
    sa.Column('knowledge_module', sa.String(length=50), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=True),
    sa.Column('synced_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['kb_id', 'batch_id'], ['t_document_batch.kb_id', 't_document_batch.id'], name='fk_document_tag_1'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('batch_id', 'weknora_knowledge_id', 'department', 'process', 'knowledge_module', name='uk_document_tag_2')
    )
    op.create_index('ix_document_tag_3', 't_document_tag', ['batch_id', 'department', 'process', 'knowledge_module'], unique=False)
    op.create_index('ix_document_tag_4', 't_document_tag', ['kb_id', 'weknora_knowledge_id'], unique=False)
    op.create_table('t_employee',
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=50), nullable=False),
    sa.Column('dept_id', sa.BigInteger(), nullable=False),
    sa.Column('role_code', sa.String(length=20), nullable=True),
    sa.Column('job_rank', mysql.TINYINT(unsigned=True), nullable=True),
    sa.Column('one_lvl_org_short', sa.String(length=100), nullable=True),
    sa.Column('tw_lvl_org_short', sa.String(length=100), nullable=True),
    sa.Column('org_perso_scope_txt', sa.String(length=100), nullable=True),
    sa.Column('position', sa.String(length=100), nullable=True),
    sa.Column('ent_date', sa.Date(), nullable=True),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('process_version', sa.Integer(), nullable=False),
    sa.Column('profile_revision', sa.BigInteger(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('status IN (0,1)', name='ck_employee_3'),
    sa.ForeignKeyConstraint(['dept_id'], ['t_department.id'], ),
    sa.PrimaryKeyConstraint('emp_id')
    )
    op.create_index('ix_employee_1', 't_employee', ['dept_id', 'status', 'emp_id'], unique=False)
    op.create_index('ix_employee_2', 't_employee', ['role_code', 'job_rank'], unique=False)
    op.create_table('t_module',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('category', sa.String(length=20), nullable=False),
    sa.Column('process', sa.String(length=50), nullable=True),
    sa.Column('is_practice_entry', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('is_enabled', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('entry_process', sa.String(length=50), sa.Computed('CASE WHEN is_practice_entry = 1 AND is_enabled = 1 THEN process ELSE NULL END', ), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint("(category = 'GENERAL' AND process IS NULL AND is_practice_entry = 0) OR (category = 'PROCESS' AND process IS NOT NULL)", name='ck_module_4'),
    sa.ForeignKeyConstraint(['process'], ['t_process.code'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('entry_process', name='uk_module_3')
    )
    op.create_index('ix_module_1', 't_module', ['category', 'is_enabled', 'sort_order'], unique=False)
    op.create_index('ix_module_2', 't_module', ['process', 'is_enabled'], unique=False)
    op.create_table('t_question_bank',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('process', sa.String(length=50), nullable=True),
    sa.Column('dim_id', sa.String(length=10), nullable=True),
    sa.Column('role_code', sa.String(length=20), nullable=True),
    sa.Column('direction', sa.String(length=50), nullable=False),
    sa.Column('question_text', mysql.MEDIUMTEXT(), nullable=False),
    sa.Column('reference_points', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('sources', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('archived', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('generation_job_id', sa.String(length=50), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['dim_id'], ['t_score_dimension.dim_id'], ),
    sa.ForeignKeyConstraint(['process'], ['t_process.code'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('fingerprint', name='uk_question_bank_1')
    )
    op.create_index('ix_question_bank_2', 't_question_bank', ['process', 'status', 'archived', 'dim_id'], unique=False)
    op.create_index('ix_question_bank_3', 't_question_bank', ['updated_at', 'id'], unique=False)
    op.create_table('t_standard_item',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('scope_type', sa.String(length=12), nullable=False),
    sa.Column('role_code', sa.String(length=20), nullable=False),
    sa.Column('job_rank', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('dim_id', sa.String(length=10), nullable=True),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint("scope_type IN ('GENERAL','PROCESS')", name='ck_standard_item_2'),
    sa.ForeignKeyConstraint(['dim_id'], ['t_score_dimension.dim_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_standard_item_1', 't_standard_item', ['role_code', 'job_rank', 'status', 'sort_order'], unique=False)
    op.create_table('t_account',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('username', sa.String(length=100), nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=True),
    sa.Column('iam_subject', sa.String(length=150), nullable=True),
    sa.Column('password_hash', sa.String(length=255), nullable=True),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('auth_version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('iam_subject', name='uk_account_2'),
    sa.UniqueConstraint('username', name='uk_account_1')
    )
    op.create_table('t_ai_session',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('app_id', sa.String(length=50), nullable=False),
    sa.Column('external_ref', sa.String(length=100), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('expires_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['app_id'], ['t_app.id'], ),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_ai_session_1', 't_ai_session', ['emp_id', 'status', 'expires_at'], unique=False)
    op.create_table('t_daily_card',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('card_date', sa.Date(), nullable=False),
    sa.Column('scope_digest', sa.String(length=64), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=True),
    sa.Column('content', sa.Text(), nullable=True),
    sa.Column('resources', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('lease_until', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('owner_token', sa.String(length=50), nullable=True),
    sa.Column('generated_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('emp_id', 'card_date', 'scope_digest', name='uk_daily_card_1')
    )
    op.create_table('t_employee_process',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('process', sa.String(length=50), nullable=False),
    sa.Column('is_enabled', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.ForeignKeyConstraint(['process'], ['t_process.code'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('emp_id', 'process', name='uk_employee_process_1')
    )
    op.create_index('ix_employee_process_2', 't_employee_process', ['process', 'is_enabled', 'emp_id'], unique=False)
    op.create_table('t_learning_unit',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('module_id', sa.BigInteger(), nullable=False),
    sa.Column('unit_type', sa.String(length=20), nullable=False),
    sa.Column('slug', sa.String(length=200), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('dim_id', sa.String(length=10), nullable=True),
    sa.Column('content', mysql.MEDIUMTEXT(), nullable=True),
    sa.Column('wiki_kb_id', sa.String(length=50), nullable=True),
    sa.Column('wiki_slug', sa.String(length=200), nullable=True),
    sa.Column('file_name', sa.String(length=200), nullable=True),
    sa.Column('file_ext', sa.String(length=10), nullable=True),
    sa.Column('file_key', sa.String(length=500), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('is_mandatory', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('is_enabled', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint("(unit_type = 'WIKI' AND wiki_slug IS NOT NULL) OR (unit_type = 'FILE' AND file_key IS NOT NULL) OR (unit_type = 'TEXT' AND content IS NOT NULL)", name='ck_learning_unit_9'),
    sa.CheckConstraint('(wiki_kb_id IS NULL AND wiki_slug IS NULL) OR (wiki_kb_id IS NOT NULL AND wiki_slug IS NOT NULL)', name='ck_learning_unit_8'),
    sa.CheckConstraint('sort_order >= 0 AND is_mandatory IN (0,1) AND is_enabled IN (0,1)', name='ck_learning_unit_7'),
    sa.ForeignKeyConstraint(['dim_id'], ['t_score_dimension.dim_id'], ),
    sa.ForeignKeyConstraint(['module_id'], ['t_module.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('module_id', 'id', name='uk_learning_unit_2'),
    sa.UniqueConstraint('module_id', 'slug', name='uk_learning_unit_1')
    )
    op.create_index('ix_learning_unit_3', 't_learning_unit', ['module_id', 'is_enabled', 'sort_order'], unique=False)
    op.create_index('ix_learning_unit_4', 't_learning_unit', ['module_id', 'unit_type', 'sort_order'], unique=False)
    op.create_index('ix_learning_unit_5', 't_learning_unit', ['wiki_kb_id', 'wiki_slug'], unique=False)
    op.create_index('ix_learning_unit_6', 't_learning_unit', ['dim_id', 'is_enabled'], unique=False)
    op.create_table('t_module_scope',
    sa.Column('module_id', sa.BigInteger(), nullable=False),
    sa.Column('dept_id', sa.BigInteger(), nullable=False),
    sa.Column('role_code', sa.String(length=20), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['dept_id'], ['t_department.id'], ),
    sa.ForeignKeyConstraint(['module_id'], ['t_module.id'], ),
    sa.PrimaryKeyConstraint('module_id', 'dept_id', 'role_code')
    )
    op.create_index('ix_module_scope_1', 't_module_scope', ['dept_id', 'role_code', 'module_id'], unique=False)
    op.create_table('t_process_standard',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('process', sa.String(length=50), nullable=False),
    sa.Column('standard_item_id', sa.String(length=50), nullable=False),
    sa.Column('target', sa.Text(), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('status', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['process'], ['t_process.code'], ),
    sa.ForeignKeyConstraint(['standard_item_id'], ['t_standard_item.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('process', 'standard_item_id', name='uk_process_standard_1')
    )
    op.create_table('t_profile_snapshot',
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('scope_key', sa.String(length=64), nullable=False),
    sa.Column('algorithm_version', sa.String(length=20), nullable=False),
    sa.Column('payload', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('sample_count', sa.Integer(), nullable=False),
    sa.Column('profile_score', sa.Numeric(precision=5, scale=1), nullable=True),
    sa.Column('last_completed_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('source_version', sa.BigInteger(), nullable=False),
    sa.Column('is_stale', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('as_of', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.PrimaryKeyConstraint('emp_id', 'scope_key', 'algorithm_version')
    )
    op.create_index('ix_profile_snapshot_1', 't_profile_snapshot', ['scope_key', 'algorithm_version', 'is_stale'], unique=False)
    op.create_index('ix_profile_snapshot_2', 't_profile_snapshot', ['scope_key', 'profile_score', 'emp_id'], unique=False)
    op.create_table('t_account_grant',
    sa.Column('account_id', sa.String(length=50), nullable=False),
    sa.Column('permission', sa.String(length=80), nullable=False),
    sa.Column('scope_key', sa.String(length=64), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['t_account.id'], ),
    sa.PrimaryKeyConstraint('account_id', 'permission', 'scope_key')
    )
    op.create_index('ix_account_grant_1', 't_account_grant', ['permission', 'scope_key'], unique=False)
    op.create_table('t_ai_turn',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('turn_no', sa.Integer(), nullable=False),
    sa.Column('user_text', sa.Text(), nullable=False),
    sa.Column('answer_text', mysql.MEDIUMTEXT(), nullable=True),
    sa.Column('sources', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('error_code', sa.String(length=60), nullable=True),
    sa.Column('finished_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('live_session', sa.String(length=50), sa.Computed("CASE WHEN status = 'STREAMING' THEN session_id ELSE NULL END", ), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['session_id'], ['t_ai_session.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('live_session', name='uk_ai_turn_2'),
    sa.UniqueConstraint('session_id', 'turn_no', name='uk_ai_turn_1')
    )
    op.create_table('t_learning_progress',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('unit_id', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('progress', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('started_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('learned_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('completed_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint("(status = 'NOT_STARTED' AND progress = 0 AND completed_at IS NULL) OR (status = 'IN_PROGRESS' AND progress < 100 AND completed_at IS NULL) OR (status = 'COMPLETED' AND progress = 100 AND completed_at IS NOT NULL)", name='ck_learning_progress_6'),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name='ck_learning_progress_5'),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.ForeignKeyConstraint(['unit_id'], ['t_learning_unit.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('emp_id', 'unit_id', name='uk_learning_progress_1')
    )
    op.create_index('ix_learning_progress_2', 't_learning_progress', ['emp_id', 'status'], unique=False)
    op.create_index('ix_learning_progress_3', 't_learning_progress', ['unit_id', 'status'], unique=False)
    op.create_index('ix_learning_progress_4', 't_learning_progress', ['learned_at', 'emp_id'], unique=False)
    op.create_table('t_practice_session',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('module_id', sa.BigInteger(), nullable=False),
    sa.Column('unit_id', sa.BigInteger(), nullable=True),
    sa.Column('process', sa.String(length=50), nullable=True),
    sa.Column('practice_type', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('role_code', sa.String(length=20), nullable=True),
    sa.Column('job_rank', mysql.TINYINT(unsigned=True), nullable=True),
    sa.Column('pass_line_snapshot', sa.Numeric(precision=5, scale=1), nullable=True),
    sa.Column('config_snapshot', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('total_score', sa.Numeric(precision=5, scale=1), nullable=True),
    sa.Column('pass_status', sa.String(length=20), nullable=True),
    sa.Column('current_run_no', sa.Integer(), nullable=True),
    sa.Column('started_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('completed_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('cancelled_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('external_ref', sa.String(length=100), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('active_scope', sa.String(length=80), sa.Computed("CASE WHEN status IN ('IN_PROGRESS','SCORING') THEN CASE WHEN practice_type = 'PROCESS' THEN CONCAT('P:',process) ELSE CONCAT('U:',unit_id) END ELSE NULL END", ), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint("(practice_type = 'UNIT' AND unit_id IS NOT NULL AND process IS NULL) OR (practice_type = 'PROCESS' AND unit_id IS NULL AND process IS NOT NULL)", name='ck_practice_session_8'),
    sa.CheckConstraint('total_score IS NULL OR total_score BETWEEN 0 AND 100', name='ck_practice_session_9'),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.ForeignKeyConstraint(['module_id', 'unit_id'], ['t_learning_unit.module_id', 't_learning_unit.id'], name='fk_practice_session_1'),
    sa.ForeignKeyConstraint(['module_id'], ['t_module.id'], ),
    sa.ForeignKeyConstraint(['process'], ['t_process.code'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('emp_id', 'active_scope', name='uk_practice_session_2')
    )
    op.create_index('ix_practice_session_3', 't_practice_session', ['emp_id', 'completed_at', 'id'], unique=False)
    op.create_index('ix_practice_session_4', 't_practice_session', ['emp_id', 'process', 'status'], unique=False)
    op.create_index('ix_practice_session_5', 't_practice_session', ['module_id', 'unit_id'], unique=False)
    op.create_index('ix_practice_session_6', 't_practice_session', ['status', 'started_at'], unique=False)
    op.create_index('ix_practice_session_7', 't_practice_session', ['completed_at', 'id'], unique=False)
    op.create_table('t_learning_event',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('progress_id', sa.BigInteger(), nullable=False),
    sa.Column('progress_version', sa.Integer(), nullable=False),
    sa.Column('emp_id', sa.String(length=20), nullable=False),
    sa.Column('unit_id', sa.BigInteger(), nullable=False),
    sa.Column('progress', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('occurred_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['emp_id'], ['t_employee.emp_id'], ),
    sa.ForeignKeyConstraint(['progress_id'], ['t_learning_progress.id'], ),
    sa.ForeignKeyConstraint(['unit_id'], ['t_learning_unit.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('progress_id', 'progress_version', name='uk_learning_event_1')
    )
    op.create_index('ix_learning_event_2', 't_learning_event', ['occurred_at', 'emp_id'], unique=False)
    op.create_index('ix_learning_event_3', 't_learning_event', ['emp_id', 'occurred_at'], unique=False)
    op.create_table('t_question_record',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('bank_id', sa.String(length=50), nullable=True),
    sa.Column('question_index', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('direction', sa.String(length=50), nullable=True),
    sa.Column('question_text', mysql.MEDIUMTEXT(), nullable=False),
    sa.Column('reference_snapshot', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('user_text', mysql.MEDIUMTEXT(), nullable=True),
    sa.Column('mcp_sources', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('answered_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('answer_key', sa.String(length=100), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('question_index BETWEEN 1 AND 8', name='ck_question_record_3'),
    sa.ForeignKeyConstraint(['bank_id'], ['t_question_bank.id'], ),
    sa.ForeignKeyConstraint(['session_id'], ['t_practice_session.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('session_id', 'answer_key', name='uk_question_record_2'),
    sa.UniqueConstraint('session_id', 'question_index', name='uk_question_record_1')
    )
    op.create_table('t_score_run',
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('run_no', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('requested_by', sa.String(length=100), nullable=False),
    sa.Column('config_snapshot', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('input_digest', sa.String(length=64), nullable=False),
    sa.Column('result_digest', sa.String(length=64), nullable=True),
    sa.Column('error_code', sa.String(length=60), nullable=True),
    sa.Column('published_at', mysql.DATETIME(fsp=3), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('run_no > 0', name='ck_score_run_2'),
    sa.ForeignKeyConstraint(['session_id'], ['t_practice_session.id'], ),
    sa.PrimaryKeyConstraint('session_id', 'run_no')
    )
    op.create_index('ix_score_run_1', 't_score_run', ['status', 'created_at'], unique=False)
    op.create_table('t_answer_grade',
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('run_no', sa.Integer(), nullable=False),
    sa.Column('question_index', mysql.TINYINT(unsigned=True), nullable=False),
    sa.Column('score', sa.Numeric(precision=5, scale=1), nullable=False),
    sa.Column('hit_points', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('missed_points', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('suggestion', sa.Text(), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('score BETWEEN 0 AND 100', name='ck_answer_grade_3'),
    sa.ForeignKeyConstraint(['session_id', 'question_index'], ['t_question_record.session_id', 't_question_record.question_index'], name='fk_answer_grade_2'),
    sa.ForeignKeyConstraint(['session_id', 'run_no'], ['t_score_run.session_id', 't_score_run.run_no'], name='fk_answer_grade_1'),
    sa.PrimaryKeyConstraint('session_id', 'run_no', 'question_index')
    )
    op.create_table('t_practice_report',
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('run_no', sa.Integer(), nullable=False),
    sa.Column('report_html', mysql.MEDIUMTEXT(), nullable=True),
    sa.Column('dim_scores', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('direction_scores', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('weak_directions', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('learning_resources', sa.JSON(none_as_null=True), nullable=False),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('overall_suggestion', sa.Text(), nullable=True),
    sa.Column('generated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.ForeignKeyConstraint(['session_id', 'run_no'], ['t_score_run.session_id', 't_score_run.run_no'], name='fk_practice_report_1'),
    sa.PrimaryKeyConstraint('session_id', 'run_no')
    )
    op.create_table('t_training_score',
    sa.Column('id', sa.String(length=50), nullable=False),
    sa.Column('session_id', sa.String(length=50), nullable=False),
    sa.Column('run_no', sa.Integer(), nullable=False),
    sa.Column('dim_id', sa.String(length=10), nullable=False),
    sa.Column('dim_name_snapshot', sa.String(length=50), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('score', sa.Numeric(precision=5, scale=1), nullable=False),
    sa.Column('weight_snapshot', sa.Numeric(precision=7, scale=6), nullable=False),
    sa.Column('hit_points', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('missed_points', sa.JSON(none_as_null=True), nullable=True),
    sa.Column('suggestion', sa.Text(), nullable=True),
    sa.Column('created_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.Column('updated_at', mysql.DATETIME(fsp=3), nullable=False),
    sa.CheckConstraint('weight_snapshot BETWEEN 0 AND 1 AND score BETWEEN 0 AND 100', name='ck_training_score_4'),
    sa.ForeignKeyConstraint(['dim_id'], ['t_score_dimension.dim_id'], ),
    sa.ForeignKeyConstraint(['session_id', 'run_no'], ['t_score_run.session_id', 't_score_run.run_no'], name='fk_training_score_1'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('session_id', 'run_no', 'dim_id', name='uk_training_score_2')
    )
    op.create_index('ix_training_score_3', 't_training_score', ['dim_id'], unique=False)


def downgrade():
    op.drop_index('ix_training_score_3', table_name='t_training_score')
    op.drop_table('t_training_score')
    op.drop_table('t_practice_report')
    op.drop_table('t_answer_grade')
    op.drop_index('ix_score_run_1', table_name='t_score_run')
    op.drop_table('t_score_run')
    op.drop_table('t_question_record')
    op.drop_index('ix_learning_event_3', table_name='t_learning_event')
    op.drop_index('ix_learning_event_2', table_name='t_learning_event')
    op.drop_table('t_learning_event')
    op.drop_index('ix_practice_session_7', table_name='t_practice_session')
    op.drop_index('ix_practice_session_6', table_name='t_practice_session')
    op.drop_index('ix_practice_session_5', table_name='t_practice_session')
    op.drop_index('ix_practice_session_4', table_name='t_practice_session')
    op.drop_index('ix_practice_session_3', table_name='t_practice_session')
    op.drop_table('t_practice_session')
    op.drop_index('ix_learning_progress_4', table_name='t_learning_progress')
    op.drop_index('ix_learning_progress_3', table_name='t_learning_progress')
    op.drop_index('ix_learning_progress_2', table_name='t_learning_progress')
    op.drop_table('t_learning_progress')
    op.drop_table('t_ai_turn')
    op.drop_index('ix_account_grant_1', table_name='t_account_grant')
    op.drop_table('t_account_grant')
    op.drop_index('ix_profile_snapshot_2', table_name='t_profile_snapshot')
    op.drop_index('ix_profile_snapshot_1', table_name='t_profile_snapshot')
    op.drop_table('t_profile_snapshot')
    op.drop_table('t_process_standard')
    op.drop_index('ix_module_scope_1', table_name='t_module_scope')
    op.drop_table('t_module_scope')
    op.drop_index('ix_learning_unit_6', table_name='t_learning_unit')
    op.drop_index('ix_learning_unit_5', table_name='t_learning_unit')
    op.drop_index('ix_learning_unit_4', table_name='t_learning_unit')
    op.drop_index('ix_learning_unit_3', table_name='t_learning_unit')
    op.drop_table('t_learning_unit')
    op.drop_index('ix_employee_process_2', table_name='t_employee_process')
    op.drop_table('t_employee_process')
    op.drop_table('t_daily_card')
    op.drop_index('ix_ai_session_1', table_name='t_ai_session')
    op.drop_table('t_ai_session')
    op.drop_table('t_account')
    op.drop_index('ix_standard_item_1', table_name='t_standard_item')
    op.drop_table('t_standard_item')
    op.drop_index('ix_question_bank_3', table_name='t_question_bank')
    op.drop_index('ix_question_bank_2', table_name='t_question_bank')
    op.drop_table('t_question_bank')
    op.drop_index('ix_module_2', table_name='t_module')
    op.drop_index('ix_module_1', table_name='t_module')
    op.drop_table('t_module')
    op.drop_index('ix_employee_2', table_name='t_employee')
    op.drop_index('ix_employee_1', table_name='t_employee')
    op.drop_table('t_employee')
    op.drop_index('ix_document_tag_4', table_name='t_document_tag')
    op.drop_index('ix_document_tag_3', table_name='t_document_tag')
    op.drop_table('t_document_tag')
    op.drop_index('ix_wiki_page_1', table_name='t_wiki_page')
    op.drop_table('t_wiki_page')
    op.drop_index('ix_score_dimension_2', table_name='t_score_dimension')
    op.drop_table('t_score_dimension')
    op.drop_index('ix_process_1', table_name='t_process')
    op.drop_table('t_process')
    op.drop_table('t_pass_line')
    op.drop_index('ix_job_3', table_name='t_job')
    op.drop_index('ix_job_2', table_name='t_job')
    op.drop_table('t_job')
    op.drop_index('ix_import_batch_1', table_name='t_import_batch')
    op.drop_table('t_import_batch')
    op.drop_index('ix_idempotency_2', table_name='t_idempotency')
    op.drop_table('t_idempotency')
    op.drop_index('ix_document_batch_3', table_name='t_document_batch')
    op.drop_table('t_document_batch')
    op.drop_index('ix_department_2', table_name='t_department')
    op.drop_table('t_department')
    op.drop_index(op.f('ix_t_auth_ticket_expires_at'), table_name='t_auth_ticket')
    op.drop_table('t_auth_ticket')
    op.drop_index('ix_audit_3', table_name='t_audit')
    op.drop_index('ix_audit_2', table_name='t_audit')
    op.drop_index('ix_audit_1', table_name='t_audit')
    op.drop_table('t_audit')
    op.drop_index('ix_app_2', table_name='t_app')
    op.drop_table('t_app')
