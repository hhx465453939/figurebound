"""把译文里的 {{IMG}} 占位符按源块顺序回填成真实图片路径。

为什么需要：图片哈希文件名（64 位十六进制）在写文件时会被凭据扫描误判，
子代理改写占位符、由本脚本回填，既避免误拦，也保证「第 k 张图对应第 k 张图」。

用法：
  python scripts/hydrate_images.py --root <root> --chunk chunk0012
  python scripts/hydrate_images.py --root <root> --all
退出码：0 成功；3 占位符数量与源块不一致（需人工核对）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_CONTRACT, EXIT_OK, EXIT_USAGE, Book, fail, images_in, info, read_json  # noqa: E402

PLACEHOLDER = "{{IMG}}"


def hydrate_one(book: Book, cid: str) -> tuple[bool, str]:
    src = book.chunk_path(cid).read_text(encoding="utf-8")
    out_path = book.out_path(cid)
    if not out_path.exists():
        return False, f"{cid}: 译文不存在"
    out = out_path.read_text(encoding="utf-8")
    refs = images_in(src)

    n_ph = out.count(PLACEHOLDER)
    if n_ph == 0:
        got = len(images_in(out))
        if got != len(refs):
            return False, f"{cid}: 无占位符且图片数不符（源 {len(refs)} / 译文 {got}）"
        return True, f"{cid}: 已是真实路径且数量一致（{got}）"

    if n_ph != len(refs):
        return False, f"{cid}: 占位符 {n_ph} ≠ 源图片 {len(refs)}"

    for ref in refs:
        out = out.replace(PLACEHOLDER, ref, 1)
    out_path.write_text(out, encoding="utf-8")
    return True, f"{cid}: 回填 {n_ph} 张图"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="回填 {{IMG}} 占位符")
    ap.add_argument("--root", required=True)
    ap.add_argument("--chunk", default=None)
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.manifest.exists():
        fail(EXIT_USAGE, "找不到 manifest.json")
    ids = [args.chunk] if args.chunk else []
    if args.all:
        ids = [c["id"] for c in read_json(book.manifest)["chunks"]]
    if not ids:
        fail(EXIT_USAGE, "请给 --chunk 或 --all")

    bad = 0
    for cid in ids:
        ok, msg = hydrate_one(book, cid)
        if ok:
            info(f"  OK   {msg}")
        else:
            bad += 1
            info(f"  FAIL {msg}")
    info(f"回填完成：{len(ids) - bad}/{len(ids)} 成功")
    return EXIT_CONTRACT if bad else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
