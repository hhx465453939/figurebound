"""自检：在临时目录造一本迷你书，跑通全链路，并逐个注入缺陷证明核查能红。

用法：python scripts/selftest.py [--keep]

断言（全部必须成立）：
  B1 基线：ingest→figmap→glossary→翻译→record→check 全绿
  B2 交付：build_docx + package 出六件套，check --docx 通过
  D1 删一个 out_chunk           → chunk_coverage 报 fail（退出码 4）
  D2 改一个数字                 → number_mismatch 报 fail
  D3 删正文 MR 标记             → mr_consistency 报 fail
  D4 改术语译名不重译           → glossary_compliance 报 fail，run_state plan 报 stale
  D5 删 DOCX                    → docx_exists 报 fail
  D6 换源文件                   → ingest 退出码 3（指纹不符）
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
RESULTS: list[tuple[str, bool, str]] = []

SOURCE_MD = """# 第一章 口腔解剖

牙吸收（tooth resorption）是小动物最常见的牙科问题之一。患猫常表现为进食困难，
临床上以 0.1 mg/kg 的剂量给药，每日两次，连续 7 天。

评估分级采用 Tier 1、Tier 2 与 Tier 3 三层体系，其中 Tier 3 为最高标准[^1]。

![](images/fig1.png)

FIG 1. (A) Dog skull lateral view. (B) Cat skull lateral view.

影像学判读需注意根尖周透射区（periapical radiolucency）。

# 第二章 治疗

牙周治疗（periodontal therapy）包括洁治与抛光。麻醉前评估要求心率 60-180 bpm，
收缩压不低于 90 mmHg。

![](images/fig2.png)

FIG 2. Periodontal probing depth chart.

| 分级 | 探诊深度 | 处理 |
|---|---|---|
| 1 | 1-2 mm | 洁治 |
| 2 | 3-4 mm | 洁治+抛光 |
| 3 | >5 mm | 手术 |

[^1]: Tier 体系见 WSAVA 指南。
"""

TRANS_TEMPLATE = """## 第{idx}块（译文）

本块译文的固定内容：牙吸收、牙周治疗、Tier 体系。数字与单位照原文：{numbers}
脚注标记：{footnotes}
{markers}
"""


def run(args: list[str], cwd: Path | None = None) -> tuple[int, str]:
    p = subprocess.run([PY, *args], capture_output=True, text=True, encoding="utf-8", cwd=str(cwd) if cwd else None)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail if not ok else ''}")


def make_images(root: Path) -> None:
    from PIL import Image

    root.mkdir(parents=True, exist_ok=True)
    for name in ("fig1.png", "fig2.png"):
        noise = os.urandom(600 * 400 * 3)
        Image.frombytes("RGB", (600, 400), noise).save(root / name, quality=95)


def build_book(tmp: Path) -> tuple[Path, Path]:
    work = tmp / "book"
    src = tmp / "source.md"
    src.write_text(SOURCE_MD, encoding="utf-8")
    # 图片必须与源 md 同级 images/ 目录（ingest 会整体拷入 00-intake/parsed/images）
    make_images(tmp / "images")
    return work, src


def read_manifest(work: Path) -> dict:
    return json.loads((work / "10-work" / "manifest.json").read_text(encoding="utf-8"))


UNITS = {"mg", "kg", "mm", "ml", "mL", "mmHg", "bpm", "cm", "min", "h", "s", "Hz", "kHz", "g", "L", "IU"}


def pseudo_translate(src: str, mapping: dict, markers: list[str]) -> str:
    """把英文词逐个替换为「译」，但保留数字、单位、脚注、图片引用、表格结构。

    这样数字/单位的出现次数与源块完全一致，可用于验证 number_mismatch 的灵敏度。
    """
    out = src
    pairs = sorted(
        ((en, zh) for zh, ens in mapping.items() for en in ens),
        key=lambda p: -len(p[0]),
    )
    for en, zh in pairs:
        out = re.sub(re.escape(en), zh, out, flags=re.I)

    def repl(m):
        w = m.group(0)
        if w in UNITS or w.lower() in {u.lower() for u in UNITS} or (w.isupper() and len(w) <= 6):
            return w
        return "译"

    lines = []
    for line in out.split("\n"):
        s = line.strip()
        if s.startswith("![") or s.startswith("|") or s.startswith("[^") or s.startswith("<"):
            lines.append(line)
            continue
        lines.append(re.sub(r"[A-Za-z][A-Za-z\-']+", repl, line))
    text = "\n".join(lines)
    if markers:
        text += "\n" + " ".join(f"图内标注见 ⟦{m}⟧" for m in markers) + "\n"
    return text


def translate_all(work: Path, mapping: dict | None = None) -> None:
    mapping = mapping or {}
    manifest = read_manifest(work)
    reg_path = work / "30-figures" / "image-registry.json"
    by_chunk: dict[str, list[str]] = {}
    if reg_path.exists():
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        for f in reg["figures"]:
            if f.get("mr_id"):
                for cid in f.get("chunks") or []:
                    by_chunk.setdefault(cid, []).append(f["mr_id"])
    for ch in manifest["chunks"]:
        cid = ch["id"]
        src = (work / "10-work" / f"{cid}.md").read_text(encoding="utf-8")
        text = pseudo_translate(src, mapping, sorted(by_chunk.get(cid, [])))
        (work / "40-translation" / f"out_{cid}.md").write_text(text, encoding="utf-8")
        run([str(HERE / "run_state.py"), "record", "--root", str(work), "--chunk", cid])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)
    tmp = Path(tempfile.mkdtemp(prefix="lft-selftest-"))
    print(f"临时工作区：{tmp}")
    try:
        work, src = build_book(tmp)
        S = lambda n: str(HERE / n)  # noqa: E731

        # ---------- B1 基线
        code, out = run([S("ingest.py"), "--src", str(src), "--root", str(work), "--title", "自检书"])
        check("B1.1 ingest", code == 0, out[-400:])
        code, out = run([S("figmap.py"), "build", "--root", str(work), "--assume-none-photos"])
        check("B1.2 figmap", code == 0, out[-400:])
        reg_path = work / "30-figures" / "image-registry.json"
        if not reg_path.exists():
            print("自检中止：figmap 未产出注册表")
            return 1
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
        mr_ids = [m["mr_id"] for m in reg["manual_review"] if m["state"] == "open"]

        code, out = run([S("glossary.py"), "init", "--root", str(work), "--top", "50"])
        check("B1.3 glossary init", code == 0, out[-400:])
        mapping = {"牙吸收": ["tooth resorption"], "牙周治疗": ["periodontal therapy"], "第1层级": ["Tier 1"]}
        mapping_file = tmp / "mapping.json"
        mapping_file.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        code, out = run([S("glossary.py"), "import", "--root", str(work), "--file", str(mapping_file)])
        check("B1.4 glossary import", code == 0, out[-400:])
        code, out = run([S("glossary.py"), "index", "--root", str(work)])
        check("B1.5 glossary index", code == 0, out[-400:])

        translate_all(work, mapping)
        for mr in mr_ids:
            run([S("figmap.py"), "resolve", "--root", str(work), "--mr", mr, "--note", "自检：保留原图，图题加注"])

        code, out = run([S("check_spec.py"), "--root", str(work)])
        check("B1.6 check_spec 基线全绿", code == 0, out[-1200:])

        # ---------- B2 构建
        code, out = run([S("build_docx.py"), "--root", str(work), "--title", "自检书"])
        check("B2.1 build_docx", code == 0, out[-800:])
        code, out = run([S("check_spec.py"), "--root", str(work), "--docx"])
        check("B2.2 check --docx", code == 0, out[-900:])
        code, out = run([S("package.py"), "--root", str(work), "--title", "自检书", "--disclaimer-medical"])
        check("B2.3 package 六件套", code == 0, out[-900:])
        delivery = work / "90-delivery"
        expect = [
            "自检书_中文版.docx", "自检书_翻译说明.docx", "自检书_术语表.xlsx",
            "自检书_图表与人工核对清单.md", "自检书_核查报告.json", "自检书_交付验收单.md",
        ]
        missing = [e for e in expect if not (delivery / e).exists()]
        check("B2.4 六件套齐", not missing, f"缺 {missing}")

        # ---------- D1 删一块译文
        manifest = read_manifest(work)
        victim = manifest["chunks"][0]["id"]
        backup = (work / "40-translation" / f"out_{victim}.md").read_text(encoding="utf-8")
        (work / "40-translation" / f"out_{victim}.md").unlink()
        code, out = run([S("check_spec.py"), "--root", str(work)])
        rep = json.loads((work / "50-review" / "r1-machine.json").read_text(encoding="utf-8"))
        hit = [c for c in rep["checks"] if c["id"] == "chunk_coverage" and not c["ok"]]
        check("D1 删译文 → chunk_coverage 红", code == 4 and bool(hit), out[-500:])
        (work / "40-translation" / f"out_{victim}.md").write_text(backup, encoding="utf-8")

        # ---------- D2 改数字
        target = work / "40-translation" / f"out_{victim}.md"
        orig = target.read_text(encoding="utf-8")
        target.write_text(orig.replace("0.1 mg/kg", "1 mg/kg", 1), encoding="utf-8")
        code, out = run([S("check_spec.py"), "--root", str(work)])
        rep = json.loads((work / "50-review" / "r1-machine.json").read_text(encoding="utf-8"))
        hit = [c for c in rep["checks"] if c["id"] == "number_mismatch" and not c["ok"]]
        check("D2 改剂量 → number_mismatch 红", code == 4 and bool(hit), out[-500:])
        target.write_text(orig, encoding="utf-8")

        # ---------- D3 删 MR 标记（挑一个确实含标记的块）
        mr_cid, mr_tok = None, None
        for ch in read_manifest(work)["chunks"]:
            t = (work / "40-translation" / f"out_{ch['id']}.md").read_text(encoding="utf-8")
            m = re.search(r"⟦MR-\d{4}(?::[^⟧]*)?⟧", t)
            if m:
                mr_cid, mr_tok = ch["id"], m.group(0)
                break
        if mr_cid:
            p = work / "40-translation" / f"out_{mr_cid}.md"
            keep = p.read_text(encoding="utf-8")
            p.write_text(keep.replace(mr_tok, "", 1), encoding="utf-8")
            code, out = run([S("check_spec.py"), "--root", str(work)])
            rep = json.loads((work / "50-review" / "r1-machine.json").read_text(encoding="utf-8"))
            hit = [c for c in rep["checks"] if c["id"] == "mr_consistency" and not c["ok"]]
            check("D3 删 MR 标记 → mr_consistency 红", code == 4 and bool(hit), out[-500:])
            p.write_text(keep, encoding="utf-8")
        else:
            check("D3 删 MR 标记 → mr_consistency 红", False, "自检样本没产生 MR，检查题注是否含 (A)")

        # ---------- D4 术语改译名不重译
        g = json.loads((work / "20-glossary" / "glossary.json").read_text(encoding="utf-8"))
        term = next((t for t in g["terms"] if t["target"] == "牙吸收"), None)
        if term:
            code, out = run([S("glossary.py"), "impact", "--root", str(work), "--id", term["id"],
                             "--target", "牙齿吸收", "--apply"])
            code2, out2 = run([S("check_spec.py"), "--root", str(work)])
            rep = json.loads((work / "50-review" / "r1-machine.json").read_text(encoding="utf-8"))
            hit = [c for c in rep["checks"] if c["id"] == "glossary_compliance" and not c["ok"]]
            code3, out3 = run([S("run_state.py"), "plan", "--root", str(work), "--json"])
            plan = json.loads(out3[out3.find("{"):]) if "{" in out3 else {"todo": []}
            stale = [r for r in plan.get("todo", []) if r["reason"] in ("glossary_changed", "untracked")]
            check("D4 改术语 → glossary_compliance 红 + plan 列受影响块",
                  code2 == 4 and bool(hit) and bool(stale), out2[-600:] + out3[-300:])
            # 复原
            run([S("glossary.py"), "impact", "--root", str(work), "--id", term["id"], "--target", "牙吸收", "--apply"])
            for ch in read_manifest(work)["chunks"]:
                run([S("run_state.py"), "record", "--root", str(work), "--chunk", ch["id"]])
        else:
            check("D4 改术语 → glossary_compliance 红", False, "术语表里找不到「牙吸收」")

        # ---------- D5 删 DOCX
        docx_backup = work / "60-build" / "book.docx"
        tmp_docx = tmp / "book.docx.bak"
        shutil.copy2(docx_backup, tmp_docx)
        docx_backup.unlink()
        code, out = run([S("check_spec.py"), "--root", str(work), "--docx"])
        rep = json.loads((work / "50-review" / "r1-machine.json").read_text(encoding="utf-8"))
        hit = [c for c in rep["checks"] if c["id"] == "docx_exists" and not c["ok"]]
        check("D5 删 DOCX → docx_exists 红", code == 4 and bool(hit), out[-400:])
        shutil.copy2(tmp_docx, docx_backup)

        # ---------- D6 换源文件
        src.write_text(SOURCE_MD + "\n补充一句导致源变更。\n", encoding="utf-8")
        code, out = run([S("ingest.py"), "--src", str(src), "--root", str(work)])
        check("D6 换源 → 退出码 3（指纹不符）", code == 3, out[-400:])

    finally:
        if args.keep:
            print(f"保留临时目录：{tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n自检结果：{passed}/{len(RESULTS)} 通过")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  - 未通过：{name}")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
