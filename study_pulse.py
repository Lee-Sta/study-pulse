# -*- coding: utf-8 -*-
"""StudyPulse v0.2 — 把错题本、复习队列和学习计时，变成一个可检查的本地报告。

只用 Python 标准库。读取：
  <root>/03-错题本.md
  <root>/04-复习队列.md
  <root>/15-学习计时.json
输出：
  --out 指定的单文件 HTML 报告。
不会上传任何数据；不依赖网络。

v0.2 的三条信任设计：
  1. 数据最小化：报告只保留日期 / 知识点 / 错因 / 状态等必要字段；
  2. 结论可解释：每条建议都带规则编号、依据、边界和下一步；
  3. 反标签：错题少于 3 条时不下“最多错因”结论。
这些不是装饰，而是可以通过 test_study_pulse.py 验证的行为。
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

VERSION = "0.2.0"
MIN_ERRORS_FOR_PATTERN = 3
ERROR_TYPES = ["概念错误", "条件遗漏", "计算错误", "逻辑跳跃", "英语理解", "代码错误", "方法选择错误"]
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
MD_RE = re.compile(r"\*\*|__|`")


def clean(s: str) -> str:
    return MD_RE.sub("", (s or "").strip())


def split_row(line: str):
    s = line.strip()
    if not s.startswith("|"):
        return None
    s = s.strip("|")
    # 数学里可能有 \| ；先保护，再按 | 分列
    s = s.replace(r"\|", "\u0001")
    cells = [c.strip().replace("\u0001", "|") for c in s.split("|")]
    return cells


def parse_errors(path: Path):
    rows = []
    warnings = []
    if not path.exists():
        return rows, [f"找不到错题本：{path.name}"]
    for no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        cells = split_row(line)
        if not cells or len(cells) < 6:
            continue
        if not DATE_RE.fullmatch(cells[0].strip()):
            continue
        if len(cells) < 9:
            warnings.append(f"错题本第 {no} 行少于 9 列，跳过")
            continue
        etype = clean(cells[5])
        found = next((t for t in ERROR_TYPES if t in etype), etype or "未分类")
        # 只保留报告真正需要的字段。第 3/4/6 列（我的答案、正确答案、修正方法）
        # 以及来源列不进入结果对象，避免报告携带不必要的学习内容和隐私。
        rows.append({
            "date": cells[0],
            "knowledge": clean(cells[2]),
            "type": found,
            "status": clean(cells[8]),
        })
    return rows, warnings


def _parse_md_date(s: str, default_year: int):
    m = re.search(r"(\d{1,2})-(\d{1,2})", s)
    if not m:
        return None
    month, day = int(m.group(1)), int(m.group(2))
    try:
        year = default_year
        if month < 9:
            # 01-01 这类跨年节点
            year += 1
        return dt.date(year, month, day)
    except ValueError:
        return None


def parse_queue(path: Path, today: dt.date):
    items = []
    warnings = []
    if not path.exists():
        return items, [f"找不到复习队列：{path.name}"]
    for no, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        cells = split_row(line)
        if not cells or len(cells) < 8:
            continue
        if not any(DATE_RE.fullmatch(c.strip()) for c in cells[:5]):
            continue
        first = next((c for c in cells if DATE_RE.fullmatch(c.strip())), "")
        if first == "首次学习":
            continue
        try:
            first_date = dt.date.fromisoformat(first)
        except ValueError:
            continue
        # 只收有明确 D+ 勾选项的行；不把“摸底”说明行误算成一条
        date_cells = cells[3:7]
        boxes = [c for c in date_cells if "☐" in c or "☑" in c]
        if not boxes and len(cells) < 8:
            continue
        open_boxes, done_boxes, next_due = [], [], None
        for cell in boxes:
            d = _parse_md_date(cell, first_date.year)
            if d is None:
                continue
            if "☑" in cell:
                done_boxes.append(d)
            if "☐" in cell:
                open_boxes.append(d)
                if next_due is None or d < next_due:
                    next_due = d
        items.append({
            "knowledge": clean(cells[0]),
            "first": first_date,
            "open": open_boxes,
            "done": done_boxes,
            "next_due": next_due,
            "overdue": bool(next_due and next_due < today),
            "status": clean(cells[8]) if len(cells) > 8 else "",
        })
    return items, warnings


def parse_time(path: Path):
    if not path.exists():
        return {"minutes": 0, "by_tag": {}, "days": [], "segments": 0}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    segs = data.get("segs") or []
    by_tag = defaultdict(float)
    by_day = defaultdict(float)
    total = 0.0
    for seg in segs:
        try:
            t0, t1 = float(seg["t0"]), float(seg["t1"])
        except (KeyError, TypeError, ValueError):
            continue
        mins = max(0.0, (t1 - t0) / 60000.0)
        if mins == 0:
            continue
        tag = seg.get("tag") or "未标注"
        day = dt.datetime.fromtimestamp(t0 / 1000.0).strftime("%Y-%m-%d")
        total += mins
        by_tag[tag] += mins
        by_day[day] += mins
    return {
        "minutes": total,
        "by_tag": dict(sorted(by_tag.items(), key=lambda kv: -kv[1])),
        "days": sorted(by_day.items()),
        "segments": len(segs),
    }


def collect(root: Path, today: dt.date):
    """一次读取三份本地记录，后面的建议和报告都只消费这一份结果。

    分开 parse / build / render 的目的：初学者可以沿着一条数据流读代码，
    而不是在一个巨大的 render() 里找“这个数字从哪来”。
    """
    errors, w1 = parse_errors(root / "03-错题本.md")
    queue, w2 = parse_queue(root / "04-复习队列.md", today)
    time = parse_time(root / "15-学习计时.json")
    return {
        "errors": errors,
        "queue": queue,
        "time": time,
        "warnings": w1 + w2,
    }


def build_data_manifest(root: Path, data: dict):
    """生成“数据说明”表：每个输入文件读了什么、读了多少、用了做什么。"""
    specs = [
        ("03-错题本.md", "日期 / 知识点 / 错误类型 / 状态", "错因分布、最近 5 条", len(data["errors"])),
        ("04-复习队列.md", "知识点 / 首次学习 / D+ 勾选 / 状态", "复习队列、到期条目", len(data["queue"])),
        ("15-学习计时.json", "t0 / t1 / tag", "按日期与科目汇总时长", data["time"]["segments"]),
    ]
    manifest = []
    for filename, fields, purpose, count in specs:
        path = root / filename
        if not path.exists():
            status = "缺失"
        elif count:
            status = "已读取"
        else:
            status = "存在，0 条有效记录"
        manifest.append({
            "file": filename,
            "fields": fields,
            "purpose": purpose,
            "count": count,
            "status": status,
        })
    return manifest


def _suggestion(rule: str, claim: str, evidence: str, limit: str, next_step: str):
    """每条建议都固定回答四件事：判断、依据、边界、下一步。"""
    return {
        "rule": rule,
        "claim": claim,
        "evidence": evidence,
        "limit": limit,
        "next": next_step,
    }


def build_suggestions(errors, queue, time, today: dt.date):
    """把计数转成可检查的建议；样本不足时不给标签，只给下一步。"""
    suggestions = []
    type_counts = Counter(e["type"] for e in errors)
    type_pairs = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    open_count = sum(1 for q in queue if q["open"])
    overdue_count = sum(1 for q in queue if q["overdue"])
    hours = time["minutes"] / 60.0

    # R1：错因分布。必须达到最小样本量，否则不生成“最多错因”的结论。
    if len(errors) < MIN_ERRORS_FOR_PATTERN:
        if errors:
            claim = f"当前只有 {len(errors)} 条错题记录，暂不判断哪类错因最多。"
            evidence = (
                f"错题本可解析 {len(errors)} 行；显示阈值是 {MIN_ERRORS_FOR_PATTERN} 条，"
                f"当前低于阈值。"
            )
            limit = "样本少时，一两条题就足以把分布带偏，不能拿来给自己贴标签。"
            next_step = "先继续记录，或手动回看最近 2 条；不急着下结论。"
        else:
            claim = "还没有可解析的错题记录，暂时无法给错因建议。"
            evidence = "没有读到符合表格格式的记录行。"
            limit = "空数据不能说明任何学习问题。"
            next_step = "先检查 --root 是否指向正确的学习记录目录。"
        suggestions.append(_suggestion("R0 样本不足", claim, evidence, limit, next_step))
    elif type_pairs:
        top_type, top_count = type_pairs[0]
        share = top_count / len(errors) * 100
        distribution = " / ".join(f"{name} {count} 条" for name, count in type_pairs)
        suggestions.append(_suggestion(
            "R1 错因分布",
            f"这 {len(errors)} 条记录的错因里，出现最多的是「{top_type}」"
            f"（{top_count} 条，{share:.0f}%）。",
            f"错题本可解析 {len(errors)} 行；按第 6 列错误类型计数：{distribution}。",
            "只描述这份记录，不代表你“总是”这样；第 6 列是当时自填的标签，"
            "可能随理解变化。",
            "下次复盘先回看这一类；如果你认为标签不对，先在错题本里改标签，再重跑报告。",
        ))

    # R2：复习队列。逾期是日程事实，不推断“遗忘”或“态度”。
    if overdue_count:
        suggestions.append(_suggestion(
            "R2 复习到期",
            f"复习队列里有 {overdue_count} 条已过最近 D+ 日期。",
            f"复习队列可解析 {len(queue)} 条；把最近一个未勾选的 D+ 日期与 "
            f"{today.isoformat()} 比较。",
            "逾期只表示“按当前记录该抽测了”，不等于你忘了；也不预测下次对错。",
            "今天只抽 3–5 条，先回忆再核对。",
        ))
    elif open_count:
        suggestions.append(_suggestion(
            "R2 复习到期",
            f"复习队列里还有 {open_count} 条带未勾选的 D+ 节点。",
            f"复习队列可解析 {len(queue)} 条；当前没有超过约定日期的节点。",
            "队列状态只按你勾选的记录计算；没有记录的学习不会出现在这里。",
            "按最近的 D+ 日期抽测，不要一次刷完整个队列。",
        ))

    # R3：时间分配。计时是投入证据，不是掌握证据。
    if time["segments"] and time["by_tag"]:
        tag, mins = next(iter(time["by_tag"].items()))
        share = mins / time["minutes"] * 100 if time["minutes"] else 0
        suggestions.append(_suggestion(
            "R3 时间分配",
            f"计时记录里投入最多的是「{tag}」：{mins/60:.1f} 小时（{share:.0f}%）。",
            f"学习计时文件中有 {time['segments']} 段、共 {hours:.1f} 小时；"
            f"只汇总已结束的 t0/t1，按 tag 分组。",
            "投入时间不等于掌握程度；没有计时的学习不会出现在这里。",
            "下次对比：这段时间是在做题、看讲解还是整理？一次只改一个环节。",
        ))

    if not suggestions:
        suggestions.append(_suggestion(
            "R0 样本不足",
            "还没有足够的记录，暂时不生成学习建议。",
            "三份输入都没有可解析的数据。",
            "空数据不能说明学习状态。",
            "先用 sample_data 跑通，或连续记录 3 天后再看。",
        ))
    return suggestions


def bar_rows(pairs, unit="", limit=None):
    pairs = list(pairs)
    if limit:
        pairs = pairs[:limit]
    top = max((v for _, v in pairs), default=1) or 1
    out = []
    for name, value in pairs:
        pct = max(0, min(100, value / top * 100))
        out.append(
            f'<div class="bar-row"><span class="bar-label">{html.escape(str(name))}</span>'
            f'<span class="bar-track"><span class="bar-fill" style="width:{pct:.1f}%"></span></span>'
            f'<span class="bar-value">{value:g}{unit}</span></div>'
        )
    return "".join(out) if out else '<p class="muted">暂无数据。</p>'


def render(root: Path, today: dt.date, collected=None):
    data = collected or collect(root, today)
    errors = data["errors"]
    queue = data["queue"]
    time = data["time"]
    warnings = data["warnings"]
    type_counts = Counter(e["type"] for e in errors)
    type_pairs = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    open_count = sum(1 for q in queue if q["open"])
    overdue_count = sum(1 for q in queue if q["overdue"])
    hours = time["minutes"] / 60.0

    manifest = build_data_manifest(root, data)
    suggestions = build_suggestions(errors, queue, time, today)

    manifest_rows = "".join(
        f"<tr><td><code>{html.escape(m['file'])}</code></td>"
        f"<td>{html.escape(m['fields'])}</td><td>{html.escape(m['purpose'])}</td>"
        f"<td class='num'>{m['count']}</td><td>{html.escape(m['status'])}</td></tr>"
        for m in manifest
    )
    suggestion_html = "".join(
        f'<article class="suggestion"><p class="rule">规则 {html.escape(s["rule"])}</p>'
        f'<h3>{html.escape(s["claim"])}</h3>'
        f'<p><strong>依据</strong> {html.escape(s["evidence"])}</p>'
        f'<p><strong>边界</strong> {html.escape(s["limit"])}</p>'
        f'<p class="action"><strong>下一步</strong> {html.escape(s["next"])}</p>'
        f'</article>'
        for s in suggestions
    )
    warn_html = "".join(f"<li>{html.escape(w)}</li>" for w in warnings)
    warning_section = (
        f'<section><h2>读取提示</h2><div class="panel"><ul>{warn_html}</ul>'
        f'<p class="note">格式不对的行会被跳过，不猜、不补。</p></div></section>'
        if warnings else ""
    )

    recent = list(reversed(errors[-5:]))
    recent_rows = "".join(
        f"<tr><td>{html.escape(e['date'])}</td><td>{html.escape(e['knowledge'])}</td>"
        f"<td><span class='tag'>{html.escape(e['type'])}</span></td>"
        f"<td>{html.escape(e['status'])}</td></tr>"
        for e in recent
    ) or "<tr><td colspan='4'>暂无错题记录</td></tr>"
    queue_rows = "".join(
        f"<tr><td>{html.escape(q['knowledge'])}</td><td>{q['first']}</td>"
        f"<td>{'逾期' if q['overdue'] else ('有未测' if q['open'] else '已勾完')}</td>"
        f"<td>{html.escape(q['status'])}</td></tr>"
        for q in queue[:8]
    ) or "<tr><td colspan='4'>暂无复习队列</td></tr>"
    day_pairs = [(d[5:], v) for d, v in time["days"][-14:]]

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>StudyPulse · 学习脉搏报告</title>
<style>
:root{{--paper:#f3f7f1;--paper2:#eaf1e9;--ink:#11251a;--muted:#4e6557;--forest:#0b3a25;--mint:#2f9e6b;--mint2:#dcefe2;--line:#cbd9cd;--orange:#aa4f1c;--white:#fbfdf9}}
*{{box-sizing:border-box}} body{{margin:0;background:var(--paper);color:var(--ink);font:16px/1.7 "Microsoft YaHei","PingFang SC","Segoe UI",system-ui,sans-serif}}
.wrap{{max-width:1120px;margin:0 auto;padding:28px 22px 70px}}
.top{{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;border-bottom:1px solid var(--line);padding-bottom:20px;margin-bottom:26px}}
.brand{{font:900 34px/1.05 "Microsoft YaHei",system-ui,sans-serif;letter-spacing:-.04em;color:var(--forest);margin:0}}
.kicker{{font:12px/1.4 "Cascadia Code",Consolas,monospace;letter-spacing:.08em;color:var(--orange);margin:0 0 8px}}
.sub{{color:var(--muted);margin:8px 0 0;max-width:42em}} .stamp{{font:12px/1.5 "Cascadia Code",Consolas,monospace;color:var(--muted);text-align:right;white-space:nowrap}}
.grid{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:0 0 24px}}
.card{{background:var(--white);border:1px solid var(--line);padding:16px 16px 14px;min-height:108px}}
.stat{{display:block;font:800 36px/1 "Cascadia Code",Consolas,monospace;color:var(--forest);margin:6px 0 4px}}
.card small{{font:12px/1.5 "Microsoft YaHei",system-ui,sans-serif;color:var(--muted)}}
section{{margin:30px 0}} h2{{font-size:21px;line-height:1.2;margin:0 0 14px;color:var(--forest);letter-spacing:-.02em}}
.panel{{background:var(--white);border:1px solid var(--line);padding:20px}}
.bars{{display:grid;grid-template-columns:1fr;gap:10px;margin-top:12px}}
.bar-row{{display:grid;grid-template-columns:minmax(92px,150px) 1fr 64px;gap:10px;align-items:center;font-size:13px}}
.bar-label{{color:var(--muted);overflow-wrap:anywhere}} .bar-track{{height:10px;background:var(--mint2);display:block}} .bar-fill{{display:block;height:100%;background:var(--mint)}}
.bar-value{{font:12px/1 "Cascadia Code",Consolas,monospace;text-align:right;color:var(--forest)}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th{{text-align:left;color:var(--muted);font-weight:600;border-bottom:1px solid var(--line);padding:8px 6px;white-space:nowrap}} td{{border-bottom:1px solid var(--paper2);padding:9px 6px;vertical-align:top}} .tag{{display:inline-block;background:var(--mint2);color:var(--forest);padding:1px 7px;font-size:12px;white-space:nowrap}}
.muted{{color:var(--muted)}} .note{{font-size:12px;color:var(--muted);line-height:1.6}} ul{{margin:8px 0 0;padding-left:20px;color:var(--muted)}} li{{margin:4px 0}}
.badges{{display:flex;flex-wrap:wrap;gap:6px;margin-top:12px}} .pill{{font:11px/1 "Cascadia Code",Consolas,monospace;color:var(--forest);background:var(--mint2);padding:5px 7px;border:1px solid var(--line)}}
.trust-grid{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:14px}}
.suggestion{{background:var(--white);border:1px solid var(--line);padding:16px 16px 14px}} .suggestion + .suggestion{{margin-top:12px}}
.rule{{font:11px/1.3 "Cascadia Code",Consolas,monospace;color:var(--orange);letter-spacing:.04em;margin:0 0 6px}}
.suggestion h3{{font-size:16px;line-height:1.45;margin:0 0 8px;color:var(--forest)}} .suggestion p{{margin:4px 0;font-size:13px;color:var(--ink)}} .suggestion strong{{color:var(--forest)}}
.suggestion .action{{border-top:1px solid var(--paper2);padding-top:8px;margin-top:9px;color:var(--muted)}}
.num{{text-align:right;font:12px/1.4 "Cascadia Code",Consolas,monospace;color:var(--forest)}}
.footer{{border-top:1px solid var(--line);padding-top:14px;margin-top:34px;font-size:12px;color:var(--muted)}}
@media(max-width:760px){{.trust-grid{{grid-template-columns:1fr}}}}
@media(max-width:760px){{.grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}.top{{display:block}}.stamp{{text-align:left;margin-top:10px}}.bar-row{{grid-template-columns:110px 1fr 50px}}}}
@media print{{body{{background:#fff}}.panel,.card{{break-inside:avoid}}}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div><p class="kicker">STUDY PULSE / LOCAL REPORT / v{VERSION}</p><h1 class="brand">学习脉搏</h1>
    <p class="sub">从错题、复习队列和计时里，看到下一步，也看到依据。</p>
    <div class="badges"><span class="pill">本地读取</span><span class="pill">不上传</span><span class="pill">规则可检查</span><span class="pill">不贴标签</span></div></div>
    <div class="stamp">generated {today.isoformat()}<br>source: local files</div>
  </header>
  <div class="grid">
    <div class="card"><small>错题记录</small><span class="stat">{len(errors)}</span><small>条</small></div>
    <div class="card"><small>复习队列</small><span class="stat">{len(queue)}</span><small>条</small></div>
    <div class="card"><small>有未测节点</small><span class="stat">{open_count}</span><small>条</small></div>
    <div class="card"><small>已统计计时</small><span class="stat">{hours:.1f}</span><small>小时</small></div>
  </div>
  <section><h2>数据说明：只读本地三个文件</h2><div class="panel">
    <table><thead><tr><th>文件</th><th>读取的字段</th><th>用来做什么</th><th>条 / 段</th><th>状态</th></tr></thead><tbody>{manifest_rows}</tbody></table>
    <p class="note">只读取 <code>--root</code> 指定的本地目录；没有账号、没有网络请求、没有遥测。源文件不会被修改。报告只展示汇总与必要标签；“我的答案 / 正确答案 / 修正方法”不进入报告。删除输出文件即可删除这份报告。</p>
  </div></section>
  {warning_section}
  <section><h2>错因分布（n={len(errors)}）</h2><div class="panel"><p class="note">按错题本里固定七类统计；只呈现你记录过的内容。样本少于 {MIN_ERRORS_FOR_PATTERN} 条时，不生成“最多错因”的结论。</p><div class="bars">{bar_rows(type_pairs)}</div></div></section>
  <section><h2>接下来先做哪一件事</h2><div class="panel">
    {suggestion_html}
    <p class="note">这里只用可检查的规则，不是机器学习预测，也不替你做决定。每条建议都写了依据和边界。</p>
  </div></section>
  <section><h2>这份报告不做什么</h2><div class="panel"><ul>
    <li>不预测考试分数，不判断智力、态度或人格。</li>
    <li>不和其他学生比较，不做排名。</li>
    <li>错题少于 {MIN_ERRORS_FOR_PATTERN} 条时只展示记录，不生成“最多错因”结论；单条记录也不构成结论。</li>
    <li>不把“计时长”等同于“掌握好”。</li>
  </ul></div></section>
  <section><h2>最近错题</h2><div class="panel"><table><thead><tr><th>日期</th><th>知识点</th><th>错因</th><th>状态</th></tr></thead><tbody>{recent_rows}</tbody></table></div></section>
  <section><h2>复习队列（前 8 条）</h2><div class="panel"><table><thead><tr><th>知识点</th><th>首次学习</th><th>状态</th><th>队列状态</th></tr></thead><tbody>{queue_rows}</tbody></table><p class="note">逾期 {overdue_count} 条；有未勾选 D+ 节点 {open_count} 条。</p></div></section>
  <section><h2>学习时长</h2><div class="panel"><div class="bars">{bar_rows(day_pairs, ' 分钟')}</div><p class="note">只统计已有 t0/t1 的计时段，未结束的计时不计入。</p></div></section>
  <div class="footer">StudyPulse v{VERSION} · 本地生成 · 无外部依赖 · 规则可检查 · 输入文件：03-错题本.md / 04-复习队列.md / 15-学习计时.json</div>
</div>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description=f"StudyPulse v{VERSION}: 本地学习分析报告生成器")
    ap.add_argument("--root", default=".", help="包含 03-错题本.md / 04-复习队列.md / 15-学习计时.json 的目录")
    ap.add_argument("--out", default="report.html", help="输出 HTML 路径")
    ap.add_argument("--today", default=None, help="验收用日期，YYYY-MM-DD；默认本机今天")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    root = Path(args.root).resolve()
    out = Path(args.out)
    data = collect(root, today)
    out.write_text(render(root, today, data), encoding="utf-8")
    errors = data["errors"]
    queue = data["queue"]
    time = data["time"]
    print(f"StudyPulse v{VERSION} wrote {out.resolve()}")
    print(f"errors={len(errors)} queue={len(queue)} time={time['minutes']/60:.1f}h")
    print("warnings:")
    for w in data["warnings"]:
        print(" -", w)


if __name__ == "__main__":
    main()
