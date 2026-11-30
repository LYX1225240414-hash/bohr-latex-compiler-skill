#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
tex_lint.py — LaTeX 源码静态检查（latex-writer Skill 执行内核）

解决的问题：在没有 LaTeX 发行版的沙箱里，很多编译错误其实可以**静态**发现——
环境没配对、花括号不平衡、$ 未闭合、\cite 指向不存在的 bib key、
\ref 的标签不存在、tabular 列数与 & 数不符、特殊字符未转义。
先静态扫一遍，能把"编译—改—再编译"的轮次从十几次压到一两次。

子命令：
  check   检查 .tex（可选 --bib）→ tex_report.json + tex_report.md
  labels  列出所有 \label / \ref / \cite 的对应关系 → 便于人工核对
  fixhint 对高风险行给出具体修法提示（不自动改文件）

检出级别：
  error    几乎必然编译失败（环境不配对、括号不平衡、缺 document 环境、列数不符）
  warning  可能失败或排版异常（$ 未闭合、特殊字符未转义、悬空 \ref、重复 label）
  info     建议项（未使用的 label、中文但未见 ctex/xeCJK）

用法：
  python3 tex_lint.py check --tex /app/work/main.tex --bib /app/work/refs.bib --out /app/work
  python3 tex_lint.py labels --tex /app/work/main.tex --bib /app/work/refs.bib
"""

import argparse
import json
import re
import sys
from pathlib import Path


def _as_outfile(p, default_name):
    """--out 兼容层：传目录则写入目录下 default_name，传文件名则直接写该文件。"""
    path = Path(p)
    if path.is_dir() or not path.suffix:
        path = path / default_name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _as_outdir(p):
    """--out 兼容层：传的是文件名时取其父目录，避免把文件路径当目录用而崩溃。"""
    path = Path(p)
    if path.suffix.lower() in (".json", ".md", ".txt", ".yaml", ".yml", ".csv", ".tex", ".bib"):
        path = path.parent if str(path.parent) not in ("", ".") else Path(".")
    path.mkdir(parents=True, exist_ok=True)
    return path

BEGIN = re.compile(r"\\begin\s*\{([^}]+)\}")
END = re.compile(r"\\end\s*\{([^}]+)\}")
LABEL = re.compile(r"\\label\s*\{([^}]+)\}")
REF = re.compile(r"\\(?:ref|eqref|autoref|cref|Cref|pageref)\s*\{([^}]+)\}")
CITE = re.compile(r"\\[cC]ite[a-zA-Z]*\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
BIBENTRY = re.compile(r"@(\w+)\s*\{\s*([^,\s]+)\s*,", re.I)
TABULAR = re.compile(r"\\begin\s*\{(tabular\*?|tabularx|longtable|array)\}\s*(?:\{[^{}]*\}\s*)?\{([^{}]*)\}", re.S)
GRAPHICS = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")

# 常用环境（不参与"未使用环境"判断，仅用于配对）
SKIP_ENV_CHECK = {"document"}


def strip_comments(tex):
    """去掉 % 注释，保留 \\% 转义。返回 (清理后文本, 行号偏移不变的文本)"""
    out_lines = []
    for line in tex.splitlines():
        buf, i = [], 0
        while i < len(line):
            ch = line[i]
            if ch == "\\" and i + 1 < len(line):
                buf.append(line[i:i + 2])
                i += 2
                continue
            if ch == "%":
                break
            buf.append(ch)
            i += 1
        out_lines.append("".join(buf))
    return "\n".join(out_lines)


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def count_brace_balance(text):
    """返回 (净值, 首次不平衡的行)"""
    depth, first_bad = 0, None
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0 and first_bad is None:
                first_bad = line_of(text, i)
                depth = 0
        i += 1
    return depth, first_bad


def check_dollar(text):
    """检查 $ 配对（忽略 \\$ 与 $$）"""
    issues = []
    for ln, line in enumerate(text.splitlines(), 1):
        i, single, i2 = 0, 0, 0
        while i < len(line):
            if line[i] == "\\" and i + 1 < len(line):
                i += 2
                continue
            if line.startswith("$$", i):
                i += 2
                continue
            if line[i] == "$":
                single += 1
            i += 1
        if single % 2 == 1:
            issues.append({"line": ln, "msg": "该行 $ 数为奇数，行内公式可能未闭合",
                           "text": line.strip()[:120],
                           "fix": "补齐成对的 $，或改用 \\( \\) 行内公式"})
    return issues


def parse_envs(text):
    stack, errors, used = [], [], {}
    events = [(m.start(), "begin", m.group(1)) for m in BEGIN.finditer(text)]
    events += [(m.start(), "end", m.group(1)) for m in END.finditer(text)]
    events.sort()
    for pos, kind, env in events:
        ln = line_of(text, pos)
        if kind == "begin":
            stack.append((env, ln))
            used[env] = used.get(env, 0) + 1
        else:
            if not stack:
                errors.append({"line": ln, "env": env, "msg": "\\end 没有对应的 \\begin"})
                continue
            top_env, top_ln = stack[-1]
            if top_env == env:
                stack.pop()
            else:
                # 允许跨层闭合（LaTeX 会报错，这里明确指出）
                idx = next((k for k in range(len(stack) - 1, -1, -1) if stack[k][0] == env), None)
                if idx is None:
                    errors.append({"line": ln, "env": env, "msg": "\\end 没有对应的 \\begin"})
                else:
                    unclosed = [f"{e}(L{l})" for e, l in stack[idx + 1:]]
                    errors.append({"line": ln, "env": env, "unclosed": stack[idx + 1:],
                                   "msg": f"环境嵌套不匹配，未闭合：{', '.join(unclosed)}"})
                    del stack[idx:]
    for env, ln in stack:
        errors.append({"line": ln, "env": env, "msg": f"\\begin{{{env}}} 未闭合"})
    return errors, used


def check_tabular(text):
    issues = []
    for m in TABULAR.finditer(text):
        env, colspec = m.group(1), re.sub(r"\s", "", m.group(2) or "")
        # 列数：l/c/r 计 1，p/m/b{..} 计 1，*{n}{x} 展开，| 与 @{} 不计
        spec = re.sub(r"@\{[^}]*\}", "", colspec)
        spec = re.sub(r"\|", "", spec)
        ncol = 0
        i = 0
        while i < len(spec):
            ch = spec[i]
            if ch in "lcrX":
                ncol += 1
                i += 1
            elif ch in "pmb":
                ncol += 1
                i = spec.find("}", i) + 1 or i + 1
            elif ch == "*":
                mm = re.match(r"\*\{(\d+)\}\{([^}]*)\}", spec[i:])
                if mm:
                    ncol += int(mm.group(1)) * max(1, len([c for c in re.sub(r"\|", "", mm.group(2)) if c in "lcrX"]))
                    i += mm.end()
                else:
                    i += 1
            else:
                i += 1
        if ncol == 0:
            continue
        start = m.end()
        # 截到 \end{tabular...}
        endm = re.search(r"\\end\s*\{" + re.escape(env) + r"\}", text[start:])
        body = text[start: start + (endm.start() if endm else len(text))]
        offset = 0
        for row in body.split("\\\\"):
            row_start = start + offset
            offset += len(row) + 2
            # 先剥离横线与列格式命令，再看这一行有几个 &
            cleaned = re.sub(r"\\(hline|toprule|midrule|bottomrule|addlinespace|cline\{[^}]*\})",
                             "", row).strip()
            if not cleaned:
                continue
            ncells = len(cleaned.split("&"))
            if ncells != ncol:
                # 行号取"最后一条横线命令之后第一个非空白字符"的位置，避免指到上一行
                cmds = list(re.finditer(r"\\(?:hline|toprule|midrule|bottomrule|addlinespace|cline\{[^}]*\})", row))
                base = cmds[-1].end() if cmds else 0
                seg = row[base:]
                lead = len(seg) - len(seg.lstrip())
                issues.append({"line": line_of(text, row_start + base + lead),
                               "expected_cols": ncol, "actual": ncells,
                               "row": cleaned[:100],
                               "msg": f"表格行有 {ncells} 列，但列声明为 {ncol} 列",
                               "fix": f"调整该行 & 数量到 {ncol - 1} 个，或修改列声明"})
    return issues


def check_specials(text):
    issues = []
    for ln, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("%"):
            continue
        # 表格外的裸 &
        if "&" in line and not re.search(r"\\(begin|end)\s*\{", line):
            # 简单判断：不在 tabular/align 上下文中难以精确，只报"行内含 & 且不在 tabular 块"
            pass
        # 未转义的 % 已在上层剥离；检查 # _ ^ 在文本模式（粗判）
        for ch, hint in [("_", "下角标符号 _ 在文本模式需转义为 \\_ ，或放进 $...$"),
                         ("#", "井号 # 需转义为 \\#"),
                         ("^", "上标符号 ^ 在文本模式需转义或放进 $...$")]:
            # 排除数学环境行与命令参数
            if ch in line and "$" not in line and "\\" + ch not in line:
                stripped = re.sub(r"\\[a-zA-Z]+(\[[^\]]*\])?(\{[^}]*\})?", "", line)
                if ch in stripped:
                    issues.append({"line": ln, "char": ch, "msg": hint,
                                   "text": line.strip()[:120],
                                   "fix": "转义（\\_ \\# \\^）或放进数学模式"})
                    break
    return issues


def check_cites_refs(text, bib_keys):
    cites = [(m.group(1), line_of(text, m.start())) for m in CITE.finditer(text)]
    labels = [(m.group(1), line_of(text, m.start())) for m in LABEL.finditer(text)]
    refs = [(m.group(1), line_of(text, m.start())) for m in REF.finditer(text)]
    label_set = {l for l, _ in labels}
    cite_keys = []
    for grp, ln in cites:
        for k in grp.split(","):
            k = k.strip()
            if k:
                cite_keys.append((k, ln))
    dup_labels = {}
    for l, ln in labels:
        dup_labels.setdefault(l, []).append(ln)
    return {
        "cites": cite_keys,
        "labels": labels,
        "refs": refs,
        "dangling_cites": [{"key": k, "line": ln} for k, ln in cite_keys if bib_keys and k not in bib_keys],
        "dangling_refs": [{"label": r, "line": ln} for r, ln in refs if r not in label_set],
        "duplicate_labels": [{"label": l, "lines": lns} for l, lns in dup_labels.items() if len(lns) > 1],
        "unused_labels": [{"label": l, "line": ln} for l, ln in labels if l not in {r for r, _ in refs}],
    }


def load_bib_keys(path):
    try:
        txt = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return set()
    return {m.group(2).strip() for m in BIBENTRY.finditer(txt)}


def cmd_check(args):
    raw = Path(args.tex).read_text(encoding="utf-8", errors="replace")
    text = strip_comments(raw)
    errors, warnings, infos = [], [], []

    # 1 文档结构
    if "\\documentclass" not in text and "\\documentclass" not in raw:
        errors.append({"line": 1, "msg": "缺 \\documentclass", "fix": "在首行补 \\documentclass[12pt]{article} 或模板要求的类"})
    if "\\begin{document}" not in text:
        errors.append({"line": 1, "msg": "缺 \\begin{document}", "fix": "补 \\begin{document}，正文在其后"})
    if "\\end{document}" not in text:
        errors.append({"line": line_of(text, len(text)), "msg": "缺 \\end{document}", "fix": "文末补 \\end{document}"})

    # 2 环境配对
    env_errors, env_used = parse_envs(text)
    for e in env_errors:
        if e.get("unclosed"):
            names = "、".join(f"\\end{{{n}}}" for n, _ in e["unclosed"])
            errors.append({**e, "fix": f"补上 {names}（或删除对应的 \\begin）"})
        else:
            errors.append({**e, "fix": f"补上 \\end{{{e['env']}}}，或删除多余的 \\begin{{{e['env']}}}"})

    # 3 花括号
    depth, first_bad = count_brace_balance(text)
    if first_bad:
        errors.append({"line": first_bad, "msg": "出现多余的 }（右括号多于左括号）",
                       "fix": "检查该行前后的 { } 配对"})
    if depth > 0:
        errors.append({"line": line_of(text, len(text)), "msg": f"花括号未闭合（多出 {depth} 个 {{）",
                       "fix": "逐个 \\command{ 检查参数是否缺少 }"})

    # 4 $ 配对
    for d in check_dollar(text):
        warnings.append({**d, "fix": "补齐成对的 $，或改用 \\( \\) 行内公式"})

    # 5 tabular 列数
    for t in check_tabular(text):
        errors.append({**t, "fix": "调整该行 & 数量，或修改列声明"})

    # 6 特殊字符
    for s in check_specials(text)[:40]:
        warnings.append({**s, "fix": "转义（\\_ \\# \\^）或放进数学模式"})

    # 7 引用与标签
    bib_keys = load_bib_keys(args.bib) if args.bib else set()
    cr = check_cites_refs(text, bib_keys)
    for d in cr["dangling_cites"]:
        (errors if bib_keys else warnings).append({
            "line": d["line"], "msg": f"\\cite{{{d['key']}}} 在 bib 中不存在" if bib_keys else f"\\cite{{{d['key']}}} 未提供 --bib，无法核验",
            "fix": "补 bib 条目或修正 key" if bib_keys else "提供 --bib 以核验引用"})
    for d in cr["dangling_refs"]:
        warnings.append({"line": d["line"], "msg": f"\\ref{{{d['label']}}} 无对应 \\label",
                         "fix": "补 \\label 或修正引用名"})
    for d in cr["duplicate_labels"]:
        errors.append({"line": d["lines"][0], "msg": f"\\label{{{d['label']}}} 重复定义（行 {d['lines']}）",
                       "fix": "重命名其中一个 label，避免 \\ref 指向错误"})
    for u in cr["unused_labels"][:30]:
        infos.append({"line": u["line"], "msg": f"\\label{{{u['label']}}} 未被引用", "fix": "如无需交叉引用可删除"})

    # 8 中文与宏包
    if re.search(r"[\u4e00-\u9fff]", text) and not re.search(r"\\(ctex|usepackage\{ctex\}|usepackage\[UTF8\]\{ctex\}|xeCJK|usepackage\{xeCJK\})", text):
        warnings.append({"line": 1, "msg": "含中文但未加载 ctex/xeCJK",
                         "fix": "加载 \\usepackage{ctex} 并用 xelatex 编译，否则中文不显示"})

    # 9 图片路径
    for m in GRAPHICS.finditer(text):
        infos.append({"line": line_of(text, m.start()), "msg": f"\\includegraphics{{{m.group(1)}}}",
                      "fix": "确认该文件在编译目录或 \\graphicspath 内，扩展名可省"})

    stats = {"errors": len(errors), "warnings": len(warnings), "infos": len(infos),
             "cites": len(cr["cites"]), "labels": len(cr["labels"]), "refs": len(cr["refs"]),
             "environments": len(env_used)}
    report = {
        "ok": len(errors) == 0, "tex": str(args.tex), "bib": args.bib,
        "stats": stats, "errors": errors[:80], "warnings": warnings[:80], "infos": infos[:60],
        "label_ref_map": {"labels": cr["labels"][:80], "refs": cr["refs"][:80],
                          "dangling_refs": cr["dangling_refs"], "duplicate_labels": cr["duplicate_labels"]},
        "verification_hint": {
            "compile_readiness": f"静态错误 {len(errors)} 条（应为 0 才能进入编译）；警告 {len(warnings)} 条",
            "reference_integrity": f"\\cite {len(cr['cites'])} 处（悬空 {len(cr['dangling_cites'])}）；\\ref {len(cr['refs'])} 处（悬空 {len(cr['dangling_refs'])}）",
            "label_uniqueness": f"label {len(cr['labels'])} 个（重复 {len(cr['duplicate_labels'])}）",
            "structure_validity": f"环境 {stats['environments']} 类；结构错误 {len([e for e in errors if '\\begin' in e.get('msg','') or '\\end' in e.get('msg','')])} 条",
        },
    }
    out = _as_outdir(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "tex_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# LaTeX 静态检查报告", "",
          f"- 错误 {len(errors)}｜警告 {len(warnings)}｜提示 {len(infos)}",
          f"- \\cite {stats['cites']} 处｜\\label {stats['labels']} 个｜\\ref {stats['refs']} 处", ""]
    for title, items in [("错误（几乎必然编译失败）", errors),
                         ("警告（可能失败或排版异常）", warnings),
                         ("提示（建议项）", infos)]:
        if items:
            md += [f"## {title}", ""]
            for it in items[:30]:
                md.append(f"- L{it.get('line','?')} {it.get('msg','')} → {it.get('fix','')}")
            md.append("")
    md += ["## 自检口径建议", ""] + [f"- `{k}`：{v}" for k, v in report["verification_hint"].items()]
    (out / "tex_report.md").write_text("\n".join(md), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))
    return 0


def cmd_labels(args):
    text = strip_comments(Path(args.tex).read_text(encoding="utf-8", errors="replace"))
    bib_keys = load_bib_keys(args.bib) if args.bib else set()
    cr = check_cites_refs(text, bib_keys)
    print(json.dumps({"cites": cr["cites"][:120], "labels": cr["labels"][:120],
                      "refs": cr["refs"][:120], "dangling_cites": cr["dangling_cites"],
                      "dangling_refs": cr["dangling_refs"],
                      "duplicate_labels": cr["duplicate_labels"],
                      "unused_labels": cr["unused_labels"][:60]}, ensure_ascii=False, indent=2))
    return 0



def _blank_contract_value(v):
    """合同字段的空占位：形状对、内容空，绝不复制合同示例当作答案。"""
    if isinstance(v, dict):
        return {}
    if isinstance(v, list):
        return []
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return 0
    return ""

def cmd_init(args):
    """读真实 case.json，先落盘含全部合同字段的 partial result.json 骨架。"""
    try:
        case = json.loads(Path(args.case).read_text(encoding="utf-8"))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": "case.json 无法读取: %s" % exc}, ensure_ascii=False))
        return 1
    if not isinstance(case, dict):
        print(json.dumps({"ok": False, "error": "case.json 顶层必须是对象"}, ensure_ascii=False))
        return 1
    contract = case.get("output_contract") or {}
    if not isinstance(contract, dict):
        contract = {}
    skeleton = {
        "case_id": case.get("case_id", "N/A"),
        "status": "partial",
        "latex_artifacts": [],
        "main_result": {},
        "compile_diagnosis": {"passes": [], "final_exit_code": None, "errors": [],
                              "warnings": [], "converged": False},
        "revision_record": [],
        "formula_table_check": [],
        "build_manifest": {"engine": "unknown", "tex_distribution": "unknown",
                           "template_version": "unknown", "packages": [], "fonts": [],
                           "commands": [], "passes": [], "output_files": []},
        "evidence_map": [],
        "verification": {k: {"result": "na", "evidence": "pending"} for k in
                         ["compile_success", "error_root_cause", "formula_numbering", "table_width",
                          "citation_ref_convergence", "template_required_fields", "anchor_spotcheck",
                          "no_new_facts", "editable_source"]},
        "uncertainties": [],
        "sources": [str(args.case)],
        "change_log": [{"issue": "initialized", "fix": "先写合同骨架，源码与编译结果待真实运行填充",
                        "location": "result.json", "verified": "file exists"}],

    }
    for key, value in contract.items():
        if key not in skeleton or skeleton[key] in (None, "", [], {}):
            skeleton[key] = _blank_contract_value(value)
    skeleton["contract_values"] = contract
    outdir = _as_outdir(args.out)
    target = outdir / "result.json"
    target.write_text(json.dumps(skeleton, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "case_id": skeleton["case_id"],
                      "contract_fields": len(contract), "status": "partial", "out": str(target)},
                     ensure_ascii=False))
    return 0


PKG_FOR_MACRO = [
    (r"\\(?:toprule|midrule|bottomrule|cmidrule|addlinespace)\b", "booktabs"),
    (r"\\includegraphics\b", "graphicx"),
    (r"\\multirow\b", "multirow"),
    (r"\\url\b", "url"),
    (r"\\(?:textcolor|color|colorbox)\b", "xcolor"),
    (r"\\(?:SI|num|si)\s*[\[{]", "siunitx"),
    (r"\\mathbb\b", "amssymb"),
    (r"\\ce\s*\{", "mhchem"),
    (r"\\(?:toprule|midrule)", "booktabs"),
]

CLASS_HINT = {
    "missing_package": "宏包未安装或拼错：换等价宏包，或在 handover 里写明需预装",
    "undefined_control_sequence": "命令未定义：多半是宏包没加载或拼写错（对照前一行看是否漏了 \\usepackage）",
    "undefined_ref": "交叉引用没收敛：确认 \\label 存在，并再编译一轮",
    "undefined_cite": "引用键在 .bib 里不存在，或没跑 bibtex/biber",
    "structure": "环境/括号不配对：先看报错行前 5 行，根因常在上游",
    "math": "数学模式问题：缺 $、上下标缺参数、& 在非对齐环境里",
    "table": "表格列数与列声明不符：数该行 & 是否比列声明多",
    "font": "字体缺失：改用模板自带字体或用 xelatex + ctex",
    "overfull": "内容溢出：调列宽/缩放，别用 \\resizebox 掩盖",
    "other": "按报错行号定位，先修第一条，后面的多半是级联",
}


def _preamble_span(text):
    """返回导言区插入点（\\begin{document} 之前）与是否已有导言区。"""
    m = re.search(r"\\begin\s*\{document\}", text)
    return (m.start() if m else len(text)), bool(m)


def cmd_fix(args):
    """保守自动修复：只做"改了一定不会错"的几件事，每处改动都记账。

    覆盖：环境缺 \\end、花括号少闭几个、缺 \\documentclass/\\begin{document} 骨架、
    检测到宏命令却没加载对应宏包、含中文没加载 ctex。
    不做：改你的措辞、动 tabular 里的 & 数量、删注释——这些需要判断，交给 Agent。
    """
    path = Path(args.tex)
    raw = path.read_text(encoding="utf-8", errors="replace")
    text = strip_comments(raw)
    fixes = []
    out_text = raw

    pre_pos, has_doc = _preamble_span(out_text)

    # 1 缺骨架
    if "\\documentclass" not in text:
        out_text = "\\documentclass[12pt]{article}\n" + out_text
        fixes.append({"rule": "skeleton", "line": 1, "action": "补 \\documentclass[12pt]{article}",
                      "before": "", "after": "\\documentclass[12pt]{article}"})
        pre_pos, has_doc = _preamble_span(out_text)
    if not has_doc:
        out_text += "\n\\begin{document}\n% 正文\n\\end{document}\n"
        fixes.append({"rule": "skeleton", "line": out_text.count("\n"), "action": "补 document 环境",
                      "before": "", "after": "\\begin{document} ... \\end{document}"})
        pre_pos, has_doc = _preamble_span(out_text)

    # 2 宏包补齐（插在导言区末尾）
    inserts = []
    declared = set(re.findall(r"\\usepackage(?:\[[^\]]*\])?\{([^}]+)\}", out_text))
    declared = {p.strip() for group in declared for p in group.split(",")}
    if re.search(r"[\u4e00-\u9fff]", text) and not ({"ctex", "xeCJK"} & declared):
        inserts.append("ctex")
    for pat, pkg in PKG_FOR_MACRO:
        if re.search(pat, text) and pkg not in declared and pkg not in inserts:
            inserts.append(pkg)
    if inserts:
        block = "".join("\\usepackage{%s}\n" % p for p in inserts)
        out_text = out_text[:pre_pos] + block + out_text[pre_pos:]
        for p in inserts:
            fixes.append({"rule": "package", "line": 1, "action": f"补 \\usepackage{{{p}}}（源码用到但未加载）",
                          "before": "", "after": f"\\usepackage{{{p}}}"})

    # 3 环境缺 \end：按未闭合顺序逆序补在 \end{document} 之前
    env_errors, _ = parse_envs(strip_comments(out_text))
    to_close = []
    for e in env_errors:
        if e.get("unclosed"):
            to_close.extend([n for n, _ in e["unclosed"]])
    if to_close:
        closers = "".join("\\end{%s}\n" % n for n in reversed(to_close))
        m = re.search(r"\\end\s*\{document\}", out_text)
        pos = m.start() if m else len(out_text)
        out_text = out_text[:pos] + closers + out_text[pos:]
        for n in to_close:
            fixes.append({"rule": "env", "line": line_of(text, len(text)), "action": f"补 \\end{{{n}}}",
                          "before": "", "after": f"\\end{{{n}}}"})

    # 4 花括号：少量未闭合时在文末补齐（差得多说明结构有问题，不硬补）
    depth, first_bad = count_brace_balance(strip_comments(out_text))
    if first_bad:
        fixes.append({"rule": "brace", "line": first_bad, "action": "存在多余 }，需人工确认（未自动改）",
                      "before": "", "after": ""})
    if 0 < depth <= 5:
        m = re.search(r"\\end\s*\{document\}", out_text)
        pos = m.start() if m else len(out_text)
        out_text = out_text[:pos] + "}" * depth + "\n" + out_text[pos:]
        fixes.append({"rule": "brace", "line": line_of(strip_comments(out_text), pos),
                      "action": f"文末补 {depth} 个 }}（花括号未闭合）", "before": "", "after": "}" * depth})

    outdir = _as_outdir(args.out)
    target = Path(args.fixed) if getattr(args, "fixed", None) else outdir / (path.stem + ".fixed.tex")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(out_text, encoding="utf-8")
    report = {"ok": True, "tex_in": str(path), "tex_out": str(target),
              "changes": len(fixes), "by_rule": {},
              "note": "只做保守修复；tabular 列数、措辞、注释未动。"}
    for f in fixes:
        report["by_rule"][f["rule"]] = report["by_rule"].get(f["rule"], 0) + 1
    (outdir / "fix_report.json").write_text(json.dumps({**report, "fixes": fixes}, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# LaTeX 自动修复报告", "", f"- 输入 `{path}` → 输出 `{target}`",
          f"- 改动 {len(fixes)} 处：" + "、".join(f"{k}×{v}" for k, v in report["by_rule"].items()), ""]
    for f in fixes:
        md.append(f"- [{f['rule']}] L{f['line']} {f['action']}")
    (outdir / "fix_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


def parse_latex_log(text):
    """把 .log / -file-line-error 输出解析成分类错误表：同一根因只留第一条。"""
    errors, warnings = [], []
    seen = set()
    lines = text.splitlines()

    def add(bucket, cls, msg, line=None, detail=""):
        key = (cls, msg[:80])
        if key in seen:
            return
        seen.add(key)
        bucket.append({"class": cls, "line": line, "msg": msg.strip()[:300],
                       "hint": CLASS_HINT.get(cls, CLASS_HINT["other"]), "detail": detail[:300]})

    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^(.+?\.(?:tex|sty|cls|bib|def)):(\d+):\s*(.+)$", ln)
        if m:
            msg = m.group(3)
            cls = "other"
            if "Undefined control sequence" in msg:
                cls = "undefined_control_sequence"
            elif "not found" in msg or "File `" in msg:
                cls = "missing_package"
            elif "Missing $" in msg:
                cls = "math"
            elif "Extra alignment tab" in msg or "Misplaced alignment" in msg:
                cls = "table"
            add(errors, cls, f"{m.group(1)}:{m.group(2)} {msg}", int(m.group(2)))
            i += 1
            continue
        m = re.match(r"^!\s*(.+)$", ln)
        if m:
            msg = m.group(1)
            ctx, line_no = "", None
            for j in range(i + 1, min(i + 6, len(lines))):
                lm = re.match(r"^l\.(\d+)\s*(.*)$", lines[j])
                if lm:
                    line_no, ctx = int(lm.group(1)), lm.group(2)
                    break
            cls = "other"
            low = msg.lower()
            if "undefined control sequence" in low:
                cls = "undefined_control_sequence"
            elif "file" in low and "not found" in low:
                cls = "missing_package"
            elif "missing $ inserted" in low or "math" in low:
                cls = "math"
            elif "alignment tab" in low or "tabular" in low:
                cls = "table"
            elif "environment" in low or "end occurred" in low or "runaway" in low:
                cls = "structure"
            elif "font" in low:
                cls = "font"
            add(errors, cls, msg, line_no, ctx)
            i += 1
            continue
        m = re.search(r"LaTeX Warning: Reference `([^']*)'", ln)
        if m:
            add(warnings, "undefined_ref", f"未定义引用 `{m.group(1)}'（再编译一轮可消除）")
            i += 1
            continue
        m = re.search(r"LaTeX Warning: Citation `([^']*)'", ln)
        if m:
            add(warnings, "undefined_cite", f"未定义文献 `{m.group(1)}'（检查 .bib 或跑 bibtex）")
            i += 1
            continue
        if ln.startswith("Overfull \\hbox"):
            add(warnings, "overfull", ln.replace("Overfull ", ""))
        i += 1
    overfull = sum(1 for w in warnings if w["class"] == "overfull")
    by_class = {}
    for e in errors + warnings:
        by_class[e["class"]] = by_class.get(e["class"], 0) + 1
    return {"errors": errors, "warnings": warnings, "by_class": by_class,
            "overfull_count": overfull,
            "needs_rerun": bool(re.search(r"Rerun to get|Rerun LaTeX|rerunfilecheck", text)),
            "undefined_refs": sum(1 for w in warnings if w["class"] == "undefined_ref"),
            "undefined_cites": sum(1 for w in warnings if w["class"] == "undefined_cite")}


def cmd_log(args):
    text = Path(args.log).read_text(encoding="utf-8", errors="replace")
    parsed = parse_latex_log(text)
    outdir = _as_outdir(args.out)
    report = {"log": str(args.log), **parsed,
              "root_cause": parsed["errors"][0]["msg"] if parsed["errors"] else ""}
    (outdir / "log_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md = ["# 编译日志诊断", "",
          f"- 错误 {len(parsed['errors'])}｜警告 {len(parsed['warnings'])}｜溢出盒 {parsed['overfull_count']}",
          f"- 需要再编译：{'是' if parsed['needs_rerun'] else '否'}｜未定义引用 {parsed['undefined_refs']}｜未定义文献 {parsed['undefined_cites']}", ""]
    if parsed["errors"]:
        md += ["## 错误（按出现顺序，先修第一条）", ""]
        for e in parsed["errors"][:30]:
            loc = f"L{e['line']} " if e.get("line") else ""
            md.append(f"- {loc}[{e['class']}] {e['msg']}")
            md.append(f"  - {e['hint']}")
            if e.get("detail"):
                md.append(f"  - 上下文：`{e['detail'][:120]}`")
        md.append("")
    if parsed["warnings"]:
        md += ["## 警告", ""] + [f"- [{w['class']}] {w['msg']}" for w in parsed["warnings"][:20]]
    (outdir / "log_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(json.dumps({"errors": len(parsed["errors"]), "warnings": len(parsed["warnings"]),
                      "by_class": parsed["by_class"], "root_cause": report["root_cause"][:120]}, ensure_ascii=False))
    return 0


def _which(name):
    from shutil import which
    return which(name)


def cmd_build(args):
    """真实编译闭环：探测引擎 → 编译 → 日志诊断 → 需要时跑 bibtex/biber → 再编译，直到收敛。

    镜像里没有 TeX 时会返回 status=no_engine 并明确提示改用 check+fix 静态兜底，
    绝不伪造"编译通过"的结论。
    """
    import subprocess
    tex = Path(args.tex).resolve()
    outdir = _as_outdir(args.out)
    workdir = tex.parent
    jobname = tex.stem
    order = [args.engine] if args.engine and args.engine != "auto" else ["xelatex", "pdflatex", "lualatex"]
    engine = next((e for e in order if _which(e)), None)
    if engine is None:
        report = {"status": "no_engine", "engine": None, "tex": str(tex),
                  "hint": "镜像无 TeX 发行版：改用 `check` 拿静态错误、`fix` 做保守修复，并在 uncertainties 写明未能真编译",
                  "searched": order}
        (outdir / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False))
        return 0

    base = [engine, "-interaction=nonstopmode", "-file-line-error", "-halt-on-error" if args.halt else "-no-shell-escape", tex.name]
    rounds, logs, converged = [], [], False
    bib_tool = None
    for rnd in range(1, max(1, args.rounds) + 1):
        proc = subprocess.run(base, cwd=str(workdir), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=args.timeout)
        out = (proc.stdout or "") + (proc.stderr or "")
        logfile = workdir / (jobname + ".log")
        logtext = logfile.read_text(encoding="utf-8", errors="replace") if logfile.exists() else out
        logs.append(f"===== round {rnd} ({engine}) exit={proc.returncode} =====\n{out}")
        parsed = parse_latex_log(logtext)
        rounds.append({"round": rnd, "exit": proc.returncode, "errors": len(parsed["errors"]),
                       "warnings": len(parsed["warnings"]), "needs_rerun": parsed["needs_rerun"],
                       "first_error": parsed["errors"][0]["msg"] if parsed["errors"] else ""})
        # 有引用但还没生成 .bbl → 跑一次 bibtex/biber
        aux = workdir / (jobname + ".aux")
        bcf = workdir / (jobname + ".bcf")
        if rnd == 1 and not (workdir / (jobname + ".bbl")).exists():
            if bcf.exists() and _which("biber"):
                bib_tool = "biber"
            elif aux.exists() and "\\bibdata" in aux.read_text(encoding="utf-8", errors="replace") and _which("bibtex"):
                bib_tool = "bibtex"
            if bib_tool:
                bproc = subprocess.run([bib_tool, jobname], cwd=str(workdir), capture_output=True,
                                       text=True, encoding="utf-8", errors="replace", timeout=args.timeout)
                logs.append(f"===== {bib_tool} exit={bproc.returncode} =====\n{(bproc.stdout or '') + (bproc.stderr or '')}")
        if proc.returncode == 0 and not parsed["needs_rerun"] and not parsed["undefined_refs"] and not parsed["undefined_cites"]:
            converged = True
            break
        if proc.returncode != 0 and parsed["errors"]:
            break  # 硬错误：改源码，不要靠多编译几轮撞过去
    pdf = workdir / (jobname + ".pdf")
    (outdir / "compile_log.txt").write_text("\n".join(logs), encoding="utf-8")
    report = {"status": "compiled" if pdf.exists() else "failed", "engine": engine, "bib_tool": bib_tool,
              "rounds": rounds, "converged": converged, "pdf": str(pdf) if pdf.exists() else None,
              "pdf_bytes": pdf.stat().st_size if pdf.exists() else 0,
              "commands": " ".join(base)}
    (outdir / "build_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("status", "engine", "converged", "pdf_bytes")}, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser(description="LaTeX 源码静态检查")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ini = sub.add_parser("init"); ini.add_argument("--case", required=True); ini.add_argument("--out", required=True)
    s1 = sub.add_parser("check"); s1.add_argument("--tex", required=True)
    s1.add_argument("--bib"); s1.add_argument("--out", required=True)
    s2 = sub.add_parser("labels"); s2.add_argument("--tex", required=True); s2.add_argument("--bib")
    s3 = sub.add_parser("fix"); s3.add_argument("--tex", required=True)
    s3.add_argument("--out", required=True); s3.add_argument("--fixed")
    s4 = sub.add_parser("log"); s4.add_argument("--log", required=True); s4.add_argument("--out", required=True)
    s5 = sub.add_parser("build"); s5.add_argument("--tex", required=True); s5.add_argument("--out", required=True)
    s5.add_argument("--engine", default="auto"); s5.add_argument("--rounds", type=int, default=3)
    s5.add_argument("--timeout", type=int, default=180); s5.add_argument("--halt", action="store_true")
    a = ap.parse_args()
    return {"check": cmd_check, "labels": cmd_labels, "init": cmd_init,
            "fix": cmd_fix, "log": cmd_log, "build": cmd_build}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
