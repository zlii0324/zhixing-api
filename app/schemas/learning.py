"""Student commands. Bind the expected category in the controller, never in JSON."""
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StrictInt, model_validator


def parse_id(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        return int(value)
    raise ValueError("单元编号须为正整数或十进制字符串")


UnitId = Annotated[int, Field(gt=0, le=9223372036854775807), BeforeValidator(parse_id)]


class StudentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emp_id: str = Field(min_length=1, max_length=20)


class ProgressBody(StudentCommand):
    unit_id: UnitId | None = None
    progress: StrictInt | None = Field(default=None, ge=0, le=100)
    process: str | None = Field(default=None, min_length=1, max_length=50)
    dim_id: str | None = Field(default=None, min_length=1, max_length=10)
    slug: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["learning", "done"] | None = None

    @model_validator(mode="after")
    def check_command(self):
        if self.unit_id is None and self.slug is None:
            raise ValueError("需要单元编号")
        if self.slug is not None and self.process is None:
            raise ValueError("别名须同时指定工序")
        if self.progress is None and self.status is None:
            raise ValueError("请提供学习进度")
        if self.status is not None and self.progress is not None:
            if (self.status == "done") != (self.progress == 100):
                raise ValueError("进度与学习状态不一致")
        return self

    @property
    def percentage(self):
        if self.progress is not None:
            return self.progress
        return 100 if self.status == "done" else 0


class ChatBody(StudentCommand):
    session_id: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=4000)
    unit_id: UnitId | None = None

    @model_validator(mode="after")
    def check_text(self):
        if not self.text.strip() or any(ord(c) < 32 and c not in "\r\n\t" for c in self.text):
            raise ValueError("请提供有效的提问内容")
        return self
