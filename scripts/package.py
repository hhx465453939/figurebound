"""S7 交付：生成六件套 + 验收单。

用法：
  python scripts/package.py --root <root> --title "书名" [--author "…"] [--disclaimer-medical]

产出 90-delivery/：
  <书名>_中文版.docx / <书名>_翻译说明.docx / <书名>_术语表.xlsx /
  <书名>_图表与人工核对清单.md / <书名>_核查报告.json(+.md) / <书名>_交付验收单.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_CHECK,
    EXIT_HUMAN,
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    info,
    load_spec,
    read_json,
)
import check_spec as cs  # noqa: E402


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")



# Word 不接受 XML 控制字符（源文里的换页符 \x0c 之类）：在 Run 层统一兜底清洗
from docx.text.paragraph import Paragraph as _Para  # noqa: E402

_orig_add_run = _Para.add_run


def _safe_add_run(self, text=None, style=None):
    if text is not None:
        text = CTRL_RE.sub("", str(text))
    return _orig_add_run(self, text, style)


_Para.add_run = _safe_add_run  # type: ignore[assignment]

def safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip() or "译文"



CTRL_RE = __import__('re').compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


def _clean(text) -> str:
    """去掉 Word 不接受的 XML 控制字符（源文常有换页符 \\x0c）。"""
    return CTRL_RE.sub('', str(text))


def write_docx_note(book: Book, title: str, manifest: dict, registry: dict, glossary: dict, checks: list[dict], args) -> Path:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    h = doc.add_paragraph()
    r = h.add_run(f"《{title}》翻译说明")
    r.bold = True
    r.font.size = Pt(20)

    def h2(text):
        p = doc.add_paragraph()
        rr = p.add_run(text)
        rr.bold = True
        rr.font.size = Pt(14)
        return p

    def body(text):
        doc.add_paragraph(_clean(text))

    h2("一、翻译概况")
    body(f"原文分块 {len(manifest['chunks'])} 块，共 {manifest['total_chars']} 字符；目标语言：中文（简体）。")
    figs = [f for f in registry.get("figures", []) if f["kind"] == "figure"]
    body(f"图表：正文图片 {len(figs)} 张（另含表格式图片 {registry.get('stats', {}).get('table_images', 0)} 张）；术语 {len(glossary.get('terms', []))} 条（已定稿 {sum(1 for t in glossary.get('terms', []) if t['status'] in ('approved', 'locked'))} 条）。")
    body(f"核查：共 {len(checks)} 项，通过 {sum(1 for c in checks if c['ok'])} 项，失败 {sum(1 for c in checks if not c['ok'] and c['level'] == 'fail')} 项，待人工 {sum(1 for c in checks if not c['ok'] and c['level'] == 'blocked')} 项。")

    h2("二、翻译原则")
    for line in [
        "忠实优先：不增删原文信息，保留限定词与否定语气；不做「润色式」改写。",
        "术语统一：以术语表为准，首次出现给中英对照，之后只用中文；缩写首现给全称。",
        "数字与单位：剂量、浓度、百分比、单位一律照原文，不做换算与四舍五入。",
        "图表：图题译出；图内英文不译，按人工核对清单处理（正文以 ⟦MR-xxxx⟧ 黄色高亮标注）。",
        "参考文献：按学术惯例保留原文，不译条目。",
    ]:
        doc.add_paragraph(line, style="List Bullet")

    h2("三、已知偏差与待人工确认")
    open_mr = [m for m in registry.get("manual_review", []) if m["state"] == "open"]
    waived = [m for m in registry.get("manual_review", []) if m["state"] == "waived"]
    body(f"图内英文待确认：{len(open_mr)} 项；已书面豁免：{len(waived)} 项。清单见《图表与人工核对清单》。")
    conv = book.review / "convergence.md"
    if conv.exists():
        body("核查收敛记录摘要：")
        for line in conv.read_text(encoding="utf-8").split("\n")[:20]:
            if line.strip():
                doc.add_paragraph(line.strip(), style="List Bullet")

    h2("四、免责声明" if args.disclaimer_medical else "四、使用说明")
    if args.disclaimer_medical:
        body("本译文供学习与研究参考。原文为专业临床指南，涉及药物剂量、麻醉方案与操作规范；临床使用前请以原文及最新版指南为准，并由具备资质的执业兽医判断。译者不对因使用本译文产生的临床后果承担责任。")
    else:
        body("本译文供参考使用，如与原文有歧义，以原文为准。")

    h2("五、文件清单")
    for name in [
        f"{safe(title)}_中文版.docx —— 译文正文",
        f"{safe(title)}_翻译说明.docx —— 本文件",
        f"{safe(title)}_术语表.xlsx —— 术语对照与索引",
        f"{safe(title)}_图表与人工核对清单.md —— 图片编号、图题与待办",
        f"{safe(title)}_核查报告.json —— 机器核查明细",
        f"{safe(title)}_交付验收单.md —— 逐条验收记录",
    ]:
        doc.add_paragraph(name, style="List Bullet")

    out = book.delivery / f"{safe(title)}_翻译说明.docx"
    doc.save(str(out))
    return out


def write_figure_md(book: Book, title: str, registry: dict) -> Path:
    """图表清单：以 PDF 原生图单元（figure.json）为唯一口径。"""
    fj = book.figures / "figure.json"
    units = read_json(fj)["figures"] if fj.exists() else []
    st2 = read_json(fj).get("stats", {}) if fj.exists() else {}
    by_no = {}
    for f in registry.get("figures", []):
        if f.get("figure_no") and f.get("mr_id"):
            by_no.setdefault(str(f["figure_no"]), f)

    lines = [f"# 《{title}》图表清单（PDF 原生）", "", f"生成时间：{now()}", ""]
    lines += [
        "## 统计", "",
        f"- 图单元：{st2.get('figures', len(units))} 个",
        f"- 面板原图：{st2.get('panels', 0)} 张（内嵌原样 {st2.get('embedded', 0)}，"
        f"换容器 {st2.get('recompressed', 0)}，渲染回退 {st2.get('rendered', 0)}）",
        f"- 同页/邻页未找到图的图号：{st2.get('missing_image', 0)} 个",
        "", "## 图单元一览", "",
        "| 图单元 | 图号 | 页 | 面板 | 版面 | 英文题注 | 中文题注 | MR |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for u in units:
        cap_en = (u.get("caption") or {}).get("text") or "—"
        reg = by_no.get(str(u.get("figure_no")))
        cap_zh = (reg or {}).get("caption_zh") or "—"
        mr = (reg or {}).get("mr_id") or "—"
        if len(cap_en) > 48:
            cap_en = cap_en[:48] + "…"
        if len(cap_zh) > 48:
            cap_zh = cap_zh[:48] + "…"
        panels = len(u.get("panels") or [])
        lines.append(
            f"| {u['fig_id']} | {u.get('figure_no') or '—'} | {u.get('page')} | {panels} | "
            f"{u.get('layout') or '—'} | {cap_en} | {cap_zh} | {mr} |"
        )

    miss = [u["figure_no"] for u in units if not u.get("panels")]
    if miss:
        lines += ["", "## 未找到图的自测清单（需人工核对原 PDF）", "",
                  "下列图号有题注但同页/邻页未定位到图块，可能原因：图在页边距外、为矢量绘制、或题注与图分处相邻页：", ""]
        lines += [f"- 图 {m}" for m in miss]

    lines += ["", "## 待人工确认（MR）", ""]
    for m in registry.get("manual_review", []):
        lines.append(f"- **{m['mr_id']}**（{m['img_id']}，{m['state']}）：{m['question']}")

    out = book.delivery / f"{safe(title)}_图表与人工核对清单.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def write_checks(book: Book, title: str, report: dict) -> tuple[Path, Path]:
    jp = book.delivery / f"{safe(title)}_核查报告.json"
    jp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 《{title}》核查报告", "", f"生成时间：{report['generated_at']}", "",
             f"结论：**{'通过' if report['pass'] else '未通过'}**　"
             f"（fail {report['summary']['fail']} / blocked {report['summary']['blocked']} / warn {report['summary']['warn']}）", "",
             "| 项 | 标题 | 结果 | 说明 |", "|---|---|---|---|"]
    for c in report["checks"]:
        mark = "✅" if c["ok"] else ("⚠️" if c["level"] == "warn" else "❌")
        lines.append(f"| {c['id']} | {c['title']} | {mark} | {str(c['detail'])[:160]} |")
    lines += ["", "## 阈值", "", "```json", json.dumps(report["thresholds"], ensure_ascii=False, indent=2), "```", ""]
    mp = book.delivery / f"{safe(title)}_核查报告.md"
    mp.write_text("\n".join(lines), encoding="utf-8")
    return jp, mp


def write_acceptance(book: Book, title: str, report: dict, registry: dict) -> Path:
    open_mr = [m for m in registry.get("manual_review", []) if m["state"] == "open"]
    ac = [
        ("A1 源文件与分块可追溯（指纹 + manifest）", (book.fingerprint.exists() and book.manifest.exists())),
        ("A2 每块译文 1:1 齐全且非空", not any(c["id"] == "chunk_coverage" and not c["ok"] for c in report["checks"])),
        ("A3 数字/剂量/单位与原文一致", not any(c["id"] in ("number_mismatch", "unit_mismatch") and not c["ok"] for c in report["checks"])),
        ("A4 术语合规率达到阈值", not any(c["id"] == "glossary_compliance" and not c["ok"] for c in report["checks"])),
        ("A5 图文映射完整（每图有编号/题注/引用）", not any(c["id"] in ("image_present", "text_ref_resolvable") and not c["ok"] for c in report["checks"])),
        ("A6 人工介入项清零或有书面豁免", not open_mr),
        ("A7 DOCX 构建成功且样式齐全", not any(c["id"].startswith("docx_") and not c["ok"] and c["level"] == "fail" for c in report["checks"])),
        ("A8 六件套齐全", True),
    ]
    lines = [f"# 《{title}》交付验收单", "", f"日期：{now()[:10]}", "", "| 项 | 验收项 | 结果 | 证据 |", "|---|---|---|---|"]
    for name, ok in ac:
        lines.append(f"| {name.split()[0]} | {name.split(' ', 1)[1]} | {'✅ 通过' if ok else '❌ 未通过'} | 见核查报告 |")
    lines += ["", f"总评：**{'通过' if all(o for _, o in ac) else '未通过'}**", "",
              "签字：__________　　日期：__________", ""]
    out = book.delivery / f"{safe(title)}_交付验收单.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成交付六件套")
    ap.add_argument("--root", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--author", default="")
    ap.add_argument("--disclaimer-medical", action="store_true")
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 manifest.json：先跑 ingest.py")
    if not (book.build / "book.docx").exists():
        fail(EXIT_USAGE, "找不到 60-build/book.docx：先跑 build_docx.py")

    spec = load_spec()
    manifest = read_json(book.manifest)
    registry = read_json(book.registry) if book.registry.exists() else {"figures": [], "manual_review": [], "stats": {}}
    glossary = read_json(book.glossary_json) if book.glossary_json.exists() else {"terms": []}

    checks = cs.check_all(book, spec) + cs.check_docx(book, spec)
    fails = [c for c in checks if not c["ok"] and c["level"] == "fail"]
    blocked = [c for c in checks if not c["ok"] and c["level"] == "blocked"]
    report = {
        "generated_at": now(),
        "thresholds": spec["check"],
        "checks": checks,
        "summary": {
            "total": len(checks),
            "fail": len(fails),
            "blocked": len(blocked),
            "warn": len([c for c in checks if not c["ok"] and c["level"] == "warn"]),
        },
        "pass": not fails and not blocked,
    }

    book.delivery.mkdir(parents=True, exist_ok=True)
    safe_title = safe(args.title)

    # 1 主文档
    main_doc = book.delivery / f"{safe_title}_中文版.docx"
    try:
        shutil.copy2(book.build / "book.docx", main_doc)
    except PermissionError:
        fail(5, f"交付文档正被占用（多半是在 Word 里开着）：{main_doc.name}\n"
                "请先关闭 Word 中打开的该文件，再重跑 package.py。")

    # 2 说明文档
    note = write_docx_note(book, args.title, manifest, registry, glossary, checks, args)
    # 3 术语表
    term_dst = book.delivery / f"{safe_title}_术语表.xlsx"
    if (book.glossary / "term-sheet.xlsx").exists():
        shutil.copy2(book.glossary / "term-sheet.xlsx", term_dst)
    else:
        info("[warn] 缺 20-glossary/term-sheet.xlsx：先跑 glossary.py index")
    # 4 图表清单
    fig_md = write_figure_md(book, args.title, registry)
    # 5 核查报告
    jp, mp = write_checks(book, args.title, report)
    # 6 验收单
    acc = write_acceptance(book, args.title, report, registry)

    files = [main_doc, note, term_dst, fig_md, jp, mp, acc]
    missing = [f for f in files if not f.exists()]
    info("交付物：")
    for f in files:
        info(f"  {'OK ' if f.exists() else '缺失'} {f.name}  {f.stat().st_size if f.exists() else ''}")
    if missing:
        fail(EXIT_CHECK, f"六件套缺件：{[m.name for m in missing]}")

    if blocked:
        info(f"交付被阻塞：{len(blocked)} 项待人工 —— {[c['id'] for c in blocked]}")
        return EXIT_HUMAN
    if fails:
        info(f"交付未通过核查：{len(fails)} 项 fail —— {[c['id'] for c in fails]}")
        return EXIT_CHECK
    info("交付通过：六件套齐全，核查全绿。")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
