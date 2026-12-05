"""S5 状态机：续跑计划（plan）、登记（record）、总览（status）。

规则（与 translate-book 的五条规划规则同构）：
  R1 输出缺失或为空            → todo（missing_output / empty_output）
  R2 无状态记录                → todo（untracked）
  R3 源块哈希变了              → todo（source_changed）
  R4 术语指纹变了              → stale（glossary_changed）
  R5 记录里的输出哈希与文件不符 → todo（output_drift）
其余为 done。

用法：
  python scripts/run_state.py plan   --root <root> [--json]
  python scripts/run_state.py record --root <root> --chunk chunk0007 [--status done|failed]
  python scripts/run_state.py status --root <root>
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    info,
    read_json,
    select_terms,
    sha256_text,
    terms_hash,
    validate_json,
    write_json,
)


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def load(book: Book) -> dict:
    if book.run_state.exists():
        return read_json(book.run_state)
    return {"version": 1, "glossary_version": 0, "chunks": {}}


def glossary(book: Book) -> dict:
    if not book.glossary_json.exists():
        return {"terms": [], "high_frequency_top_n": 0, "revision": 0}
    return read_json(book.glossary_json)


def plan(book: Book) -> list[dict]:
    manifest = read_json(book.manifest)
    state = load(book)
    g = glossary(book)
    rev = int(g.get("revision", 0))
    rows = []
    for ch in manifest["chunks"]:
        cid = ch["id"]
        out = book.out_path(cid)
        src_text = book.chunk_path(cid).read_text(encoding="utf-8")
        want_hash = terms_hash(select_terms(g, src_text))
        rec = state["chunks"].get(cid)
        row = {"chunk": cid, "source_sha256": ch["sha256"], "terms_hash": want_hash}

        if not out.exists():
            row.update(status="todo", reason="missing_output")
        elif not out.read_text(encoding="utf-8").strip():
            row.update(status="todo", reason="empty_output")
        elif not rec:
            row.update(status="todo", reason="untracked")
        elif rec.get("source_sha256") != ch["sha256"]:
            row.update(status="todo", reason="source_changed")
        elif rec.get("terms_hash") != want_hash and rec.get("status") == "done":
            row.update(status="stale", reason="glossary_changed")
        elif rec.get("output_sha256") != hashlib.sha256(out.read_bytes()).hexdigest():
            row.update(status="todo", reason="output_drift")
        else:
            row.update(status="done", reason="ok")
        rows.append(row)
    return rows


def cmd_plan(args) -> int:
    book = Book(args.root)
    rows = plan(book)
    todo = [r for r in rows if r["status"] != "done"]
    if args.json:
        print(json.dumps({"todo": todo, "done": len(rows) - len(todo), "total": len(rows)}, ensure_ascii=False, indent=2))
    else:
        by = {}
        for r in todo:
            by.setdefault(r["reason"], []).append(r["chunk"])
        info(f"计划：{len(rows) - len(todo)}/{len(rows)} 已完成，{len(todo)} 块待处理")
        for reason, chunks in sorted(by.items()):
            info(f"  {reason}: {len(chunks)} 块　{', '.join(chunks[:8])}{' …' if len(chunks) > 8 else ''}")
    return EXIT_OK


def cmd_record(args) -> int:
    book = Book(args.root)
    manifest = read_json(book.manifest)
    ids = {c["id"]: c for c in manifest["chunks"]}
    if args.chunk not in ids:
        fail(EXIT_USAGE, f"manifest 里没有这个块：{args.chunk}")
    out = book.out_path(args.chunk)
    if not out.exists():
        fail(EXIT_USAGE, f"译文不存在，不能登记：{out}")
    text = out.read_text(encoding="utf-8")
    if not text.strip():
        fail(EXIT_USAGE, "译文为空，不能登记")
    g = glossary(book)
    src_text = book.chunk_path(args.chunk).read_text(encoding="utf-8")
    terms = select_terms(g, src_text)
    state = load(book)
    state["version"] = 1
    state["glossary_version"] = int(g.get("revision", 0))
    state["updated_at"] = now()
    state["chunks"][args.chunk] = {
        "source_sha256": ids[args.chunk]["sha256"],
        "output_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
        "glossary_version_used": int(g.get("revision", 0)),
        "entity_ids_used": [t["id"] for t in terms],
        "terms_hash": terms_hash(terms),
        "status": args.status,
        "at": now(),
    }
    errs = validate_json(state, "run-state.schema.json")
    if errs:
        fail(3, "run_state 不符合 schema：" + "; ".join(errs[:5]))
    write_json(book.run_state, state)
    info(f"{args.chunk} 已登记：{args.status}，术语 {len(terms)} 条，glossary_rev={state['glossary_version']}")
    return EXIT_OK


def cmd_status(args) -> int:
    book = Book(args.root)
    rows = plan(book)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"] + ":" + r["reason"]] = counts.get(r["status"] + ":" + r["reason"], 0) + 1
    for k in sorted(counts):
        info(f"  {k}: {counts[k]}")
    info(f"合计 {len(rows)} 块")
    return EXIT_OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="续跑状态")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan"); p.add_argument("--root", required=True); p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("record"); p.add_argument("--root", required=True); p.add_argument("--chunk", required=True)
    p.add_argument("--status", default="done", choices=["done", "failed"]); p.set_defaults(func=cmd_record)
    p = sub.add_parser("status"); p.add_argument("--root", required=True); p.set_defaults(func=cmd_status)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
