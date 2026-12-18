# -*- coding: utf-8 -*-
"""StudyPulse v0.1 — 把错题本、复习队列和学习计时，变成一个可读的本地报告。

只用 Python 标准库。读取：
  <root>/03-错题本.md
  <root>/04-复习队列.md
  <root>/15-学习计时.json
输出：
  --out 指定的单文件 HTML 报告。
不会上传任何数据；不依赖网络。
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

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
        return rows, [f"找不到错题本：{path}"]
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
        rows.append({
            "date": cells[0],
            "source": clean(cells[1]),
            "knowledge": clean(cells[2]),
            "wrong": clean(cells[3]),
            "right": clean(cells[4]),
            "type": found,
            "fix": clean(cells[6]),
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
        return items, [f"找不到复习队列：{path}"]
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
            "accuracy": clean(cells[7]) if len(cells) > 7 else "",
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


def render(root: Path, today: dt.date):
    errors, w1 = parse_errors(root / "03-错题本.md")
    queue, w2 = parse_queue(root / "04-复习队列.md", today)
    time = parse_time(root / "15-学习计时.json")
    warnings = w1 + w2
    type_counts = Counter(e["type"] for e in errors)
    type_pairs = sorted(type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    open_count = sum(1 for q in queue if q["open"])
    overdue_count = sum(1 for q in queue if q["overdue"])
    hours = time["minutes"] / 60.0

    suggestions = []
    if type_pairs:
        suggestions.append(f"最多的错因是「{type_pairs[0][0]}」，共 {type_pairs[0][1]} 条；下次复盘先看这一类。")
    if overdue_count:
        suggestions.append(f"复习队列里有 {overdue_count} 条已过未测，今天只抽 3–5 条，先回忆再核对。")
    elif open_count:
        suggestions.append(f"还有 {open_count} 条复习项带未勾选节点，按最近的 D+ 日期抽测。")
    if time["by_tag"]:
        tag, mins = next(iter(time["by_tag"].items()))
        suggestions.append(f"计时记录里投入最多的是「{tag}」：{mins/60:.1f} 小时；看看这是主动做题还是只是在看。")
    if not suggestions:
        suggestions.append("还没有足够的记录；先用错题本和计时连续记 3 天，再看趋势。")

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
    warn_html = "".join(f"<li>{html.escape(w)}</li>" for w in warnings)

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
.footer{{border-top:1px solid var(--line);padding-top:14px;margin-top:34px;font-size:12px;color:var(--muted)}}
@media(max-width:760px){{.grid{{grid-template-columns:repeat(2,minmax(0,1fr))}}.top{{display:block}}.stamp{{text-align:left;margin-top:10px}}.bar-row{{grid-template-columns:110px 1fr 50px}}}}
@media print{{body{{background:#fff}}.panel,.card{{break-inside:avoid}}}}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div><p class="kicker">STUDY PULSE / LOCAL REPORT</p><h1 class="brand">学习脉搏</h1>
    <p class="sub">从错题、复习队列和计时里，看到下一步。数据只来自本地，不上传。</p></div>
    <div class="stamp">generated {today.isoformat()}<br>source: local files</div>
  </header>
  <div class="grid">
    <div class="card"><small>错题记录</small><span class="stat">{len(errors)}</span><small>条</small></div>
    <div class="card"><small>复习队列</small><span class="stat">{len(queue)}</span><small>条</small></div>
    <div class="card"><small>有未测节点</small><span class="stat">{open_count}</span><small>条</small></div>
    <div class="card"><small>已统计计时</small><span class="stat">{hours:.1f}</span><small>小时</small></div>
  </div>
  <section><h2>错因分布</h2><div class="panel"><p class="note">按错题本里固定七类统计；只呈现你记录过的内容。</p><div class="bars">{bar_rows(type_pairs)}</div></div></section>
  <section><h2>接下来先做哪一件事</h2><div class="panel"><ul>{''.join(f'<li>{html.escape(s)}</li>' for s in suggestions)}</ul><p class="note">这里只用规则提示，不是机器学习预测，也不替你做决定。</p></div></section>
  <section><h2>最近错题</h2><div class="panel"><table><thead><tr><th>日期</th><th>知识点</th><th>错因</th><th>状态</th></tr></thead><tbody>{recent_rows}</tbody></table></div></section>
  <section><h2>复习队列（前 8 条）</h2><div class="panel"><table><thead><tr><th>知识点</th><th>首次学习</th><th>状态</th><th>队列状态</th></tr></thead><tbody>{queue_rows}</tbody></table><p class="note">逾期 {overdue_count} 条；有未勾选 D+ 节点 {open_count} 条。</p></div></section>
  <section><h2>学习时长</h2><div class="panel"><div class="bars">{bar_rows(day_pairs, ' 分钟')}</div><p class="note">只统计已有 t0/t1 的计时段，未结束的计时不计入。</p></div></section>
  <div class="footer">StudyPulse v0.1 · 本地生成 · 无外部依赖 · 输入文件：03-错题本.md / 04-复习队列.md / 15-学习计时.json</div>
</div>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="StudyPulse: 本地学习分析报告生成器")
    ap.add_argument("--root", default=".", help="包含 03-错题本.md / 04-复习队列.md / 15-学习计时.json 的目录")
    ap.add_argument("--out", default="report.html", help="输出 HTML 路径")
    ap.add_argument("--today", default=None, help="验收用日期，YYYY-MM-DD；默认本机今天")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.today) if args.today else dt.date.today()
    root = Path(args.root).resolve()
    out = Path(args.out)
    out.write_text(render(root, today), encoding="utf-8")
    errors, _ = parse_errors(root / "03-错题本.md")
    queue, _ = parse_queue(root / "04-复习队列.md", today)
    time = parse_time(root / "15-学习计时.json")
    print(f"StudyPulse wrote {out.resolve()}")
    print(f"errors={len(errors)} queue={len(queue)} time={time['minutes']/60:.1f}h")
    print("warnings:")
    for w in parse_errors(root / "03-错题本.md")[1] + parse_queue(root / "04-复习队列.md", today)[1]:
        print(" -", w)


if __name__ == "__main__":
    main()
