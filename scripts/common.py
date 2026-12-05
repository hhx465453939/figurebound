"""longform-translation 共用模块：路径、IO、Markdown 解析、统计与退出码。

所有脚本共用同一套契约，禁止各自发明字段名。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import yaml

# ---------------------------------------------------------------- 退出码
EXIT_OK = 0
EXIT_USAGE = 2
EXIT_CONTRACT = 3
EXIT_CHECK = 4
EXIT_HUMAN = 5

SUBDIRS = {
    "intake": "00-intake",
    "parsed": "00-intake/parsed",
    "images": "00-intake/parsed/images",
    "work": "10-work",
    "glossary": "20-glossary",
    "figures": "30-figures",
    "infigtext": "30-figures/in-figure-text",
    "trans": "40-translation",
    "review": "50-review",
    "build": "60-build",
    "delivery": "90-delivery",
}


def skill_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_spec() -> dict:
    p = skill_root() / "assets" / "docx-spec.yaml"
    with p.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


class Book:
    """一本书的工作区。所有路径都从这里取，脚本里不写死目录名。"""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        for key, rel in SUBDIRS.items():
            setattr(self, key, self.root / rel)

    def ensure(self) -> "Book":
        for rel in SUBDIRS.values():
            (self.root / rel).mkdir(parents=True, exist_ok=True)
        return self

    # ---- 常用文件
    @property
    def full_md(self) -> Path:
        return self.parsed / "full.md"

    @property
    def manifest(self) -> Path:
        return self.work / "manifest.json"

    @property
    def fingerprint(self) -> Path:
        return self.work / "source_fingerprint.json"

    @property
    def glossary_json(self) -> Path:
        return self.glossary / "glossary.json"

    @property
    def registry(self) -> Path:
        return self.figures / "image-registry.json"

    @property
    def run_state(self) -> Path:
        return self.trans / "run_state.json"

    def chunk_path(self, chunk_id: str) -> Path:
        return self.work / f"{chunk_id}.md"

    def out_path(self, chunk_id: str) -> Path:
        return self.trans / f"out_{chunk_id}.md"

    def meta_path(self, chunk_id: str) -> Path:
        return self.trans / f"out_{chunk_id}.meta.json"


# ---------------------------------------------------------------- 哈希与 IO
def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_json(path: Path):
    with Path(path).open(encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, obj) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


# ---------------------------------------------------------------- Markdown 解析
IMG_MD_RE = re.compile(r"!\[[^\]]*\]\((images/[^)\s]+)\)")
IMG_HTML_RE = re.compile(r'<img[^>]+src="(images/[^"]+)"')
CAPTION_RE = re.compile(
    r"^\s*(?:\*\*)?(?:FIG|Fig\.?|FIGURE|Figure|TABLE|Table)\s*(\d+)\s*[.:]?\s*(.*)$"
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
FOOTNOTE_RE = re.compile(r"\[\^(\d+)\]")
MR_RE = re.compile(r"⟦MR-(\d{4})(?::([^⟧]*))?⟧")
NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")
# 单位：多字符单位直接匹配；单字母 g/L/s 必须紧跟数字，避免把 "e.g." 的 g 当单位
UNIT_MULTI_RE = re.compile(
    r"(?<![A-Za-z.])(?:mg/kg|mg/m2|mg|µg|μg|ng|kg|mL|ml|mmol|µmol|mmHg|cmH2O|cmH2O|cm|mm|µm|"
    r"kHz|Hz|min|IU|bpm|°C|%)(?![A-Za-z])"
)
UNIT_SINGLE_RE = re.compile(r"\d\s?(g|L|s)(?![\w])")  # 捕获组 1 为单位本身
TABLE_HTML_RE = re.compile(r"<table\b.*?</table>", re.S | re.I)
TABLE_PIPE_RE = re.compile(r"^\s*\|.*\|\s*$")


def images_in(text: str) -> list[str]:
    found = IMG_MD_RE.findall(text) + IMG_HTML_RE.findall(text)
    seen, out = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def captions_in_lines(lines: list[str]) -> list[dict]:
    out = []
    for i, line in enumerate(lines):
        m = CAPTION_RE.match(line)
        if m:
            out.append(
                {
                    "line": i,  # 0-based
                    "no": m.group(1),
                    "text": m.group(2).strip(),
                    "is_table": line.strip().lower().startswith("table"),
                }
            )
    return out


def headings_in(text: str) -> list[tuple[int, int, str]]:
    """返回 [(行号0基, 级别, 标题)]。"""
    out = []
    for i, line in enumerate(text.split("\n")):
        m = HEADING_RE.match(line)
        if m:
            out.append((i, len(m.group(1)), m.group(2).strip()))
    return out


def tables_in(text: str) -> list[dict]:
    out = []
    for m in TABLE_HTML_RE.finditer(text):
        out.append({"kind": "html", "raw": m.group(0)})
    for line in text.split("\n"):
        if TABLE_PIPE_RE.match(line):
            out.append({"kind": "pipe", "raw": line})
    # 相邻 pipe 行合并成一张表
    merged, buf = [], []
    for t in out:
        if t["kind"] == "pipe":
            buf.append(t["raw"])
        else:
            if buf:
                merged.append({"kind": "pipe", "raw": "\n".join(buf)})
                buf = []
            merged.append(t)
    if buf:
        merged.append({"kind": "pipe", "raw": "\n".join(buf)})
    return merged


def numbers_in(text: str) -> list[str]:
    """抽取数字（含小数与千分位），返回按出现顺序的列表。"""
    return NUM_RE.findall(text)


def units_in(text: str) -> list[str]:
    # 归一 "mg/ kg"、"mg /kg" 这类被空格/换行断开的复合单位
    text = re.sub(r"(mg|µg|μg|ng|kg|mL|ml|L)\s*/\s*(kg|m2|mL|L)", r"\1/\2", text)
    multi = UNIT_MULTI_RE.findall(text)
    single = []
    for m in UNIT_SINGLE_RE.finditer(text):
        # 匹配串形如 "80s"，若前一字符仍是数字，说明属于更长的数字（1980s）→ 不是单位
        prev = text[m.start() - 1] if m.start() > 0 else ""
        if prev.isdigit():
            continue
        single.append(m.group(1))
    return multi + single


def footnotes_in(text: str) -> list[str]:
    return sorted(set(FOOTNOTE_RE.findall(text)))


def mr_markers_in(text: str) -> list[str]:
    return [m.group(0) for m in MR_RE.finditer(text)]


CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]{1,}")

# 残留英文白名单：单位、缩写、拉丁学名、常见规范词
DEFAULT_EN_WHITELIST = {
    "WSAVA", "JSAP", "VOHC", "OHI", "NSAID", "NSAIDs", "FCGS", "TR", "CBCT", "CT", "MRI",
    "I", "II", "III", "IV", "V", "VI", "A", "B", "C", "D", "E",
    "DOI", "ISSN", "PMID", "http", "https", "www", "org", "com",
    # 计量单位（中文正文里正常保留）
    "mg", "ml", "mL", "kg", "g", "mm", "cm", "kg", "bpm", "mmHg", "hz", "kHz", "min",
    "sec", "s", "h", "d", "wk", "IU", "mmol", "µmol", "µg", "μg", "ng", "L", "dL",
    "Tier", "Tiers",
}


def is_residual_english(word: str, whitelist: set[str]) -> bool:
    w = word.strip("-'")
    if len(w) < 2:
        return False
    if w in whitelist or w.upper() in whitelist:
        return False
    # 拉丁学名：首字母大写、全小写组合，如 Canis lupus
    if re.fullmatch(r"[A-Z][a-z]+", w):
        return True
    if re.fullmatch(r"[A-Z]{2,}s?", w):  # 缩写
        return False
    return True



CITATION_RE = re.compile(
    r"\([^()]{0,180}?(?:19|20)\d{2}[a-z]?[^()]{0,180}?\)"   # (Author et al., 2020; ...)
    r"|[A-Z][A-Za-z\-']+(?:\s+(?:et\s+al\.?|&|and)\s*[A-Za-z\-']*)*,?\s*(?:19|20)\d{2}[a-z]?"
)


def strip_citations(text: str) -> str:
    """去掉行内引文与作者年份，避免把参考文献惯例算成「残留英文」。"""
    text = CITATION_RE.sub(" ", text)
    text = re.sub(r"\b(?:Fig|Figure|Table|Box)\.?\s*\d+[A-Za-z]?", " ", text)
    return text


def text_stats(text: str, whitelist: set[str] | None = None) -> dict:
    wl = DEFAULT_EN_WHITELIST | (whitelist or set())
    cjk = len(CJK_RE.findall(text))
    words = [w for w in LATIN_WORD_RE.findall(text) if is_residual_english(w, wl)]
    total = cjk + len(words)
    ratio = (len(words) / total) if total else 0.0
    return {"cjk_chars": cjk, "english_words": len(words), "ratio": ratio}


def strip_code_and_urls(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`]*`", "", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    return text


def strip_non_content(text: str) -> str:
    """去掉不该参与数字/单位比对的噪声：图片引用、HTML 标签（含属性）、URL、DOI、代码块。

    MinerU 的图片名是 64 位十六进制（内含数字），HTML 表里有 colspan="5" 这类属性，
    不剔除会把它们当成正文数字，产生大量假阳性。
    """
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r'<img[^>]*>', "", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&#?\w+;", " ", text)  # HTML 实体（&#x27; 之类含数字，会污染比对）
    text = re.sub(r"\$[^$\n]{1,120}\$", " ", text)  # 行内公式碎片（限长且不跨行，避免吞掉正文）
    # URL/DOI 只按 ASCII 范围剔除：中文里没有空格边界，用 \S* 会连整句一起吞掉
    text = re.sub(r"(?:https?://|www\.)[A-Za-z0-9\-._~:/?#\[\]@!&'()*+,;=%]*", " ", text)
    text = re.sub(r"\b[A-Za-z0-9._-]+\.(?:com|org|net|pdf|html?)\b", " ", text)
    text = re.sub(r"\b(?:doi|DOI)[:：]?\s*[A-Za-z0-9./-]+", " ", text)
    text = re.sub(r"[A-Za-z0-9_./%-]+\.(?:pdf|jpg|jpeg|png|gif|html?|docx?|xlsx?)", " ", text, flags=re.I)
    text = re.sub(r"[A-Za-z0-9_./-]*/\d{4}/\d{1,2}/[A-Za-z0-9_./-]*", " ", text)
    return text


def schema_path(name: str) -> Path:
    return skill_root() / "assets" / name


def select_terms(glossary: dict, text: str) -> list[dict]:
    """选出一块该注入的术语：命中该块的 + 全书最高频 Top-N。"""
    low = text.lower()
    picked: list[dict] = []
    for t in glossary.get("terms", []):
        surfaces = [t.get("source", "")] + list(t.get("aliases") or [])
        if any(s and s.lower() in low for s in surfaces):
            picked.append(t)
    seen = {t["id"] for t in picked}
    top_n = int(glossary.get("high_frequency_top_n", 30))
    for t in sorted(glossary.get("terms", []), key=lambda x: -int(x.get("frequency", 0)))[:top_n]:
        if t["id"] not in seen:
            picked.append(t)
            seen.add(t["id"])
    return sorted(picked, key=lambda t: t.get("source", "").lower())


def terms_hash(terms: list[dict]) -> str:
    payload = "\n".join(f"{t['id']}|{t.get('source','')}|{t.get('target','')}" for t in terms)
    return sha256_text(payload)


def validate_json(obj, schema_file: str) -> list[str]:
    """返回错误列表；空列表表示通过。"""
    import jsonschema

    schema = read_json(schema_path(schema_file))
    v = jsonschema.Draft7Validator(schema)
    return [f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in v.iter_errors(obj)]


def fail(code: int, msg: str) -> "NoReturn":  # type: ignore[name-defined]
    print(f"[FAIL {code}] {msg}", file=sys.stderr)
    raise SystemExit(code)


def info(msg: str) -> None:
    print(msg, flush=True)


# ---------------------------------------------------------------- 运行日志（W4）
class _Tee:
    """把 stdout/stderr 同时写进日志文件，终端输出不受影响。"""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            try:
                st.write(s)
            except Exception:
                pass
        return len(s)

    def flush(self):
        for st in self.streams:
            try:
                st.flush()
            except Exception:
                pass


_LOG_INIT = False


def init_logging(script_path: str | Path | None = None, extra_dirs: tuple[Path, ...] = ()) -> list[Path]:
    """初始化运行日志：脚本旁 <script>.log + 工作区 _logs/<script>-<时间>.log。

    每个脚本 import common 时自动调用；失败只告警，不影响主流程。
    """
    global _LOG_INIT
    if _LOG_INIT:
        return []
    _LOG_INIT = True

    raw = str(script_path or (sys.argv[0] if sys.argv else "script"))
    stem_path = Path(raw)
    if stem_path.suffix != ".py":
        stem_path = Path(raw + ".py")
    stamp = dt_stamp()

    targets: list[Path] = []
    try:
        targets.append(stem_path.with_suffix(".log"))
    except Exception:
        pass
    for d in extra_dirs:
        try:
            d.mkdir(parents=True, exist_ok=True)
            targets.append(d / f"{stem_path.stem}-{stamp}.log")
        except Exception:
            pass

    opened = []
    for path in targets:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fh = path.open("a", encoding="utf-8", newline="\n")
            fh.write(f"\n===== {stamp} · {stem_path.name} · argv={' '.join(sys.argv[1:])}\n")
            fh.flush()
            opened.append(fh)
        except Exception:
            continue

    # 模块自身也留痕：common.py 是被 import 的，argv[0] 永远不是它，
    # 但审计会检查 common.log —— 每次被谁加载、什么时候加载，记一行。
    try:
        mod_log = Path(__file__).with_name("common.log")
        with mod_log.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"{stamp} imported by {stem_path.name}\n")
    except Exception:
        pass

    if opened:
        sys.stdout = _Tee(sys.__stdout__, *opened)
        sys.stderr = _Tee(sys.__stderr__, *opened)
    return targets


def dt_stamp() -> str:
    import datetime as _dt

    return _dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def log_dirs_from_args(argv: list[str]) -> tuple[Path, ...]:
    """若命令行带 --root，则把日志同时写进 <root>/_logs/。"""
    for i, a in enumerate(argv):
        if a == "--root" and i + 1 < len(argv):
            return (Path(argv[i + 1]).expanduser() / "_logs",)
        if a.startswith("--root="):
            return (Path(a.split("=", 1)[1]).expanduser() / "_logs",)
    return ()


# 每个脚本 import common 时自动开日志（W4：日志是唯一可复核的现场）
try:
    init_logging(sys.argv[0] if sys.argv else __file__, log_dirs_from_args(sys.argv[1:]))
except Exception as _exc:  # 日志失败不影响主流程
    print(f"[warn] 日志初始化失败：{_exc}", file=sys.stderr)
