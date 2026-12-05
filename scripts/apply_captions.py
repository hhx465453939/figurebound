"""把中文图题批量灌进 image-registry。

输入 JSON 形如 {"IMG-0001": "（A）猫上颌背侧观。（B）犬上颌腹侧观。", ...}
或 [{"img_id": "IMG-0001", "caption_zh": "..."}]

用法：
  python scripts/apply_captions.py --root <root> --file captions.zh.json
退出码：0 成功；3 有 img_id 不在注册表里。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_CONTRACT, EXIT_OK, EXIT_USAGE, Book, fail, info, read_json, write_json, write_text  # noqa: E402
from figmap import render_queue  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="批量写入中文图题")
    ap.add_argument("--root", required=True)
    ap.add_argument("--file", required=True)
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.registry.exists():
        fail(EXIT_USAGE, "找不到 image-registry.json")
    reg = read_json(book.registry)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if isinstance(data, list):
        mapping = {row["img_id"]: row["caption_zh"] for row in data if row.get("img_id")}
    else:
        mapping = dict(data)

    ids = {f["img_id"] for f in reg["figures"]}
    unknown = [k for k in mapping if k not in ids]
    applied = 0
    for f in reg["figures"]:
        zh = mapping.get(f["img_id"])
        if zh:
            f["caption_zh"] = zh.strip()
            applied += 1

    reg["stats"]["captions_zh"] = sum(1 for f in reg["figures"] if f.get("caption_zh"))
    write_json(book.registry, reg)
    write_text(book.figures / "manual-review-queue.md", render_queue(reg))
    info(f"写入中文图题 {applied} 条；注册表中共 {reg['stats']['captions_zh']} 条有中文题注")
    if unknown:
        info(f"未知 img_id {len(unknown)} 个：{unknown[:5]}")
        return EXIT_CONTRACT
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
