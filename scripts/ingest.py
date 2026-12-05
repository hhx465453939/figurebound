"""S0-S2：受理体检 → 解析规范化 → 分块与清单。

用法：
  python scripts/ingest.py --src book.pdf --root work/book [--from-md parsed/full.md]
                          [--max-chars 6000] [--target-lang zh] [--title "书名"]

产出：00-intake/{source.*, source-manifest.json, intake-report.json}
      00-intake/parsed/{full.md, images/}
      10-work/{chunkNNNN.md, manifest.json, source_fingerprint.json}
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_CONTRACT,
    EXIT_HUMAN,
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    footnotes_in,
    images_in,
    info,
    read_text,
    sha256_file,
    sha256_text,
    text_stats,
    tables_in,
    validate_json,
    write_json,
    write_text,
    headings_in,
)

CHUNKER_VERSION = 1
PLACEHOLDERS = [
    ("<!-- image -->", "image_placeholder", "解析器丢弃了图片，请用 MinerU/Marker 重新解析"),
    ("<!-- formula-not-decoded -->", "formula_placeholder", "公式未解码，请重解析"),
    ("<!-- table -->", "table_placeholder", "表格被丢弃，请重解析"),
]


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def copy_source(src: Path, book: Book) -> Path:
    dest = book.intake / f"source{src.suffix.lower()}"
    if dest.exists():
        if sha256_file(dest) == sha256_file(src):
            return dest
        dest = book.intake / f"source-{sha256_file(src)[:8]}{src.suffix.lower()}"
    shutil.copy2(src, dest)
    return dest


def parse_pdf(pdf: Path, book: Book) -> tuple[str, int]:
    """PyMuPDF 兜底解析：按页取文本与图片。质量不如 MinerU，仅用于无 md 时。"""
    import fitz

    doc = fitz.open(str(pdf))
    parts: list[str] = []
    img_no = 0
    book.images.mkdir(parents=True, exist_ok=True)
    for pno, page in enumerate(doc, start=1):
        parts.append(f"\n\n<!-- page {pno} -->\n")
        text = page.get_text("text").strip()
        if text:
            parts.append(text)
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                pix = fitz.Pixmap(doc, xref)
                if pix.n - pix.alpha >= 4:
                    pix = fitz.Pixmap(fitz.csRGB, pix)
                img_no += 1
                name = f"images/p{pno:04d}-{img_no:04d}.png"
                pix.save(str(book.parsed / name))
                parts.append(f"\n![]({name})\n")
            except Exception as exc:  # 图片损坏不应中断解析
                parts.append(f"\n<!-- image-error: {exc} -->\n")
    pages = doc.page_count
    doc.close()
    return "".join(parts), pages


def normalize_md(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip() + "\n"


def protected_lines(lines: list[str]) -> set[int]:
    """HTML 表格内部与代码块内部的行，分块时不得切断。"""
    protected: set[int] = set()
    in_table = False
    in_code = False
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            protected.add(i)
            continue
        if in_code:
            protected.add(i)
            continue
        low = s.lower()
        if in_table or low.startswith("<table"):
            protected.add(i)
            # 同一行开闭（<table>…</table>）时立刻复位，否则会吞掉后文
            in_table = "</table>" not in low
        elif low.startswith("</table>"):
            protected.add(i)
            in_table = False
    return protected


def heading_paths(lines: list[str]) -> list[list[str]]:
    """预计算每一行的标题路径，避免分块时 O(n^2) 回扫。"""
    out: list[list[str]] = []
    stack: list[tuple[int, str]] = []
    for line in lines:
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if m:
            lvl = len(m.group(1))
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            stack.append((lvl, m.group(2).strip()))
        out.append([t for _, t in stack])
    return out


def chunk_lines(lines: list[str], max_chars: int) -> list[dict]:
    """按行切块：**连续覆盖、不丢行、不切断表格/代码块、块长贴近 max_chars**。"""
    protected = protected_lines(lines)
    paths = heading_paths(lines)
    total = len(lines)
    spans: list[tuple[int, int]] = []
    start = 0
    soft = max(400, int(max_chars * 0.6))  # 低于此值不切

    while start < total:
        acc = 0
        i = start
        last_blank = None
        while i < total:
            acc += len(lines[i]) + 1
            if lines[i].strip() == "":
                last_blank = i
            if acc >= max_chars and acc >= soft:
                break
            i += 1
        if i >= total:
            spans.append((start, total))
            break

        # 边界优先级：紧邻的后置空行 → 最近的空行 → 当前行末
        cut = None
        for j in range(i + 1, min(total, i + 40)):
            if lines[j].strip() == "":
                cut = j + 1
                break
        if cut is None and last_blank is not None and last_blank > start:
            cut = last_blank + 1
        if cut is None:
            cut = i + 1
        # 不许切进受保护块内部
        while cut < total and (cut - 1) in protected:
            cut += 1
        if cut <= start:  # 防御：绝不产生空块
            cut = min(total, start + 1)
        spans.append((start, cut))
        start = cut

    return [
        {
            "line_start": a + 1,
            "line_end": b,
            "text": "\n".join(lines[a:b]),
            "heading_path": paths[a] if a < len(paths) else [],
        }
        for a, b in spans
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="长文本翻译：受理 → 解析 → 分块")
    ap.add_argument("--src", required=True, help="源文件（pdf/docx/epub/md）")
    ap.add_argument("--root", required=True, help="工作区根目录")
    ap.add_argument("--from-md", default=None, help="已有的解析 Markdown（推荐 MinerU/Marker 产物）")
    ap.add_argument("--max-chars", type=int, default=6000)
    ap.add_argument("--target-lang", default="zh")
    ap.add_argument("--title", default=None)
    args = ap.parse_args(argv)

    src = Path(args.src).expanduser().resolve()
    if not src.exists():
        fail(EXIT_USAGE, f"源文件不存在：{src}")
    if args.max_chars < 500:
        fail(EXIT_USAGE, "--max-chars 必须 >= 500")

    book = Book(args.root).ensure()
    issues: list[dict] = []

    # ---- S0 受理
    copied = copy_source(src, book)
    source_sha = sha256_file(copied)
    pages = None
    parsed_by = "md"

    if args.from_md:
        md_src = Path(args.from_md).expanduser().resolve()
        if not md_src.exists():
            fail(EXIT_USAGE, f"--from-md 不存在：{md_src}")
        raw = read_text(md_src)
        img_dir = md_src.parent / "images"
        if img_dir.is_dir():
            book.images.mkdir(parents=True, exist_ok=True)
            for p in img_dir.iterdir():
                if p.is_file():
                    shutil.copy2(p, book.images / p.name)
    elif src.suffix.lower() in {".pdf"}:
        raw, pages = parse_pdf(src, book)
        parsed_by = "pymupdf"
        issues.append(
            {
                "level": "warn",
                "code": "fallback_pdf_parser",
                "message": "未提供 --from-md，使用 PyMuPDF 兜底解析：表格与双栏排版可能失真，建议改用 MinerU/Marker 产物。",
            }
        )
    elif src.suffix.lower() in {".md", ".markdown", ".txt"}:
        raw = read_text(src)
        img_dir = src.parent / "images"
        if img_dir.is_dir():
            book.images.mkdir(parents=True, exist_ok=True)
            for p in img_dir.iterdir():
                if p.is_file():
                    shutil.copy2(p, book.images / p.name)
    else:
        fail(EXIT_USAGE, f"不支持的源格式（请先用 MinerU/Calibre 转 md）：{src.suffix}")

    md = normalize_md(raw)
    write_text(book.full_md, md)

    # ---- S1 体检
    for needle, code, msg in PLACEHOLDERS:
        if needle in md:
            issues.append({"level": "block", "code": code, "message": msg})

    missing_imgs = []
    for ref in images_in(md):
        if not (book.parsed / ref).exists():
            missing_imgs.append(ref)
    if missing_imgs:
        issues.append(
            {
                "level": "block",
                "code": "missing_images",
                "message": f"{len(missing_imgs)} 个图片引用找不到文件，例：{missing_imgs[:3]}",
            }
        )

    stats = text_stats(md)
    if stats["cjk_chars"] == 0 and len(md) < 2000:
        issues.append(
            {
                "level": "block",
                "code": "empty_parse",
                "message": "解析结果几乎为空：可能是扫描件或加密 PDF，请先 OCR。",
            }
        )
    if pages and len(md) / max(pages, 1) < 100:
        issues.append(
            {
                "level": "warn",
                "code": "low_text_density",
                "message": f"平均每页仅 {len(md) // pages} 字符，疑似扫描件。",
            }
        )

    levels = {i["level"] for i in issues}
    status = "block" if "block" in levels else ("warn" if "warn" in levels else "ok")

    write_json(
        book.intake / "source-manifest.json",
        {
            "source_name": src.name,
            "source_file": str(copied),
            "source_sha256": source_sha,
            "bytes": copied.stat().st_size,
            "ext": copied.suffix.lower(),
            "pages": pages,
            "parsed_by": parsed_by,
            "text_chars": len(md),
            "images": len(images_in(md)),
            "target_lang": args.target_lang,
            "created_at": now(),
        },
    )
    write_json(
        book.intake / "intake-report.json",
        {"status": status, "stats": stats, "issues": issues, "checked_at": now()},
    )

    if status == "block":
        for i in issues:
            if i["level"] == "block":
                info(f"[BLOCK] {i['code']}: {i['message']}")
        fail(EXIT_HUMAN, "S1 体检不通过：先修解析问题再分块")

    # ---- S2 分块
    fingerprint = {
        "version": CHUNKER_VERSION,
        "source_sha256": source_sha,
        "target_lang": args.target_lang,
        "max_chars": args.max_chars,
        "parsed_by": parsed_by,
        "created_at": now(),
    }
    if book.fingerprint.exists():
        old = __import__("json").loads(book.fingerprint.read_text(encoding="utf-8"))
        key = ("source_sha256", "target_lang", "max_chars", "version")
        if any(old.get(k) != fingerprint.get(k) for k in key):
            fail(
                EXIT_CONTRACT,
                "source_fingerprint 不符：源文件/目标语言/分块参数已变。"
                "请换新的 --root 重新开始，不要在旧目录硬改。",
            )
        if any(book.trans.glob("out_chunk*.md")):
            fail(
                EXIT_CONTRACT,
                "工作区已有译文：重新分块会使译文失去对应关系。请换新的 --root。",
            )

    lines = md.split("\n")
    raw_chunks = chunk_lines(lines, args.max_chars)
    if not raw_chunks:
        fail(EXIT_CONTRACT, "分块结果为空")

    # 清掉旧 chunk 文件（只在确认无译文时执行）
    for p in book.work.glob("chunk*.md"):
        p.unlink()

    manifest_chunks = []
    for idx, ch in enumerate(raw_chunks, start=1):
        cid = f"chunk{idx:04d}"
        text = ch["text"]
        write_text(book.chunk_path(cid), text + "\n")
        manifest_chunks.append(
            {
                "id": cid,
                "sha256": sha256_text(text),
                "chars": len(text),
                "line_start": ch["line_start"],
                "line_end": ch["line_end"],
                "heading_path": ch["heading_path"],
                "figures": images_in(text),
                "tables": len(tables_in(text)),
                "footnotes": len(footnotes_in(text)),
            }
        )

    # 覆盖性自证：块拼回必须与源文逐字节一致
    joined = "\n".join(c["text"] for c in raw_chunks)
    if sha256_text(joined) != sha256_text(md):
        fail(
            EXIT_CONTRACT,
            f"分块覆盖性校验失败：块拼回 {len(joined)} 字符 ≠ full.md {len(md)} 字符（分块器有 bug）",
        )

    manifest = {
        "version": 1,
        "source_sha256": source_sha,
        "target_lang": args.target_lang,
        "max_chars": args.max_chars,
        "total_chars": sum(c["chars"] for c in manifest_chunks),
        "source_lines": len(lines),
        "title": args.title,
        "chunks": manifest_chunks,
    }
    errs = validate_json(manifest, "manifest.schema.json")
    if errs:
        fail(EXIT_CONTRACT, "manifest 不符合 schema：" + "; ".join(errs[:5]))

    write_json(book.manifest, manifest)
    write_json(book.fingerprint, fingerprint)

    # 顺手把风格指南模板铺到项目里（已存在则不覆盖）
    sg = book.glossary / "style-guide.md"
    if not sg.exists():
        shutil.copy2(skill_root_assets("style-guide.template.md"), sg)

    info(
        f"S0-S2 完成：{len(manifest_chunks)} 块 / {manifest['total_chars']} 字符 / "
        f"图片 {len(images_in(md))} 个 / 标题 {len(headings_in(md))} 个"
    )
    if issues:
        for i in issues:
            info(f"  [{i['level']}] {i['code']}: {i['message']}")
    return EXIT_OK


def skill_root_assets(name: str) -> Path:
    return Path(__file__).resolve().parent.parent / "assets" / name


if __name__ == "__main__":
    raise SystemExit(main())
