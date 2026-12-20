"""练习 HTTP 输入和评分适配器约束。评分结果中的总分、阈值和归属均由服务端产生。"""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, StrictBool, StringConstraints,
    model_validator,
)


QUESTION_COUNT = 8
DIMENSION_COUNT = 6
PROCESS_DIRECTIONS = ("控制点要求", "失效影响", "失效原因", "失效机理",
                      "探测方式", "探测有效性保证", "失效排查", "失效后处理")


def positive_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError("单元 ID 必须是正整数")
    return value


def score(value):
    if type(value) not in (Decimal, float, int, str):
        raise ValueError("分数必须为数值")
    return value


UnitId = Annotated[int, BeforeValidator(positive_id)]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Index = Annotated[int, Field(strict=True, ge=1, le=QUESTION_COUNT)]
Point = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Points = Annotated[list[Point], Field(max_length=50)]
Score = Annotated[Decimal, Field(ge=0, le=100, decimal_places=1, allow_inf_nan=False), BeforeValidator(score)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Target(Payload):
    unit_id: UnitId | None = None
    sub_process: Identifier | None = None

    @model_validator(mode="after")
    def one_scope(self):
        if (self.unit_id is None) == (self.sub_process is None):
            raise ValueError("必须指定且只指定一个工序或通识单元")
        return self

    @property
    def kind(self):
        return "PROCESS" if self.sub_process else "UNIT"

    @property
    def scope(self):
        return f"P:{self.sub_process}" if self.sub_process else f"U:{self.unit_id}"


class Start(Target):
    practice_type: Literal["PROCESS", "UNIT"]
    force_new: StrictBool = False
    previous_session_id: Identifier | None = None

    @model_validator(mode="after")
    def consistent_type(self):
        if self.practice_type != self.kind:
            raise ValueError("陪练类型和范围不匹配")
        return self


class Answer(Payload):
    question_index: Index
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    client_answer_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Feedback(Payload):
    score: Score
    hit_points: Points
    missed_points: Points
    suggestion: str = Field(max_length=1000)


class QuestionGrade(Feedback):
    question_index: Index
    evidence_ids: list[Annotated[str, Field(min_length=1, max_length=150)]] = Field(max_length=50)


class DimensionGrade(Feedback):
    dim_id: Identifier
    evidence_question_indices: list[Index] = Field(min_length=1, max_length=QUESTION_COUNT)


class Evaluation(Payload):
    questions: list[QuestionGrade] = Field(min_length=QUESTION_COUNT, max_length=QUESTION_COUNT)
    dimensions: list[DimensionGrade] = Field(min_length=DIMENSION_COUNT, max_length=DIMENSION_COUNT)
    summary: str = Field(min_length=1, max_length=3000)
    overall_suggestion: str = Field(max_length=3000)
    learning_unit_ids: list[UnitId] = Field(max_length=20)


class StudentTarget(Target):
    emp_id: str = Field(min_length=1, max_length=20)


class ActiveQuery(StudentTarget):
    channel: Literal["local", "khm"] = "local"


class Abandon(Target):
    previous_session_id: Identifier


class StartQuery(StudentTarget):
    force_new: Literal["true", "false", "1", "0"] = "false"
