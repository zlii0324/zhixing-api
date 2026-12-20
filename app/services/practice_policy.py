from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, InvalidOperation, localcontext
from decimal import Decimal as D

from app.schemas.practice import DIMENSION_COUNT, QUESTION_COUNT

EXPECTED_INDICES = frozenset(range(1, QUESTION_COUNT + 1))


def freeze_slots(practice_type: str, slots: Sequence[str]) -> tuple[str, ...]:
    if practice_type not in ("PROCESS", "UNIT"):
        raise ValueError("INVALID_PRACTICE_TYPE")
    if isinstance(slots, (str, bytes)) or len(slots) != QUESTION_COUNT:
        raise ValueError("INVALID_TEMPLATE_LENGTH")
    if any(not isinstance(k, str) or not k.strip() for k in slots):
        raise ValueError("EMPTY_SLOT")
    return tuple(k.strip() for k in slots)


@dataclass(frozen=True)
class SubmittedAnswer:
    index: int
    text: str | None
    submitted_at: datetime | None


@dataclass(frozen=True)
class DimensionResult:
    dim_id: str
    score: D


def answered_indices(answers: Sequence[SubmittedAnswer]) -> frozenset[int]:
    seen = set()
    valid = set()
    for item in answers:
        if (
            type(item.index) is not int
            or item.index not in EXPECTED_INDICES
            or item.index in seen
        ):
            raise ValueError("QUESTION_INDEX_INVALID")
        seen.add(item.index)
        if (
            item.submitted_at is not None
            and isinstance(item.text, str)
            and item.text.strip()
        ):
            valid.add(item.index)
    return frozenset(valid)


def as_decimal(value, upper: int, scale: int) -> D:
    if type(value) not in (str, D, int, float):
        raise ValueError("INVALID_DECIMAL")
    try:
        result = D(str(value))
        if not result.is_finite() or not 0 <= result <= upper:
            raise ValueError("OUT_OF_RANGE")
        if result != result.quantize(D(1).scaleb(-scale)):
            raise ValueError("EXCESS_PRECISION")
        return result
    except InvalidOperation as exc:
        raise ValueError("INVALID_DECIMAL") from exc


def evaluate(
    answers: Sequence[SubmittedAnswer],
    rows: Sequence[DimensionResult],
    frozen_weights: Mapping[str, D],
) -> D:
    """The current attempt produces a score. Passing uses the best result in the period."""
    if answered_indices(answers) != EXPECTED_INDICES:
        raise ValueError("ANSWERS_INCOMPLETE")
    if len(rows) != DIMENSION_COUNT or len(frozen_weights) != DIMENSION_COUNT:
        raise ValueError("DIMENSIONS_INCOMPLETE")
    ids = {row.dim_id for row in rows}
    if len(ids) != DIMENSION_COUNT or ids != set(frozen_weights):
        raise ValueError("DIMENSION_SET_MISMATCH")
    with localcontext() as ctx:
        ctx.prec = 32
        w = {k: as_decimal(v, 1, 6) for k, v in frozen_weights.items()}
        if sum(w.values(), D(0)) != D(1):
            raise ValueError("INVALID_WEIGHT_SUM")
        exact = sum((as_decimal(r.score, 100, 1) * w[r.dim_id] for r in rows), D(0))
        return exact.quantize(D("0.1"), rounding=ROUND_HALF_UP)


def period_best(attempts: Sequence[Mapping[str, D]], weights: Mapping[str, D]) -> D:
    """Reweight each complete attempt independently and retain one actual result."""
    if not attempts:
        raise ValueError("EMPTY_PERIOD")
    if len(weights) != DIMENSION_COUNT or any(row.keys() != weights.keys() for row in attempts):
        raise ValueError("DIMENSION_SET_MISMATCH")
    if sum(weights.values()) != D(1):
        raise ValueError("INVALID_WEIGHT_SUM")
    best = max(sum(row[key] * weight for key, weight in weights.items()) for row in attempts)
    return best.quantize(D("0.1"), rounding=ROUND_HALF_UP)


def pass_status(score, threshold):
    if score is None:
        return "UNSCORED"
    if threshold is None:
        return "UNCONFIGURED"
    return "PASS" if D(str(score)) > as_decimal(threshold, 100, 1) else "FAIL"
