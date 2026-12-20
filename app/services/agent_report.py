"""Self-contained, read-only HTML for a single external practice session."""
from html import escape

from app.schemas.practice import QUESTION_COUNT


_STYLES = """
*{box-sizing:border-box}
body{margin:0;background:#f5f6fa;color:#202841;font:16px/1.65 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:860px;margin:auto;padding:clamp(12px,3vw,32px);overflow-wrap:anywhere}
header,section,details{padding:clamp(16px,3vw,26px);background:white;border:1px solid #e3e6ef;border-radius:16px}
header{background:#25245b;color:white}
header small{color:#deddfd}
h1,h2,p,ul{margin:0}
h1{font-size:clamp(22px,4vw,30px);margin:6px 0}
h2{font-size:18px}
h2,section,details{margin-top:14px}
section h2:first-child{margin-top:0}
p,li{white-space:pre-wrap}
ul{padding-left:22px}
.resources li+li{margin-top:10px}
.resources small{display:block}
small{font-size:14px;color:#58617a}
strong{font-size:32px;margin-right:12px}
.result{display:inline-block;background:#ffffff24;border-radius:8px;padding:3px 10px}
.dim{display:grid;grid-template-columns:minmax(110px,1fr) 2fr 55px;align-items:center;gap:10px;margin-top:12px}
.dim small{display:block}
.dim b,summary b{color:#4d40bd;text-align:right}
meter{width:100%;height:16px;border:0;background:none}
meter::-webkit-meter-bar{background:#eeedfb;border:none}
meter::-webkit-meter-optimum-value{background:#6758dd}
meter::-moz-meter-bar{background:#6758dd}
summary{cursor:pointer;font-weight:600}
summary b{float:right}
details[open] summary{padding-bottom:12px;border-bottom:1px solid #e3e6ef}
details h3{margin:14px 0 2px;font-size:14px;color:#58617a}
@media(max-width:400px){.dim{grid-template-columns:1fr auto}.dim meter{grid-row:2;grid-column:span 2}}
@media print{body{background:white}header,header small{background:white;color:#202841}details{break-inside:avoid}}
"""

_STATUS = {"pass": "已通过", "fail": "未通过", "unconfigured": "未设达标线", "incomplete": "未完成"}
_PERIOD = {"MONTH": "当月", "QUARTER": "本季度", "HALF_YEAR": "本半年度", "YEAR": "本年度"}


def _text(value):
    return escape(str(value)) if value is not None else ""


def _section(title, value):
    return f"<h2>{title}</h2><p>{_text(value)}</p>" if value else ""


def _points(title, items):
    if not items:
        return ""
    return f"<h3>{title}</h3><ul>" + "".join(f"<li>{_text(item)}</li>" for item in items) + "</ul>"


def _question(q):
    sources = [s["title"] for s in q.get("mcp_sources") or [] if s.get("title")]
    suggestion = _text(q.get("suggestion"))
    return (
        '<details open><summary>'
        f'<b>{_text(q["score"])} 分</b>第 {_text(q["question_index"])} 问 · {_text(q["direction"])}</summary>'
        f'<h3>题目</h3><p>{_text(q["question_text"])}</p>'
        f'<h3>我的回答</h3><p>{_text(q["user_text"])}</p>'
        + _points("答到的要点", q.get("hit_points"))
        + _points("遗漏或需要纠正的要点", q.get("missed_points"))
        + (f"<h3>学习建议</h3><p>{suggestion}</p>" if suggestion else "")
        + _points("参考资料", sources)
        + "</details>"
    )


def _dimension(dim):
    score = _text(dim["score"])
    weight = f'{float(dim["weight"]) * 100:.4f}'.rstrip("0").rstrip(".")
    name = _text(dim["dim_name"])
    return (
        f'<div class="dim"><span>{name}<small>权重 {weight}%</small></span>'
        f'<meter aria-label="{name}" value="{score}" min="0" max="100"></meter><b>{score}</b></div>'
    )


def _review_plan(data):
    """Use the published low-score ranking. Older reports may have direction names only."""
    weak = []
    for item in (data.get("weak_directions") or [])[:3]:
        name, separator, score = item.rpartition(":")
        label = f"{name} · {score} 分" if separator else item
        weak.append(f"<li>{_text(label)}</li>")
    resources = "".join(
        f'<li><b>{_text(item["title"])}</b><small>{_text(item.get("reason"))}</small></li>'
        for item in data.get("learning_resources") or []
    )
    directions = f'<ul>{"".join(weak)}</ul>' if weak else "<p>暂无方向评分。</p>"
    materials = f'<ul class="resources">{resources}</ul>' if resources else "<p>暂无推荐资源。</p>"
    return (
        "<section><h2>薄弱方向 · 得分最低的三项</h2>" + directions
        + _section("整体建议", data.get("overall_suggestion") or "暂无整体建议。")
        + "<h2>学习资源</h2>" + materials + "</section>"
    )


def render_agent_report(data: dict) -> str:
    """Render published scores verbatim. Never include identity or access metadata."""
    questions = data["questions"]
    subject = "通识" if data.get("practice_type") == "UNIT" else "工序"
    status = data["pass_status"].lower()
    incomplete = status == "incomplete"
    title = _text(data["process_name"]) + (" · 阶段报告" if incomplete else " · 陪练报告")
    score = "" if incomplete else f'本次得分 <strong>{_text(data["total_score"])} 分</strong>'
    if not incomplete and data.get("period_best_score") is not None:
        period = _PERIOD.get(data.get("score_period"), "本期")
        score += f'<p>{period}最高分（截至本次） {_text(data["period_best_score"])} 分</p>'
    line = data.get("pass_line")
    threshold = f"　达标线 {_text(line)} 分" if line is not None and not incomplete else ""
    feedback = _section("本场反馈", data.get("summary"))
    plan = "" if incomplete else _review_plan(data)
    dimensions = ""
    if data.get("dimensions") and not incomplete:
        rows = "".join(_dimension(dim) for dim in data["dimensions"])
        dimensions = f"<section><h2>本场六维得分</h2>{rows}</section>"
    review = "".join(_question(q) for q in questions) or "<p>本场暂无作答记录。</p>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title}</title><style>{_STYLES}</style></head><body><main>
<header><small>知行 · {subject}陪练　已答 {len(questions)}/{QUESTION_COUNT} 题</small>
<h1>{title}</h1>{score}<span class="result">{_STATUS[status]}</span>{threshold}</header>
{f"<section>{feedback}</section>" if feedback else ""}
{dimensions}{plan}<h2>逐题回顾</h2>{review}
</main></body></html>"""
