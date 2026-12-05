"""S4：术语表 index 管理 —— 抽取候选、词频、每块词表、索引、影响面。

用法：
  python scripts/glossary.py init            --root <root> [--top 300]
  python scripts/glossary.py refresh         --root <root>
  python scripts/glossary.py set             --root <root> --id T0007 --target "牙吸收" [--category pathology] [--status approved] [--aliases "resorptive lesion"] [--notes "..."]
  python scripts/glossary.py import          --root <root> --file mapping.json     # {"牙吸收": ["tooth resorption", ...]} 或 [{"source":..,"target":..}]
  python scripts/glossary.py index           --root <root>
  python scripts/glossary.py terms-for-chunk --root <root> --chunk chunk0007
  python scripts/glossary.py impact          --root <root> --id T0007 --target "新译名"
  python scripts/glossary.py status          --root <root>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    EXIT_OK,
    EXIT_USAGE,
    Book,
    fail,
    info,
    load_spec,
    read_json,
    validate_json,
    write_json,
    write_text,
)

STOP = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "has", "have",
    "had", "not", "but", "can", "may", "must", "should", "would", "could", "will", "shall",
    "which", "when", "where", "while", "than", "then", "there", "these", "those", "their",
    "they", "them", "its", "his", "her", "our", "you", "your", "all", "any", "both", "each",
    "more", "most", "some", "such", "only", "also", "into", "onto", "over", "under", "about",
    "after", "before", "during", "between", "within", "without", "because", "however",
    "therefore", "thus", "e.g", "i.e", "etc", "fig", "figure", "table", "see", "used", "use",
    "using", "one", "two", "three", "four", "five", "first", "second", "third", "well",
    "been", "being", "does", "did", "doing", "who", "whom", "what", "how", "why", "if",
    "or", "as", "at", "by", "in", "of", "on", "to", "be", "is", "it", "an", "a",
}

CATEGORY_BY_HINT = [
    ("drug", re.compile(r"(?:caine|barbital|propofol|opioid|nsaid|antibiotic|sedative|anaesthetic|anesthetic| analgesic)", re.I)),
    ("unit", re.compile(r"^(?:mg|ml|kg|mm|cm|%)", re.I)),
    ("org", re.compile(r"(?:association|committee|council|society|college|university|foundation|WSAVA|VOHC)", re.I)),
    ("procedure", re.compile(r"(?:ectomy|otomy|plasty|scaling|polishing|extraction|block|intubation|radiograph)", re.I)),
    ("equipment", re.compile(r"(?:scaler|probe|handpiece|ultrasonic|elevator|forcep|mirror|drill|machine)", re.I)),
    ("pathology", re.compile(r"(?:itis|osis|oma|resorption|fracture|disease|hypoplasia|periodont|malocclusion|caries|abscess)", re.I)),
    ("anatomy", re.compile(r"(?:foramen|canal|process|muscle|nerve|artery|vein|gland|mucosa|gingiva|alveol|maxilla|mandible|tooth|teeth)", re.I)),
]


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def guess_category(term: str) -> str:
    for name, rx in CATEGORY_BY_HINT:
        if rx.search(term):
            return name
    return "other"


def pinyin_of(text: str) -> str:
    try:
        from pypinyin import lazy_pinyin  # type: ignore

        return " ".join(lazy_pinyin(text)).lower()
    except Exception:
        return ""


def iter_texts(book: Book):
    manifest = read_json(book.manifest)
    for ch in manifest["chunks"]:
        yield ch["id"], book.chunk_path(ch["id"]).read_text(encoding="utf-8")


GENERIC = {
    "images", "image", "journal", "page", "pages", "section", "sections", "box", "boxes",
    "chapter", "part", "right", "left", "shown", "show", "shows", "line", "lines", "text",
    "note", "notes", "example", "examples", "case", "cases", "study", "studies", "review",
    "clinical", "patient", "patients", "animal", "animals", "dog", "dogs", "cat", "cats",
    "year", "years", "time", "times", "day", "days", "week", "weeks", "month", "months",
}


def extract_candidates(book: Book, top: int) -> list[dict]:
    cnt: Counter = Counter()
    forms: dict[str, Counter] = defaultdict(Counter)
    first: dict[str, tuple[str, int, str]] = {}
    word_rx = re.compile(r"[A-Za-z][A-Za-z\-']{2,}")

    for cid, text in iter_texts(book):
        for line_no, line in enumerate(text.split("\n"), start=1):
            words = word_rx.findall(line)
            if not words:
                continue
            for n in (1, 2, 3):
                for i in range(len(words) - n + 1):
                    gram = words[i : i + n]
                    if gram[0].lower() in STOP or gram[-1].lower() in STOP:
                        continue
                    if n == 1 and len(gram[0]) < 4:
                        continue
                    if n == 1 and gram[0].lower() in GENERIC:
                        continue
                    display = " ".join(gram)
                    key = display.lower()
                    cnt[key] += 1
                    forms[key][display] += 1
                    if key not in first:
                        first[key] = (cid, line_no, line.strip()[:160])

    scored = []
    for key, n in cnt.items():
        if n < 3:
            continue
        bonus = 1.6 if forms[key].most_common(1)[0][0].split()[0][0].isupper() else 1.0
        scored.append((n * bonus * (1 + 0.4 * (len(key.split()) - 1)), key, n))
    scored.sort(reverse=True)

    picked: list[tuple[str, int]] = []
    for _, key, n in scored:
        if len(picked) >= top:
            break
        if any(key != p and (key in p or p in key) for p, _ in picked):
            continue
        picked.append((key, n))

    out = []
    for i, (key, n) in enumerate(picked, start=1):
        term = forms[key].most_common(1)[0][0]
        cid, line_no, ctx = first[key]
        out.append(
            {
                "id": f"T{i:04d}",
                "source": term,
                "target": "",
                "aliases": [],
                "category": guess_category(term),
                "letter": term[0].upper(),
                "pinyin": "",
                "first_section": None,
                "frequency": n,
                "confidence": "medium" if n >= 10 else "low",
                "status": "draft",
                "evidence_refs": [f"{cid}@L{line_no}"],
                "notes": ctx,
                "used_in_chunks": [],
            }
        )
    return out


def load_glossary(book: Book) -> dict:
    if not book.glossary_json.exists():
        fail(EXIT_USAGE, "找不到 20-glossary/glossary.json：先跑 glossary.py init")
    return read_json(book.glossary_json)


def save_glossary(book: Book, g: dict) -> None:
    g["revision"] = int(g.get("revision", 0)) + 1
    g["updated_at"] = now()
    errs = validate_json({k: v for k, v in g.items() if k in
                          {"version", "terms", "high_frequency_top_n", "applied_meta_hashes"}},
                         "glossary.schema.json")
    if errs:
        fail(3, "glossary 不符合 schema：" + "; ".join(errs[:5]))
    write_json(book.glossary_json, g)


def refresh(book: Book, g: dict) -> dict:
    """刷新词频、首现章节、被哪些块使用。"""
    texts = dict(iter_texts(book))
    joined = {cid: t.lower() for cid, t in texts.items()}
    for t in g["terms"]:
        surfaces = [t["source"]] + list(t.get("aliases") or [])
        freq = 0
        used = []
        for cid, text in texts.items():
            low = text.lower()
            hit = 0
            for s in surfaces:
                if not s:
                    continue
                if s.isascii() and " " not in s:
                    hit += len(re.findall(rf"\b{re.escape(s.lower())}\b", low))
                else:
                    hit += low.count(s.lower())
            if hit:
                freq += hit
                used.append(cid)
        t["frequency"] = freq
        t["used_in_chunks"] = used
        if not t.get("first_section") and used:
            t["first_section"] = used[0]
    return g


def cmd_init(args) -> int:
    book = Book(args.root)
    if book.glossary_json.exists() and not args.force:
        fail(EXIT_USAGE, "glossary.json 已存在；如需重建加 --force（会丢弃已有译名）")
    if not book.manifest.exists():
        fail(EXIT_USAGE, "先跑 ingest.py 生成分块")
    terms = extract_candidates(book, args.top)
    g = {
        "version": 2,
        "revision": 0,
        "high_frequency_top_n": 30,
        "applied_meta_hashes": {},
        "terms": terms,
    }
    g = refresh(book, g)
    save_glossary(book, g)
    info(f"S4 init：抽出 {len(terms)} 条候选术语（status=draft，target 待填）")
    info("  下一步：glossary.py set / import 填译名，然后 glossary.py index")
    return EXIT_OK


def cmd_refresh(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    g = refresh(book, g)
    save_glossary(book, g)
    approved = sum(1 for t in g["terms"] if t["status"] in ("approved", "locked"))
    info(f"刷新完成：{len(g['terms'])} 条，已定稿 {approved} 条，revision={g['revision']}")
    return EXIT_OK


def find_term(g: dict, tid: str) -> dict:
    for t in g["terms"]:
        if t["id"] == tid:
            return t
    fail(EXIT_USAGE, f"没有这个术语 id：{tid}")
    raise SystemExit(EXIT_USAGE)


def cmd_set(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    t = find_term(g, args.id)
    if args.target is not None:
        t["target"] = args.target
    if args.category:
        t["category"] = args.category
    if args.status:
        t["status"] = args.status
    if args.aliases is not None:
        t["aliases"] = [a.strip() for a in args.aliases.split(",") if a.strip()]
    if args.notes is not None:
        t["notes"] = args.notes
    if args.confidence:
        t["confidence"] = args.confidence
    if t["target"]:
        t["letter"] = t["target"][0].upper() if t["target"][0].isascii() else (t.get("letter") or "")
        t["pinyin"] = pinyin_of(t["target"])
    if t["status"] == "approved" and not t.get("evidence_refs"):
        fail(EXIT_USAGE, f"{t['id']} 无 evidence_refs，不得 approved")
    g = refresh(book, g)
    save_glossary(book, g)
    info(f"{t['id']} {t['source']} → {t['target']} [{t['status']}] 词频 {t['frequency']}，revision={g['revision']}")
    return EXIT_OK


def cmd_import(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    pairs: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for target, sources in data.items():
            if isinstance(sources, str):
                sources = [sources]
            for s in sources:
                pairs.append((s, target))
    else:
        for row in data:
            pairs.append((row["source"], row["target"]))
    idx = {t["source"].lower(): t for t in g["terms"]}
    added, updated = 0, 0
    for source, target in pairs:
        t = idx.get(source.lower())
        if t:
            t["target"] = target
            t["status"] = "approved"
            t["pinyin"] = pinyin_of(target)
            updated += 1
        else:
            tid = f"T{len(g['terms']) + 1:04d}"
            g["terms"].append(
                {
                    "id": tid,
                    "source": source,
                    "target": target,
                    "aliases": [],
                    "category": guess_category(source),
                    "letter": (source[0].upper() if source else ""),
                    "pinyin": pinyin_of(target),
                    "first_section": None,
                    "frequency": 0,
                    "confidence": "medium",
                    "status": "approved",
                    "evidence_refs": [],
                    "notes": "imported",
                    "used_in_chunks": [],
                }
            )
            idx[source.lower()] = g["terms"][-1]
            added += 1
    g = refresh(book, g)
    save_glossary(book, g)
    info(f"import 完成：新增 {added}，更新 {updated}，revision={g['revision']}")
    return EXIT_OK


def cmd_terms_for_chunk(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    chunk = book.chunk_path(args.chunk)
    if not chunk.exists():
        fail(EXIT_USAGE, f"找不到块文件：{chunk}")
    text = chunk.read_text(encoding="utf-8").lower()
    top_n = int(g.get("high_frequency_top_n", 30))
    by_freq = sorted(g["terms"], key=lambda t: -int(t.get("frequency", 0)))[:top_n]

    picked = []
    for t in g["terms"]:
        surfaces = [t["source"]] + list(t.get("aliases") or [])
        if any(s and s.lower() in text for s in surfaces):
            picked.append(t)
    ids = {t["id"] for t in picked}
    for t in by_freq:
        if t["id"] not in ids:
            picked.append(t)
            ids.add(t["id"])

    print("| 原文 | 别名 | 译文 | 状态 |")
    print("|---|---|---|---|")
    for t in sorted(picked, key=lambda x: x["source"].lower()):
        alias = ", ".join(t.get("aliases") or []) or "—"
        target = t["target"] or "（待定）"
        print(f"| {t['source']} | {alias} | {target} | {t['status']} |")
    return EXIT_OK


def cmd_impact(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    t = find_term(g, args.id)
    old = t["target"]
    affected = list(t.get("used_in_chunks") or [])
    info(f"{t['id']} 《{t['source']}》：{old or '(空)'} → {args.target}")
    info(f"受影响块 {len(affected)} 个：{', '.join(affected[:20])}{' …' if len(affected) > 20 else ''}")
    if args.apply:
        t["target"] = args.target
        t["pinyin"] = pinyin_of(args.target)
        g = refresh(book, g)
        save_glossary(book, g)
        info(f"已改并刷新，revision={g['revision']}；下一步：run_state.py plan 查看需重译的块")
    else:
        info("（未写入。确认后加 --apply，或改完再 run_state.py plan）")
    return EXIT_OK


def cmd_index(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    terms = sorted([t for t in g["terms"] if t["target"] or t["status"] != "draft"], key=lambda x: x["source"].lower())

    def section_of(t):
        return (t.get("first_section") or "未定位")

    lines = ["# 术语索引（glossary index）", "", f"生成时间：{now()}　revision：{g.get('revision')}　条目：{len(terms)}", ""]

    lines += ["## 按章节", ""]
    by_sec = defaultdict(list)
    for t in terms:
        by_sec[section_of(t)].append(t)
    for sec in sorted(by_sec):
        lines += [f"### {sec}", "", "| 原文 | 译名 | 类别 | 词频 | 状态 |", "|---|---|---|---|---|"]
        for t in sorted(by_sec[sec], key=lambda x: x["source"].lower()):
            lines.append(f"| {t['source']} | {t['target'] or '—'} | {t['category']} | {t['frequency']} | {t['status']} |")
        lines.append("")

    lines += ["## 按首字母", ""]
    by_letter = defaultdict(list)
    for t in terms:
        by_letter[(t.get("letter") or "#").upper()].append(t)
    for letter in sorted(by_letter):
        names = "、".join(f"{t['source']}（{t['target'] or '待定'}）" for t in sorted(by_letter[letter], key=lambda x: x["source"].lower()))
        lines.append(f"- **{letter}**：{names}")
    lines.append("")

    if any(t.get("pinyin") for t in terms):
        lines += ["## 按拼音", ""]
        by_py = defaultdict(list)
        for t in terms:
            by_py[(t.get("pinyin") or "#")[:1]].append(t)
        for k in sorted(by_py):
            names = "、".join(f"{t['target']}（{t['source']}）" for t in sorted(by_py[k], key=lambda x: x.get("pinyin") or ""))
            lines.append(f"- **{k}**：{names}")
        lines.append("")

    write_text(book.glossary / "glossary-index.md", "\n".join(lines))
    write_term_sheet(book, terms)
    info(f"index 完成：glossary-index.md + term-sheet.xlsx（{len(terms)} 条）")
    return EXIT_OK


def write_term_sheet(book: Book, terms: list[dict]) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "术语表"
    headers = ["ID", "原文", "译名", "别名", "类别", "首字母", "拼音", "首现章节", "词频", "状态", "备注"]
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for t in sorted(terms, key=lambda x: (x.get("letter") or "", x["source"].lower())):
        ws.append([
            t["id"], t["source"], t["target"], ", ".join(t.get("aliases") or []),
            t["category"], t.get("letter") or "", t.get("pinyin") or "",
            t.get("first_section") or "", t["frequency"], t["status"], t.get("notes") or "",
        ])
    ws.freeze_panes = "A2"
    widths = [8, 34, 22, 26, 12, 8, 16, 16, 8, 10, 40]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[chr(64 + i)].width = w

    ws2 = wb.create_sheet("按章节索引")
    ws2.append(["章节", "原文", "译名"])
    for t in terms:
        ws2.append([t.get("first_section") or "未定位", t["source"], t["target"]])
    wb.save(book.glossary / "term-sheet.xlsx")


def cmd_prune(args) -> int:
    """剔除不该进术语表的候选（虚词/人名/期刊碎片），并写 decisions.md 留痕。"""
    book = Book(args.root)
    g = load_glossary(book)
    if args.all_draft:
        victims = [t for t in g["terms"] if t["status"] == "draft" and not t["target"]]
    else:
        ids = {i.strip() for i in (args.ids or "").split(",") if i.strip()}
        victims = [t for t in g["terms"] if t["id"] in ids]
    if not victims:
        info("没有可剔除的条目")
        return EXIT_OK
    keep = [t for t in g["terms"] if t not in victims]
    g["terms"] = keep
    save_glossary(book, g)

    dec = book.glossary / "decisions.md"
    lines = [f"\n## {now()} 剔除 {len(victims)} 条候选", f"理由：{args.reason}", ""]
    for t in sorted(victims, key=lambda x: -int(x.get("frequency", 0))):
        lines.append(f"- {t['id']}　{t['source']}（词频 {t.get('frequency', 0)}）")
    header = "" if dec.exists() else "# 术语裁决记录\n\n> 每次改动写清：谁改、依据、影响。\n"
    prev = dec.read_text(encoding="utf-8") if dec.exists() else ""
    dec.write_text(header + prev + "\n".join(lines) + "\n", encoding="utf-8")

    info(f"已剔除 {len(victims)} 条，剩余 {len(keep)} 条；记录写入 20-glossary/decisions.md")
    return EXIT_OK


def cmd_status(args) -> int:
    book = Book(args.root)
    g = load_glossary(book)
    total = len(g["terms"])
    by_status = Counter(t["status"] for t in g["terms"])
    no_target = sum(1 for t in g["terms"] if not t["target"])
    freq_total = sum(int(t.get("frequency", 0)) for t in g["terms"])
    approved_freq = sum(int(t.get("frequency", 0)) for t in g["terms"] if t["status"] in ("approved", "locked"))
    cov = (approved_freq / freq_total) if freq_total else 0.0
    info(f"术语 {total} 条：{dict(by_status)}；未填译名 {no_target}")
    info(f"已定稿词频覆盖 {cov:.1%}（阈值见 docx-spec.check.glossary_compliance_min）")
    info(f"revision={g.get('revision')}，structured high_frequency_top_n={g.get('high_frequency_top_n')}")
    return EXIT_OK


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="术语表 index 管理")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init"); p.add_argument("--root", required=True)
    p.add_argument("--top", type=int, default=300); p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("refresh"); p.add_argument("--root", required=True); p.set_defaults(func=cmd_refresh)

    p = sub.add_parser("set"); p.add_argument("--root", required=True); p.add_argument("--id", required=True)
    p.add_argument("--target"); p.add_argument("--category"); p.add_argument("--status")
    p.add_argument("--aliases"); p.add_argument("--notes"); p.add_argument("--confidence")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("import"); p.add_argument("--root", required=True); p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("index"); p.add_argument("--root", required=True); p.set_defaults(func=cmd_index)

    p = sub.add_parser("terms-for-chunk"); p.add_argument("--root", required=True)
    p.add_argument("--chunk", required=True); p.set_defaults(func=cmd_terms_for_chunk)

    p = sub.add_parser("impact"); p.add_argument("--root", required=True); p.add_argument("--id", required=True)
    p.add_argument("--target", required=True); p.add_argument("--apply", action="store_true")
    p.set_defaults(func=cmd_impact)

    p = sub.add_parser("status"); p.add_argument("--root", required=True); p.set_defaults(func=cmd_status)

    p = sub.add_parser("prune"); p.add_argument("--root", required=True)
    p.add_argument("--ids", default=None, help="逗号分隔的术语 id")
    p.add_argument("--all-draft", action="store_true", help="剔除所有未定译名的 draft 条目")
    p.add_argument("--reason", default="非术语（虚词/人名/期刊碎片）")
    p.set_defaults(func=cmd_prune)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
