"""Apply only HR attributes in the caller's transaction, including revocations."""
from pydantic import ValidationError

from app.core import Fault
from app.repositories.employee_sync import EmployeeSyncRepository
from app.schemas.employee_sync import EmployeeMessage


def _validated(payload):
    try:
        return EmployeeMessage.model_validate(payload)
    except ValidationError:
        # Do not propagate validation details containing names or other HR data.
        raise Fault(422, "EMPLOYEE_MESSAGE_INVALID", "员工同步字段无效") from None


def _values(message, departments, ranks):
    dept_id = departments.get(message.one_lvl_org_short)
    if dept_id is None:
        raise Fault(422, "DEPARTMENT_INVALID", "员工一级部门未配置或已停用")
    if message.rank not in ranks:
        raise Fault(422, "RANK_INVALID", "员工职级未配置")
    return dict(message.employee_values(dept_id), hr_managed=1)


def _differs(employee, values):
    return any(getattr(employee, key) != value for key, value in values.items())


async def _apply(repo, incoming, locked):
    inserts, updates, transferred, revoked = [], [], [], []
    for emp_id, values in incoming.items():
        employee = locked.get(emp_id)
        if employee is None:
            inserts.append(dict(values, emp_id=emp_id))
            continue
        if not _differs(employee, values):
            continue
        moved = employee.dept_id != values["dept_id"]
        changed_scope = moved or employee.job_rank != values["job_rank"]
        if moved:
            transferred.append(emp_id)
        if changed_scope:
            revoked.append(emp_id)
        updates.append(dict(values, emp_id=emp_id, version=employee.version + 1,
                            profile_revision=employee.profile_revision + int(moved),
                            process_version=employee.process_version + int(changed_scope)))
    await repo.write_rows(inserts, updates)
    if transferred:
        await repo.disable_unavailable(transferred)
    if revoked:
        await repo.revoke_many(revoked)
    return len(inserts), len(updates)


async def sync_employee(db, payload: dict) -> str:
    message = _validated(payload)
    repo = EmployeeSyncRepository(db)
    departments = await repo.departments(codes=[message.one_lvl_org_short], lock=True)
    values = _values(message, {d.code: d.id for d in departments if d.status}, await repo.job_ranks())
    existing = await repo.lock_employee(message.emp_num)
    created, updated = await _apply(repo, {message.emp_num: values}, {message.emp_num: existing})
    return "created" if created else "updated" if updated else "unchanged"


async def sync_sso(db, *, batch_size=250) -> dict:
    """Keyset scan of tran_employee_sso. Missing IDs never imply an account deletion."""
    if type(batch_size) is not int or not 1 <= batch_size <= 1000:
        raise ValueError("每批同步人数须为 1 到 1000 的整数")
    repo = EmployeeSyncRepository(db)
    departments = {d.code: d.id for d in await repo.departments() if d.status}
    ranks = set(await repo.job_ranks())
    counts = dict(created=0, updated=0, unchanged=0, failed=0)
    after = None
    while rows := await repo.source_page(after, batch_size):
        after = rows[-1]["emp_num"]
        incoming = {}
        for row in rows:
            try:
                message = _validated(row)
                # Do not merge two distinct primary keys by trimming whitespace.
                if message.emp_num != row["emp_num"]:
                    counts["failed"] += 1
                    continue
                incoming[message.emp_num] = _values(message, departments, ranks)
            except Fault as exc:
                if exc.status != 422:
                    raise
                counts["failed"] += 1

        # Avoid locking unchanged rows for the duration of a full-directory scan.
        existing = await repo.employee_rows(list(incoming))
        pending = {key: values for key, values in incoming.items()
                   if key not in existing or _differs(existing[key], values)}
        locked = await repo.employee_rows(existing.keys() & pending.keys(), lock=True)
        created, updated = await _apply(repo, pending, locked)
        counts["created"] += created
        counts["updated"] += updated
        counts["unchanged"] += len(incoming) - created - updated
        if len(rows) < batch_size:
            break
    return counts
