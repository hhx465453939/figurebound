"""冒烟测试：用「伪翻译」在真实书上把全链路跑一遍，验证规模（90+ 块、300+ 图）下不崩。

伪翻译 = 把英文词替换为「译」，保留数字/单位/脚注/图片/表格，用于压测构建与核查，
**产物不可用于交付**，只用于验证工具链。

用法：
  python scripts/smoke_pipeline.py --src book.pdf --from-md parsed/full.md --root <新目录> [--title 书名]
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_docx  # noqa: E402
import check_spec  # noqa: E402
import figmap  # noqa: E402
import glossary  # noqa: E402
import ingest  # noqa: E402
import run_state  # noqa: E402
from common import Book, info, read_json  # noqa: E402
from selftest import pseudo_translate  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--from-md", default=None)
    ap.add_argument("--root", required=True)
    ap.add_argument("--title", default=None)
    args = ap.parse_args(argv)

    t0 = time.time()
    root = Path(args.root).resolve()
    if root.exists() and any(root.iterdir()):
        info(f"[skip] 目录非空，换一个新目录：{root}")
        return 2

    info("① ingest ...")
    ingest_args = ["--src", args.src, "--root", str(root), "--title", args.title or "冒烟"]
    if args.from_md:
        ingest_args += ["--from-md", args.from_md]
    code = ingest.main(ingest_args)
    if code:
        return code

    info("② figmap ...")
    code = figmap.main(["build", "--root", str(root), "--assume-none-photos"])
    if code:
        return code

    info("③ glossary ...")
    glossary.main(["init", "--root", str(root), "--top", "200"])
    mapping_file = root / "smoke-mapping.json"
    mapping_file.write_text(
        '{"牙吸收": ["tooth resorption"], "牙周治疗": ["periodontal therapy"], "牙科": ["dentistry"]}',
        encoding="utf-8",
    )
    glossary.main(["import", "--root", str(root), "--file", str(mapping_file)])
    glossary.main(["index", "--root", str(root)])
    mapping = {"牙吸收": ["tooth resorption"], "牙周治疗": ["periodontal therapy"], "牙科": ["dentistry"]}

    info("④ 伪翻译 + record ...")
    book = Book(root)
    manifest = read_json(book.manifest)
    reg = read_json(book.registry)
    by_chunk: dict[str, list[str]] = {}
    for f in reg["figures"]:
        if f.get("mr_id"):
            for cid in f.get("chunks") or []:
                by_chunk.setdefault(cid, []).append(f["mr_id"])

    for i, ch in enumerate(manifest["chunks"], start=1):
        cid = ch["id"]
        src = book.chunk_path(cid).read_text(encoding="utf-8")
        text = pseudo_translate(src, mapping, sorted(by_chunk.get(cid, [])))
        book.out_path(cid).write_text(text, encoding="utf-8")
        run_state.main(["record", "--root", str(root), "--chunk", cid])
        if i % 20 == 0:
            info(f"   {i}/{len(manifest['chunks'])}")

    info("⑤ build docx ...")
    code = build_docx.main(["--root", str(root), "--title", args.title or "冒烟"])
    if code:
        return code

    info("⑥ check --docx ...")
    code = check_spec.main(["--root", str(root), "--docx"])
    info(f"冒烟结束：{time.time() - t0:.0f}s，check 退出码 {code}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
