"""Validated filters for reports. Field names follow A05/A06/A09."""
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from app.schemas.admin import DeptId, EmpId


Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50,
                                        pattern=r"^[^\x00-\x1f\x7f]+$")]
PassStatus = Literal["PASS", "FAIL", "UNCONFIGURED"]


class ScopeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    dept_id: DeptId | None = None
    emp_id: EmpId | None = None
    job_rank: int | None = Field(None, ge=7, le=10)
    process: Code | None = None


class PeriodQuery(ScopeQuery):
    start_date: date | None = Field(None, ge=date(1000, 1, 2), le=date(9999, 12, 30))
    end_date: date | None = Field(None, ge=date(1000, 1, 2), le=date(9999, 12, 30))

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def iso_day(cls, value):
        if isinstance(value, str) and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError("日期格式应为 YYYY-MM-DD")
        return value

    @model_validator(mode="after")
    def check_range(self):
        if self.start_date and self.end_date:
            if not 0 <= (self.end_date - self.start_date).days < 366:
                raise ValueError("日期区间必须在 1 至 366 天之间")
        return self


class PaginatedScope(ScopeQuery):
    page: int = Field(1, ge=1, le=2**31 - 1)
    page_size: int = Field(20, ge=1, le=100)
    keyword: str | None = Field(None, max_length=100, pattern=r"^[^\x00-\x1f\x7f]*$")
    order: Literal["asc", "desc"] = "asc"


class RosterQuery(PaginatedScope):
    category: Literal["unpracticed", "failed", "unassigned"] = "unpracticed"


class PageQuery(PaginatedScope):
    pass_status: PassStatus | None = None


class SessionQuery(PeriodQuery, PageQuery):
    order: Literal["asc", "desc"] = "desc"
    sort_by: Literal["started_at", "completed_at", "total_score", "id"] = "started_at"
    status: Literal["IN_PROGRESS", "SCORING", "COMPLETED", "FAILED", "CANCELLED"] | None = None
    practice_type: Literal["PROCESS", "UNIT"] | None = None
    module_id: DeptId | None = None


class SummaryQuery(PageQuery):
    sort_by: Literal["emp_id", "name"] = "emp_id"
