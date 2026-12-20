from datetime import timedelta
from decimal import Decimal

from app.clock import local_day, period_bounds, utc_now
from app.core import uid
from app.entities import AppConfig, PassLine, ProcessStandard
from app.repositories.admin import ConfigurationRepo
from app.repositories.scoring_period import period_config
from app.services.admin_common import AdminContext, check, found, mutation, paged, pick, update_row, version


def period_view(row):
    start, stop = period_bounds(utc_now(), row.period)
    return dict(period=row.period, version=row.version, period_start=local_day(start).isoformat(),
                period_end=(local_day(stop) - timedelta(days=1)).isoformat())


def validate_weights(dims, dept_codes):
    check(dept_codes, "WEIGHT_SET_INCOMPLETE", "暂无已启用部门", 409)
    enabled = [d for d in dims if d.status]
    check(len(enabled) == 6, "WEIGHT_SET_INCOMPLETE", "必须保留 6 个启用维度", 409)
    for dim in enabled:
        check(isinstance(dim.dept_weights, dict) and set(dim.dept_weights) == set(dept_codes),
              "WEIGHT_SET_INCOMPLETE", "请填写所有部门权重", 409)
    for dept_code in dept_codes:
        weights = [Decimal(str(d.dept_weights[dept_code])) for d in enabled]
        check(all(v.is_finite() and 0 <= v <= 1 for v in weights) and sum(weights) == 1,
              "WEIGHT_SET_INCOMPLETE", f"{dept_code} 的六维权重合计必须是 100%", 409)


def _weight_columns(rows, codes):
    return {code: {d.dim_id: d.dept_weights.get(code) for d in rows
                   if d.status and isinstance(d.dept_weights, dict)} for code in codes}


def level_view(row):
    return dict(dept_code=row.dept_code, pass_line=float(row.pass_line),
                **pick(row, "job_rank level_name is_enabled version"))


def app_view(row):
    return dict(has_secret=bool(row.secret_ref), **pick(row, "id name scene provider_alias status version"))


def app_fields(body, options):
    data = body.changes() if hasattr(body, "changes") else body.model_dump()
    if "provider_alias" in data:
        check(data["provider_alias"] in options["providers"], "UNKNOWN_PROVIDER", "未注册的模型提供方")
    if "credential_alias" in data:
        alias = data.pop("credential_alias")
        check(alias is None or alias in options["credential_aliases"], "UNKNOWN_CREDENTIAL", "请使用已登记的凭据别名")
        data["secret_ref"] = f"alias:{alias}" if alias else None
    return data


def validate_app(row, others):
    for other in others:
        if other.id == row.id:
            continue
        check(row.name != other.name, "APP_EXISTS", "应用名称已存在", 409)
        check(not (row.status and row.scene == other.scene and other.status),
              "ACTIVE_APP_CONFLICT", "请先停用该场景的现有应用", 409)
    if row.status and row.provider_alias == "openai-compatible":
        check(row.secret_ref == "alias:intranet", "CREDENTIAL_REQUIRED", "请选择内网模型凭据别名 intranet")
    check(not row.status or row.secret_ref,
          "CREDENTIAL_REQUIRED", "启用此应用需要凭据别名")


class ConfigurationService(AdminContext):
    def __init__(self, db, user, key=None):
        super().__init__(db, user, key)
        self.require_global()
        self.repo = ConfigurationRepo(db)

    async def standards(self, page, page_size, dept_code, job_rank, dim_id, status, keyword):
        total, rows = await self.repo.standards(page, page_size, dept_code, job_rank, dim_id, status,
                                                keyword.strip() if keyword else None)
        fields = "id scope_type dept_code job_rank dim_id title description sort_order status version"
        return paged([dict(**pick(row, fields), dim_name=name) for row, name in rows], total, page, page_size)

    @mutation("standard.update")
    async def update_standard(self, item_id, body):
        item = found(await self.repo.standard(item_id))
        version(item, body.version)
        if body.status == 0:
            check(not await self.repo.bound(item_id), "STANDARD_IN_USE", "请先解除关联的工序标准", 409)
        update_row(item, body.changes())
        return dict(id=item.id, version=item.version, updated=True)

    async def mappings(self):
        return [dict(**pick(row, "id process standard_item_id target sort_order status"), title=title,
                     dept_code=dept_code, job_rank=rank, process_name=name)
                for row, title, dept_code, rank, name in await self.repo.mappings()]

    @mutation("standard.bind")
    async def bind(self, body):
        item = await self.repo.standard(body.standard_item_id)
        check(item and item.status and item.scope_type == "PROCESS", "STANDARD_INVALID", "请选择启用的工序标准项")
        check(await self.repo.process(body.process), "PROCESS_INVALID", "请选择有效的末级工序")
        row = await self.repo.mapping(process=body.process, item_id=body.standard_item_id)
        if row:
            check(not row.status, "STANDARD_MAPPING_EXISTS", "此工序已绑定该标准", 409)
            row.status, row.target, row.sort_order = 1, body.target, body.sort_order
        else:
            row = ProcessStandard(id=uid("PS"), **body.model_dump(), status=1)
            self.repo.add(row)
        return pick(row, "id process standard_item_id status")

    @mutation("standard.unbind")
    async def unbind(self, mapping_id):
        row = found(await self.repo.mapping(mapping_id=mapping_id))
        changed = bool(row.status)
        row.status = 0
        return dict(id=row.id, status=0, changed=changed)

    async def dimensions(self, status, dim_name=None):
        rows = await self.repo.dimensions(status, dim_name=dim_name)
        return [dict(id=d.dim_id, **pick(d, "dim_id dim_name suggestion dept_weights sort_order status version"))
                for d in rows]

    @mutation("dimension.update")
    async def update_dimension(self, dim_id, body):
        rows = await self.repo.dimensions()
        codes = await self.repo.department_codes()
        revisions = {r.dim_id: r.version for r in rows}
        before = _weight_columns(rows, codes)
        index = {r.dim_id: r for r in rows}
        target = found(index.get(dim_id))
        version(target, body.version)
        fields = body.changes()
        matrix = fields.pop("weight_matrix", None)
        updates = {dim_id: fields}
        if matrix:
            check("dept_weights" not in fields and {v["dim_id"] for v in matrix} ==
                  {row.dim_id for row in rows if row.status} and len({v["dim_id"] for v in matrix}) == 6,
                  "WEIGHT_SET_INCOMPLETE", "矩阵需要包含全部六个启用维度且不重复", 409)
            for item in matrix:
                version(index[item["dim_id"]], item["version"])
                updates.setdefault(item["dim_id"], {})["dept_weights"] = item["dept_weights"]
        for key, changes in updates.items():
            if "dept_weights" in changes:
                changes["dept_weights"] = {dept_code: float(value) for dept_code, value in changes["dept_weights"].items()}
            update_row(index[key], changes)
        validate_weights(rows, codes)
        after = _weight_columns(rows, codes)
        changed = {code for code in codes if before[code] != after[code]}
        # Recheck after acquiring the locks. A conflict rolls back the profile
        # invalidations and the entire matrix in the same transaction.
        check(await self.repo.lock_dimension_changes(changed) == revisions,
              "STALE_VERSION", "评分维度已变更，请刷新后重试", 409)
        return dict(dim_id=dim_id, version=target.version, effective=True,
                    versions={key: index[key].version for key in updates})

    async def scoring_period(self):
        return period_view(await period_config(self.db))

    @mutation("scoring_period.update", audit_target="global")
    async def update_scoring_period(self, body):
        row = await period_config(self.db, lock=True)
        version(row, body.version)
        if row.period != body.period:
            update_row(row, {"period": body.period})
        return period_view(row)

    async def levels(self):
        rows = await self.repo.levels()
        return dict(dept_codes=await self.repo.department_codes(), job_ranks=await self.repo.job_ranks(),
                    items=[level_view(r) for r in rows])

    @mutation("levels.update", audit_target="matrix")
    async def update_levels(self, body):
        # Serialize matrix writers even when some pass-line rows do not exist yet.
        departments = await self.repo.department_codes(lock=True)
        ranks = await self.repo.job_ranks()
        cells = {(item.dept_code, item.job_rank): item for item in body.items}
        expected = {(dept, rank) for dept in departments for rank in ranks}
        check(len(cells) == len(body.items) and cells.keys() == expected,
              "LEVEL_SET_INCOMPLETE", "每个启用部门的各职级都必须且只能配置一次", 409)
        rows = {(row.dept_code, row.job_rank): row for row in await self.repo.levels(lock=True)}
        for key, item in cells.items():
            row = rows.get(key)
            check(item.version == (row.version if row else None),
                  "STALE_VERSION", "达标分数已变更，请刷新后重试", 409)
        for key, item in cells.items():
            row = rows.get(key)
            score = Decimal(str(item.pass_line))
            if row is None:
                self.repo.add(PassLine(dept_code=item.dept_code, job_rank=item.job_rank,
                                       pass_line=score, is_enabled=item.is_enabled))
            elif (row.pass_line, row.is_enabled) != (score, item.is_enabled):
                update_row(row, dict(pass_line=score, is_enabled=item.is_enabled))
        return await self.levels()

    @mutation("level.update")
    async def update_level(self, dept_code, job_rank, body):
        row = found(await self.repo.level(dept_code, job_rank), "LEVEL_NOT_CONFIGURED", "未配置此职级")
        version(row, body.version)
        update_row(row, body.changes())
        return level_view(row)

    async def apps(self):
        return [app_view(row) for row in await self.repo.apps()]

    @mutation("app.create")
    async def create_app(self, body):
        row = AppConfig(id=uid("APP"), version=1, **app_fields(body, await self.repo.app_options()))
        validate_app(row, await self.repo.apps(lock=True))
        self.repo.add(row)
        return app_view(row)

    @mutation("app.update")
    async def update_app(self, app_id, body):
        rows = await self.repo.apps(lock=True)
        row = found(next((r for r in rows if r.id == app_id), None))
        version(row, body.version)
        update_row(row, app_fields(body, await self.repo.app_options()))
        validate_app(row, rows)
        return app_view(row)

    @mutation("app.archive")
    async def archive(self, app_id):
        rows = await self.repo.apps(lock=True)
        row = found(next((r for r in rows if r.id == app_id), None))
        check(not row.status and not await self.repo.in_use(app_id), "APP_IN_USE",
              "请停用并等待进行中的会话与任务结束后再归档", 409)
        update_row(row, {"archived": 1})
        return dict(id=row.id, archived=True)
