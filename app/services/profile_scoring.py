"""Personal scores from current published results, independent of report snapshots."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction

from app.clock import local_day, period_bounds
from app.core import Fault
from app.repositories.scoring_period import scoring_period
from app.schemas.practice import DIMENSION_COUNT
from app.services.practice_grading import frozen_dimensions
from app.services.practice_policy import pass_status


ALGORITHM = "best_20_80_v4"
GENERAL_WEIGHT = Fraction(1, 5)
PROCESS_WEIGHT = 1 - GENERAL_WEIGHT
CATEGORY_WEIGHTS = {"general_weight": float(GENERAL_WEIGHT), "process_weight": float(PROCESS_WEIGHT)}


@dataclass(frozen=True)
class ScoreWindow:
    start: datetime
    stop: datetime
    metadata: dict


async def active_window(db, now: datetime) -> ScoreWindow:
    period = await scoring_period(db)
    first, following = period_bounds(now, period)
    # Report inclusive calendar dates but never count future completions.
    fields = dict(score_period=period, score_month=local_day(now).strftime("%Y-%m"),
                  period_start=local_day(first), period_end=local_day(following) - timedelta(days=1))
    return ScoreWindow(first, now + timedelta(microseconds=1), fields)


@dataclass
class PeriodScore:
    general_score: float | None = None
    process_score: float | None = None
    profile_score: float | None = None
    general_count: int = 0
    process_count: int = 0
    completed: bool = False
    radar: list = field(default_factory=list)
    ability_radar: list = field(default_factory=list)
    processes: list = field(default_factory=list)

    def profile_fields(self, window, detail=False):
        # Retain the original monthly_* response names for existing clients.
        result = {
            **window.metadata, "general_score": self.general_score,
            "process_score": self.process_score, "profile_score": self.profile_score,
            "monthly_general_count": self.general_count, "monthly_process_count": self.process_count,
        }
        if detail:
            result.update(radar=self.radar, ability_radar=self.ability_radar, processes=self.processes)
        return result


def displayed(score: Fraction | None) -> float | None:
    """Round nonnegative scores half-up to tenths only at the output boundary."""
    if score is None:
        return None
    return int(score * 10 + Fraction(1, 2)) / 10


def _statistics(groups):
    latest = max(groups, key=lambda group: (group.last_completed_at, group.latest_id), default=None)
    return {
        "session_count": sum(group.session_count for group in groups),
        "latest_score": float(latest.latest_score) if latest else None,
        "best_score": float(max(group.best_score for group in groups)) if latest else None,
        "last_completed_at": latest.last_completed_at if latest else None,
        "pass_status": latest.pass_status if latest else None,
    }


def empty_summary():
    return {**_statistics([]), "profile_score": None, "general_score": None, "process_score": None,
            "general_count": 0, "process_count": 0}


def department_weights(dimensions, dept_code):
    try:
        definitions = frozen_dimensions(dimensions, dept_code)
    except ValueError as exc:
        raise Fault(409, "INVALID_WEIGHTS", "请检查该部门的六维权重配置") from exc
    return {d["dim_id"]: (d["dim_name"], Fraction(d["weight"])) for d in definitions}


async def best_measurements(repo, employee_weights, process=None, *, general_units=None, period=None, totals=False):
    """Rank by live department weights, keeping all six values from one attempt."""
    points = defaultdict(lambda: defaultdict(dict))
    if not employee_weights:
        return points
    # Weights have at most six decimal places. Group identical matrices so
    # ranking a page of employees needs one query with just a few sets of weights.
    groups = defaultdict(list)
    for emp, definitions in employee_weights.items():
        matrix = tuple((dim, int(weight * 1_000_000)) for dim, (_, weight) in definitions.items())
        groups[matrix].append(emp)
    rows = await repo.best_dimensions(employee_weights.keys(), weight_groups=groups,
                                      dimension_count=DIMENSION_COUNT, process=process,
                                      general_units=general_units, totals=totals,
                                      start=period.start if period else None, stop=period.stop if period else None)
    for row in rows:
        points[row.emp_id][row.scope_code][row.dim_id] = row
    return points


def _weighted(scores, definitions):
    return sum(scores[key] * weight for key, (_, weight) in definitions.items())


def _winner(points, definitions):
    """Use the winning attempt's complete vector, including zero scores."""
    if not points or points.keys() != definitions.keys():
        return {}, None
    vector = {key: Fraction(row.score) for key, row in points.items()}
    return vector, _weighted(vector, definitions)


def process_result(points, definitions):
    vector, score = _winner(points, definitions)
    return vector, displayed(score), int(score is not None)


def _dimension_rows(scores, definitions):
    return [{"dim_id": key, "dim_name": name, "weight": float(weight),
             "score": displayed(scores.get(key))}
            for key, (name, weight) in definitions.items()]


def _performance_note(dims):
    """A factual fallback for older scores without model feedback."""
    low = min(d["score"] for d in dims)
    high = max(d["score"] for d in dims)
    if high == low:
        return f"本场六个维度均为 {high:g} 分。"
    strongest = "、".join(d["dim_name"] for d in dims if d["score"] == high)
    weakest = "、".join(d["dim_name"] for d in dims if d["score"] == low)
    return f"本场表现较好的维度是{strongest}。下次练习可重点复习{weakest}。"


def _summary_fields(dims, report, point):
    if point is None or not dims or any(d["score"] is None for d in dims):
        return dict(ai_summary=None, ai_summary_source=None)
    feedback = []
    if report:
        # The Agent's summary is a completion notice. Its actual assessment
        # is stored in overall_suggestion. Local scoring supplies both texts.
        if report.source != "AGENT":
            feedback.append(report.summary)
        feedback.append(report.overall_suggestion)
    parts = list(dict.fromkeys(text.strip() for text in feedback if text and text.strip()))
    if not parts:
        source = "rule"
        parts.append(_performance_note(dims))
    elif report.model_alias == "mock":
        source = "demo"
        parts.insert(0, _performance_note(dims))
    else:
        source = "model"
    if point.previous_total is not None:
        previous, latest = Decimal(str(point.previous_total)), Decimal(str(point.latest_total))
        delta = latest - previous
        change = "基本持平"
        if abs(delta) > 5:
            change = ("提高" if delta > 0 else "下降") + f" {float(abs(delta)):g} 分"
        parts[0] = "最高分场次反馈　" + parts[0]
        parts.insert(0, f"本期共 {point.total_sessions} 场，最近两场得分依次为 {float(previous):g} 分和 {float(latest):g} 分，{change}。")
    return dict(ai_summary="\n".join(parts), ai_summary_source=source)


async def add_profile_summaries(repo, cards, measurements):
    """Use the exact same session and published score version as each radar."""
    winners = {code: next(iter(measurements[code].values())) for code in cards if measurements.get(code)}
    versions = {code: (p.session_id, p.run_no) for code, p in winners.items()}
    reports = await repo.profile_reports(list(versions.values()))
    for code, card in cards.items():
        dims = card.get("radar") or card.get("dimensions")
        card.update(_summary_fields(dims, reports.get(versions.get(code)), winners.get(code)))


def scope_card(points, definitions, pass_line, *, general=False, include_radar=False):
    vector, score, attempts = process_result(points, definitions)
    status = pass_status(score, pass_line)
    result = dict(scored_sessions=attempts, pass_line=pass_line)
    if general:
        result.update(direction_score=score, direction_pass_status=status)
    else:
        result.update(process_score=score, process_pass_status=status)
    if include_radar:
        result["radar"] = _dimension_rows(vector, definitions)
    return result


def combined_scores(general, process_vectors, definitions):
    """Share the six-axis and category weighting between historical and current results."""
    if not process_vectors:
        return {}, None, None
    averages = {key: sum(vector[key] for vector in process_vectors) / len(process_vectors)
                for key in definitions}
    process_score = _weighted(averages, definitions)
    combined = None if general is None else general * GENERAL_WEIGHT + process_score * PROCESS_WEIGHT
    return averages, displayed(process_score), displayed(combined)


def _ability_rows(directions, averages, definitions):
    """Project each general direction's card score onto its own axis only."""
    rows = []
    for dim_id, (name, _) in definitions.items():
        _, general = _winner(directions.get(dim_id), definitions)
        process = averages.get(dim_id)
        if general is not None and process is not None:
            score = general * GENERAL_WEIGHT + process * PROCESS_WEIGHT
        else:
            score = general if general is not None else process
        rows.append(dict(dim_id=dim_id, dim_name=name, general_score=displayed(general),
                         process_score=displayed(process), score=displayed(score)))
    return rows


def period_result(general, samples, measurements, definitions, assigned, *, directions=None):
    """Use one set of valid, assigned process vectors for the score, radar and breakdown."""
    detail = directions is not None
    vectors, items = [], []
    for code in sorted(assigned.intersection(measurements)):
        points = measurements[code]
        vector, score, count = process_result(points, definitions)
        if count:
            vectors.append(vector)
            if detail:
                items.append(dict(process=code, score=score, sessions=next(iter(points.values())).total_sessions,
                                  scored_sessions=count, dimensions=_dimension_rows(vector, definitions)))
    averages, process, combined = combined_scores(general, vectors, definitions)
    result = PeriodScore(general_score=displayed(general), process_score=process, profile_score=combined,
                         general_count=samples, process_count=len(vectors))
    if detail:
        result.radar = [{**row, "samples": len(vectors)} for row in _dimension_rows(averages, definitions)]
        result.ability_radar = _ability_rows(directions, averages, definitions)
        result.processes = items
    return result


def score_profile(groups, measurements, definitions):
    """Historical projection. Public scores are always overlaid from the live period."""
    common = groups.get(None)
    general = Fraction(common.points) / common.session_count if common else None
    process_vectors = []
    scopes = {}
    for code in sorted(c for c in groups if c is not None):
        group = groups[code]
        vector, score, attempts = process_result(measurements.get(code, {}), definitions)
        if attempts:
            process_vectors.append(vector)
        scopes[f"P:{code}"] = {
            **_statistics([group]), "profile_score": score, "process_score": score,
            "process_count": int(bool(attempts)), "general_count": 0, "general_score": None,
        }

    count = len(process_vectors)
    _, process_score, combined = combined_scores(general, process_vectors, definitions)
    scopes["ALL"] = {
        **_statistics(groups.values()), "general_score": displayed(general),
        "general_count": common.session_count if common else 0, "process_count": count,
        "process_score": process_score, "profile_score": combined,
    }
    return scopes
