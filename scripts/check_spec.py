"""S6-R1：机器硬核查（12 项 + 可选 DOCX 产物核查）。

用法：
  python scripts/check_spec.py --root <root>            # R1：md 层 12 项
  python scripts/check_spec.py --root <root> --docx     # 额外做 R4 产物核查
退出码：0 全过；4 有 fail 项；5 有 blocked（如 MR 未清零）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_CHECK,
    EXIT_HUMAN,
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    footnotes_in,
    headings_in,
    images_in,
    info,
    load_spec,
    mr_markers_in,
    numbers_in,
    read_json,
    select_terms,
    sha256_text,
    strip_citations,
    strip_non_content,
    text_stats,
    units_in,
    write_json,
)


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def num_norm(s: str) -> str:
    return s.replace(",", "").rstrip(".")


CN_SCALE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(万|亿)")


def cn_expand(text: str) -> str:
    """把中文数量写法折回阿拉伯数字：20 万 → 200000，1.5 亿 → 150000000。"""

    def repl(m):
        v = float(m.group(1)) * (10000 if m.group(2) == "万" else 100000000)
        return str(int(v)) if v == int(v) else str(v)

    return CN_SCALE_RE.sub(repl, text)


def pipe_tables(text: str) -> list[list[str]]:
    tables, cur = [], []
    for line in text.split("\n"):
        if line.strip().startswith("|"):
            cur.append(line)
        elif cur:
            tables.append(cur)
            cur = []
    if cur:
        tables.append(cur)
    return tables



CN_UNIT_MAP = {
    "毫米": "mm", "毫克": "mg", "千克": "kg", "毫升": "mL", "厘米": "cm",
    "微克": "µg", "分钟": "min", "秒": "s", "小时": "h", "赫兹": "Hz",
}


def cn_units_expand(text: str) -> str:
    """中文单位词折算回符号，避免「平方毫米」被判成丢了 mm。"""
    for cn, en in CN_UNIT_MAP.items():
        text = text.replace(cn, f" {en} ")
    return text



REF_HEAD_RE = re.compile(r"^\s*#*\s*(?:REFERENCES|References|参考文献|ACKNOWLEDG\w*|致谢)\s*$", re.M)


def truncate_references(text: str) -> str:
    """切掉块内从「REFERENCES」标题往后的内容：文献条目按惯例保留英文，不该计入残留英文。"""
    m = REF_HEAD_RE.search(text)
    return text[: m.start()] if m else text


def check_all(book: Book, spec: dict) -> list[dict]:
    cfg = spec["check"]
    manifest = read_json(book.manifest)
    checks: list[dict] = []

    def add(cid, title, ok, level, detail):
        checks.append({"id": cid, "title": title, "ok": bool(ok), "level": level if not ok else "ok", "detail": detail})

    # 0 源完整性：分块拼回必须等于 full.md（chunk 文件写入时各加了一个换行，读回后精确剥离）
    md = book.full_md.read_text(encoding="utf-8")
    parts = []
    for c in manifest["chunks"]:
        p = book.chunk_path(c["id"])
        if not p.exists():
            parts = None
            break
        t = p.read_text(encoding="utf-8")
        parts.append(t[:-1] if t.endswith("\n") else t)
    if parts is None:
        add("source_integrity", "分块拼回 == full.md", False, "fail", "有 chunk 文件缺失")
    else:
        joined = "\n".join(parts)
        join_ok = sha256_text(joined.rstrip("\n")) == sha256_text(md.rstrip("\n"))
        add("source_integrity", "分块拼回 == full.md", join_ok, "fail",
            "分块与源文不一致（有人改过 chunk 或分块器有 bug）" if not join_ok
            else f"一致（{len(joined)} 字符）")

    # 1 块覆盖与 1:1
    missing, empty, outs = [], [], {}
    for ch in manifest["chunks"]:
        cid = ch["id"]
        p = book.out_path(cid)
        if not p.exists():
            missing.append(cid)
            continue
        t = p.read_text(encoding="utf-8")
        if not t.strip():
            empty.append(cid)
            continue
        outs[cid] = t
    add("chunk_coverage", "每块都有非空译文（1:1）", not missing and not empty, "fail",
        f"缺译文 {len(missing)} 块 {missing[:6]}；空译文 {len(empty)} 块 {empty[:6]}")

    if not outs:
        add("translation_present", "存在译文可用于后续检查", False, "fail", "40-translation 下没有可检查的译文")
        return checks

    # 2 脚注标记守恒
    fn_bad = []
    for cid, out in outs.items():
        src = book.chunk_path(cid).read_text(encoding="utf-8")
        miss = set(footnotes_in(src)) - set(footnotes_in(out))
        if miss:
            fn_bad.append(f"{cid} 缺 {sorted(miss)}")
    add("footnote_markers", "脚注标记守恒", not fn_bad, "fail", "; ".join(fn_bad[:5]) or "全部保留")

    # 3 数字与单位一致（blocking）
    num_bad, unit_bad = [], []
    ref_sections = ("reference", "参考文献", "acknowledg", "致谢")
    for cid, out in outs.items():
        heading = " ".join(manifest["chunks"][int(cid[5:]) - 1].get("heading_path") or []).lower()
        if any(k in heading for k in ref_sections):
            continue  # 参考文献区保留英文，不参与数字比对
        src = strip_non_content(book.chunk_path(cid).read_text(encoding="utf-8"))
        out_expanded = cn_expand(cn_units_expand(strip_non_content(out)))
        sc = Counter(num_norm(n) for n in numbers_in(src))
        oc = Counter(num_norm(n) for n in numbers_in(out_expanded))
        lost = {k: sc[k] - oc.get(k, 0) for k in sc if oc.get(k, 0) < sc[k]}
        if lost:
            num_bad.append(f"{cid}: 丢失/改动 {dict(list(lost.items())[:4])}")
        su, ou = Counter(units_in(src)), Counter(units_in(out_expanded))
        ulost = {k: su[k] - ou.get(k, 0) for k in su if ou.get(k, 0) < su[k]}
        if ulost:
            unit_bad.append(f"{cid}: 单位丢失 {dict(list(ulost.items())[:4])}")
    add("number_mismatch", "数字/剂量一致", not num_bad, "fail", "; ".join(num_bad[:5]) or "一致")
    add("unit_mismatch", "单位一致", not unit_bad, "fail", "; ".join(unit_bad[:5]) or "一致")

    # 4 术语合规率（按词频加权；参考文献区保留英文，不计入分母）
    g = read_json(book.glossary_json) if book.glossary_json.exists() else {"terms": [], "revision": 0}
    expected_freq = compliant_freq = 0
    violations = []
    ref_sections = ("reference", "参考文献", "acknowledg", "致谢")
    for cid, out in outs.items():
        heading = " ".join(manifest["chunks"][int(cid[5:]) - 1].get("heading_path") or []).lower()
        if any(k in heading for k in ref_sections):
            continue
        src = book.chunk_path(cid).read_text(encoding="utf-8")
        for t in select_terms(g, src):
            if t["status"] not in ("approved", "locked") or not t.get("target"):
                continue
            src_low = src.lower()
            surfaces = [t["source"]] + list(t.get("aliases") or [])
            n = sum(src_low.count(s.lower()) for s in surfaces if s)
            if n == 0:
                continue
            expected_freq += n
            # 合规 = 出现主译名，或术语表登记的自然变体（如 evidence→证据/循证）
            accepted = [t["target"]] + list(t.get("variants") or [])
            if any(x and x in out for x in accepted):
                compliant_freq += n
            else:
                variants = "/".join(x for x in accepted if x)
                violations.append(f"{cid}:{t['source']}→{variants}")
    ratio = (compliant_freq / expected_freq) if expected_freq else 1.0
    add("glossary_compliance", f"术语合规率 ≥ {cfg['glossary_compliance_min']:.0%}",
        ratio >= cfg["glossary_compliance_min"], "fail",
        f"实际 {ratio:.1%}（{compliant_freq}/{expected_freq}）；样例 {violations[:5]}")

    # 5 残留英文率
    excl = set(cfg.get("exclude_sections_from_english_check") or [])
    all_out, checked = [], 0
    worst = (0.0, "")
    for cid, out in outs.items():
        src = book.chunk_path(cid).read_text(encoding="utf-8")
        path = " ".join(manifest["chunks"][int(cid[5:]) - 1].get("heading_path") or [])
        if any(e.lower() in path.lower() for e in excl) or any(e in out[:200] for e in excl):
            continue
        st = text_stats(strip_citations(truncate_references(out)))
        checked += 1
        all_out.append(out)
        if st["ratio"] > worst[0]:
            worst = (st["ratio"], cid)
    total_stats = text_stats(strip_citations(truncate_references("\n".join(all_out)))) if all_out else {"ratio": 0.0, "english_words": 0, "cjk_chars": 0}
    add("residual_english", f"残留英文率 ≤ {cfg['residual_english_max']:.1%}",
        total_stats["ratio"] <= cfg["residual_english_max"], "warn",
        f"整体 {total_stats['ratio']:.2%}（{total_stats['english_words']} 词 / {total_stats['cjk_chars']} 汉字）；最差 {worst[1]} {worst[0]:.2%}；检查 {checked} 块")

    # 6 图文映射（PDF 原生口径）：占位符 ↔ 图单元 1:1、面板齐全、顺序不乱
    fig_json = book.figures / "figure.json"
    if not fig_json.exists():
        # 未做 PDF 原生图文分离时，图文四查没有判定依据：显式跳过并给出提示，而不是判失败
        add("figure_stage", "已执行 PDF 原生图文分离（S1.5）", False, "warn",
            "缺 30-figures/figure.json：本工作区未跑 pdf_figures.py，图文归属无法核查")
        units = []
        fig_ready = False
    else:
        units = read_json(fig_json)["figures"]
        fig_ready = True
    if fig_ready:
        by_no = {str(u["figure_no"]): u for u in units}

        ph_seq = []          # 正文里占位符出现的顺序
        unknown_ph = []
        leftover = []
        for cid in sorted(outs):
            for line in outs[cid].split("\n"):
                for m in re.finditer(r"\[\[FIG:(\d{1,3})\]\]", line):
                    no = m.group(1)
                    ph_seq.append(no)
                    if no not in by_no:
                        unknown_ph.append(f"{cid}:FIG{no}")
                if "![](images/" in line:
                    leftover.append(cid)

        add("figure_placeholders", "正文占位符都能对上 PDF 图单元", not unknown_ph, "fail",
            f"对不上 {unknown_ph[:6]}" if unknown_ph else f"{len(ph_seq)} 处占位符全部命中 {len(units)} 个图单元")
        add("figure_leftover", "没有残留的旧图片引用", not leftover, "fail",
            f"仍在用 MinerU 图的块 {leftover[:6]}" if leftover else "0 处残留")

        missing_panels = []
        for u in units:
            know = str(u.get("figure_no"))
            if know not in ph_seq:
                continue
            for pf in u.get("panels") or []:
                fp = book.root / pf["file"]
                if not fp.exists() or fp.stat().st_size == 0:
                    missing_panels.append(f"{u['fig_id']}/{pf['file'].split('/')[-1]}")
        add("figure_panels", "用到的图单元原图文件齐全", not missing_panels, "fail",
            f"缺 {missing_panels[:6]}" if missing_panels else "全部就绪")

        pages = [by_no[n]["page"] for n in ph_seq if n in by_no]
        inversions = [k for k in range(1, len(pages)) if pages[k] < pages[k - 1]]
        add("figure_order", "图单元顺序与 PDF 页序一致", not inversions, "warn",
            f"{len(inversions)} 处逆序（首个在占位符 #{inversions[0] + 1}）" if inversions
            else f"{len(pages)} 个图单元顺序正常（P{pages[0] if pages else '-'}–P{pages[-1] if pages else '-'}）")

        numbers = sorted({int(n) for n in by_no if n.isdigit()})
        refs = set()
        for out in outs.values():
            for m in re.finditer(r"图\s*(\d{1,3})", out):
                refs.add(int(m.group(1)))
        unresolved = sorted(r for r in refs if r not in numbers)
        add("text_ref_resolvable", "正文「图 N」引用均可在图单元表解析", not unresolved, "warn",
            f"无法解析：{unresolved[:10]}" if unresolved else f"{len(refs)} 处引用全部命中")

    reg = read_json(book.registry) if book.registry.exists() else {"figures": [], "manual_review": []}

    # 7 MR 三处一致
    text_mrs = set()
    for out in outs.values():
        for mark in mr_markers_in(out):
            m = re.search(r"MR-(\d{4})", mark)
            if m:
                text_mrs.add(f"MR-{m.group(1)}")
    reg_mrs = {f["mr_id"] for f in reg["figures"] if f.get("mr_id")}
    queue_file = book.figures / "manual-review-queue.md"
    queue_mrs = set(re.findall(r"MR-\d{4}", queue_file.read_text(encoding="utf-8"))) if queue_file.exists() else set()
    consistent = text_mrs == reg_mrs == queue_mrs
    add("mr_consistency", "MR 标记三处一致（正文/注册表/清单）", consistent, "fail",
        "不一致：" + json.dumps({"仅正文": sorted(text_mrs - reg_mrs)[:5], "仅注册表": sorted(reg_mrs - text_mrs)[:5],
                                 "仅清单": sorted(queue_mrs - reg_mrs)[:5]}, ensure_ascii=False))

    open_mr = [m for m in reg.get("manual_review", []) if m["state"] == "open"]
    add("mr_open", "人工介入项已清零", not open_mr, "blocked",
        f"仍有 {len(open_mr)} 项 open：{[m['mr_id'] for m in open_mr][:8]}" if open_mr else "无未决项")

    # 8 标题层级
    seq = []
    for cid in sorted(outs):
        for _, lvl, _t in headings_in(outs[cid]):
            seq.append(lvl)
    jumps = [(i, a, b) for i, (a, b) in enumerate(zip(seq, seq[1:])) if b - a > cfg["max_heading_jump"]] if seq else []
    add("heading_levels", "标题层级不跳级", not jumps, "warn",
        f"跳级 {jumps[:5]}" if jumps else f"{len(seq)} 个标题层级正常")

    # 9 表格完整性
    bad_tables = []
    for cid, out in outs.items():
        for ti, tbl in enumerate(pipe_tables(out), start=1):
            widths = {len(r.strip().strip("|").split("|")) for r in tbl if r.strip().strip("|")}
            if len(widths) > 1:
                bad_tables.append(f"{cid}#{ti} 列数不一致 {sorted(widths)}")
        if out.lower().count("<table") != out.lower().count("</table>"):
            bad_tables.append(f"{cid} HTML 表格标签不配对")
    add("table_integrity", "表格行列完整", not bad_tables, "fail", "; ".join(bad_tables[:5]) or "全部完整")

    return checks


def check_docx(book: Book, spec: dict) -> list[dict]:
    from docx import Document

    min_paras = int(spec["check"].get("docx_min_paragraphs", 5))
    checks = []
    docx_path = book.build / "book.docx"
    if not docx_path.exists():
        return [{"id": "docx_exists", "title": "DOCX 已生成", "ok": False, "level": "fail", "detail": "60-build/book.docx 不存在"}]

    doc = Document(str(docx_path))
    paragraphs = [p for p in doc.paragraphs if p.text.strip()]
    styles = Counter(p.style.name for p in doc.paragraphs)
    images = len(doc.inline_shapes)
    has_toc = any("TOC" in (p._p.xml or "") for p in doc.paragraphs) or any(
        "TOC" in fld for fld in re.findall(r'<w:instrText[^>]*>(.*?)</w:instrText>', doc.element.xml, re.S)
    )
    checks.append({"id": "docx_exists", "title": "DOCX 已生成", "ok": True, "level": "ok", "detail": f"{docx_path.stat().st_size / 1024:.0f} KB"})
    checks.append({"id": "docx_paragraphs", "title": f"正文段落 ≥{min_paras}", "ok": len(paragraphs) >= min_paras,
                   "level": "fail" if len(paragraphs) < min_paras else "ok", "detail": f"{len(paragraphs)} 个非空段落"})
    checks.append({"id": "docx_headings", "title": "标题样式存在", "ok": styles.get("Heading 1", 0) > 0 or styles.get("标题 1", 0) > 0,
                   "level": "fail" if not (styles.get("Heading 1", 0) or styles.get("标题 1", 0)) else "ok",
                   "detail": dict(styles)})
    checks.append({"id": "docx_images", "title": "图片已嵌入", "ok": images > 0, "level": "warn", "detail": f"{images} 张"})
    checks.append({"id": "docx_toc", "title": "目录域存在", "ok": has_toc, "level": "warn", "detail": "有 TOC 域" if has_toc else "未找到 TOC 域"})
    return checks


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="R1/R4 机器核查")
    ap.add_argument("--root", required=True)
    ap.add_argument("--docx", action="store_true")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 manifest.json：先跑 ingest.py")
    spec = load_spec()
    checks = check_all(book, spec)
    if args.docx:
        checks += check_docx(book, spec)

    fails = [c for c in checks if not c["ok"] and c["level"] == "fail"]
    blocked = [c for c in checks if not c["ok"] and c["level"] == "blocked"]
    warns = [c for c in checks if not c["ok"] and c["level"] == "warn"]

    report = {
        "generated_at": now(),
        "thresholds": spec["check"],
        "checks": checks,
        "summary": {"total": len(checks), "fail": len(fails), "blocked": len(blocked), "warn": len(warns)},
        "pass": not fails and not blocked,
    }
    out = Path(args.json_out) if args.json_out else book.review / "r1-machine.json"
    write_json(out, report)

    for c in checks:
        mark = "OK  " if c["ok"] else ("WARN" if c["level"] == "warn" else "FAIL")
        info(f"[{mark}] {c['id']:<20} {c['title']} — {c['detail']}")
    info(f"结果：{len(checks)} 项，fail {len(fails)}，blocked {len(blocked)}，warn {len(warns)} → {out}")

    if blocked:
        return EXIT_HUMAN
    if fails:
        return EXIT_CHECK
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
