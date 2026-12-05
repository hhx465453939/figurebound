"""把 MR 标记注入译文，使「正文↔注册表↔清单」三处一致。

做法：对每个带 mr_id 的图，在其所属分块里找到首次出现的「图 N」，后面补 ⟦MR-xxxx⟧。
幂等：该分块里已有此编号则跳过。

用法：python scripts/inject_mr_markers.py --root <root>
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import EXIT_OK, EXIT_USAGE, Book, fail, info, read_json  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="注入 MR 标记")
    ap.add_argument("--root", required=True)
    args = ap.parse_args(argv)

    book = Book(args.root)
    if not book.registry.exists():
        fail(EXIT_USAGE, "找不到 image-registry.json")
    reg = read_json(book.registry)
    manifest = read_json(book.manifest)

    texts = {}
    for ch in manifest["chunks"]:
        p = book.out_path(ch["id"])
        if p.exists():
            texts[ch["id"]] = p.read_text(encoding="utf-8")

    injected = 0
    missing = []
    for f in reg["figures"]:
        no, mr = f.get("figure_no"), f.get("mr_id")
        if not no or not mr:
            continue
        token = f"⟦{mr}⟧"
        pat = re.compile(rf"图\s*{no}(?!\d)")
        placed = False
        # 优先图所属分块，其次全部分块
        order = [c for c in (f.get("chunks") or []) if c in texts] + [c for c in texts if c not in (f.get("chunks") or [])]
        for cid in order:
            t = texts[cid]
            if token in t:
                placed = True
                break
            m = pat.search(t)
            if m:
                insert_at = m.end()
                t = t[:insert_at] + f"（{token}）" + t[insert_at:]
                texts[cid] = t
                injected += 1
                placed = True
                break
        if not placed:
            missing.append(f"{no}/{mr}")

    for cid, t in texts.items():
        book.out_path(cid).write_text(t, encoding="utf-8")

    info(f"注入 {injected} 处；仍无处可标的 {len(missing)} 个：{missing[:10]}")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
