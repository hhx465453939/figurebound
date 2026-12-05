"""把译文里的散图（MinerU 抽的图片引用）重排成「图单元占位符」。

规则（与 pdf_figures.py 的 figure.json 对齐）：
  1. 题注「图 N.」/「FIG N.」之前 12 行内的所有图片引用，整体替换成一个 [[FIG:N]]
  2. 找不到题注的散图（多为被 MinerU 拆散的面板副本）一律删除并记入报告，
     因为它们的完整内容已经包含在 PDF 原生图单元里
  3. 正文文字一字不改，只动图片引用位置

产出：
  40-translation/out_chunkNNNN.md   就地重写（图片引用 → 占位符）
  30-figures/reflow-report.json     每个块替换了几处、删了几张孤儿图、哪些图号没对上

用法：python scripts/apply_figures.py --root <root> [--dry-run]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_OK, EXIT_USAGE, Book, fail, images_in, info, read_json, write_json  # noqa: E402

CAP_RE = re.compile(r"^\s*图\s*(\d{1,3})\s*[.、．:：]|^\s*(?:FIG|Fig)\.?\s*(\d{1,3})\s*[.:]")
PH = "[[FIG:{no}]]"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="散图 → 图单元占位符")
    ap.add_argument("--root", required=True)
    ap.add_argument("--lookback", type=int, default=12)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    book = Book(args.root)
    fig_json = book.figures / "figure.json"
    if not fig_json.exists():
        fail(EXIT_USAGE, "找不到 30-figures/figure.json：先跑 pdf_figures.py")
    units = read_json(fig_json)["figures"]
    known = {str(u["figure_no"]) for u in units}
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 manifest.json")

    manifest = read_json(book.manifest)
    report = {"version": 1, "chunks": [], "orphans": [], "unknown_fig_no": []}
    total_ph = total_orphan = 0

    for ch in manifest["chunks"]:
        cid = ch["id"]
        path = book.out_path(cid)
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8").split("\n")

        # 1) 定位每个题注，回看 12 行收集待合并的图片引用
        consumes: dict[int, list[int]] = {}  # 题注行号 → 图片行号列表
        for i, line in enumerate(lines):
            m = CAP_RE.match(line)
            if not m:
                continue
            no = m.group(1) or m.group(2)
            if no not in known:
                report["unknown_fig_no"].append({"chunk": cid, "line": i + 1, "no": no})
                continue
            imgs = []
            j = i - 1
            while j >= 0 and i - j <= args.lookback:
                if images_in(lines[j]):
                    imgs.append(j)
                elif lines[j].strip() and not images_in(lines[j]):
                    # 遇到非空且无图的正文行就停：题注只在图片紧邻处生效
                    if not re.match(r"^\s*[A-Za-z]$", lines[j].strip()):
                        break
                j -= 1
            if imgs:
                consumes[i] = sorted(imgs)

        # 2) 重写：图引用 → 占位符；**只删图片引用本身，行内其它内容必须保留**
        def strip_refs(line: str) -> str:
            out = re.sub(r"!\[[^\]]*\]\(images/[^)]*\)", "", line)
            out = re.sub(r'<img[^>]*src="images/[^"]*"[^>]*>', "", out)
            return out

        new_lines = list(lines)
        drop: set[int] = set()
        for cap_line, img_lines in consumes.items():
            m = CAP_RE.match(lines[cap_line])
            no = m.group(1) or m.group(2)
            first = img_lines[0]
            leftover = strip_refs(lines[first]).strip()
            new_lines[first] = PH.format(no=no) + (("\n" + leftover) if leftover else "")
            for other in img_lines[1:]:
                rest = strip_refs(lines[other]).strip()
                if rest:
                    new_lines[other] = rest
                else:
                    drop.add(other)
            total_ph += 1

        # 3) 剩余散图（无题注）→ 只摘掉引用，保留该行其它内容（表格、数字、文字）
        for i, line in enumerate(lines):
            if i in drop or not images_in(line):
                continue
            if any(i in v for v in consumes.values()):
                continue
            rest = strip_refs(line).strip()
            if rest:
                new_lines[i] = rest
            else:
                drop.add(i)
            report["orphans"].append({"chunk": cid, "line": i + 1, "refs": images_in(line)[:3]})
            total_orphan += 1

        out = [ln for i, ln in enumerate(new_lines) if i not in drop]
        report["chunks"].append(
            {"chunk": cid, "placeholders": len(consumes), "dropped": len(drop), "orphans": sum(1 for o in report["orphans"] if o["chunk"] == cid)}
        )
        if not args.dry_run:
            path.write_text("\n".join(out), encoding="utf-8")

    report["totals"] = {"placeholders": total_ph, "orphans": total_orphan, "units": len(units)}
    write_json(book.figures / "reflow-report.json", report)
    info(
        f"重排完成：占位符 {total_ph} 处，删除孤儿散图 {total_orphan} 张"
        f"（{len(units)} 个图单元可用）"
    )
    if report["unknown_fig_no"]:
        info(f"  有 {len(report['unknown_fig_no'])} 个题注图号在 figure.json 里找不到，已保留原样")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
