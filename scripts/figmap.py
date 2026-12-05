"""S3：图文映射 —— 图片分类、IMG 编号、题注绑定、图内英文三态、人工介入队列。

用法：
  python scripts/figmap.py build   --root <root> [--ocr] [--assume-none-photos]
  python scripts/figmap.py list    --root <root> [--state open]
  python scripts/figmap.py resolve --root <root> --mr MR-0007 --note "图内为英文缩写，保留原图，图题加注" [--state resolved|waived]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_HUMAN,
    EXIT_OK,
    EXIT_USAGE,
    Book,
    CAPTION_RE,
    fail,
    images_in,
    info,
    load_spec,
    read_json,
    sha256_file,
    validate_json,
    write_json,
    write_text,
)

# 图内几乎必然含英文的题注信号
LABEL_HINTS = re.compile(
    r"\(A\)|\(B\)|\(C\)|radiograph|x-?ray|diagram|flow|algorithm|chart|graph|"
    r"classification|index|score|table|scheme|map|grid|charting|form|scale|tier|stage",
    re.I,
)
IMG_ID_RE = re.compile(r"^(IMG|FRAG)-(\d{4})$")


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def image_size(path: Path) -> tuple[int, int]:
    try:
        from PIL import Image

        with Image.open(path) as im:
            return im.size
    except Exception:
        return (0, 0)


def try_ocr(path: Path) -> tuple[str, str]:
    """返回 (status, raw)。无 OCR 引擎时 status=unknown。"""
    try:
        import pytesseract  # type: ignore
        from PIL import Image

        with Image.open(path) as im:
            txt = pytesseract.image_to_string(im, lang="eng")
        txt = " ".join(txt.split())
        if txt:
            return "detected", txt
        return "none", ""
    except Exception:
        return "unknown", ""


def build(args) -> int:
    book = Book(args.root)
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 10-work/manifest.json：先跑 ingest.py")
    spec = load_spec()["check"]
    min_bytes = int(spec["min_image_bytes"])
    min_w, min_h = spec["min_image_px"]

    manifest = read_json(book.manifest)
    md_lines = book.full_md.read_text(encoding="utf-8").split("\n")

    # 行号 → 题注（含表格行内的 "FIG 161." 这类非行首题注）
    captions = []
    seen_caps = set()
    for i, line in enumerate(md_lines):
        m = CAPTION_RE.match(line)
        if m:
            captions.append(
                {
                    "line": i,
                    "no": m.group(1),
                    "text": m.group(2).strip(),
                    "is_table": line.strip().lower().startswith("table"),
                }
            )
            seen_caps.add(m.group(1))
    for i, line in enumerate(md_lines):
        for m in re.finditer(r"(?:FIG|FIGURE|Fig\.?)\s*(\d{1,3})\s*[.:]\s*([^<\n]{0,120})", line):
            no = m.group(1)
            if no in seen_caps:
                continue
            seen_caps.add(no)
            captions.append({"line": i, "no": no, "text": m.group(2).strip(), "is_table": False})

    # 行号 → 图片引用
    refs: list[tuple[int, str]] = []
    for i, line in enumerate(md_lines):
        for ref in images_in(line):
            refs.append((i, ref))

    # 每块引用到的图 + 每块是否出现 Fig N 文本引用
    chunk_figs: dict[str, list[str]] = {}
    fig_text_refs: dict[str, set[str]] = {}
    for ch in manifest["chunks"]:
        cid = ch["id"]
        chunk_figs[cid] = list(ch.get("figures") or [])
        text = book.chunk_path(cid).read_text(encoding="utf-8")
        for m in re.finditer(r"\b(?:Fig|Figure|fig)\.?\s*(\d{1,3})(?!\d)", text):
            fig_text_refs.setdefault(m.group(1), set()).add(cid)

    # HTML 表格内的图片判为 table-image
    html_table_imgs: set[str] = set()
    for m in re.finditer(r"<table\b.*?</table>", "\n".join(md_lines), re.S | re.I):
        html_table_imgs.update(images_in(m.group(0)))

    used_ids: set[str] = set()
    figures = []
    manual = []
    img_seq = 0
    frag_seq = 0
    mr_seq = 0

    for line_no, ref in refs:
        path = book.parsed / ref
        if not path.exists():
            continue
        if ref in used_ids:
            continue
        used_ids.add(ref)
        size_bytes = path.stat().st_size
        w, h = image_size(path)

        # 就近题注（前 3 行 / 后 6 行），表格题注优先给 table-image
        nearby = [
            c
            for c in captions
            if -4 <= (c["line"] - line_no) <= 12 and (not c["is_table"] or ref in html_table_imgs)
        ]
        cap = min(nearby, key=lambda c: abs(c["line"] - line_no)) if nearby else None

        if ref in html_table_imgs:
            kind = "table-image"
        elif size_bytes < min_bytes or w < min_w or h < min_h:
            kind = "fragment"
        else:
            kind = "figure"

        # 碎片但紧邻真图（≤5 行内还有大图）→ 判为该图的子图面板
        panel_of = None
        if kind == "fragment":
            for other_line, other_ref in refs:
                if other_ref == ref:
                    continue
                if abs(other_line - line_no) <= 5:
                    op = book.parsed / other_ref
                    if op.exists() and op.stat().st_size >= min_bytes:
                        panel_of = other_ref
                        break

        if panel_of:
            kind = "figure"

        if kind == "figure":
            img_seq += 1
            img_id = f"IMG-{img_seq:04d}"
        else:
            frag_seq += 1
            img_id = f"FRAG-{frag_seq:04d}"

        caption_en = cap["text"] if cap else None
        figure_no = cap["no"] if cap else None

        # 图内英文三态
        status, raw = "none", None
        if kind == "figure":
            if args.ocr:
                status, raw = try_ocr(path)
            else:
                status = "unknown"
            if status == "unknown" and args.assume_none_photos:
                if caption_en and LABEL_HINTS.search(caption_en):
                    status = "needs_human"
                else:
                    status = "none"

        mr_id = None
        review_state = "none"
        if kind == "figure" and status in ("detected", "needs_human", "unknown"):
            mr_seq += 1
            mr_id = f"MR-{mr_seq:04d}"
            review_state = "open"
            if status == "unknown":
                question = f"图内是否含英文文字？（题注：{(caption_en or '无题注')[:80]}）"
            elif status == "detected":
                question = f"图内英文如何呈现？识别结果：{(raw or '')[:120]}"
            else:
                question = f"题注特征提示图内 likely 含英文标注（如 (A)(B)、radiograph、chart），请确认呈现方式"
            manual.append(
                {
                    "mr_id": mr_id,
                    "img_id": img_id,
                    "question": question,
                    "state": "open",
                    "answer": None,
                    "by": None,
                    "at": None,
                }
            )

        figures.append(
            {
                "img_id": img_id,
                "path": ref,
                "kind": kind,
                "file_sha256": sha256_file(path),
                "bytes": size_bytes,
                "width": w,
                "height": h,
                "pdf_page": None,
                "figure_no": figure_no,
                "caption_en": caption_en,
                "caption_zh": None,
                "in_text_refs": sorted(fig_text_refs.get(figure_no, set())) if figure_no else [],
                "chunks": [c for c, fs in chunk_figs.items() if ref in fs],
                "in_figure_text": {
                    "status": status,
                    "raw": raw,
                    "note": "panel" if panel_of else None,
                },
                "mr_id": mr_id,
                "review_state": review_state,
                "decision": "embed" if kind in ("figure", "table-image") else "drop",
            }
        )

        # 每图 sidecar，便于人工核对时逐个查看
        write_json(
            book.infigtext / f"{img_id}.json",
            {
                "img_id": img_id,
                "path": ref,
                "size": [w, h],
                "bytes": size_bytes,
                "caption_en": caption_en,
                "in_figure_text": {"status": status, "raw": raw},
                "mr_id": mr_id,
            },
        )

    # 题注存在但没解析出图片 → 登记为 GAP，转人工补图（不许静默丢号）
    covered = {str(f.get("figure_no")) for f in figures if f.get("figure_no")}
    gap_seq = 0
    all_chunks = {ch["id"]: book.chunk_path(ch["id"]).read_text(encoding="utf-8") for ch in manifest["chunks"]}
    for cap in captions:
        if cap["is_table"] or cap["no"] in covered:
            continue
        gap_seq += 1
        img_id = f"GAP-{gap_seq:04d}"
        mr_seq += 1
        mr_id = f"MR-{mr_seq:04d}"
        owner_chunks = [
            cid for cid, text in all_chunks.items()
            if re.search(rf"(?i)\b(?:FIG|Figure)\s*{cap['no']}\b", text)
        ]
        figures.append(
            {
                "img_id": img_id,
                "path": "",
                "kind": "figure",
                "bytes": 0,
                "width": 0,
                "height": 0,
                "figure_no": cap["no"],
                "caption_en": cap["text"],
                "caption_zh": None,
                "in_text_refs": sorted(set(owner_chunks) | fig_text_refs.get(cap["no"], set())),
                "chunks": owner_chunks,
                "in_figure_text": {"status": "needs_human", "raw": None, "note": "missing_image"},
                "mr_id": mr_id,
                "review_state": "open",
                "decision": "placeholder",
            }
        )
        manual.append(
            {
                "mr_id": mr_id,
                "img_id": img_id,
                "question": f"原文有「图 {cap['no']}」题注但未解析出图片（题注：{cap['text'][:70]}），请核对原 PDF 补图或确认可删。",
                "state": "open",
                "answer": None,
                "by": None,
                "at": None,
            }
        )
        write_json(
            book.infigtext / f"{img_id}.json",
            {"img_id": img_id, "path": "", "caption_en": cap["text"], "issue": "missing_image", "mr_id": mr_id},
        )

    # 正文引用了图号、但原文既无题注也无图 → 同样登记 GAP（否则图号断档、引用无法解析）
    full_text = "\n".join(md_lines)
    called = {m.group(1) for m in re.finditer(r"\b(?:Fig|Figure|FIG)\.?\s*(\d{1,3})(?!\d)", full_text)}
    for no in sorted(called, key=lambda x: int(x)):
        if no in covered:
            continue
        gap_seq += 1
        img_id = f"GAP-{gap_seq:04d}"
        mr_seq += 1
        mr_id = f"MR-{mr_seq:04d}"
        owner_chunks = [
            cid for cid, text in all_chunks.items()
            if re.search(rf"(?i)\b(?:FIG|Figure|Fig)\.?\s*{no}(?!\d)", text)
        ]
        figures.append(
            {
                "img_id": img_id,
                "path": "",
                "kind": "figure",
                "bytes": 0,
                "width": 0,
                "height": 0,
                "figure_no": no,
                "caption_en": None,
                "caption_zh": None,
                "in_text_refs": sorted(owner_chunks),
                "chunks": owner_chunks,
                "in_figure_text": {"status": "needs_human", "raw": None, "note": "missing_figure"},
                "mr_id": mr_id,
                "review_state": "open",
                "decision": "placeholder",
            }
        )
        manual.append(
            {
                "mr_id": mr_id,
                "img_id": img_id,
                "question": f"正文引用了「图 {no}」，但原文无对应题注与图片，请核对原 PDF 是否漏页或编号错误。",
                "state": "open",
                "answer": None,
                "by": None,
                "at": None,
            }
        )
        covered.add(no)
        write_json(
            book.infigtext / f"{img_id}.json",
            {"img_id": img_id, "path": "", "figure_no": no, "issue": "missing_figure", "mr_id": mr_id},
        )

    registry = {
        "version": 1,
        "generated_at": now(),
        "figures": figures,
        "manual_review": manual,
        "stats": {
            "figures": sum(1 for f in figures if f["kind"] == "figure"),
            "fragments": sum(1 for f in figures if f["kind"] == "fragment"),
            "table_images": sum(1 for f in figures if f["kind"] == "table-image"),
            "open_mr": sum(1 for m in manual if m["state"] == "open"),
            "needs_human": sum(1 for f in figures if f["in_figure_text"]["status"] == "needs_human"),
            "detected": sum(1 for f in figures if f["in_figure_text"]["status"] == "detected"),
            "unknown": sum(1 for f in figures if f["in_figure_text"]["status"] == "unknown"),
        },
    }
    errs = validate_json(registry, "image-registry.schema.json")
    if errs:
        fail(3, "image-registry 不符合 schema：" + "; ".join(errs[:5]))

    write_json(book.registry, registry)
    write_text(book.figures / "manual-review-queue.md", render_queue(registry))
    st = registry["stats"]
    info(
        f"S3 完成：figure {st['figures']} / fragment {st['fragments']} / table-image {st['table_images']} ｜ "
        f"人工介入 {st['open_mr']} 项（needs_human {st['needs_human']}，detected {st['detected']}，unknown {st['unknown']}）"
    )
    if st["open_mr"]:
        info("  待办清单：30-figures/manual-review-queue.md")
    return EXIT_OK


def render_queue(registry: dict) -> str:
    lines = [
        "# 人工核对清单（图内英文与题注）",
        "",
        f"生成时间：{registry['generated_at']}",
        "",
        "> 规则：`MR-xxxx` 为唯一编号，正文 `⟦MR-xxxx⟧`、image-registry.json、本文件三处必须一致。",
        "> 交付前 open 必须为 0，或逐条 `waived` 并在翻译说明中写明理由。",
        "",
        "## 待办",
        "",
        "| MR | 图片 | 状态 | 问题 | 处理方式 |",
        "|---|---|---|---|---|",
    ]
    for m in registry["manual_review"]:
        if m["state"] != "open":
            continue
        lines.append(
            f"| {m['mr_id']} | {m['img_id']} | open | {m['question']} | |"
        )
    done = [m for m in registry["manual_review"] if m["state"] != "open"]
    if done:
        lines += ["", "## 已处理", "", "| MR | 结果 | 处理人 | 时间 |", "|---|---|---|---|"]
        for m in done:
            lines.append(f"| {m['mr_id']} | {m['state']}：{m.get('answer') or ''} | {m.get('by') or ''} | {m.get('at') or ''} |")

    lines += ["", "## 统计", "", "```json", json.dumps(registry["stats"], ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(lines)


def list_mr(args) -> int:
    book = Book(args.root)
    if not book.registry.exists():
        fail(EXIT_USAGE, "找不到 30-figures/image-registry.json：先跑 figmap.py build")
    reg = read_json(book.registry)
    rows = [m for m in reg["manual_review"] if args.state in ("all", m["state"])]
    for m in rows:
        info(f"{m['mr_id']}\t{m['state']}\t{m['img_id']}\t{m['question'][:80]}")
    info(f"共 {len(rows)} 条（state={args.state}）")
    return EXIT_OK


def resolve(args) -> int:
    book = Book(args.root)
    reg = read_json(book.registry)
    hit = None
    for f in reg["figures"]:
        if f.get("mr_id") == args.mr:
            hit = f
    for m in reg["manual_review"]:
        if m["mr_id"] == args.mr:
            m["state"] = args.state
            m["answer"] = args.note
            m["by"] = args.by
            m["at"] = now()
    if hit is None:
        fail(EXIT_USAGE, f"没有这个 MR：{args.mr}")
    hit["review_state"] = args.state
    hit["in_figure_text"]["note"] = args.note
    reg["stats"]["open_mr"] = sum(1 for m in reg["manual_review"] if m["state"] == "open")
    write_json(book.registry, reg)
    write_text(book.figures / "manual-review-queue.md", render_queue(reg))
    info(f"{args.mr} → {args.state}；剩余 open {reg['stats']['open_mr']}")
    return EXIT_OK


def set_caption(args) -> int:
    """登记图题中文译法（build_docx 会优先使用）。"""
    book = Book(args.root)
    reg = read_json(book.registry)
    hit = None
    for f in reg["figures"]:
        if f["img_id"] == args.img:
            hit = f
            break
    if hit is None:
        fail(EXIT_USAGE, f"没有这个图片 id：{args.img}")
    hit["caption_zh"] = args.zh
    write_json(book.registry, reg)
    write_text(book.figures / "manual-review-queue.md", render_queue(reg))
    info(f"{args.img} 图题中文已登记：{args.zh}")
    return EXIT_OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="图文映射与人工介入队列")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build")
    b.add_argument("--root", required=True)
    b.add_argument("--ocr", action="store_true", help="尝试 OCR（需 pytesseract + tesseract）")
    b.add_argument("--assume-none-photos", action="store_true", help="题注无标签信号的照片默认判为无文字")
    b.set_defaults(func=build)

    l = sub.add_parser("list")
    l.add_argument("--root", required=True)
    l.add_argument("--state", default="open", choices=["open", "resolved", "waived", "all"])
    l.set_defaults(func=list_mr)

    r = sub.add_parser("resolve")
    r.add_argument("--root", required=True)
    r.add_argument("--mr", required=True)
    r.add_argument("--note", required=True)
    r.add_argument("--state", default="resolved", choices=["resolved", "waived"])
    r.add_argument("--by", default="human")
    r.set_defaults(func=resolve)

    c = sub.add_parser("caption")
    c.add_argument("--root", required=True)
    c.add_argument("--img", required=True)
    c.add_argument("--zh", required=True)
    c.set_defaults(func=set_caption)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
