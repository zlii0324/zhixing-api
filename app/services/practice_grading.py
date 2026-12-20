"""评分输入与输出校验。无 I/O，永远不采纳模型给出的总分。"""
from hashlib import sha256
from html import escape
import json

from app.schemas.practice import DIMENSION_COUNT, Evaluation
from app.services.practice_policy import (
    DimensionResult, EXPECTED_INDICES, QUESTION_COUNT, SubmittedAnswer,
    answered_indices, as_decimal, evaluate, freeze_slots,
)


def digest(payload):
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(raw.encode()).hexdigest()


def is_agent_session(session):
    return isinstance(session.config_snapshot, dict) and session.config_snapshot.get("source") == "AGENT"


def frozen_dimensions(rows, dept_code):
    dims = []
    for row in rows:
        if not isinstance(row.dept_weights, dict):
            raise ValueError("INVALID_DEPT_WEIGHTS")
        weight = row.dept_weights.get(dept_code)
        dims.append({
            "dim_id": row.dim_id, "dim_name": row.dim_name, "sort_order": row.sort_order,
            "weight": str(as_decimal(weight, 1, 6)), "version": row.version,
        })
    validate_weights(dims)
    return dims


def validate_weights(dims):
    weights = {d["dim_id"]: as_decimal(d["weight"], 1, 6) for d in dims}
    if len(dims) != DIMENSION_COUNT or len(weights) != DIMENSION_COUNT or sum(weights.values()) != 1:
        raise ValueError("INVALID_DEPT_WEIGHTS")
    return weights


def answers(rows):
    return [SubmittedAnswer(q.question_index, q.user_text, q.answered_at) for q in rows]


def slot_ids(kind):
    prefix = "PROCESS" if kind == "PROCESS" else "GENERAL"
    return [f"{prefix}_SLOT_{i:02}" for i in range(1, QUESTION_COUNT + 1)]


def collect(config, rows):
    """校验开局模板及 8 份答案，返回完全不含员工身份的模型输入。"""
    if answered_indices(answers(rows)) != EXPECTED_INDICES:
        raise ValueError("ANSWERS_INCOMPLETE")
    if not isinstance(config, dict) or config.get("schema_version") != 1:
        raise ValueError("CONFIG_SNAPSHOT_MISSING")
    validate_weights(config["dimensions"])
    directions = freeze_slots(config["practice_type"], [q.direction for q in rows])
    if list(directions) != config["slots"] or config["slot_ids"] != slot_ids(config["practice_type"]):
        raise ValueError("DIRECTION_MISMATCH")
    # Older active sessions still use their frozen bank IDs. New sessions refer
    # only to their own immutable question records and Wiki source revisions.
    generated = config.get("source") == "WIKI"
    ids = [q.id if generated else q.bank_id for q in rows]
    if ids != config["question_ids" if generated else "bank_ids"]:
        raise ValueError("QUESTION_MISMATCH")
    questions = []
    for q in rows:
        refs = q.reference_snapshot
        if not isinstance(refs, list) or not refs or any(
            not isinstance(p, str) or not p.strip() for p in refs
        ):
            raise ValueError("MISSING_REFERENCES")
        questions.append({
            "question_index": q.question_index, "question_text": q.question_text,
            "text": q.user_text, "points": refs, "evidence_ids": [q.id if generated else q.bank_id],
        })
    return {
        "questions": questions,
        "dimensions": config["dimensions"],
        "rubric": config["rubric_version"],
        "prompt": config["prompt_version"],
    }


def validate_grades(raw, data, config, rows):
    result = Evaluation.model_validate(raw)
    if {q.question_index for q in result.questions} != EXPECTED_INDICES:
        raise ValueError("QUESTION_SET_MISMATCH")
    allowed = {q["question_index"]: set(q["evidence_ids"]) for q in data["questions"]}
    for q in result.questions:
        if not set(q.evidence_ids) <= allowed[q.question_index]:
            raise ValueError("INVALID_QUESTION_SOURCE")
    for dim in result.dimensions:
        refs = dim.evidence_question_indices
        if len(set(refs)) != len(refs) or not set(refs) <= EXPECTED_INDICES:
            raise ValueError("INVALID_DIMENSION_SOURCE")
    # 本地评分没有对模型开放资源推荐，拒绝未知来源。
    if result.learning_unit_ids:
        raise ValueError("UNKNOWN_RESOURCE")
    total = evaluate(
        answers(rows), [DimensionResult(d.dim_id, d.score) for d in result.dimensions],
        validate_weights(config["dimensions"]),
    )
    return result, total


def render_report(result, scores, total):
    """固定 HTML 模板，只插入经过转义的文本与已校验数值。"""
    items = "".join(
        f"<li>{escape(row.dim_name_snapshot)} · {row.score} 分</li>" for row in scores
    )
    return (
        f"<article><h1>陪练报告</h1><p>本次得分 {total}</p>"
        f"<p>{escape(result.summary)}</p><ul>{items}</ul>"
        f"<p>{escape(result.overall_suggestion)}</p></article>"
    )
