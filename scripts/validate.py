"""校验所有 JSON 产物是否符合 assets/ 下的 schema。

用法：python scripts/validate.py --root <root>
退出码：0 全过；3 有不符合项。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_CONTRACT, EXIT_OK, Book, info, read_json, validate_json  # noqa: E402

TARGETS = [
    ("10-work/manifest.json", "manifest.schema.json"),
    ("30-figures/image-registry.json", "image-registry.schema.json"),
    ("20-glossary/glossary.json", "glossary.schema.json"),
    ("40-translation/run_state.json", "run-state.schema.json"),
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="JSON 产物 schema 校验")
    ap.add_argument("--root", required=True)
    args = ap.parse_args(argv)
    book = Book(args.root)

    bad = 0
    checked = 0
    for rel, schema in TARGETS:
        path = book.root / rel
        if not path.exists():
            info(f"[SKIP] {rel}（不存在）")
            continue
        checked += 1
        try:
            obj = read_json(path)
        except Exception as exc:
            info(f"[FAIL] {rel} 不是合法 JSON：{exc}")
            bad += 1
            continue
        # glossary 允许带 revision 等扩展字段，schema 只校验必需子集
        payload = obj
        if schema == "glossary.schema.json":
            payload = {k: obj.get(k) for k in ("version", "terms", "high_frequency_top_n") if k in obj}
            payload.setdefault("high_frequency_top_n", 30)
        errs = validate_json(payload, schema)
        if errs:
            bad += 1
            info(f"[FAIL] {rel}：" + "; ".join(errs[:6]))
        else:
            info(f"[OK  ] {rel}")

    info(f"校验 {checked} 个产物，失败 {bad} 个")
    return EXIT_CONTRACT if bad else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
