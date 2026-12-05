---
name: figurebound
description: 专业文献与长文本/书籍的工程化翻译工作流（PDF/DOCX/EPUB/Markdown → 中文 DOCX 六件套）。当任务是「整本书/整篇长文（几十页以上）翻译成中文、要求术语一致、图文对得上、可断点续跑、可核查交付」时使用；包含分块与清单、图文映射与图内英文人工介入标记、术语表 index 管理、四轮核查、DOCX 规格构建与交付包。不用于：单页/单段快译、网页全文机翻、字幕翻译。
---

# Figurebound · 图钉 —— 长文本 / 书籍翻译工作流

> 一句话：**把「翻一本书」变成「一条有闸门、有留痕、可续跑的产线」**。
> 契约层借鉴 [translate-book](https://github.com/deusyu/translate-book)（分块 + SHA-256 manifest + 1:1 校验 + run_state 选择性重译 + glossary v2），渲染与核查层自建（python-docx，原生 Windows，无 Calibre/Pandoc 依赖）。

## 0. 铁律（违反即返工，不接受「差不多」）

1. **不跳段**：S0→S7 顺序执行，每段有闸门；闸门不过就停，不许「先译后面再补」。
2. **不改源**：`00-intake/source.*` 与 `parsed/full.md` 全程只读。所有修改只发生在 `40-translation/` 之后。
3. **不缺件**：每块译文必须 1:1 存在且非空；缺一块 = 未完成，不是「大部分完成」。
4. **不编造**：术语没证据不得 approved；图内英文没识别不得杜撰译法，一律标 `⟦MR-xxxx⟧` 交人工。
5. **不放宽阈值**：核查阈值写在 `assets/docx-spec.yaml`，要改必须写进 `50-review/convergence.md` 并说明理由。
6. **不吞异常**：脚本失败按退出码处置（2 用法 / 3 契约冲突 / 4 核查不过 / 5 需人工），不许 `|| true`。
7. **交付前 MR 必须清零或有书面豁免**；豁免写进说明文档与验收单。
8. **医学/法律/金融内容**：说明文档强制加免责声明，并在 R3 把剂量、否定句、单位、分级（Tier）列为必查。

## 1. 标准 IO（先建目录，再干活）

**唯一权威输入**：用户给的 PDF（或 DOCX/EPUB）。中间的 Markdown、拆出来的图片、坐标表**都是中间件**，可以保留供复核，但**绝不能反过来当成产物来源**。

```
<book-root>/
├── 00-intake/   source.<ext> · source-manifest.json · parsed/full.md · parsed/images/ · intake-report.json
├── 10-work/     chunkNNNN.md · manifest.json · source_fingerprint.json
├── 20-glossary/ glossary.json · glossary-index.md · term-sheet.xlsx · decisions.md
├── 30-figures/  figure.json（PDF 原生图文映射）· original/FIG-xxxx/p1.jpg（原图）
│                image-registry.json（选题/图内文字人工介入）· manual-review-queue.md
├── 40-translation/ out_chunkNNNN.md（含 [[FIG:n]] 占位符）· meta.json · run_state.json
├── 50-review/   r1-machine.json · r2-findings.md · r3-sample.md · convergence.md
├── 60-build/    book.docx · build.log · spec-report.json
└── 90-delivery/ 六件套（见 §9）
```

四个 Schema 在 `assets/`：`manifest.schema.json`、`image-registry.schema.json`、`glossary.schema.json`、`run-state.schema.json`。**每个产物写盘后都要过 schema 校验**（`scripts/validate.py`）。

## 2. 命令速查（全部在 skill 根目录执行）

```bash
python scripts/ingest.py  --src <源文件> --root <book-root> [--from-md <已有md>] [--max-chars 6000] [--title 书名]
python scripts/pdf_figures.py --pdf <源.pdf> --root <book-root>      # S1.5 图文分离（PDF 原生，不裁剪）
python scripts/apply_figures.py --root <book-root> [--dry-run]       # 散图 → [[FIG:n]] 占位符
python scripts/validate.py --root <book-root>                  # JSON 产物 schema 校验
python scripts/figmap.py build   --root <book-root> [--ocr] [--assume-none-photos]
python scripts/figmap.py list    --root <book-root> [--state open]
python scripts/figmap.py resolve --root <book-root> --mr MR-0007 --note "保留原图，图题加注"
python scripts/figmap.py caption --root <book-root> --img IMG-0007 --zh "中文图题"
python scripts/glossary.py init    --root <book-root> [--top 300]
python scripts/glossary.py import  --root <book-root> --file mapping.json
python scripts/glossary.py set     --root <book-root> --id T0007 --target "牙吸收" --status approved
python scripts/glossary.py index   --root <book-root>          # glossary-index.md + term-sheet.xlsx
python scripts/glossary.py terms-for-chunk --root <book-root> --chunk chunk0007
python scripts/glossary.py impact  --root <book-root> --id T0007 --target "新译名" [--apply]
python scripts/glossary.py prune   --root <book-root> [--ids T0001,T0009] [--all-draft] [--reason "…"]
python scripts/glossary.py status  --root <book-root>
python scripts/run_state.py plan   --root <book-root> [--json]
python scripts/run_state.py record --root <book-root> --chunk chunk0007
python scripts/run_state.py status --root <book-root>
python scripts/hydrate_images.py --root <book-root> [--chunk chunk0007 | --all]   # 回填 {{IMG}}
python scripts/inject_mr_markers.py --root <book-root>          # 正文注入 ⟦MR-xxxx⟧，保证三处一致
python scripts/sync_captions.py --root <book-root>             # 从译文回收中文图题进注册表
python scripts/apply_captions.py --root <book-root> --file zh.json   # 批量写入中文图题
python scripts/check_spec.py --root <book-root> [--docx]       # R1 十二项（+R4 产物）
python scripts/build_docx.py --root <book-root> [--title 书名]  # 60-build/book.docx
python scripts/package.py    --root <book-root> --title "<书名>" [--disclaimer-medical]
python scripts/selftest.py                                     # 证明核查能红（16 项断言）
python scripts/smoke_pipeline.py --src <源> --from-md <md> --root <新目录>   # 真实规模冒烟（伪翻译，产物不可交付）
```

> 所有脚本的退出码：0 通过 / 2 用法错 / 3 契约冲突 / 4 核查不过 / 5 需人工。

## 3. 阶段与闸门

### S0 受理体检
`ingest.py` 读源文件，产出 `source-manifest.json`（SHA-256、页数、字符数）、`intake-report.json`。
**G0**：源可解析、页数与字符数非零、扫描件/加密/缺页必须显式告警。扫描件直接停：先 OCR 再进 S1。

### S1 解析规范化
有 MinerU/Marker 产物走 `--from-md`（推荐，保表格与图）；否则 PyMuPDF 兜底。
**G1**：`full.md` 中不得残留 `<!-- image -->`、`<!-- formula-not-decoded -->`；图片引用全部落盘可读。

### S1.5 图文分离（PDF 原生，**产物的图只能来自这里**）
`pdf_figures.py`：直接读原始 PDF 的版面坐标与内嵌图像。
- 题注按**文本行**识别（`FIG N.` / `Table N.`），bbox 用行坐标；
- 归属：同页 + 题注上方 + 距离最近 + **单调一对一**（禁止交叉分配）；
- 面板：同一单元内相邻图块合并为 `panels[]`，保留顺序与相对宽度；
- 取图：`doc.extract_image` 取**原始字节**，**不裁剪、不缩放、不重采样**；Word 认不得的编码（Adobe APP14 / JPEG2000）只换容器（JPEG q95 / PNG），原字节另存 `p1.orig.bin` 溯源；
- 产出 `figure.json`（page/bbox/caption{relation,gap}/panels/anchors）+ `original/FIG-xxxx/pN.jpg`。

**G1.5**：每个有图的题注都能配到图；面板数与 PDF 图块数一致；`stats.embedded + recompressed = panels`（不允许出现"凭空渲染"的图，除矢量图按放置矩形回退且记录 `method=rendered`）。

### S2 分块与清单
按标题层级与段落切块（默认 ≤6000 字符，不跨章节标题），写 `manifest.json`（每块 SHA-256、字符数、标题路径）与 `source_fingerprint.json`（绑定源哈希 + 目标语言 + 分块参数）。
**G2**：块覆盖全文字符数（覆盖率 ≥99.5%）、无空块、SHA-256 全部落表。源变了重跑必须换目录（指纹不符会拒绝复用）。

### S3 图文映射
`figmap.py` 扫描所有图片引用与题注：
- 分类 `figure` / `fragment`（碎片）/ `table-image`；
- 真图分配 `IMG-xxxx`，绑定 PDF 页、英文题注、正文引用位置；
- 图内英文：无 OCR 引擎时一律 `needs_human`，有 OCR 时写 `detected` + `raw`；
- 生成 `manual-review-queue.md`（唯一权威待办）。
**G3**：每张 `figure` 有 IMG-ID；碎片全部记录在案而非静默丢弃；`MR` 编号连续无重复；有题注却无图的记 `GAP-xxxx` 并进 MR（不许静默丢号）。

### S4 术语与风格
1. `glossary.py init`：从全文抽候选术语（ASCII 术语用词边界正则、CJK 用子串），带词频与首现位置。
2. 人工/主 agent 裁决 Top-N（默认 30）与全部专业名词，填 `target`，`status=approved`；法规名、药名 `locked`。
3. `glossary.py index`：生成 `glossary-index.md`（章节/首字母/拼音三套索引）与 `term-sheet.xlsx`。
**G4**：高频术语覆盖率 ≥95%（按词频加权）、无同形异义冲突（同 surface form 不许挂两条）、每条 approved 都有 `evidence_refs`。

### S5 并行翻译
- 一块一个子代理（**并发 ≤6**；宿主上限通常是 8 个活跃子代理，超了会直接报 `subagent limit reached`，必须批内并发、批间等待）。
- 每块注入：源块全文 + `20-glossary/per-chunk/<chunk>.terms.md` + `20-glossary/style-guide.md`；前后块上下文按需。
- **图片写占位符**：源块 `![](images/<64位哈希>.jpg)` 在译文里写成 `![]({{IMG}})`，表格内 `<img src="...">` 写成 `<img src="{{IMG}}">`。原因：64 位十六进制文件名会被写文件工具的凭据扫描误判为密钥而拒写；且能强制「第 k 图对应第 k 图」。
- 译完立刻 `hydrate_images.py` 回填真实路径（占位符数必须等于源块图片数，否则退出码 3）。
- 子代理只写 `out_chunkNNNN.md` 与 `out_chunkNNNN.meta.json`；**不写 glossary.json / run_state.json**（单一写者：主 agent）。
- 写完即 `run_state.py record`。
**G5**：1:1 齐全、非空、脚注标记 `[^N]` 守恒、`⟦MR-⟧` 标记未被改写或删除。

### S6 四轮核查
| 轮 | 执行者 | 判据 |
|---|---|---|
| R1 机器 | `check_spec.py` | 16 项，任一不过 → 退出码 4 |
| R2 独立审校 | 子代理，只报不改 | 无 blocking（误译/漏译/剂量/否定/术语漂移） |
| R3 抽样高风险 | 主 agent | 随机 10% + 表格/剂量/否定/分级；错误率 ≤2% 且无剂量类错误 |
| R4 产物 | `check_spec.py --docx` | DOCX 打开、目录域、图表与清单一致 |

**图文四查（专治「图跑错章节」）**：`figure_placeholders`（占位符 ↔ 图单元 1:1）、`figure_leftover`（无残留 MinerU 图引用）、`figure_panels`（原图文件齐全）、`figure_order`（图单元顺序与 PDF 页序一致）。这四项是 MIS-2026-12-05 那次「图 1 就错位」事故后补的——当时的 12 项全绿也没能发现图被挪进了别的章节。

**G6**：R1 全绿 + R2 无 blocking + R3 达标；结果写 `convergence.md`（每轮问题数、修复数、遗留与理由）。

> 数字核对会把中文数量写法折回阿拉伯数字（`20 万 → 200000`、`1.5 亿 → 150000000`），避免中文惯用写法被误判成「改了数字」。

### S7 构建与交付
`build_docx.py` 出 `60-build/book.docx` → `package.py` 出 `90-delivery/` 六件套并重跑 R1/R4 出 `核查报告`。
**G7**：`spec-report` 全绿、MR 清零或豁免有据、六件套齐。

## 4. 图文映射（PDF 原生，本 workflow 的核心）

**一句话**：图的唯一来源是原始 PDF；图与题的归属由版面坐标决定；翻译只改文字，不改图的归属。

- **图单元（unit）**：一个题注 + 它的全部面板。`figure.json` 一条记录 = 一个 unit：
  `fig_id / figure_no / page / bbox / caption{text,bbox,relation,gap_pt} / panels[{file,bbox,px,extract}] / layout / anchors`
- **不裁剪**：面板取 PDF 内嵌原始字节；只允许"换容器"（Word 不认的编码转 JPEG q95/PNG），原字节另存 `pN.orig.bin` 溯源。
- **锚定**：正文里写 `[[FIG:n]]` 占位符，图按 unit 渲染（多面板无边框并排、题注在下）。中英文长度变化只影响正文流，**不会把图和题注拆开**。
- **图内英文**：默认不重绘（保留原图 + 中文图题）；需要重绘的图（评估表/分级图）单列人工任务，不进自动流程。

## 5. 术语表 index 管理

| 字段 | 用途 |
|---|---|
| `id` T0001 | 唯一键，块级引用与影响面计算 |
| `category` | anatomy/pathology/procedure/equipment/drug/unit/org/other |
| `letter` / `pinyin` | 英文首字母索引 / 拼音索引 |
| `first_section` | 首现章节（首现给「中文（English）」） |
| `frequency` | 词频，决定注入哪些块 |
| `aliases` | 别名与拼写漂移，一并计入词频 |
| `status` | draft / approved / locked |
| `evidence_refs` | 至少一条「块@行」，否则不得 approved |
| `variants` | 自然变体（如 `evidence → 证据/循证`），合规检查认所有变体，避免把合法译法判成违规 |
| `used_in_chunks` | 反查：术语一改，`glossary.py impact` 列出要重译的块 |

多轮裁决留痕写 `20-glossary/decisions.md`（谁、何时、依据、影响块）。

## 6. DOCX 规格（`assets/docx-spec.yaml`）

正文宋体 10.5pt / 行距 1.5 / 首行缩进 2 字符；标题黑体 18/15/13pt；图为居中、最大宽 15cm、图题在下；表为三线表、表题在上；目录用 Word TOC 域；页眉书名、页脚「第 X 页 共 Y 页」；每章分节新页起。
**改规格 = 改 yaml，不许在脚本里硬编码。**

## 6.5 运行日志（强制，W4）

**每个脚本都必须留日志**——日志是几个月后唯一能复核的现场。

- 机制已内置：`common.py` 在 import 时自动把 stdout/stderr 双写两份：
  1. 脚本旁 `<script>.log`（追加，带时间戳与完整 argv）
  2. `<book-root>/_logs/<script>-<YYYYmmdd-HHMMSS>.log`
- `common.py` 自身是被 import 的模块，`argv[0]` 永远不是它，所以额外维护 `scripts/common.log`，每次被加载记一行「谁在什么时候 import 了它」。
- 只告警不阻断：日志失败不影响业务，但会打印 `[warn] 日志初始化失败`。
- 一次性诊断脚本（探针、取证、批量修补）**跑完即删**，但必须把结论写进 `20-glossary/decisions.md`、`50-review/convergence.md` 或项目根 `SESSION-NOTE.md`，否则等于没做过。
- 复核顺序：`_logs/` 按时间 → `50-review/convergence.md` → `20-glossary/decisions.md` → `SESSION-NOTE.md`。

## 7. 失败处置| 退出码 | 场景 | 处置 |
|---|---|---|
| 2 | 参数/路径错 | 打印用法，修正后重跑；不许猜 |
| 3 | 契约冲突（指纹不符、块缺失、manifest 不一致） | 换新 root 或重跑 S1–S2；**不许在旧目录硬改** |
| 4 | 核查不过 | 按 `r1-machine.json` 逐条修 `out_chunkNNNN.md`，再 `run_state record` 后重跑 |
| 5 | 需人工（图内英文、术语裁决） | 写队列，阻塞交付，等人拍板 |

修译文只改 `out_chunkNNNN.md`，**永不改 `book.docx`**（下次构建会覆盖）。

## 8. 反「假绿」自检（交付前逐条过）

- 删一个 `out_chunk` → R1 必须报 `chunk_coverage`
- 剂量 `0.1 mg/kg` 改 `1 mg/kg` → 必须报 `number_mismatch`（blocking）
- 删正文 `⟦MR-0007⟧` → 必须报 `mr_consistency`
- 术语改译名但不动译文 → 必须报 `glossary_compliance`，且 `run_state plan` 列出受影响块
- 删一张图 → R4 必须报 `figure_missing`
- 换源文件 → 退出码 3
> 这些用例由 `scripts/selftest.py` 覆盖；改脚本后必须重跑它并全绿。

## 9. 交付六件套

1. `<书名>_中文版.docx`
2. `<书名>_翻译说明.docx`（译序、翻译原则、译名规则、已知偏差、MR 摘要、免责声明）
3. `<书名>_术语表.xlsx`（含 index 页签）
4. `<书名>_图表与人工核对清单.md`
5. `<书名>_核查报告.json`（+ 可读 md）
6. `<书名>_交付验收单.md`（逐条 AC 打勾 + 签字位）

## 10. 参考文档

- `references/workflow-detail.md` — 阶段细节、子代理与审校提示词模板、失败处置手册
- `references/checklist.md` — 交付前人工检查清单（机器查不出的那些）
- `assets/style-guide.template.md` — 风格指南模板（复制到项目后改写）

## 11. 已知边界（照实说）

- **文字仍可用 MinerU 的 Markdown**（版式解析它擅长），但**图与图文映射必须来自 PDF 原生**（`pdf_figures.py`）。两者混用是上次「图 1 就错位」的根因：MinerU 会把同一版面的面板拆开并线性化到别的小节。
- **纯扫描件**（无文本层、图是整页扫描）：本 skill 不做 OCR。需先由用户用 MinerU/OCR 产出带文本层的 PDF 或 Markdown，再进流程——这是用户侧的前置决定，不自动降级。
- **图内文字识别需要 OCR 引擎**：未装 `pytesseract` + `tesseract` 时一律标 `needs_human`，由人工判定，不自动编造译法。
- **图号缺号**通常意味着原文该处图未被解析出来；`pdf_figures` 会建缺图记录，但补图仍需人工。
- **Adobe APP14 / JPEG2000 编码**：Word 不认，会"换容器"（JPEG q95 或 PNG）并另存原字节；像素不变、宽高不变，只是重新编码。
- **`residual_english` 是 warn 级**：参考文献、拉丁学名、器械型号会推高比例；`exclude_sections_from_english_check` 可排除整节，但排除本身要写进 `convergence.md`。
- **DOCX 版式为程序化排版**：适合「章节 + 图 + 三线表」的标准书稿，不支持跨页浮动图、复杂分栏、脚注自动编号（脚注按段落呈现）。
