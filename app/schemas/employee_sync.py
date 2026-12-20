"""The HR feed is a whitelist. Local account state and grants are never bound."""
import re

from pydantic import ConfigDict, field_validator

from app.schemas.admin import EmpId, EmployeeFields, Label, Rank, Short


class EmployeeMessage(EmployeeFields):
    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)

    emp_num: EmpId
    name: Short
    rank: Rank
    one_lvl_org_short: Short
    tw_lvl_org_short: Label | None = None
    org_perso_scope_txt: Label | None = None
    one_lvl_prg_cn_name: Label | None = None
    dir_org_resp_ppl_name: Label | None = None

    @field_validator("emp_num", mode="before")
    @classmethod
    def employee_number(cls, value):
        if type(value) is int and 0 < value < 10**20:
            return str(value)
        return value

    @field_validator("rank", mode="before")
    @classmethod
    def parse_rank(cls, value):
        if isinstance(value, str):
            match = re.fullmatch(r"(?:JG)?([1-9][0-9]?)", value.strip())
            if match:
                return int(match[1])
        return value

    @field_validator("tw_lvl_org_short", "org_perso_scope_txt", "one_lvl_prg_cn_name",
                     "dir_org_resp_ppl_name", "ent_date", mode="before")
    @classmethod
    def nullable_value(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("*")
    @classmethod
    def single_line(cls, value):
        if isinstance(value, str) and not value.isprintable():
            raise ValueError("员工字段不能含控制字符")
        return value

    def employee_values(self, department_id: int) -> dict:
        # Omitted attributes remain untouched on updates. Explicit null clears a field.
        fields = self.model_dump(exclude={"emp_num", "rank"}, exclude_unset=True)
        return dict(fields, dept_id=department_id, job_rank=self.rank)
