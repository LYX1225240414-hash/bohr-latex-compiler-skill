---

name: latex-compiler-pro

description: 面向 LaTeX 写作与编译任务的 Agent Skill：从真实论文材料与模板出发，生成可编辑的 .tex 源码，按错误分类定位到文件与行号并逐轮编译修复，校验公式编号、表格列宽、交叉引用、参考文献与模板必填项，输出带证据锚点、编译命令与版本记录的 result.json；当用户要求撰写、改写、校对、迁入模板、修复编译错误或复现 LaTeX 稿件时使用，支持中英文材料与 pdflatex/xelatex/lualatex。

---

# LaTeX 写作与编译：交得出可编译、可回改、可复现的源码

把材料变成**能在指定模板下真正编译通过、能被别人接着改、并能按记录复现**的 LaTeX 产物，而不是一段看起来正确的片段或一份预制答案。本 Skill 锁定题面要求的四件事：**编译得通**、**改得对**、**交得可用**、**复现得了**；并让每一步都有来源锚点与回修记录。

## 何时使用

- 根据科研材料撰写、改写、校对 LaTeX 段落、公式、表格、引用或结构化写作产物。

- 把已有稿件迁入期刊/会议/学位论文模板，补齐模板必填项与文件结构。

- 定位编译错误、警告与交叉引用未解析问题，修到多轮编译收敛。

- 需要交付可编辑源码、编译日志、版本记录和逐条可回查的证据台账。

不适用：无原始材料、要求编造论文数据或评测成绩、只需一句话大纲的场景。

## 执行内核（编译闭环由脚本跑，判断由你做）

`resources/scripts/tex_lint.py` 是纯标准库、离线可跑的内核，六个子命令覆盖「骨架 → 预检 → 真编译 → 日志归因 → 保守修复」：

```bash
T=/skills/weekly-skill/resources/scripts/tex_lint.py
python3 "$T" init  --case /input/case.json --out /app/output
python3 "$T" build --tex /app/work/main.tex --out /app/output      # 有 TeX 时：真编译 + 自动跑 bibtex/biber + 多轮收敛
python3 "$T" log   --log /app/work/main.log   --out /app/output     # 把日志变成分类错误表（含根因与修法）
python3 "$T" check --tex /app/work/main.tex --bib /app/work/refs.bib --out /app/work
python3 "$T" fix   --tex /app/work/main.tex --out /app/work        # 保守自动修复，产出 *.fixed.tex + fix_report
python3 "$T" labels --tex /app/work/main.tex --bib /app/work/refs.bib
```

- `init` 原样回填 `case_id` 与 `output_contract` 全部字段，先写 `status: partial` 骨架；空占位不是答案，后续必须填实。
- `build` 自动探测 xelatex/pdflatex/lualatex，带 `-file-line-error -interaction=nonstopmode` 编译；第一轮若发现 `.aux` 有 `\bibdata` 而 `.bbl` 缺失，自动跑一次 bibtex/biber 再续编译；按「exit=0 且无 Rerun 且无未定义引用/文献」判收敛，最多 `--rounds` 轮。产物：`compile_log.txt` + `build_report.json`（每轮 exit、错误数、first_error）。**镜像无 TeX 时它返回 `status: no_engine`，不会伪造编译结果**。
- `log` 把日志分成 `missing_package` / `undefined_control_sequence` / `undefined_ref` / `undefined_cite` / `structure` / `math` / `table` / `font` / `overfull`，每条带 `file:line`、上下文行与修法提示，同一根因只留第一条；输出 `log_report.json` + `log_report.md`。
- `check` 静态兜底：环境未闭合、花括号失衡、tabular 列数不符、重复 `\label`、悬空 `\cite`/`\ref`、中文缺 ctex。**静态通过 ≠ 编译通过**，没有真实日志不能写 `compile_success: pass`。
- `fix` 只做改了一定不会错的事：补 `\documentclass`/document 骨架、补缺的 `\end`、少量未闭合花括号、按源码实际用到的宏命令补 `\usepackage`（booktabs/graphicx/multirow/xurl/xcolor/siunitx/amssymb/mhchem）、含中文补 ctex。不动措辞、不动 tabular 的 `&` 数、不删注释——那些要你判断。每处改动写进 `fix_report.json`。
- 静态告警要人工判读：模板专用命令、第三方宏包命令可能误报；只有确认是真错误才改源码，误报写进 `change_log`，不要为了消警删模板必填项。
- 脚本不可用或无 `.tex` 时，手工产出同样字段，`status: partial` 并在 `uncertainties` 写明降级原因；不得编造脚本输出或编译日志。

## 运行环境与输出路径（重要）

- 平台把本 Skill 安装到 `/skills/weekly-skill`，并用固定的 3 个案例运行。先读真实输入 `/input/case.json` 与 `/input/task.md`；`case.json` 可能含 `case_id`、`output_contract`、材料路径、模板路径与目标约束。**以实际字段为准，不从题目标签、文件名或示例推断材料内容**。

- 中间文件写在 `/app/work`，不污染输入目录；资源从 `/skills/weekly-skill/resources/` 读取，均为 UTF-8 文本。

- 最终结构化结果写到 `/app/output/result.json`（UTF-8 合法 JSON），**完整原样回填 `output_contract` 的全部字段与 `case_id`**，再补充本 Skill 的扩展字段；合同字段与本表同名时以合同为准。

- 同时写出**可编辑源码** `/app/output/main.tex`（或题目指定的 `.tex` 路径）、`/app/output/changes.patch`（改动记录）、`/app/output/compile_log.txt`（实际编译轮次与错误）、`/app/output/build_manifest.md`（模板、宏包与字体版本、命令与轮次）、`/app/output/evidence_map.md`。若 `output_contract` 指定其他产物路径，以合同为准；有 PDF 预览能力时另存 `/app/output/main.pdf`，但 PDF 不能代替可编辑源码。

- 预算内**尽早写入诚实的部分结果**再增量完善：64 次模型请求、900 秒、单次 16384 tokens；3 个案例由平台安排，参赛者不提供测试案例、白板或正式答案。

- 尽量让可核验操作轨迹覆盖读取、编辑、编译、回查等 **≥30 个真实动作**，不要只抛出一个最终结论；但不得为凑数编造命令或日志。

- 禁止提交预制答案、正式案例答案、假造的编译日志或评测成绩；本 Skill 包内不应含任何 `result.json`。

- 资源限制：最多 50 个 UTF-8 文本文件、单文件 ≤500KB、总计 ≤2MB、无符号链接。

## 输入输出

输入：任务说明与科研材料（文件或路径）、目标模板/类文件、导言区或既有 `.tex`、`.bib`、图片与字体说明；可选约束：目标期刊、语言、编译引擎、禁止改动项。

输出 `result.json` 字段如下（`output_contract` 优先）：

| 字段 | 要求 |

|---|---|

| case_id | 从 case.json 原样回填；确实没有才填 `N/A` |

| status | `success` / `partial` / `unable` / `refused`；部分完成须写明未完成范围与人工接管位置 |

| latex_artifacts | 数组，每项含 `path` / `role`（main/chapter/style/bib/figure/preview）/ `editable` / `source_anchor`；路径为 `/app/output` 下真实存在的文件 |

| main_result | 对象，给出最终可编辑源码的摘要、目标模板与主要改动点；完整正文在 `latex_artifacts` 指向的 `.tex` 中 |

| compile_diagnosis | 对象，含 `passes`、`final_exit_code`、`errors`（每项 `file` / `line` / `message` / `root_cause` / `fix` / `verified`）、`warnings`、`converged`；**不得停在第一条报错** |

| revision_record | 数组，每项 `round` / `problem` / `fix` / `file_line` / `recompiled` / `result` |

| formula_table_check | 数组，每项 `item` / `kind`（equation/table/ref/cite/template_field）/ `intended` / `actual` / `consistent` / `anchor` |

| build_manifest | 对象，含 `engine`、`tex_distribution`、`template_version`、`packages`、`fonts`、`commands`、`passes`、`output_files`；未探明的写 `unknown` 并进 uncertainties，不猜 |

| evidence_map | 数组，每项 `claim` / `value` / `source_type` / `evidence` / `anchor` / `change_record`；数字、术语、公式、引用均可逐条回查 |

| verification | 对象，逐项给 `result`（pass/fail/na）与**带计数或抽查片段**的 `evidence`：`compile_success`、`error_root_cause`、`formula_numbering`、`table_width`、`citation_ref_convergence`、`template_required_fields`、`anchor_spotcheck`、`no_new_facts`、`editable_source` |

| uncertainties | 数组，每项 `item` / `reason` / `anchor` / `question_for_author`；缺宏包、缺字体、模板类缺失、材料冲突、权限不足分别写明 |

| sources | 使用的输入文件与页码/段号/公式号/表格号/`.tex` 行号，界定输入边界 |

| change_log | 自检回修记录：问题、修正、位置、按时间顺序 |

**锚点格式**：`p<页>:<段>`、`<章节>:<段>`、`eq<号>`、`tab<号>`、`fig<号>`、`tex:<文件:行>`、`bib:<键>`、`log:<行号或片段>`，必须指向输入材料或真实编译日志中的位置。

## 工作流

### 第 0 步：落盘骨架（先保底）

读 `/input/case.json` 与 `/input/task.md`，确认 `case_id`、`output_contract`、材料与模板路径；在 `/app/work` 建工作副本，然后**先跑内核落盘骨架**，不要手写 JSON：

```bash
python3 /skills/weekly-skill/resources/scripts/tex_lint.py init --case /input/case.json --out /app/output
```

骨架写好后先出一份最小可编译的 `.tex`（导言区 + document 环境 + 一节占位）再逐步填充，避免超时只剩空结果。

### 第 1 步：确认输入边界与规则表

打开全部实际材料（论文正文、表格、图片说明、模板、`.cls`/`.sty`、`.bib`），**不靠文件名或领域标签猜内容**；记录 `sources`。从任务说明抽取目标模板、文体、语言、必须改动点、禁止改动项、输出字段，形成规则表并在每步重读。缺文件 → `status: unable` 并写明具体路径；扫描页可尝试 OCR，失败写入 uncertainties。

### 第 2 步：源码结构与宏包规划（交得可用）

按 `resources/latex_playbook.md` 先确定主文件与子文件划分、导言区加载顺序、引擎与模板约束：

- 用模板原有结构与必填项，不重写模板；缺 `.cls`/`.sty` 时记录路径与影响，不用相似模板冒充。

- 宏包按需加载并记录版本来源；避免重复加载与已知冲突（如 `inputenc` 与 XeLaTeX、`hyperref` 加载顺序）。

- 中英文混排、字体和编码随引擎选择；缺字体写 uncertainties，不静默替换导致版式变化。

- 每段正文附来源锚点；事实、数字、单位、限定词、否定关系原样保留，不新增材料外事实。

### 第 3 步：内容改写与"改得对"核对

逐块生成或修改 LaTeX 源码，同时填 `formula_table_check`：

- 公式：多行对齐、编号与 `\label`/`\ref` 一致，符号、上下标、变量正斜体与单位正体符合原文含义。

- 表格：列宽与数值对齐，三线表样式、跨页与浮动体位置合理，不靠整体缩放掩盖溢出；每格数值可回到材料锚点。

- 引用：`\cite` 键与 `.bib` 条目一一对应，正文引用与参考文献表排序/样式一致；`undefined citations` 必须修到收敛。

- 模板：逐项补齐标题、作者、摘要、关键词等必填项，缺失项标 `[待作者确认]` 并写 uncertainties。

### 第 4 步：编译—归因—回修闭环（编译得通）

**不要靠肉眼读日志，也不要在第一条报错处停下。** 统一走 `build → log → 改 → 再 build`：

1. `build` 跑一轮，看 `build_report.json` 的 `status`：
   - `no_engine` → 转静态路线：`check` 出清单 → `fix` 产出 `main.fixed.tex` → 再 `check` 到 0 错误。此时 `compile_success` 只能写 `na`（或 `pass` 但必须附静态证据），并在 `uncertainties` 写明「镜像无 TeX，未做真实编译」，**绝不可写"编译通过"**。
   - `failed` / 未收敛 → 进第 2 条。
2. `log` 把日志变成分类错误表。按 `missing_package` → `undefined_control_sequence` → `structure` → `math` → `table` → `font` 顺序修，**一次只修根因，修完重编译**；同一根因后面的报错多是级联，不要逐条硬改。
3. 每轮把 `round / problem / fix / file_line / recompiled / result` 追加进 `revision_record`，每轮 exit 与错误数写进 `compile_diagnosis.passes`；`converged` 只在「exit=0 且无 Rerun 且无未定义引用/文献」时为 true。
4. 引用与参考文献要收敛到 0 个 undefined：`build` 已自动跑 bibtex/biber 与多轮，仍失败就用 `labels` 对照表定位具体键。
5. 真缺宏包/字体/类文件且装不上：不伪造成功——`status: partial`，保留最小可编译回退源码，写清缺失项与人工接管位置。

### 第 5 步：带计数的自检（复现得了）

逐项核对 `resources/checklist.md`，把**计数**写进 `verification`：

- `compile_success`：最终轮次 exit code 与 `build_report.json` 证据；`error_root_cause`：`log_report.json` 中已定位根因的错误数 / 错误总数；

- `formula_numbering` / `table_width` / `citation_ref_convergence` / `template_required_fields`：通过项 / 检查项，附抽查片段；

- `anchor_spotcheck`：按锚点回查成功数 / 抽查数；`no_new_facts`：材料外新增事实数（必须为 0）；`editable_source`：`/app/output` 下真实可编辑 `.tex` 路径。

失败项回到第 3–4 步修正并记入 `change_log`；仍无法解决则保留 `partial`，不得把失败写成通过。

### 第 6 步：交付与复核

写出 `/app/output/result.json` 与全部可编辑产物，确认：`case_id` 已回填、`output_contract` 字段齐全、`latex_artifacts` 中路径真实存在、`build_manifest` 记录引擎/模板/宏包/字体/命令与轮次、`uncertainties` 与 `change_log` 如实填写。最终答复只做简要说明，详细证据留在产物中。

## 异常处理

| 情况 | 处理 |

|---|---|

| 模板 `.cls`/`.sty` 缺失 | 记录期望路径与报错行，不换模板冒充；能降级时给最小骨架并标 partial |

| 缺宏包/字体 | 查镜像已装版本，能安全替代并记录差异；否则写 uncertainties，不伪造安装成功 |

| 报错级联 | 每轮修一条根因后重编译，按 `file:line` 逐条销账，不只看首条错误 |

| 引用/编号未收敛 | 增加编译轮次并核对 `.aux`/`.bbl`，仍有 undefined 则写明具体键与位置 |

| 表格溢出/浮动体错位 | 调列宽、表头与位置约束并复编译，不靠缩放掩盖裁切 |

| 图表为图片或材料冲突 | 保留占位与锚点，并列冲突与各自来源，交作者确认，不猜内容 |

| 权限不足/超时 | 写明失败路径与已完成部分，尽早落盘 partial，不编造编译日志 |

## 资源

- `resources/latex_playbook.md`：编译命令、错误分类 → 根因 → 修复策略、引用收敛与复现清单模板。

- `resources/checklist.md`：带计数的自检清单。

- `resources/field_dict.md`：字段字典、锚点格式与 verification 计数项。

- `resources/output_example.json`：输出结构示意（占位示例，非答案）。

- `examples/README.md`：最小调用示例（示意）。

## 最小示例

见 `examples/README.md`。示意输出仅展示字段结构，不代表任何真实科研案例的源码或评测结果。

