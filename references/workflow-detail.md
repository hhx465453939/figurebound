# 阶段细则与提示词模板

> 配合 SKILL.md 使用。SKILL.md 讲「做什么、什么算通过」，本文讲「具体怎么做、怎么派活、怎么问」。

## 1. 受理（S0–S1）

### 1.1 解析器的选择顺序

| 场景 | 用什么 | 命令 |
|---|---|---|
| PDF 有文本层、版式简单 | PyMuPDF 兜底即可 | `ingest.py --src book.pdf --root ...` |
| PDF 有多栏/表格/公式（学术文献、指南） | **MinerU** 先转 Markdown，再喂给 ingest | `mineru-kit parse book.pdf -o out/` → `--from-md out/book.md` |
| DOCX/EPUB | 先转 Markdown（pandoc / calibre），再 `--from-md` | 视工具而定 |

**判断标准**：`00-intake/intake-report.json` 的 `stats.cjk_chars` 与页数比值。低于 100 字符/页 → 疑似扫描件，先 OCR，不要硬译。

### 1.2 体检查什么

- `missing_images`：Markdown 引用了 `images/xxx.jpg` 但文件不在 → 解析不完整，重解析。
- `image_placeholder` / `formula_placeholder`：解析器丢了图/公式 → 换解析器。
- `empty_parse`：几乎没文本 → OCR。
- `low_text_density`：警告级，知悉即可。

## 2. 分块（S2）

- 默认 6000 字符。超过 8000 时子代理容易截断；低于 3000 时上下文丢失严重。
- 分块边界优先取空行（段落），其次当前行末；**绝不允许切断 HTML 表格与代码块**。
- `manifest.json` 里每块记录 `heading_path`，用于判断「这块属于哪一章」——术语首现、图表编号都依赖它。
- 源文件一改，指纹就不符（退出码 3）。**不要试图原地修**，换新 root 重跑，旧目录留作对照。

## 3. 图文映射（S3）

### 3.1 分类规则

| 类型 | 判据 | 处置 |
|---|---|---|
| `figure` | ≥8KB 且 ≥200×150，或被题注引用 | 分配 IMG 编号，嵌入正文 |
| `fragment` | 小于阈值 | 不入正文，登记在案 |
| `table-image` | 位于 HTML `<table>` 内 | 作为图片嵌入，按表格处理 |
| `GAP` | 有「FIG N」题注但没解析出图 | 建 GAP 记录 + MR，人工补图 |

### 3.2 图内英文三态

- `none`：确认无文字（照片类，可用 `--assume-none-photos` 批量判定，题注含 (A)(B)/radiograph/chart 等信号时不会被判为 none）。
- `detected`：OCR 出文字（需装 pytesseract），原文进 `raw`。
- `needs_human`：无法判定或确认有标注，必须人看。

**不许跳过**：三态为 `unknown` 也一律进 MR 队列，宁可多问不可漏。

### 3.3 人工介入的处理动作

```bash
# 查看
python scripts/figmap.py list --root <root> --state open
# 结论一：保留原图，图题里加中文说明 → 解析 + 登记图题
python scripts/figmap.py caption --root <root> --img IMG-0007 --zh "牙周探诊深度记录表"
python scripts/figmap.py resolve --root <root> --mr MR-0007 --note "图内为英文缩写，保留原图并在图题注明"
# 结论二：已重绘中文版 → 替换图片文件后在注册表改 path
# 结论三：该图可删 → resolve 时写 waived 并在说明文档写明理由
```

## 4. 术语（S4）

### 4.1 初抽之后必须人工裁决的三类

1. **高频泛词**（pain、treatment、disease）：是否入表取决于本书是否赋予其特定含义；不确定就不入表，避免「术语合规」变成噪音。
2. **同形异义**：同一英文词在不同章节译法不同（如 `crown`=牙冠/齿冠/冠部）。必须拆成两条并加 `notes` 区分，`glossary.json` 禁止同 surface form 挂两条。
3. **法规名/药名/器械名**：`status=locked`，任何情况下不许改译名。

### 4.2 批量导入格式

```json
{ "牙吸收": ["tooth resorption", "resorptive lesion"],
  "牙周治疗": ["periodontal therapy"] }
```
或 `[{"source": "...", "target": "..."}]`。

### 4.3 改术语后的动作

```bash
python scripts/glossary.py impact --root <root> --id T0012 --target "新译名" --apply
python scripts/run_state.py plan --root <root>     # 看哪些块 stale
# 只重译 stale 的块，其余不动
python scripts/glossary.py index --root <root>     # 重建索引与 xlsx
```

## 5. 翻译派活（S5）

### 5.1 每块一个子代理的契约（复制改写）

```
目标：把 chunkNNNN.md 译成简体中文，写入 out_chunkNNNN.md，并写 out_chunkNNNN.meta.json。

输入（只读）：
- 源块：10-work/chunkNNNN.md
- 该块术语表：见下方注入表格（必须逐条遵守）
- 前文末 300 字 / 后文首 300 字：仅用于代词与实体消歧，不要翻译它
- 风格指南：20-glossary/style-guide.md

硬约束：
1. 不改结构：标题层级、段落顺序、列表、表格行列、图片引用位置全部保持。
2. 数字、单位、剂量、百分比、分级（Tier 1/2/3）照原文，不换算不四舍五入。
3. 术语必须用表格里的译名；首次出现给「中文（English）」。
4. 脚注标记 [^N] 原样保留，不许重排编号。
5. 图内英文不翻译，在原位置保留图片引用，并在图题后加 ⟦MR-xxxx⟧（编号从注册表取）。
6. 不增删信息，不写译者按语，不改参考文献条目。

输出：
- out_chunkNNNN.md：纯译文 Markdown
- out_chunkNNNN.meta.json：{"used_terms": ["T0007"], "new_terms": [{"source":"…","suggest":"…"}], "questions": ["…"]}

自检后再交：数字逐个核对、否定词保留、术语与表格一致、脚注数量一致。
```

### 5.2 并发与失败

- **并发上限**：宿主通常限制 8 个活跃子代理。超了不会排队，直接报 `subagent limit reached`。因此必须「批内并发 6、批间串行等待」，不要把几十块一次性 `Promise.all`。
- 单块失败重试 1 次；仍失败标 `failed` 继续其他块，不要整批停。
- 每块写完立即 `run_state.py record`，这样中断后 `plan` 能精确续跑。

### 5.3 踩过的坑：64 位哈希文件名被当成凭据

MinerU 抽出的图片名是 64 位十六进制（`images/ab12…（64 位）.jpg`）。子代理用写文件工具保存含这些路径的译文时，会被凭据扫描判为疑似密钥而**拒写**，各子代理于是各显神通（PowerShell 重定向、先写占位再回填），极易造成路径错位。

**统一解法**：译文里图片一律写 `{{IMG}}` 占位符，落盘后用 `hydrate_images.py` 按源块图片顺序回填。脚本会校验占位符个数 = 源块图片数，不等就退出码 3，逼你回头查。

### 5.4 图题翻译

`figmap build` 只抓到英文题注；中文题注用 `figmap caption --img … --zh …` 逐条登记（也可批量：让子代理产出 `{img_id: 中文题注}` 的 JSON，再用脚本灌进注册表）。**没有中文题注的图，构建时会退回英文题注**，交付前必须清零。

## 6. 审校派活（R2）

```
角色：独立审校。你只报告问题，不修改文件。

输入：源块 chunkNNNN.md + 译文 out_chunkNNNN.md + 术语表
输出：50-review/r2-findings.md 追加一节：
  ## chunkNNNN
  - [blocking|major|minor] 行号/原句 → 问题类型（误译/漏译/术语漂移/剂量/否定/语病/数字）
    依据：原文哪句；建议译法（可选）

判定 blocking 的情形：剂量或单位错、否定丢失、结论反向、漏译整段、术语与表不一致。
不要把「风格偏好」报成 blocking。
```

## 7. 抽样（R3）

- 随机 10% 块 + 全部含剂量的块 + 全部含否定句（no/not/never/without/unless）的块 + 全部表格块。
- 逐句对照原文，记录错误数与类型到 `50-review/r3-sample.md`。
- 通过线：错误率 ≤2%，且剂量类错误为 0（任一剂量错误即整批返工）。

## 8. 收敛记录模板（`50-review/convergence.md`）

```markdown
# 核查收敛记录

| 轮次 | 时间 | R1 fail | R2 blocking | R3 错误率 | 处理 |
|---|---|---|---|---|---|
| 1 | 2026-12-05 15:00 | 6 | 3 | 4.1% | 修 chunk0012/0034 剂量；统一 Tier 译法 |
| 2 | 2026-12-05 16:20 | 0 | 0 | 1.2% | 通过 |

## 阈值变更（如有）
- 2026-12-05：residual_english 从 0.5% 放宽到 0.8%，原因：参考文献区拉丁学名过多，已在 exclude_sections 里排除后仍少量超出。
```

## 9. 失败处置手册

| 现象 | 根因 | 处置 |
|---|---|---|
| `source_fingerprint 不符` | 换过源/改过分块参数 | 换新 root 重跑，旧目录留档 |
| `分块覆盖性校验失败` | 分块器 bug 或有人手改 chunk | 重跑 ingest（有译文时会拒绝，需新 root） |
| `chunk_coverage` 红 | 有块没译/译文空 | `run_state.py plan` 看缺哪些，补译 |
| `number_mismatch` 红 | 数字/剂量被改写 | 定位到块与句，逐句对照原文；这是 blocking，不许豁免 |
| `glossary_compliance` 红 | 术语没用表里的译名 | 看 `violations` 样例，改译文或改术语表（改表要 `impact` 重译） |
| `mr_consistency` 红 | 三处标记不一致 | 以注册表为准，补齐正文标记或删掉多余标记 |
| `image_present` 红 | 图片文件丢失 | 重跑 ingest 或手动补 `00-intake/parsed/images/` |
| DOCX 打不开 | 构建中断 | 重跑 build_docx；不要手改 book.docx |
