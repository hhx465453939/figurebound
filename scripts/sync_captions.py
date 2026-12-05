"""从已翻译的分块里回收中文图题，回填 image-registry 的 caption_zh。

译文中的图题形如「图 21. 下颌犬齿舌向移位（三幅图）」，按图号匹配注册表即可，
避免再单独组织一轮图题翻译。

用法：python scripts/sync_captions.py --root <root>
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_OK, EXIT_USAGE, Book, fail, info, read_json, write_json, write_text  # noqa: E402
from figmap import render_queue  # noqa: E402

CAP_ZH_RE = re.compile(r"^\s*图\s*(\d{1,3})\s*[.、．:：]\s*(.+?)\s*$")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="从译文回收中文图题")
    ap.add_argument("--root", required=True)
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.registry.exists():
        fail(EXIT_USAGE, "找不到 image-registry.json")
    manifest = read_json(book.manifest)
    reg = read_json(book.registry)

    found: dict[str, str] = {}
    for ch in manifest["chunks"]:
        out = book.out_path(ch["id"])
        if not out.exists():
            continue
        for line in out.read_text(encoding="utf-8").split("\n"):
            m = CAP_ZH_RE.match(line)
            if m and m.group(1) not in found:
                found[m.group(1)] = m.group(2)

    updated = 0
    for f in reg["figures"]:
        no = f.get("figure_no")
        if not no:
            continue
        zh = found.get(str(no))
        if zh and not f.get("caption_zh"):
            f["caption_zh"] = zh
            updated += 1

    reg["stats"]["captions_zh"] = sum(1 for f in reg["figures"] if f.get("caption_zh"))
    write_json(book.registry, reg)
    write_text(book.figures / "manual-review-queue.md", render_queue(reg))
    info(f"回填中文图题 {updated} 条；当前有中文题注 {reg['stats']['captions_zh']}/{sum(1 for f in reg['figures'] if f.get('figure_no'))} 条带号图")
    missing = sorted({f["figure_no"] for f in reg["figures"] if f.get("figure_no") and not f.get("caption_zh")}, key=lambda x: int(x))
    if missing:
        info(f"仍缺中文题注的图号：{missing[:15]}{' …' if len(missing) > 15 else ''}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
