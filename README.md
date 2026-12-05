<div align="center">

<img src="assets/hero.svg" alt="Figurebound · 图钉" width="100%">

<br>

**翻整本书，不丢一张图。**
把「译一本书」变成一条有闸门、有留痕、可续跑的产线。

[![skill](https://img.shields.io/badge/agent%20skill-DSH%20%C2%B7%20Claude%20Code%20%C2%B7%20Codex-14161A?style=flat-square)](#-快速开始)
[![python](https://img.shields.io/badge/python-3.9%2B-B23A2E?style=flat-square)](https://www.python.org/)
[![platform](https://img.shields.io/badge/platform-Windows%20%C2%B7%20macOS%20%C2%B7%20Linux-8C8F8A?style=flat-square)](#-边界)
[![license](https://img.shields.io/badge/license-MIT-14161A?style=flat-square)](LICENSE)
[![selftest](https://github.com/hhx465453939/figurebound/actions/workflows/selftest.yml/badge.svg)](https://github.com/hhx465453939/figurebound/actions/workflows/selftest.yml)

</div>

---

## 01 ｜ 它治什么病

长文档翻译翻车，几乎不是「句子译得不好」，而是这三件事：

| 失败模式 | 你看到的现象 | 图钉怎么处理 |
|---|---|---|
| **图跑了** | 图 1 只剩半个版面，B 面板跑到两节之后；题注贴在错图上 | 图与图题由 **PDF 版面坐标**配对，正文只写 `[[FIG:n]]` 占位符，图按单元回填 |
| **术语漂移** | 同一概念三种译法：牙吸收 / 牙齿吸收 / 牙重吸收 | 术语表带 id、别名、词频、首现位置、被哪些块用过；改一条术语，精确算出要重译的块 |
| **无法验收** | 「译完了」但没法证明：缺块、数字被改、剂量写错 | 16 项机器核查，断言能红：`0.1 mg/kg` 改成 `1 mg/kg` 必挂 |

> 核心一句：**文字可以重译，图一旦错位，读者就再也信不过这份译稿。**

## 02 ｜ 快速开始

把下面这段**原样复制**给你的 agent（DSH / Claude Code / Codex 均可）：

```text
请把这个仓库安装到你的全局 skill 目录，并完成自检：
https://github.com/hhx465453939/figurebound

安装位置：~/.claude/skills/figurebound（DSH 与 Claude Code 读这里）；
若你用 Codex/Cursor，改装到 ~/.agents/skills/figurebound。

装好后：
1. 运行 python scripts/selftest.py，把 16 项自检结果发我
2. 告诉我它支持哪些输入格式、翻译一本 PDF 书需要哪些前置条件
3. 不要现在开始翻译，等我给书
```

装完它会回你自检结果（16/16 通过才算装对）。之后翻译只需再说一句：

```text
用 figurebound 翻译 E:\books\某本书.pdf 到中文，输出 DOCX 六件套，
图片必须从原 PDF 抽取、不裁剪，图题译成中文。
```

<details>
<summary><b>不想让 agent 装？手动三步</b></summary>

```bash
# 1. 取
git clone https://github.com/hhx465453939/figurebound ~/.claude/skills/figurebound

# 2. 验（必须 16/16）
cd ~/.claude/skills/figurebound && python scripts/selftest.py

# 3. 用（一句话即可，脚本也可单独跑）
python scripts/ingest.py --src book.pdf --root work/book
```
</details>

## 03 ｜ 它怎么跑

```mermaid
flowchart LR
  A[PDF / DOCX<br/>唯一权威输入] --> B[S0 受理体检]
  B --> C[S1 解析<br/>MinerU 或 PyMuPDF]
  B --> D[S1.5 图文分离<br/>PDF 原生坐标]
  C --> E[S2 分块 + SHA-256 清单]
  D --> F[figure.json<br/>图单元 / 面板 / 锚点]
  E --> G[S3 术语表 index]
  G --> H[S4 并行翻译<br/>批内 6 并发]
  F --> I[正文 [[FIG:n]] 占位符]
  H --> I
  I --> J[S5 四轮核查<br/>16 项机器断言]
  J --> K[S6 DOCX 构建<br/>图按单元回填]
  K --> L[S7 交付六件套]
  style A fill:#14161A,color:#F6F3EC,stroke:none
  style D fill:#B23A2E,color:#F6F3EC,stroke:none
  style J fill:#B23A2E,color:#F6F3EC,stroke:none
```

**关键分叉**：文字走解析器（MinerU/PyMuPDF 都行），**图只走 PDF 原生坐标**。
两件事分开做，是因为解析器擅长还原文字，却不保证图的归属——同一版面的 A/B 面板常被拆开、按阅读顺序塞到别处。

## 04 ｜ 16 项机器核查

| 类别 | 查什么 | 挂掉意味着 |
|---|---|---|
| 源与结构 | 分块拼回 == 源文、每块 1:1 非空、脚注守恒、标题不跳级、表格行列完整 | 有人改过块，或有块没译 |
| 数字 | 数字/剂量一致、单位一致（含「20 万 → 200000」折算） | 剂量被改写 —— 医学稿这里必须挂 |
| 语言 | 术语合规率、残留英文率 | 术语漂移，或整段漏译 |
| **图文** | 占位符↔图单元 1:1、无解析器残留图、原图齐全、**图序与 PDF 页序一致** | 图跑到了别的章节 |
| 人工位 | MR 标记三处一致、未决项清零 | 图内英文没交代清楚 |

> 这四项「图文核查」是踩坑换来的：曾经 12 项全绿，成品却从图 1 就错位——
> **存在性合格，不等于归属正确。**

## 05 ｜ 你会拿到什么

| 交付件 | 内容 |
|---|---|
| `书名_中文版.docx` | 正文、图、表、可更新目录、黄色高亮 MR 批注 |
| `书名_翻译说明.docx` | 翻译原则、已知偏差、豁免理由、医学免责声明 |
| `书名_术语表.xlsx` | 术语 + 章节/音序索引 |
| `书名_图表清单.md` | 逐图单元：页码、面板数、中英题注、缺图清单 |
| `书名_核查报告.json` | 16 项核查明细与阈值 |
| `书名_交付验收单.md` | 逐条 AC 打勾、签字位 |

## 06 ｜ 仓库结构

```text
figurebound/
├── SKILL.md                  # 工作流本体：阶段、闸门、标准 IO、退出码
├── scripts/                  # 16 个 CLI + 1 个共用模块，全部可单跑
│   ├── pdf_figures.py        #   S1.5 PDF 原生图文分离（不裁剪）
│   ├── apply_figures.py      #   散图 → [[FIG:n]] 占位符
│   ├── ingest.py figmap.py glossary.py run_state.py
│   ├── check_spec.py         #   16 项核查
│   ├── build_docx.py package.py
│   └── selftest.py           #   16 项断言（证明核查能红）
├── assets/                   # schema + 输出规格（字体白名单在这里）
└── references/               # 阶段细则 / 交付前人工检查清单
```

## 07 ｜ 三个设计取舍

1. **图只从 PDF 来**。解析器的图一律不用于产物；只允许「换容器」（Word 不认的编码转标准 JPEG，像素与宽高不变，原字节另存溯源）。
2. **不依赖 Calibre / Pandoc**。DOCX 用 `python-docx` 直接构建，样式由 YAML 驱动，跨平台一致。
3. **字体只认四款**：中文 宋体/微软雅黑，英文 Times New Roman/Arial。别的字体在不同机器上极易缺失，排版直接崩——不在白名单就自动回退并告警。

## 08 ｜ 边界

- **纯扫描件**：不做 OCR。先用 OCR/MinerU 产出带文本层的 PDF，再进流程。
- **图内英文**：默认不重绘（保留原图 + 中文图题），逐图标 `⟦MR-xxxx⟧` 交人工确认。
- **版式**：适合「章节 + 图 + 三线表」的书稿；跨页浮动图、复杂分栏、脚注自动编号不支持。
- **长书**：90 块量级实测约半小时（并发 6），中断可续跑。

## 09 ｜ FAQ

**Q：能翻成英文或其他语言吗？**
能。目标语言是参数，中文是默认。

**Q：必须用 MinerU 吗？**
不必须。文字解析器可换（MinerU / Marker / PyMuPDF 兜底）；图始终走 PDF 原生。

**Q：能只翻一章吗？**
可以。`ingest.py` 支持只分块指定章节，核查与构建对部分块同样有效。

---

<div align="center" style="color:#8C8F8A">· · ·</div>

# Figurebound

**Translate a whole book. Lose no figure.**

Figurebound is an agent skill for translating long documents and whole books into another language while keeping every figure bound to its caption. Text goes through a parser; **figures come only from the original PDF's layout coordinates** — because parsers routinely split a multi-panel plate and re-linearize it somewhere else.

## What it fixes

| Failure | Symptom | How Figurebound handles it |
|---|---|---|
| Figures drift | Panel B lands two sections later; caption sticks to the wrong image | Figure↔caption pairing by PDF geometry; body text carries `[[FIG:n]]` placeholders only |
| Terminology drift | Three translations for one term | Glossary with id, aliases, frequency, first occurrence, and per-chunk usage; editing one term lists exactly the chunks to re-translate |
| Unverifiable | "Done", but nobody can prove chunk coverage, numbers, or dosage | 16 machine checks whose assertions actually fail when they should |

## Quick start

Copy this to your agent (DSH / Claude Code / Codex):

```text
Install this repository as a global agent skill, then self-check it:
https://github.com/hhx465453939/figurebound

Skill root: ~/.claude/skills/figurebound  (DSH, Claude Code)
Codex / Cursor: ~/.agents/skills/figurebound

After installing:
1. Run `python scripts/selftest.py` and report all 16 assertions
2. Tell me which input formats it supports and what a PDF book requires
3. Do not start translating yet — I'll hand you the book
```

Then translate with one sentence:

```text
Use figurebound to translate E:\books\some-book.pdf into Chinese and produce
the DOCX deliverables. Figures must be extracted from the original PDF without
cropping; captions translated.
```

## CI

Every push runs the self-test on Ubuntu and Windows (Python 3.11 / 3.13). A green badge means all 16 assertions still hold — including the ones that are *supposed* to fail.

## Pipeline

```
PDF/DOCX (single source of truth)
  ├─ text  → parser (MinerU / PyMuPDF) → chunks → SHA-256 manifest
  └─ figure → PDF geometry: captions by text-line bbox, images by nearest-above
              pairing, panels grouped, original bytes, never cropped
                        ↓
        figure.json + body placeholders [[FIG:n]]
                        ↓
   glossary index → parallel translation (6 concurrent) → hydrate figures
                        ↓
   16 checks (structure · numbers · terms · figure ownership) → DOCX → 6 deliverables
```

## The 16 checks

Structure (coverage, footnotes, headings, tables) · Numbers (digits, dosage, units, CJK numerals) · Language (glossary compliance, residual English) · **Figures** (placeholder↔unit 1:1, no parser leftovers, originals present, figure order vs PDF page order) · Human review (MR markers consistent, zero open).

## Deliverables

Translated DOCX (with figures and a live TOC) · translation notes · glossary XLSX · figure manifest · check report JSON · acceptance sheet.

## Design decisions

1. Figures only from the PDF; re-encoding containers is allowed (pixels and dimensions untouched, original bytes kept for audit).
2. No Calibre, no Pandoc — DOCX is built with `python-docx`, styles driven by YAML.
3. Four fonts only: Noto/SimSun or Microsoft YaHei for Chinese; Times New Roman or Arial for Latin. Anything else falls back with a warning.

## Limitations

Scanned PDFs need OCR first (not included). English text inside figures is not redrawn — it is flagged `⟦MR-xxxx⟧` for human review. Layout support targets "chapters + figures + three-line tables"; floating figures and complex multi-column layouts are out of scope.

## License

MIT. Contract layer inspired by [translate-book](https://github.com/deusyu/translate-book) (chunk manifest, resumable state, glossary v2 semantics); rendering and verification are original.
