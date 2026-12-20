"""Requests used by the organization, configuration and knowledge consoles."""
from datetime import date
from decimal import Decimal
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, field_validator, model_validator


def reject_flag(value):
    if isinstance(value, bool):
        raise ValueError("不能用布尔值代替数字")
    return value


def positive_id(value):
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdigit()):
        return int(value)
    raise ValueError("主键格式错误")


def clean(value: str):
    if any(ord(ch) < 32 and ch not in "\r\n\t" for ch in value):
        raise ValueError("包含无效控制字符")
    return value


def word(length):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=length),
                     BeforeValidator(lambda v: clean(v) if isinstance(v, str) else v)]


Short = word(50)
Label = word(100)
LongText = word(8000)
EmpId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20,
                                         pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")]
DeptId = Annotated[int, BeforeValidator(positive_id), Field(gt=0, le=2**63 - 1)]
Flag = Annotated[int, Field(ge=0, le=1, strict=True)]
Rank = Annotated[int, Field(ge=7, le=10, strict=True)]
Order = Annotated[int, Field(ge=0, le=2**31 - 1, strict=True)]
Version = Annotated[int, Field(ge=1, strict=True)]
Scene = Literal["TEACHING", "SCORING", "GENERATION", "DAILY_CARD"]
QuestionState = Literal["DRAFT", "ENABLED", "DISABLED"]
Weight = Annotated[Decimal, Field(ge=0, le=1, decimal_places=6), BeforeValidator(reject_flag)]
Weights = dict[Short, Weight]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Patch(RequestModel):
    nullable: ClassVar[set[str]] = set()
    version: Version | None = None

    @model_validator(mode="after")
    def explicit_values(self):
        if not (self.model_fields_set - {"version"}):
            raise ValueError("至少修改一个字段")
        for key in self.model_fields_set - self.nullable:
            if getattr(self, key) is None:
                raise ValueError(f"{key} 不能为 null")
        return self

    def changes(self):
        return self.model_dump(exclude={"version"}, exclude_unset=True)


class EmployeeFields(RequestModel):
    ent_date: date | None = None

    @field_validator("ent_date", mode="before")
    @classmethod
    def date_format(cls, value):
        if value is None or type(value) is date or (isinstance(value, str) and len(value) == 10
                                                   and value[4] == value[7] == "-"):
            return value
        raise ValueError("日期需为 YYYY-MM-DD")


class EmployeeCreate(EmployeeFields):
    emp_id: EmpId
    name: Short
    dept_id: DeptId
    job_rank: Rank
    status: Flag = 1


class EmployeePatch(Patch, EmployeeFields):
    nullable = {"ent_date"}
    job_rank: Rank | None = None
    name: Short | None = None
    dept_id: DeptId | None = None
    status: Flag | None = None


class Assignments(RequestModel):
    sub_processes: list[Short] = Field(max_length=500)
    version: Version | None = None


class StandardPatch(Patch):
    nullable = {"description"}
    title: word(200) | None = None
    description: LongText | None = None
    sort_order: Order | None = None
    status: Flag | None = None


class MappingCreate(RequestModel):
    process: Short
    standard_item_id: Short
    target: LongText | None = None
    sort_order: Order = 0


class WeightRow(RequestModel):
    dim_id: word(10)
    dept_weights: Weights
    version: Version


class DimensionPatch(Patch):
    nullable = {"suggestion"}
    dim_name: Short | None = None
    suggestion: LongText | None = None
    dept_weights: Weights | None = None
    weight_matrix: list[WeightRow] | None = Field(None, min_length=6, max_length=6)
    sort_order: Order | None = None
    status: Flag | None = None


class LevelPatch(Patch):
    nullable = {"level_name"}
    pass_line: Annotated[Decimal, Field(ge=0, le=100, decimal_places=1), BeforeValidator(reject_flag)]
    level_name: word(20) | None = None
    is_enabled: Flag | None = None


class LevelCell(RequestModel):
    dept_code: Short
    job_rank: Rank
    pass_line: float = Field(strict=True, ge=0, le=100, multiple_of=0.1)
    is_enabled: Flag = 1  # Legacy clients may still send an explicit flag.
    version: Version | None = Field(description="已有配置需提供当前版本，仅缺失的单元格传 null")


class LevelMatrix(RequestModel):
    items: list[LevelCell] = Field(min_length=16, max_length=16)


class ScoringPeriodUpdate(RequestModel):
    period: Literal["MONTH", "QUARTER", "HALF_YEAR", "YEAR"]
    version: Version


class AppCreate(RequestModel):
    name: Label
    scene: Scene
    provider_alias: Short
    credential_alias: Short | None = None
    status: Flag = 0


class AppPatch(Patch):
    name: Label | None = None
    provider_alias: Short | None = None
    credential_alias: Short | None = None
    status: Flag | None = None


class Generate(RequestModel):
    process: Short
    dim_id: word(10) | None = None
    dept_code: Short | None = None
    direction: Short | None = None
    count: int = Field(ge=1, le=50, strict=True)
    source_ids: list[Short] | None = Field(None, min_length=1, max_length=100)


class QuestionPatch(Patch):
    question_text: LongText | None = None
    direction: Short | None = None
    dim_id: word(10) | None = None
    reference_points: list[word(500)] | None = Field(None, min_length=1, max_length=30)
    status: QuestionState | None = None
