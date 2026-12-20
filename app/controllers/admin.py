"""A12–A43, administration commands. The authenticated scope is per operation."""
from typing import Annotated

from pydantic import AwareDatetime
from fastapi import APIRouter, Depends, Path, Query, Request, UploadFile

from app.core import Fault, Principal
from app.deps import admin, get_db, ok
from app.schemas import admin as dto
from app.services.admin_config import ConfigurationService
from app.services.admin_import import ImportService
from app.services.admin_knowledge import KnowledgeService
from app.services.admin_org import OrganizationService

router = APIRouter(prefix="/api", tags=["管理配置"])
Page = Annotated[int, Query(ge=1, le=2**31 - 1)]
PageSize = Annotated[int, Query(ge=1, le=100)]
Keyword = Annotated[str | None, Query(max_length=100)]
Code = Annotated[str | None, Query(min_length=1, max_length=50)]
Status = Annotated[int | None, Query(ge=0, le=1)]
Rank = Annotated[int | None, Query(ge=7, le=10)]
Emp = Annotated[str, Path(min_length=1, max_length=20)]
Id = Annotated[str, Path(min_length=1, max_length=50)]


def service(kind, permission):
    async def provide(request: Request, user: Principal = Depends(admin(permission)), db=Depends(get_db)):
        return kind(db, user, request.headers.get("Idempotency-Key"))
    return Depends(provide)


EmployeeRead = Annotated[OrganizationService, service(OrganizationService, "employee.read")]
EmployeeWrite = Annotated[OrganizationService, service(OrganizationService, "employee.write")]
DepartmentRead = Annotated[OrganizationService, service(OrganizationService, "department.read")]
OrganizationRead = Annotated[OrganizationService, service(OrganizationService, None)]
StandardRead = Annotated[ConfigurationService, service(ConfigurationService, "standard.read")]
StandardWrite = Annotated[ConfigurationService, service(ConfigurationService, "standard.write")]
ConfigRead = Annotated[ConfigurationService, service(ConfigurationService, "config.read")]
ConfigWrite = Annotated[ConfigurationService, service(ConfigurationService, "config.write")]
AppRead = Annotated[ConfigurationService, service(ConfigurationService, "app.read")]
AppWrite = Annotated[ConfigurationService, service(ConfigurationService, "app.write")]
QuestionRead = Annotated[KnowledgeService, service(KnowledgeService, "question.read")]
QuestionWrite = Annotated[KnowledgeService, service(KnowledgeService, "question.write")]
TagRead = Annotated[KnowledgeService, service(KnowledgeService, "tag.read")]


@router.get("/employees", summary="A12 员工列表")
async def employees(request: Request, svc: EmployeeRead, page: Page = 1, page_size: PageSize = 20,
                    dept_id: dto.DeptId | None = None, job_rank: Rank = None,
                    emp_id: dto.EmpId | None = None, status: Status = None, process: Code = None, keyword: Keyword = None,
                    one_lvl_org_short: Keyword = None, tw_lvl_org_short: Keyword = None):
    return ok(request, await svc.employees(page, page_size, dept_id, job_rank, emp_id, status, process, keyword,
                                             one_lvl_org_short, tw_lvl_org_short))


@router.post("/employees", summary="A13 新建员工")
async def create_employee(request: Request, body: dto.EmployeeCreate, svc: EmployeeWrite):
    return ok(request, await svc.create_employee(body))


@router.post("/employees/import", summary="A16 导入员工")
async def import_employees(request: Request, file: UploadFile,
                           svc: ImportService = service(ImportService, "employee.import")):
    return ok(request, await svc.import_employees(file))


@router.put("/employees/{id}", summary="A14 编辑员工")
async def update_employee(request: Request, id: Emp, body: dto.EmployeePatch, svc: EmployeeWrite):
    return ok(request, await svc.update_employee(id, body))


@router.delete("/employees/{id}", summary="A15 停用员工")
async def disable_employee(request: Request, id: Emp, svc: EmployeeWrite):
    return ok(request, await svc.disable_employee(id))


@router.get("/employees/{id}/processes", summary="A17 工序分配")
async def processes(request: Request, id: Emp, svc: EmployeeRead):
    return ok(request, await svc.processes(id))


@router.put("/employees/{id}/processes", summary="A18 替换工序分配")
async def replace_processes(request: Request, id: Emp, body: dto.Assignments, svc: EmployeeWrite):
    return ok(request, await svc.replace(id, body))


@router.get("/standard-items", summary="A19 标准项列表")
async def standards(request: Request, svc: StandardRead, page: Page = 1, page_size: PageSize = 20,
                    dept_code: Code = None, job_rank: Rank = None, dim_id: Code = None,
                    status: Status = None, keyword: Keyword = None):
    return ok(request, await svc.standards(page, page_size, dept_code, job_rank, dim_id, status, keyword))


@router.put("/standard-items/{id}", summary="A20 更新标准项")
async def update_standard(request: Request, id: Id, body: dto.StandardPatch, svc: StandardWrite):
    return ok(request, await svc.update_standard(id, body))


@router.get("/process-standards", summary="A21 工序标准")
async def mappings(request: Request, svc: StandardRead):
    return ok(request, await svc.mappings())


@router.post("/process-standards", summary="A22 绑定工序标准")
async def bind(request: Request, body: dto.MappingCreate, svc: StandardWrite):
    return ok(request, await svc.bind(body))


@router.delete("/process-standards/{id}", summary="A23 解除工序标准绑定")
async def unbind(request: Request, id: Id, svc: StandardWrite):
    return ok(request, await svc.unbind(id))


@router.get("/organization-options", summary="当前账号可选的部门、职级和配置")
async def organization_options(request: Request, svc: OrganizationRead):
    return ok(request, await svc.options())


@router.get("/departments", summary="A24 部门列表")
async def departments(request: Request, svc: DepartmentRead):
    return ok(request, await svc.departments())


# Keep the three legacy URLs so old clients receive an explicit read-only error.
@router.post("/departments", summary="A25 部门字典只读", deprecated=True)
@router.post("/departments/import", summary="A27 部门字典只读", deprecated=True)
async def read_only_departments(svc: OrganizationRead):
    raise Fault(403, "DEPARTMENT_READ_ONLY", "部门由系统统一维护，不能新增、停用或导入")


@router.delete("/departments/{id}", summary="A26 部门字典只读", deprecated=True)
async def disable_department(id: dto.DeptId, svc: OrganizationRead):
    return await read_only_departments(svc)


@router.get("/dimensions", summary="A28 评分维度")
async def dimensions(request: Request, svc: ConfigRead, status: Status = None, dim_name: Code = None):
    return ok(request, await svc.dimensions(status, dim_name))


@router.put("/dimensions/{id}", summary="A29 编辑维度与权重矩阵")
async def edit_dimension(request: Request, id: Id, body: dto.DimensionPatch, svc: ConfigWrite):
    return ok(request, await svc.update_dimension(id, body))


@router.get("/scoring-period", summary="读取全局评分与完成率统计周期")
async def scoring_period(request: Request, svc: ConfigRead):
    return ok(request, await svc.scoring_period())


@router.put("/scoring-period", summary="设置全局评分与完成率统计周期")
async def update_scoring_period(request: Request, body: dto.ScoringPeriodUpdate, svc: ConfigWrite):
    return ok(request, await svc.update_scoring_period(body))


@router.get("/levels", summary="A30 等级配置")
async def levels(request: Request, svc: ConfigRead):
    return ok(request, await svc.levels())


@router.put("/levels", summary="批量保存部门与职级的达标分数")
async def update_levels(request: Request, body: dto.LevelMatrix, svc: ConfigWrite):
    return ok(request, await svc.update_levels(body))


@router.put("/levels/{dept_code}/{jobRank}", summary="A31 编辑职级达标线")
async def update_level(request: Request, dept_code: Id, jobRank: Annotated[int, Path(ge=7, le=10)],
                       body: dto.LevelPatch, svc: ConfigWrite):
    return ok(request, await svc.update_level(dept_code, jobRank, body))


@router.get("/apps", summary="A32 应用列表")
async def apps(request: Request, svc: AppRead):
    return ok(request, await svc.apps())


@router.post("/apps", summary="A33 新建应用")
async def create_app(request: Request, body: dto.AppCreate, svc: AppWrite):
    return ok(request, await svc.create_app(body))


@router.put("/apps/{id}", summary="A34 更新应用")
async def update_app(request: Request, id: Id, body: dto.AppPatch, svc: AppWrite):
    return ok(request, await svc.update_app(id, body))


@router.delete("/apps/{id}", summary="A35 归档应用")
async def archive_app(request: Request, id: Id, svc: AppWrite):
    return ok(request, await svc.archive(id))


@router.get("/question-bank", summary="A36 题库列表")
async def questions(request: Request, svc: QuestionRead, page: Page = 1, page_size: PageSize = 20,
                    process: Code = None, dim_id: Code = None, dept_code: Code = None,
                    status: dto.QuestionState | None = None, direction: Code = None, keyword: Keyword = None,
                    generation_job_id: Code = None):
    return ok(request, await svc.questions(page, page_size, process, dim_id, dept_code, status, direction,
                                           keyword, generation_job_id))


@router.get("/question-bank/stats", summary="A40 题库统计")
async def question_counts(request: Request, svc: QuestionRead):
    return ok(request, await svc.question_counts())


@router.post("/question-bank/generate", summary="A37 提交生成任务")
async def generate(request: Request, body: dto.Generate,
                   svc: KnowledgeService = service(KnowledgeService, "question.generate")):
    return ok(request, await svc.generate(body))


@router.put("/question-bank/{id}", summary="A38 题目审核与编辑")
async def edit_question(request: Request, id: Id, body: dto.QuestionPatch, svc: QuestionWrite):
    return ok(request, await svc.edit_question(id, body))


@router.delete("/question-bank/{id}", summary="A39 归档题目")
async def archive_question(request: Request, id: Id, svc: QuestionWrite):
    return ok(request, await svc.archive_question(id))


@router.get("/document-tags", summary="A42 文档标签")
async def tags(request: Request, svc: TagRead, page: Page = 1, page_size: PageSize = 20, kb_id: Code = None,
               department: Code = None, process: Code = None, knowledge_module: Code = None, keyword: Keyword = None,
               synced_before: AwareDatetime | None = None):
    return ok(request, await svc.tags(page, page_size, kb_id, department, process, knowledge_module, keyword, synced_before))


@router.get("/document-tags/stats", summary="A43 文档标签统计")
async def tag_counts(request: Request, svc: TagRead):
    return ok(request, await svc.tag_counts())
