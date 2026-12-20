from app.core import settings
from app.entities import Employee, EmployeeProcess
from app.repositories.admin import OrganizationRepo
from app.services.admin_common import AdminContext, check, found, mutation, paged, pick, update_row, version


def employee_view(row):
    return dict(id=row.emp_id, dept_id=str(row.dept_id),
                **pick(row, "emp_id name job_rank ent_date status version hr_managed "
                       "one_lvl_org_short tw_lvl_org_short one_lvl_prg_cn_name "
                       "org_perso_scope_txt dir_org_resp_ppl_name"))


class OrganizationService(AdminContext):
    def __init__(self, db, user, key=None):
        super().__init__(db, user, key)
        self.repo = OrganizationRepo(db)

    async def departments(self):
        rows = await self.repo.departments(ids=self.user.allowed_depts)
        return [dict(id=str(row.id), **pick(row, "code name status version")) for row in rows if row.status]

    async def options(self):
        departments = [dict(id=d["id"], code=d["code"], name=d["name"]) for d in await self.departments()]
        choices = dict(departments=departments, job_ranks=await self.repo.job_ranks(),
                       employee_source=settings.employee_source, mock_ai=False)
        if self.user.permissions.intersection({"tag.read", "tag.sync", "question.generate"}):
            choices["kb_ids"] = await self.repo.knowledge_bases()
        if "question.generate" in self.user.permissions and self.user.global_access:
            choices["processes"] = [pick(p, "code name parent_code parent_name")
                                    for p in await self.repo.process_options()]
        if "app.write" in self.user.permissions and self.user.global_access:
            choices.update(await self.repo.app_options())
        return choices

    async def employees(self, page, page_size, dept_id, job_rank, emp_id, status, process, keyword,
                        first_org=None, second_org=None):
        depts = self.user.allowed_depts
        if dept_id is not None:
            self.check_dept(dept_id)
            depts = depts & {dept_id}
        check(not second_org or first_org, "ORG_REQUIRED", "请先指定一级组织")
        if process and status is None:
            status = 1
        total, rows = await self.repo.employees(depts, page, page_size, job_rank, emp_id, status,
                                                process, keyword.strip() if keyword else None, first_org, second_org)
        return paged([dict(**employee_view(row), dept_name=dept, process_count=count)
                      for row, dept, count in rows], total, page, page_size)

    @mutation("employee.create")
    async def create_employee(self, body):
        check(settings.employee_source == "local", "HR_MANAGED", "员工资料由人事系统同步", 403)
        depts = await self.repo.departments(ids=[body.dept_id], lock=True)
        check(depts and depts[0].status, "DEPARTMENT_INVALID", "所选部门无效")
        self.check_dept(body.dept_id)
        check(body.job_rank in await self.repo.job_ranks(), "RANK_INVALID", "所选职级无效")
        matches, _ = await self.repo.existing([body.emp_id], self.user.allowed_depts)
        check(not matches, "EMPLOYEE_EXISTS", "工号已存在", 409)
        row = Employee(**body.model_dump())
        self.repo.add(row)
        await self.repo.flush()
        return dict(id=row.emp_id, **pick(row, "emp_id status version"))

    @mutation("employee.update")
    async def update_employee(self, emp_id, body):
        before = found(await self.repo.employee(emp_id, self.user.allowed_depts))
        previous_dept = before.dept_id
        target = body.dept_id or previous_dept
        self.check_dept(target)
        depts = await self.repo.departments(ids={previous_dept, target}, lock=True)
        check(any(d.id == target and d.status for d in depts), "DEPARTMENT_INVALID", "所选部门无效")
        row = found(await self.repo.employee(emp_id, self.user.allowed_depts, lock=True))
        check(row.dept_id == previous_dept, "STALE_VERSION", "部门已变更，请刷新后重试", 409)
        version(row, body.version)
        delta = body.changes()
        if row.hr_managed or settings.employee_source == "sso":
            check(set(delta) <= {"status"}, "HR_MANAGED", "人事字段由 SSO 同步，只能修改本地状态", 403)
        if "job_rank" in delta:
            check(body.job_rank in await self.repo.job_ranks(), "RANK_INVALID", "所选职级无效")
        reassigned = any(k in delta and delta[k] != getattr(row, k) for k in ("dept_id", "job_rank"))
        update_row(row, delta)
        if row.dept_id != previous_dept:
            row.profile_revision += 1
        if reassigned:
            links = await self.repo.assignments(emp_id)
            allowed = {p.code for p in await self.repo.available(row)}
            for code, link in links.items():
                if code not in allowed:
                    link.is_enabled = 0
            row.process_version += 1
        if reassigned or not row.status:
            await self.repo.revoke(emp_id)
        return dict(dept_id=str(row.dept_id), **pick(row, "emp_id job_rank status version"))

    @mutation("employee.disable")
    async def disable_employee(self, emp_id):
        row = found(await self.repo.employee(emp_id, self.user.allowed_depts, lock=True))
        changed = bool(row.status)
        if changed:
            update_row(row, {"status": 0})
            await self.repo.revoke(emp_id)
        return dict(emp_id=emp_id, status=0, changed=changed)

    async def processes(self, emp_id):
        emp = found(await self.repo.employee(emp_id, self.user.allowed_depts))
        links = await self.repo.assignments(emp_id)
        available = [pick(p, "code name parent_code parent_name") for p in await self.repo.available(emp)]
        assigned = [p for p in available if p["code"] in links and links[p["code"]].is_enabled]
        disabled = [p for p in available if p["code"] in links and not links[p["code"]].is_enabled]
        return dict(emp_id=emp_id, sub_processes=assigned, available_processes=available,
                    disabled_sub_processes=disabled, version=emp.process_version)

    @mutation("employee.replace_processes")
    async def replace(self, emp_id, body):
        emp = found(await self.repo.employee(emp_id, self.user.allowed_depts, lock=True))
        version(emp, body.version, "process_version")
        links = await self.repo.assignments(emp_id)
        previous = {code for code, link in links.items() if link.is_enabled}
        selected = set(body.sub_processes)
        check(selected <= {p.code for p in await self.repo.available(emp)},
              "PROCESS_INVALID", "请选择此部门下有效的末级工序")
        for code in selected - previous:
            if code in links:
                links[code].is_enabled = 1
            else:
                self.repo.add(EmployeeProcess(emp_id=emp_id, process=code, is_enabled=1))
        for code in previous - selected:
            links[code].is_enabled = 0
        if previous - selected:
            await self.repo.revoke(emp_id, previous - selected)
        if previous != selected:
            emp.process_version += 1
        return dict(emp_id=emp_id, added=sorted(selected - previous), removed=sorted(previous - selected),
                    unchanged=sorted(selected & previous), version=emp.process_version)
