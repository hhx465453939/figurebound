"""S7：把译文块构建为 DOCX（样式全部来自 assets/docx-spec.yaml）。

用法：
  python scripts/build_docx.py --root <root> [--out 60-build/book.docx]

处理：标题层级、正文、项目符号、图片与图题、HTML/管道表格、脚注段、MR 标记（高亮 + 批注）、
     目录域、页眉页脚、分章分页。
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    info,
    load_spec,
    read_json,
)

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


MR_RE = re.compile(r"⟦MR-(\d{4})(?::([^⟧]*))?⟧")
PH_RE = re.compile(r"\[\[FIG:(\d{1,3})\]\]")
CAP_ZH_RE = re.compile(r"^\s*图\s*(\d{1,3})\s*[.、．:：\s]")
CAPTION_RE = re.compile(r"^\s*(?:\*\*)?(?:FIG|Fig\.?|FIGURE|Figure|TABLE|Table)\s*(\d+)\s*[.:]?\s*(.*)$")
HEAD_RE = re.compile(r"^(#{1,6})\s+(.*)$")
BULLET_RE = re.compile(r"^\s*(?:[•·]|[-*])\s+(.*)$")
FOOTNOTE_DEF_RE = re.compile(r"^\[\^(\d+)\]:\s*(.*)$")


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- 样式
def safe_font(name: str, allowed: list[str], fallback: str, kind: str) -> str:
    """字体白名单校验：不在白名单里的字体一律回退，避免不同机器上排版崩坏。"""
    if name in allowed:
        return name
    info(f"  [warn] {kind} 字体「{name}」不在白名单 {allowed} 内，已回退为「{fallback}」")
    return fallback


def setup_styles(doc, spec: dict):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Pt

    fonts = spec.get("fonts", {})
    allowed_cn = fonts.get("allowed_cn", ["宋体", "微软雅黑"])
    allowed_en = fonts.get("allowed_en", ["Times New Roman", "Arial"])
    body = spec["body"]
    body_cn = safe_font(body["font_cn"], allowed_cn, fonts.get("fallback_cn", "宋体"), "正文中文")
    body_en = safe_font(body["font_en"], allowed_en, fonts.get("fallback_en", "Times New Roman"), "正文英文")
    normal = doc.styles["Normal"]
    normal.font.name = body_en
    normal.font.size = Pt(body["size_pt"])
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), body_cn)
    pf = normal.paragraph_format
    pf.line_spacing = body["line_spacing"]
    pf.first_line_indent = Pt(body["size_pt"] * body.get("first_line_indent_chars", 2))
    pf.space_before = Pt(body.get("space_before_pt", 0))
    pf.space_after = Pt(body.get("space_after_pt", 0))

    for h_lvl in (1, 2, 3, 4):
        key = f"h{h_lvl}"
        if key not in spec["headings"]:
            continue
        cfg = spec["headings"][key]
        st = doc.styles[f"Heading {h_lvl}"]
        head_cn = safe_font(cfg["font"], allowed_cn, fonts.get("fallback_cn", "宋体"), f"标题{h_lvl}")
        st.font.name = head_cn
        st.font.size = Pt(cfg["size_pt"])
        st.font.bold = True
        st.font.color.rgb = None
        st.element.rPr.rFonts.set(qn("w:eastAsia"), head_cn)
        st.paragraph_format.space_before = Pt(cfg.get("space_before_pt", 6))
        st.paragraph_format.space_after = Pt(cfg.get("space_after_pt", 4))
        st.paragraph_format.first_line_indent = Pt(0)
        if cfg.get("page_break_before"):
            st.paragraph_format.page_break_before = True
    return normal


def setup_page(doc, spec: dict):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    for section in doc.sections:
        section.page_width = Cm(21.0)
        section.page_height = Cm(29.7)
        m = spec["page"]["margin_cm"]
        section.top_margin = Cm(m["top"])
        section.bottom_margin = Cm(m["bottom"])
        section.left_margin = Cm(m["left"])
        section.right_margin = Cm(m["right"])


def add_field(paragraph, instr: str, placeholder: str = ""):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = paragraph.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = instr
    fld_sep = OxmlElement("w:fldChar")
    fld_sep.set(qn("w:fldCharType"), "separate")
    txt = OxmlElement("w:t")
    txt.text = placeholder
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr_el)
    run._r.append(fld_sep)
    run._r.append(txt)
    run._r.append(fld_end)
    return run


def setup_header_footer(doc, spec: dict, title: str):
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    hf = spec["header_footer"]
    for section in doc.sections:
        hp = section.header.paragraphs[0]
        hp.text = hf["header_text"].format(title=title)
        hp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fp = section.footer.paragraphs[0]
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fp.text = ""
        run = fp.add_run("第 ")
        add_field(fp, "PAGE", "1")
        fp.add_run(" 页 / 共 ")
        add_field(fp, "NUMPAGES", "1")
        fp.add_run(" 页")


# ---------------------------------------------------------------- 段落级渲染
def _apply_inline(paragraph, text: str, registry_by_mr: dict, doc, spec: dict):
    """把 **粗体** 与 ⟦MR⟧ 标记渲染成 run；标记加黄色高亮 + 批注。"""
    from docx.enum.text import WD_COLOR_INDEX

    cursor = 0
    pattern = re.compile(r"(\*\*[^*]+\*\*)|(⟦MR-\d{4}(?::[^⟧]*)?⟧)")
    for m in pattern.finditer(text):
        if m.start() > cursor:
            paragraph.add_run(text[cursor : m.start()])
        token = m.group(0)
        if token.startswith("**"):
            r = paragraph.add_run(token.strip("*"))
            r.bold = True
        else:
            mid = re.search(r"MR-(\d{4})", token).group(0)
            r = paragraph.add_run(token)
            r.font.highlight_color = WD_COLOR_INDEX.YELLOW
            q = registry_by_mr.get(mid, {}).get("question", "图内英文待人工确认")
            try:
                doc.add_comment(runs=[r], text=f"{mid}：{q}", author="译审", initials="TR")
            except Exception:
                pass  # 批注失败不影响正文；高亮仍在
        cursor = m.end()
    if cursor < len(text):
        paragraph.add_run(text[cursor:])


def add_body_paragraph(doc, text: str, registry_by_mr: dict, spec: dict, indent: bool = True):
    from docx.shared import Pt

    p = doc.add_paragraph()
    if not indent:
        p.paragraph_format.first_line_indent = Pt(0)
    _apply_inline(p, CTRL_RE.sub("", text), registry_by_mr, doc, spec)
    return p


def add_bullet(doc, text: str, registry_by_mr: dict, spec: dict):
    from docx.shared import Pt

    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.first_line_indent = Pt(0)
    _apply_inline(p, CTRL_RE.sub("", text), registry_by_mr, doc, spec)
    return p


def _no_borders(table):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tblPr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), "none")
        el.set(qn("w:sz"), "0")
        el.set(qn("w:space"), "0")
        borders.append(el)
    tblPr.append(borders)


def add_figure_unit(doc, unit: dict, book: Book, spec: dict) -> int:
    """渲染一个图单元：面板原图（不裁剪）+ 保持相对宽度；多面板并排。返回放入的图数。"""
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    panels = unit.get("panels") or []
    if not panels:
        return 0
    max_w = float(spec["figure"]["max_width_cm"])
    paths = [book.root / p["file"] for p in panels]
    if any(not p.exists() for p in paths):
        info(f"  [warn] 图单元 {unit['fig_id']} 缺原图文件，跳过")
        return 0

    if len(panels) == 1:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Cm(0)
        p.add_run().add_picture(str(paths[0]), width=Cm(max_w))
        return 1

    # 多面板：无边框表格，按 PDF 里各面板的宽度比例分配版面
    widths = [float(p["bbox"][2]) - float(p["bbox"][0]) for p in panels]
    total = sum(widths) or 1.0
    table = doc.add_table(rows=1, cols=len(panels))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    _no_borders(table)
    for idx, (pf, wpt) in enumerate(zip(panels, widths)):
        cell = table.cell(0, idx)
        para = cell.paragraphs[0]
        para.alignment = WD_ALIGN_PARAGRAPH.CENTER
        para.paragraph_format.first_line_indent = Cm(0)
        para.add_run().add_picture(str(paths[idx]), width=Cm(max_w * wpt / total))
    return len(panels)


def add_image(doc, path: Path, spec: dict):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Cm

    max_w = Cm(spec["figure"]["max_width_cm"])
    try:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.first_line_indent = Cm(0)
        p.add_run().add_picture(str(path), width=max_w)
        return True
    except Exception as exc:
        info(f"  [warn] 图片嵌入失败 {path.name}: {exc}")
        return False


def add_caption(doc, text: str, spec: dict):
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.space_before = Pt(3)
    p.paragraph_format.space_after = Pt(9)
    r = p.add_run(text)
    r.font.size = Pt(spec["figure"]["caption_size_pt"])
    return p


def add_pipe_table(doc, lines: list[str], spec: dict, caption: str | None):
    rows = []
    for line in lines:
        if re.fullmatch(r"\|[\s:\-\|]+\|", line.strip()):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        rows.append(cells)
    if not rows:
        return
    if caption:
        add_caption(doc, caption, spec)
    ncol = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=ncol)
    table.style = "Table Grid"
    for ri, row in enumerate(rows):
        cells = table.add_row().cells
        for ci in range(ncol):
            txt = row[ci] if ci < len(row) else ""
            cells[ci].text = txt
            for p in cells[ci].paragraphs:
                for r in p.runs:
                    r.font.size = __import__("docx").shared.Pt(spec["table"]["cell_size_pt"])
                    if ri == 0 and spec["table"].get("header_bold"):
                        r.bold = True
    doc.add_paragraph()


def add_html_table(doc, html: str, spec: dict, caption: str | None):
    try:
        from lxml import html as lxml_html
    except Exception:
        add_body_paragraph(doc, "[表格：需要 lxml 解析]", {}, spec, indent=False)
        return
    try:
        root = lxml_html.fromstring(html)
        trs = root.xpath(".//tr")
        if not trs:
            return
        if caption:
            add_caption(doc, caption, spec)
        grid = []
        for tr in trs:
            cells = tr.xpath("./td|./th")
            grid.append([(" ".join(c.text_content().split()) or "（图）") for c in cells])
        ncol = max(len(r) for r in grid)
        table = doc.add_table(rows=0, cols=ncol)
        table.style = "Table Grid"
        for row in grid:
            cells = table.add_row().cells
            for ci in range(ncol):
                cells[ci].text = row[ci] if ci < len(row) else ""
        doc.add_paragraph()
    except Exception as exc:
        info(f"  [warn] HTML 表格解析失败：{exc}")


def add_footnote_paragraph(doc, num: str, text: str):
    from docx.shared import Pt

    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Pt(0)
    p.paragraph_format.left_indent = Pt(18)
    r = p.add_run(f"[{num}] {text}")
    r.font.size = Pt(9)
    return p


# ---------------------------------------------------------------- 主流程
def build(args) -> int:
    from docx import Document
    from docx.shared import Pt

    book = Book(args.root)
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 manifest.json：先跑 ingest.py")
    spec = load_spec()
    dcfg = spec["docx"]
    manifest = read_json(book.manifest)
    registry = read_json(book.registry) if book.registry.exists() else {"figures": [], "manual_review": []}
    figs_by_path = {f["path"]: f for f in registry["figures"]}
    units_by_no: dict[str, dict] = {}
    fig_json = book.figures / "figure.json"
    if fig_json.exists():
        for u in read_json(fig_json).get("figures", []):
            units_by_no.setdefault(str(u.get("figure_no")), u)
    registry_by_mr = {m["mr_id"]: m for m in registry.get("manual_review", [])}

    title = args.title or manifest.get("title") or "译文"
    doc = Document()
    setup_page(doc, dcfg)
    setup_styles(doc, dcfg)
    setup_header_footer(doc, dcfg, title)

    # 标题页
    tp = doc.add_paragraph()
    tp.alignment = 1  # center
    tp.paragraph_format.first_line_indent = Pt(0)
    tr = tp.add_run(title)
    tr.font.size = Pt(26)
    tr.bold = True
    sub = doc.add_paragraph()
    sub.alignment = 1
    sub.paragraph_format.first_line_indent = Pt(0)
    sub.add_run(f"译自：{Path(manifest.get('title') or '').name or ''}").font.size = Pt(12)
    meta = doc.add_paragraph()
    meta.alignment = 1
    meta.paragraph_format.first_line_indent = Pt(0)
    meta.add_run(f"分块 {len(manifest['chunks'])}　·　术语 {len(read_json(book.glossary_json)['terms']) if book.glossary_json.exists() else 0} 条　·　{now()[:10]}").font.size = Pt(10)

    # 目录
    doc.add_page_break()
    h = doc.add_paragraph()
    hr = h.add_run(dcfg["toc"]["title"])
    hr.bold = True
    hr.font.size = Pt(18)
    toc_p = doc.add_paragraph()
    toc_p.paragraph_format.first_line_indent = Pt(0)
    add_field(toc_p, f'TOC \\o "1-{dcfg["toc"]["levels"]}" \\h \\z \\u', "（在 Word 中按 F9 更新目录）")
    doc.add_page_break()

    # 正文
    h1_idx = 0
    fig_seq = 0
    stats = {"images": 0, "tables": 0, "paragraphs": 0, "mr": 0, "skipped_images": 0, "figure_units": 0, "missing_units": 0}
    chunks = manifest["chunks"]
    for ci, ch in enumerate(chunks):
        out = book.out_path(ch["id"])
        if not out.exists():
            continue
        lines = out.read_text(encoding="utf-8").split("\n")
        i = 0
        while i < len(lines):
            line = lines[i].rstrip()
            if not line.strip():
                i += 1
                continue

            m = HEAD_RE.match(line)
            if m:
                lvl = min(len(m.group(1)), 4)
                if lvl == 1:
                    h1_idx += 1
                    fig_seq = 0
                doc.add_heading(m.group(2).strip(), level=lvl)
                i += 1
                continue

            # 图单元占位符（PDF 原生图，绝不裁剪）
            if PH_RE.search(line):
                placed = 0
                for mm in PH_RE.finditer(line):
                    u = units_by_no.get(mm.group(1))
                    if u:
                        placed += add_figure_unit(doc, u, book, dcfg)
                        stats["figure_units"] += 1
                    else:
                        info(f"  [warn] 占位符 [[FIG:{mm.group(1)}]] 在 figure.json 里没有对应单元")
                        stats["missing_units"] += 1
                stats["images"] += placed
                rest = PH_RE.sub("", line).strip()
                if rest:
                    add_body_paragraph(doc, rest, registry_by_mr, dcfg)
                i += 1
                continue

            # 中文图题：单独成段，不与正文合并
            if CAP_ZH_RE.match(line):
                add_caption(doc, line.strip(), dcfg)
                i += 1
                continue

            # 图片
            if line.strip().startswith("!["):
                imgs = re.findall(r"!\[[^\]]*\]\(([^)\s]+)\)", line)
                for ref in imgs:
                    f = figs_by_path.get(ref)
                    if f and f["decision"] != "embed":
                        stats["skipped_images"] += 1
                        i += 1
                        continue
                    path = book.parsed / ref
                    if path.exists() and add_image(doc, path, dcfg):
                        stats["images"] += 1
                    # 紧随其后的题注
                    j = i + 1
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    if j < len(lines):
                        cm = CAPTION_RE.match(lines[j])
                        if cm and not lines[j].strip().lower().startswith("table"):
                            if f:
                                zh = f.get("caption_zh") or cm.group(2).strip()
                                no = f.get("figure_no") or f"{h1_idx}"
                            else:
                                zh, no = cm.group(2).strip(), cm.group(1)
                            mark = f"（图内标注见 ⟦{f['mr_id']}⟧）" if f and f.get("mr_id") else ""
                            add_caption(doc, f"图 {no}　{zh}{mark}", dcfg)
                            stats["mr"] += 1 if mark else 0
                            i = j + 1
                            continue
                i += 1
                continue

            # HTML 表格
            if line.strip().lower().startswith("<table"):
                buf = [line]
                while "</table>" not in buf[-1].lower() and i + 1 < len(lines):
                    i += 1
                    buf.append(lines[i])
                add_html_table(doc, "\n".join(buf), dcfg, None)
                stats["tables"] += 1
                i += 1
                continue

            # 管道表格（含题注在上）
            if line.strip().startswith("|"):
                buf = []
                while i < len(lines) and lines[i].strip().startswith("|"):
                    buf.append(lines[i])
                    i += 1
                add_pipe_table(doc, buf, dcfg, None)
                stats["tables"] += 1
                continue

            # 表题
            cm = CAPTION_RE.match(line)
            if cm and line.strip().lower().startswith("table"):
                add_caption(doc, f"表 {cm.group(1)}　{cm.group(2).strip()}", dcfg)
                i += 1
                continue

            # 图题（原图缺失的 GAP 或图题单独成行）
            if cm and line.strip().lower().startswith(("fig", "figure")):
                gap = next((f for f in registry["figures"]), None)
                no = cm.group(1)
                match = next((f for f in registry["figures"] if f.get("figure_no") == no), None)
                if match and match.get("decision") == "placeholder":
                    mark = f"⟦{match['mr_id']}⟧" if match.get("mr_id") else ""
                    add_caption(doc, f"图 {no}（原图缺失，请核对原文）{mark}", dcfg)
                else:
                    zh = (match or {}).get("caption_zh") or cm.group(2).strip()
                    add_caption(doc, f"图 {no}　{zh}", dcfg)
                i += 1
                continue

            # 脚注定义
            fm = FOOTNOTE_DEF_RE.match(line.strip())
            if fm:
                add_footnote_paragraph(doc, fm.group(1), fm.group(2))
                i += 1
                continue

            # 项目符号
            bm = BULLET_RE.match(line)
            if bm:
                add_bullet(doc, bm.group(1).strip(), registry_by_mr, dcfg)
                stats["paragraphs"] += 1
                i += 1
                continue

            # 普通段落（合并连续非空行为一段，MinerU 常把一段拆成多行）
            buf = [line.strip()]
            j = i + 1
            while j < len(lines):
                nxt = lines[j].strip()
                if (not nxt) or HEAD_RE.match(nxt) or nxt.startswith("![") or nxt.startswith("|") \
                        or nxt.lower().startswith("<table") or CAPTION_RE.match(nxt) or BULLET_RE.match(nxt) \
                        or FOOTNOTE_DEF_RE.match(nxt) or PH_RE.search(nxt) or CAP_ZH_RE.match(nxt):
                    break
                buf.append(nxt)
                j += 1
            add_body_paragraph(doc, " ".join(buf), registry_by_mr, dcfg)
            stats["paragraphs"] += 1
            i = j

    out_path = Path(args.out) if args.out else book.build / "book.docx"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    info(f"S7 构建完成：{out_path}（段落 {stats['paragraphs']}，图 {stats['images']}，表 {stats['tables']}，"
         f"跳过图 {stats['skipped_images']}）")
    write_build_log(book, out_path, stats)
    return EXIT_OK


def write_build_log(book: Book, out_path: Path, stats: dict):
    log = book.build / "build.log"
    lines = [f"[{now()}] build {out_path}", f"size={out_path.stat().st_size}"] + [f"{k}={v}" for k, v in stats.items()]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="构建 DOCX")
    ap.add_argument("--root", required=True)
    ap.add_argument("--title", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)
    return build(args)


if __name__ == "__main__":
    raise SystemExit(main())
