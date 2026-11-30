#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
latex_outline.py - 从 .tex 源码推演编译后的结构与编号，产出 formula_table_check。

不依赖 TeX 发行版，纯标准库。解决的问题：交付契约要求逐条核对「公式编号 / 表格列宽 /
交叉引用 / 模板必填项」，但沙箱里往往没有 LaTeX，编译跑不起来，Agent 只能肉眼数公式。
本工具按源码顺序推演自动编号（含 nonumber / tag 的例外）、逐表核对列格式与每行列数、
把引用键回查 .bib，直接产出可写进 result.json 的 formula_table_check 数组。

用法:
  python3 latex_outline.py outline --tex /app/work/main.tex --bib /app/work/refs.bib --out /app/work
输出:
  outline_report.json / formula_table_check.json / outline_report.md
"""

import argparse
import json
import sys
from pathlib import Path

BS = chr(92)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tex_lint as T  # noqa: E402  复用 strip_comments / LABEL / CITE / TABULAR / load_bib_keys

NUMBERED = ("equation", "align", "gather", "multline", "eqnarray", "alignat", "flalign")
UNNUMBERED = ("equation*", "align*", "gather*", "multline*", "eqnarray*",
              "alignat*", "flalign*", "displaymath")
REQUIRED_FIELDS = (("title", "题名"), ("author", "作者"))


# ---------- 基础扫描（不用正则，避免反斜杠转义出错） ----------

def brace_end(text, i):
    """i 指向 '{'，返回配对 '}' 的下标；找不到返回 -1。"""
    if i >= len(text) or text[i] != "{":
        return -1
    depth = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
    return -1


def brace_content(text, i):
    j = brace_end(text, i)
    return text[i + 1:j] if j > 0 else ""


def find_cmd(text, name, start=0):
    """找命令 \\name[opt]{arg}，返回 (命令起始, 参数内容, 结束位置)；没有返回 (-1, '', -1)。"""
    key = BS + name
    i = text.find(key, start)
    while i >= 0:
        j = i + len(key)
        if j < len(text) and text[j] == "*":
            j += 1
        while j < len(text) and text[j] in " \t\n":
            j += 1
        if j < len(text) and text[j] == "[":
            k = text.find("]", j)
            if k > 0:
                j = k + 1
                while j < len(text) and text[j] in " \t\n":
                    j += 1
        if j < len(text) and text[j] == "{":
            e = brace_end(text, j)
            if e > 0:
                return i, text[j + 1:e], e + 1
        i = text.find(key, i + 1)
    return -1, "", -1


def iter_env(text, env):
    """yield (起始位置, 环境体) for each \\begin{env} ... \\end{env}。"""
    b = BS + "begin{" + env + "}"
    e = BS + "end{" + env + "}"
    pos = 0
    while True:
        i = text.find(b, pos)
        if i < 0:
            return
        j = text.find(e, i + len(b))
        if j < 0:
            return
        yield i, text[i + len(b):j]
        pos = j + len(e)


def has_env(text, env):
    return (BS + "begin{" + env + "}") in text


def split_rows(body):
    """按 \\\\ 切行，跳过紧随其后的可选长度参数。"""
    out, i = [], 0
    while i < len(body):
        k = body.find(BS + BS, i)
        if k < 0:
            out.append(body[i:])
            break
        out.append(body[i:k])
        j = k + 2
        if j < len(body) and body[j] == "[":
            m = body.find("]", j)
            if m > 0:
                j = m + 1
        i = j
    return out


def strip_escapes(row):
    """去掉 \\& 这类转义，避免误计列分隔符。"""
    return row.replace(BS + "&", "").replace(BS + BS, "")


# ---------- 公式编号推演 ----------

def collect_equations(text):
    """按源码顺序推演自动编号。返回每行一条记录。"""
    found = []
    for env in NUMBERED + UNNUMBERED:
        for pos, body in iter_env(text, env):
            found.append((pos, env, body))
    found.sort(key=lambda x: x[0])

    counter = 0
    rows = []
    for pos, env, body in found:
        line = T.line_of(text, pos)
        numbered = env in NUMBERED
        if not numbered:
            labels = T.LABEL.findall(body)
            rows.append({"env": env, "line": line, "label": labels[0] if labels else "",
                         "number": None, "numbered": False, "tag": None})
            continue
        for piece in split_rows(body):
            if not piece.strip():
                continue
            tag = None
            ti = piece.find(BS + "tag")
            if ti >= 0:
                k = piece.find("{", ti)
                if k > 0:
                    tag = brace_content(piece, k).strip()
            nonum = (BS + "nonumber") in piece or (BS + "notag") in piece
            if tag:
                num = tag
            elif nonum:
                num = None
            else:
                counter += 1
                num = str(counter)
            labels = T.LABEL.findall(piece)
            if num is None and not labels:
                continue
            rows.append({"env": env, "line": line,
                         "label": labels[0] if labels else "",
                         "number": num, "numbered": num is not None, "tag": tag})
    return rows


# ---------- 表格结构核对 ----------

def count_cols(spec):
    """解析 tabular 列格式串 -> 声明的列数。支持 l c r X p{} m{} b{} *{n}{} @{} |。"""
    n, i = 0, 0
    while i < len(spec):
        ch = spec[i]
        if ch in "lcrX":
            n += 1
            i += 1
        elif ch in "pmb":
            n += 1
            if i + 1 < len(spec) and spec[i + 1] == "{":
                j = brace_end(spec, i + 1)
                i = (j + 1) if j > 0 else i + 2
            else:
                i += 1
        elif ch == "*":
            if i + 1 < len(spec) and spec[i + 1] == "{":
                j = brace_end(spec, i + 1)
                try:
                    cnt = int(spec[i + 2:j].strip())
                except Exception:
                    cnt = 1
                k = j + 1
                sub = ""
                if k < len(spec) and spec[k] == "{":
                    m = brace_end(spec, k)
                    sub = spec[k + 1:m] if m > 0 else ""
                    k = (m + 1) if m > 0 else k
                n += cnt * count_cols(sub)
                i = k
            else:
                i += 1
        elif ch in "@!><":
            if i + 1 < len(spec) and spec[i + 1] == "{":
                j = brace_end(spec, i + 1)
                i = (j + 1) if j > 0 else i + 1
            else:
                i += 1
        else:
            i += 1
    return n


def enclosing_table(text, pos):
    """返回 (caption, label, in_table)。仅当 pos 落在 table 环境内才归属。"""
    b = BS + "begin{table"
    e = BS + "end{table"
    last_b = text.rfind(b, 0, pos)
    if last_b < 0:
        return "", "", False
    last_e = text.rfind(e, 0, pos)
    if last_e > last_b:
        return "", "", False
    end = text.find(e, pos)
    body = text[last_b:end if end > 0 else len(text)]
    cap = find_cmd(body, "caption")[1] or ""
    labels = T.LABEL.findall(body)
    return cap if isinstance(cap, str) else "", (labels[0] if labels else ""), True


TABULAR_ENVS = ("tabular", "tabular*", "tabularx", "longtable")


def iter_tabular(text):
    """yield (起始, 环境名, 列格式串, 表体)。列格式串取最后一个花括号组，兼容 *{n}{c} 与 tabularx 的宽度参数。"""
    for env in TABULAR_ENVS:
        key = BS + "begin{" + env + "}"
        pos = 0
        while True:
            i = text.find(key, pos)
            if i < 0:
                break
            k = i + len(key)
            while k < len(text) and text[k] in " \t\n":
                k += 1
            if k < len(text) and text[k] == "[":
                m = text.find("]", k)
                k = (m + 1) if m > 0 else k + 1
            specs = []
            while k < len(text) and text[k] == "{":
                e = brace_end(text, k)
                if e < 0:
                    break
                specs.append(text[k + 1:e])
                k = e + 1
                while k < len(text) and text[k] in " \t\n":
                    k += 1
                if len(specs) >= 2:
                    break
            spec = specs[-1] if specs else ""
            endkey = BS + "end{" + env + "}"
            e2 = text.find(endkey, k)
            body = text[k:e2] if e2 > 0 else ""
            yield i, env, spec, body
            pos = (e2 + len(endkey)) if e2 > 0 else i + len(key)
        # 继续下一个环境名


NOISE_CMDS = ("caption", "label", "endfirsthead", "endhead", "endfoot", "endlastfoot")


def strip_noise(row):
    """删掉 caption / label / 表格续页标记，剩下的才是可能有数据的部分。"""
    s = row
    for cmd in NOISE_CMDS:
        while True:
            k = s.find(BS + cmd)
            if k < 0:
                break
            j = k + len(BS + cmd)
            while j < len(s) and s[j].isalpha():
                j += 1
            while j < len(s) and s[j] in " \t":
                j += 1
            if j < len(s) and s[j] == "{":
                e = brace_end(s, j)
                j = (e + 1) if e > 0 else j
            elif j < len(s) and s[j] == "[":
                m = s.find("]", j)
                j = (m + 1) if m > 0 else j
            s = s[:k] + s[j:]
    return s


def is_rule_row(row):
    """纯规则线行（toprule / midrule / bottomrule / hline / cmidrule / caption）不是数据行。"""
    s = strip_noise(row).strip()
    if not s:
        return True
    out, i = [], 0
    while i < len(s):
        if s[i] == BS:
            j = i + 1
            while j < len(s) and s[j].isalpha():
                j += 1
            while j < len(s) and s[j] in "[]0123456789.-+ ":
                j += 1
            i = j
        else:
            out.append(s[i])
            i += 1
    rest = "".join(out).strip()
    return rest == "" or rest in ("()", "[]", "|")


def count_cells(row):
    """一行实际占几列：& 数 + 1，再把 multicolumn 的跨度并进去。"""
    r = strip_escapes(strip_noise(row))
    mc_total, mc_count = 0, 0
    while True:
        k = r.find(BS + "multicolumn")
        if k < 0:
            break
        b1 = r.find("{", k)
        if b1 < 0:
            break
        e1 = brace_end(r, b1)
        try:
            n = int(r[b1 + 1:e1].strip())
        except Exception:
            n = 1
        k2 = e1 + 1
        for _ in range(2):
            while k2 < len(r) and r[k2] in " \t":
                k2 += 1
            if k2 < len(r) and r[k2] == "{":
                e = brace_end(r, k2)
                k2 = (e + 1) if e > 0 else k2
        r = r[:k] + " __MC__ " + r[k2:]
        mc_total += n
        mc_count += 1
    return (r.count("&") + 1) - mc_count + mc_total


def collect_tables(text):
    out = []
    for start, env, spec, body in iter_tabular(text):
        cols = count_cols(spec)
        line = T.line_of(text, start)
        bad_rows, rowcount = [], 0
        for row in split_rows(body):
            if is_rule_row(row):
                continue
            rowcount += 1
            cells = count_cells(row)
            if cells != cols:
                bad_rows.append({"row": rowcount, "cells": cells})
        cap, label, in_table = enclosing_table(text, start)
        if not in_table:
            # longtable 没有 table 环境，题注就在表体里；再从表体前文兜底
            inner = find_cmd(body, "caption")[1]
            if isinstance(inner, str) and inner.strip():
                cap = inner
            else:
                head = text[max(0, start - 400):start]
                best = ""
                p = 0
                while True:
                    hit = find_cmd(head, "caption", p)
                    if hit[0] < 0:
                        break
                    best = hit[1] if isinstance(hit[1], str) else ""
                    p = hit[2]
                cap = best or cap
        out.append({"env": env, "spec": spec.strip(), "cols": cols, "line": line,
                    "rows": rowcount, "bad_rows": bad_rows[:10],
                    "caption": cap.strip()[:80], "label": label, "in_table": in_table})
    return out


# ---------- 引用与必填项 ----------

def collect_cites(text, bib_path):
    keys = []
    for m in T.CITE.finditer(text):
        for k in m.group(1).split(","):
            k = k.strip()
            if k and k not in keys:
                keys.append(k)
    bib_keys = T.load_bib_keys(bib_path) if bib_path else set()
    resolved = {k: (k in bib_keys) for k in keys} if bib_keys else {}
    return keys, bib_keys, resolved


def collect_required(text):
    out = []
    doc = find_cmd(text, "documentclass")[1]
    out.append(("documentclass", bool(str(doc).strip()), "文档类"))
    for name, cn in REQUIRED_FIELDS:
        val = find_cmd(text, name)[1]
        out.append((name, bool(str(val).strip()), cn))
    out.append(("maketitle", (BS + "maketitle") in text, "题名块已输出"))
    out.append(("abstract", has_env(text, "abstract"), "摘要环境"))
    has_kw = (BS + "keywords") in text or (BS + "keyword") in text or "keyword" in text.lower()
    out.append(("keywords", has_kw, "关键词"))
    return out


# ---------- 主命令 ----------

def cmd_outline(args):
    path = Path(args.tex)
    if not path.exists():
        print(json.dumps({"ok": False, "error": "tex 不存在: %s" % path}, ensure_ascii=False))
        return 1
    text = T.strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    if not text.strip():
        print(json.dumps({"ok": False, "error": "tex 为空"}, ensure_ascii=False))
        return 1
    name = path.name
    checks = []

    # 1) 公式编号
    eqs = collect_equations(text)
    defined = set()
    for e in eqs:
        if e["label"]:
            defined.add(e["label"])
        if not e["label"] and not e["numbered"]:
            continue
        intended = "(%s)" % e["number"] if e["numbered"] else "unnumbered"
        anchor = "%s:%d" % (name, e["line"])
        item = e["label"] or "第%d个编号公式" % (int(e["number"]) if e["number"] and e["number"].isdigit() else 0)
        consistent = e["numbered"]
        checks.append({
            "item": item, "kind": "equation",
            "intended": intended,
            "actual": "自动编号 %s" % (intended if e["numbered"] else "无编号"),
            "consistent": consistent,
            "anchor": "tex:" + anchor,
        })

    # 2) 表格：先收集，把表 label 并入已定义集合，避免 ref 检查误报
    tables = collect_tables(text)
    for t in tables:
        if t["label"]:
            defined.add(t["label"])

    # 3) 交叉引用是否都指向已定义标签
    refs_used = []
    for m in T.REF.finditer(text):
        for r in m.group(1).split(","):
            r = r.strip()
            if r and r not in refs_used:
                refs_used.append(r)
    dangling = [r for r in refs_used if r not in defined]
    checks.append({
        "item": "交叉引用 %d 处" % len(refs_used), "kind": "ref",
        "intended": "全部指向已定义 label",
        "actual": ("未定义 %d 个: %s" % (len(dangling), ", ".join(dangling[:5]))) if dangling else "全部已定义",
        "consistent": not dangling,
        "anchor": "tex:%s" % name,
    })

    # 4) 表格列数与列格式
    for t in tables:
        item = t["label"] or (t["caption"][:40] if t["caption"] else "表格@L%d" % t["line"])
        if t["bad_rows"]:
            actual = "声明 %d 列，第 %s 行列数不符" % (
                t["cols"], "/".join(str(b["row"]) for b in t["bad_rows"][:3]))
        else:
            actual = "声明 %d 列，%d 行全部匹配" % (t["cols"], t["rows"])
        checks.append({
            "item": item, "kind": "table",
            "intended": "%d 列（%s）" % (t["cols"], t["spec"]),
            "actual": actual,
            "consistent": not t["bad_rows"] and t["cols"] > 0,
            "anchor": "tex:%s:%d" % (name, t["line"]),
        })

    # 4) 引用键回查 .bib
    keys, bib_keys, resolved = collect_cites(text, args.bib)
    missing = [k for k, ok in resolved.items() if not ok]
    if keys:
        checks.append({
            "item": "引用键 %d 个" % len(keys), "kind": "cite",
            "intended": "全部在参考文献库中可解析",
            "actual": ("缺失 %d 个: %s" % (len(missing), ", ".join(missing[:5]))) if missing
                      else ("全部可解析" if bib_keys else "未提供 --bib，无法回查"),
            "consistent": (not missing) if bib_keys else False,
            "anchor": "tex:%s" % name,
        })

    # 5) 模板必填项
    for field, present, cn in collect_required(text):
        checks.append({
            "item": cn, "kind": "template_field",
            "intended": "present",
            "actual": "present" if present else "missing",
            "consistent": present,
            "anchor": "tex:%s" % name,
        })

    total = len(checks)
    ok = sum(1 for c in checks if c["consistent"])
    report = {
        "ok": True,
        "tex": str(path),
        "documentclass": str(find_cmd(text, "documentclass")[1]).strip(),
        "packages": [p.strip() for p in str(find_cmd(text, "documentclass")[1]).split(",") if p.strip()],
        "lines": text.count("\n") + 1,
        "equations": eqs,
        "tables": tables,
        "cite_keys": keys,
        "dangling_refs": dangling,
        "required_fields": [{"field": f, "present": p, "label": cn} for f, p, cn in collect_required(text)],
        "formula_table_check": checks,
        "summary": {"checks": total, "consistent": ok, "inconsistent": total - ok},
        "verification_hint": {
            "formula_numbering": "%d/%d 个编号公式可定位" % (
                sum(1 for e in eqs if e["numbered"]), max(1, len([e for e in eqs]))),
            "table_width": "%d 张表，列数不符 %d 张" % (
                len(tables), sum(1 for t in tables if t["bad_rows"])),
            "citation_ref_convergence": "引用键 %d（缺 %d），悬空引用 %d" % (
                len(keys), len(missing), len(dangling)),
            "template_required_fields": "%d/%d 项存在" % (
                sum(1 for _, p, _ in collect_required(text)), len(collect_required(text))),
        },
    }

    outdir = T._as_outdir(args.out)
    (outdir / "outline_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (outdir / "formula_table_check.json").write_text(
        json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 源码结构推演（未编译）", "",
          "- 文档类 `%s`｜%d 行｜公式环境 %d｜表格 %d｜引用键 %d｜核对项 %d（一致 %d）" % (
              report["documentclass"] or "未声明", report["lines"], len(eqs), len(tables),
              len(keys), total, ok), "",
          "## 公式编号推演", ""]
    if eqs:
        for e in eqs[:40]:
            tag = e["label"] or "-"
            num = "(%s)" % e["number"] if e["numbered"] else "无编号"
            md.append("- L%d `%s` %s → %s" % (e["line"], e["env"], tag, num))
    else:
        md.append("- 未发现公式环境")
    md += ["", "## 表格列数核对", ""]
    if tables:
        for t in tables[:20]:
            flag = "OK" if not t["bad_rows"] else "列数不符"
            md.append("- L%d `%s` %d 列 / %d 行 / %s / %s" % (
                t["line"], t["env"], t["cols"], t["rows"], flag, t["label"] or t["caption"][:30]))
    else:
        md.append("- 未发现表格")
    md += ["", "## 需处理项", ""]
    bad = [c for c in checks if not c["consistent"]]
    if bad:
        for c in bad:
            md.append("- [%s] %s：%s（%s）" % (c["kind"], c["item"], c["actual"], c["anchor"]))
    else:
        md.append("- 全部通过；仍须真实编译确认。")
    (outdir / "outline_report.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(json.dumps({"ok": True, "checks": total, "consistent": ok,
                      "inconsistent": total - ok,
                      "equations": len(eqs), "tables": len(tables),
                      "missing_cites": missing, "dangling_refs": dangling},
                     ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser(description="LaTeX 源码结构与编号推演")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("outline")
    s.add_argument("--tex", required=True)
    s.add_argument("--bib")
    s.add_argument("--out", required=True)
    a = ap.parse_args()
    return {"outline": cmd_outline}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
