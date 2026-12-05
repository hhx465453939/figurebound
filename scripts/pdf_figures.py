"""S1.5：从原始 PDF 原生抽取图片与图文映射（不经任何中间解析器的图片）。

铁律：
  1. 图片一律取 PDF 内嵌原始字节，**不裁剪、不缩放、不重采样**；
     只有取不到内嵌图（矢量绘制/带蒙版合成）时，才按该图的放置矩形渲染，且记录取法。
  2. 归属靠版面坐标：同页 + 题注上/下方 + 距离最近 + 单调一对一（禁止交叉分配）。
  3. 同一图题吸收相邻的其它图块作为面板（panels），保留顺序与相对尺寸，绝不拆散。

产出：
  30-figures/figure.json                 图文映射主表（含 page/bbox/caption/panels/anchors）
  30-figures/original/FIG-0001/p1.jpg    原图（原始字节）
  30-figures/pdf-text-blocks.json        文本块（bbox + 文本），供锚点与后续核对

用法：
  python scripts/pdf_figures.py --pdf <源.pdf> --root <book-root> [--dpi 300]
"""
from __future__ import annotations

import argparse
import io
import json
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
    sha256_file,
    validate_json,
    write_json,
)

CAPTION_RE = re.compile(r"^\s*(?:FIG|Fig\.?|FIGURE|Figure)\s*(\d{1,3})\s*[.:]\s*(.*)$", re.S)
TABLE_CAP_RE = re.compile(r"^\s*(?:TABLE|Table)\s*(\d{1,3})\s*[.:]\s*(.*)$", re.S)


def rect_to_list(r) -> list[float]:
    return [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)]


def overlap_y(a, b) -> bool:
    return not (a[3] < b[1] or b[3] < a[1])


def gap_y(img_rect, cap_rect) -> float:
    """图片与题注的垂直间隙（图片在上为正）。已重叠返回负值。"""
    return cap_rect[1] - img_rect[3]


DOCX_SAFE = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "BMP": "bmp", "TIFF": "tif"}


def docx_readable(blob: bytes) -> bool:
    """用 python-docx 自己的解析器判断这个字节流它能不能吃。"""
    try:
        import io as _io

        from docx.image.image import Image as _DocxImage

        _DocxImage.from_file(_io.BytesIO(blob))
        return True
    except Exception:
        return False


def normalize_blob(blob: bytes, ext: str) -> tuple[bytes, str, str]:
    """像素不动，只保证容器是 Word 认得的格式。

    能原样吃 → 原样保留（一个像素不改）；
    Adobe APP14 / JPEG2000 等 Word 不认的编码 → 解码后用 JPEG q95 重编码（再不行退 PNG）。
    重编码只换容器与量化表，不裁剪、不缩放、不改宽高。
    """
    import io as _io

    if docx_readable(blob):
        try:
            from PIL import Image as _Image

            return blob, DOCX_SAFE.get(_Image.open(_io.BytesIO(blob)).format, ext), "embedded"
        except Exception:
            return blob, ext, "embedded"

    from PIL import Image as _Image

    im = _Image.open(_io.BytesIO(blob))
    buf = _io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=95, subsampling=0)
    out = buf.getvalue()
    if docx_readable(out):
        return out, "jpg", "recompressed"
    buf = _io.BytesIO()
    im.convert("RGB").save(buf, "PNG")
    return buf.getvalue(), "png", "recompressed_png"


def extract_image_bytes(doc, page, xref: int, rect, dpi: int) -> tuple[bytes, str, str, bytes]:
    """返回 (docx可用字节, ext, method, PDF原始字节)。优先原始字节，其次渲染。"""
    try:
        info = doc.extract_image(xref)
        if info and info.get("image") and not info.get("smask"):
            raw = info["image"]
            blob, ext, method = normalize_blob(raw, info.get("ext", "png"))
            return blob, ext, method, raw
    except Exception:
        pass
    # 回退：按该图的放置矩形渲染（矢量图 / 带透明蒙版），不做任何裁剪
    pix = page.get_pixmap(clip=rect, dpi=dpi)
    raw = pix.tobytes("png")
    blob, ext, method = normalize_blob(raw, "png")
    return blob, ext, method, raw


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PDF 原生图文分离")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--dpi", type=int, default=300)
    args = ap.parse_args(argv)

    import fitz  # PyMuPDF

    pdf = Path(args.pdf).expanduser().resolve()
    if not pdf.exists():
        fail(EXIT_USAGE, f"PDF 不存在：{pdf}")
    book = Book(args.root).ensure()
    out_dir = book.figures / "original"
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(str(pdf))
    info(f"PDF {doc.page_count} 页，开始原生抽取")

    figures: list[dict] = []
    text_blocks_all: list[dict] = []
    seq = 0

    # 预扫每页图块，供跨页归属使用
    page_images: dict[int, list[dict]] = {}
    for pno in range(doc.page_count):
        page = doc[pno]
        bucket = []
        for im in page.get_images(full=True):
            xref = im[0]
            for r in page.get_image_rects(xref):
                rect = rect_to_list(r)
                if rect[2] - rect[0] < 20 or rect[3] - rect[1] < 20:
                    continue
                bucket.append({"xref": xref, "bbox": rect, "w": round(r.width), "h": round(r.height)})
        page_images[pno] = bucket

    for pno in range(doc.page_count):
        page = doc[pno]

        # ---- 文本行（题注识别用）：按行取，bbox 才准
        captions, texts = [], []
        page_dict = page.get_text("dict")
        for blk in page_dict.get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                line_text = "".join(s.get("text", "") for s in ln.get("spans", []))
                flat = " ".join(line_text.split())
                if not flat:
                    continue
                rect = [round(ln["bbox"][0], 2), round(ln["bbox"][1], 2), round(ln["bbox"][2], 2), round(ln["bbox"][3], 2)]
                m = CAPTION_RE.match(flat)
                t = TABLE_CAP_RE.match(flat)
                if m:
                    captions.append({"no": m.group(1), "kind": "figure", "text": m.group(2).strip(), "bbox": rect})
                elif t:
                    captions.append({"no": t.group(1), "kind": "table", "text": t.group(2).strip(), "bbox": rect})
                else:
                    texts.append({"text": flat, "bbox": rect})
        for t in texts:
            text_blocks_all.append({"page": pno + 1, **t})

        if not captions:
            continue

        # ---- 图块（同一 xref 可能放置多次，按放置矩形各算一次）
        images = [dict(im) for im in page_images.get(pno, [])]

        if not images:
            continue

        captions.sort(key=lambda c: c["bbox"][1])
        used: set[int] = set()

        for cap in captions:
            if cap["kind"] != "figure":
                continue
            cap_rect = cap["bbox"]
            # 候选：同页、未占用、在题注上方且间隙合理（图在题注下方也接受，relation 记为 above）
            cands = []
            for idx, img in enumerate(images):
                if idx in used:
                    continue
                g = gap_y(img["bbox"], cap_rect)
                if -40 <= g <= 400:  # 图底到题注顶的垂直距离（pt）
                    cands.append((abs(g) if g >= 0 else abs(g) + 100, idx, g))
            if not cands and pno + 1 < doc.page_count:
                ph = page.rect.height
                if cap_rect[1] > ph * 0.6:
                    for img in page_images.get(pno + 1, []):
                        if img["bbox"][1] < ph * 0.35:
                            # 用负 gap 表示"图在次页"，避免与同页候选混淆
                            cands.append((500 + img["bbox"][1], len(images), -1))
                            images.append(img)
            if not cands:
                figures.append(
                    {
                        "fig_id": f"FIG-{int(cap['no']):04d}" if cap["no"].isdigit() else f"FIG-{len(figures)+1:04d}",
                        "figure_no": cap["no"],
                        "page": pno + 1,
                        "bbox": None,
                        "caption": {"text": cap["text"], "bbox": cap_rect, "relation": "missing_image", "gap_pt": None},
                        "panels": [],
                        "layout": None,
                        "anchors": {},
                        "kind": "figure",
                        "extract": "none",
                    }
                )
                continue

            cands.sort(key=lambda x: (x[0], x[1]))
            _, main_idx, main_gap = cands[0]
            used.add(main_idx)
            main_img = images[main_idx]

            # ---- 吸收面板：与主图垂直相邻（间隙 <120pt）或水平并排（y 带重叠、水平间隙 <60pt）
            panels = [main_img]
            changed = True
            while changed:
                changed = False
                for idx, img in enumerate(images):
                    if idx in used:
                        continue
                    for p in panels:
                        vgap = gap_y(img["bbox"], p["bbox"])
                        hgap = img["bbox"][0] - p["bbox"][2]
                        side_by_side = overlap_y(img["bbox"], p["bbox"]) and -60 < hgap < 60
                        stacked = -20 < vgap < 140 and overlap_y(img["bbox"], p["bbox"])
                        if side_by_side or stacked:
                            panels.append(img)
                            used.add(idx)
                            changed = True
                            break

            # ---- 面板排序：先按行（y），再按列（x），保证阅读顺序
            panels.sort(key=lambda p: (round((p["bbox"][1] + p["bbox"][3]) / 2 / 20), p["bbox"][0]))

            seq += 1
            fig_id = f"FIG-{seq:04d}"
            fdir = out_dir / fig_id
            fdir.mkdir(parents=True, exist_ok=True)

            panel_files = []
            for k, p in enumerate(panels, start=1):
                blob, ext, method, raw = extract_image_bytes(doc, page, p["xref"], fitz.Rect(p["bbox"]), args.dpi)
                fpath = fdir / f"p{k}.{ext}"
                fpath.write_bytes(blob)
                if raw != blob:
                    (fdir / f"p{k}.orig.bin").write_bytes(raw)
                panel_files.append(
                    {
                        "order": k,
                        "file": str(fpath.relative_to(book.root)).replace("\\", "/"),
                        "bbox": p["bbox"],
                        "px": [p["w"], p["h"]],
                        "bytes": len(blob),
                        "sha256": sha256_file(fpath),
                        "extract": method,
                    }
                )

            # 版面关系：主图在题注上方 → below；在下方 → above
            relation = "below" if gap_y(main_img["bbox"], cap_rect) >= 0 else "above"
            layout = "horizontal" if len(panel_files) > 1 and all(
                overlap_y(pf["bbox"], panel_files[0]["bbox"]) for pf in panel_files
            ) else ("vertical" if len(panel_files) > 1 else "single")

            union = [
                min(p["bbox"][0] for p in panels),
                min(p["bbox"][1] for p in panels),
                max(p["bbox"][2] for p in panels),
                max(p["bbox"][3] for p in panels),
            ]

            figures.append(
                {
                    "fig_id": fig_id,
                    "figure_no": cap["no"],
                    "page": pno + 1,
                    "bbox": [round(v, 2) for v in union],
                    "caption": {
                        "text": cap["text"],
                        "bbox": cap_rect,
                        "relation": relation,
                        "gap_pt": round(gap_y(panels[-1]["bbox"], cap_rect), 2),
                    },
                    "panels": panel_files,
                    "layout": layout,
                    "anchors": {},
                    "kind": "figure",
                    "extract": ",".join(sorted({pf["extract"] for pf in panel_files})),
                }
            )

    # ---- 锚点：把每张图挂到「它前面最近的一段正文」与「它后面最近的一段正文」
    for f in figures:
        page_texts = [t for t in text_blocks_all if t["page"] == f["page"]]
        if f["bbox"]:
            top = f["bbox"][1]
            prev = [t for t in page_texts if t["bbox"][3] < top - 2]
            nxt = [t for t in page_texts if t["bbox"][1] > (f["caption"]["bbox"][3] if f["caption"]["bbox"] else top)]
            f["anchors"] = {
                "prev_text": (max(prev, key=lambda t: t["bbox"][3])["text"][:120] if prev else None),
                "next_text": (min(nxt, key=lambda t: t["bbox"][1])["text"][:120] if nxt else None),
                "prev_section": None,
            }

    payload = {
        "version": 2,
        "source_pdf": str(pdf),
        "pages": doc.page_count,
        "dpi_fallback": args.dpi,
        "figures": figures,
        "stats": {
            "figures": len(figures),
            "panels": sum(len(f["panels"]) for f in figures),
            "missing_image": sum(1 for f in figures if not f["panels"]),
            "embedded": sum(1 for f in figures for p in f["panels"] if p["extract"] == "embedded"),
            "recompressed": sum(1 for f in figures for p in f["panels"] if p["extract"].startswith("recompressed")),
            "rendered": sum(1 for f in figures for p in f["panels"] if p["extract"] == "rendered"),
        },
    }
    write_json(book.figures / "figure.json", payload)
    write_json(book.figures / "pdf-text-blocks.json", {"version": 1, "blocks": text_blocks_all})

    st = payload["stats"]
    info(
        f"S1.5 完成：{st['figures']} 个图单元 / {st['panels']} 张原图"
        f"（内嵌 {st['embedded']}，回退渲染 {st['rendered']}），缺图 {st['missing_image']} 个"
    )
    info(f"  映射表：30-figures/figure.json；原图：30-figures/original/FIG-xxxx/")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
