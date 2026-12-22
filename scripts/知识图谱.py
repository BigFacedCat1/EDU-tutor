# -*- coding: utf-8 -*-
"""edu-tutor 知识图谱与掌握度（R2.9.33 产品化 P0）
VERSION: R1

解决“只有六维得分，没有章节—知识点—前置关系—掌握状态—复测记录”的缺口：
  1. 读取 学情台账/知识图谱.csv（科目/章节/知识点/前置知识点/常见错因/掌握状态/复测记录/最近复核日期/证据）；
  2. 归一掌握状态为 未开始 / 未掌握 / 模糊 / 已掌握；
  3. 校验重复节点、缺失前置、前置循环，给出每科 已掌握/模糊/未掌握/未开始 统计；
  4. 计算 next_learnable（前置已掌握的未开始节点）、review_queue（需复测的模糊/未掌握节点）、blocked（前置未满足）；
  5. 输出 学情台账/知识图谱状态.json 与 知识图谱状态.md。

能力边界：
  - 不自动生成知识点内容/题库；图谱节点由老师/家长/教研按模板维护。
  - 掌握状态只按 CSV 与复测记录判定，不替代真实复测。
  - 没有图谱文件时不伪造节点。

用法：
  python scripts\\知识图谱.py --ledger "<台账>" --template
  python scripts\\知识图谱.py --ledger "<台账>" [--input "<知识图谱.csv>"] [--json]
  python scripts\\知识图谱.py --input "<知识图谱.csv>" --json
  python scripts\\知识图谱.py --rules
  python scripts\\知识图谱.py --selftest
退出码：0 成功｜2 参数错｜3 输入缺失｜4 写入失败
"""
import io, os, sys, csv, json, datetime, tempfile, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = "R1"
SCHEMA = "edu-knowledge-graph/v1"
OUT_JSON = u"知识图谱状态.json"
OUT_MD = u"知识图谱状态.md"
CSV_NAME = u"知识图谱.csv"
ROOT = os.path.dirname(HERE)
TPL_ASSET = os.path.join(ROOT, "assets", u"台账模板", u"知识图谱.csv")
FIELDS = [u"科目", u"章节", u"知识点", u"前置知识点", u"常见错因", u"掌握状态", u"复测记录", u"最近复核日期", u"证据"]
STATUSES = [u"未开始", u"未掌握", u"模糊", u"已掌握"]

RULES = [
    ("K01", u"输入固定字段：科目/章节/知识点/前置知识点/常见错因/掌握状态/复测记录/最近复核日期/证据"),
    ("K02", u"掌握状态只允许 未开始/未掌握/模糊/已掌握；中文别名按固定映射归一，未知状态记警告并按未掌握处理"),
    ("K03", u"同一科目下知识点作为唯一键；重复节点记警告并保留全部记录"),
    ("K04", u"前置知识点按同科节点匹配；找不到前置记警告，不视为前置已掌握"),
    ("K05", u"next_learnable = 未开始且前置已掌握；review_queue = 模糊/未掌握；blocked = 前置未满足或缺失；存在前置循环时记警告"),
    ("K06", u"只写 知识图谱状态.json/.md，不改原始 CSV，不自动生成教学讲解"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def norm_status(x):
    s = str(x or u"").strip()
    if s in (u"未开始", u"未学", u"未接触", u"未启动", u"待学"):
        return u"未开始", True
    if s in (u"未掌握", u"薄弱", u"不会", u"未过关", u"待提高"):
        return u"未掌握", True
    if s in (u"模糊", u"半会", u"不稳定", u"待巩固", u"半熟"):
        return u"模糊", True
    if s in (u"已掌握", u"掌握", u"熟练", u"通过", u"已过关"):
        return u"已掌握", True
    if not s:
        return u"未掌握", False
    return u"未掌握", False


def split_pre(x):
    s = str(x or u"").strip()
    if not s or s in (u"无", u"-", u"—", u"/", u"空"):
        return []
    for sep in ("；", ";", "，", ",", "、", "|", "\n"):
        s = s.replace(sep, u";")
    return [p.strip() for p in s.split(u";") if p.strip() and p.strip() not in (u"无", u"-", u"—")]


def load_csv(path):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(path, "r", encoding=enc, newline="") as f:
                rd = csv.DictReader(f)
                return [dict(row) for row in rd]
        except UnicodeDecodeError:
            continue
        except Exception:
            return []
    return []


def _find_cycles(nodes):
    adj = {}
    for n in nodes:
        adj.setdefault(n["kp"], [])
    for n in nodes:
        for p in n["prereqs"]:
            if p in adj and p not in adj[n["kp"]]:
                adj[n["kp"]].append(p)
    color = {}
    cycles = []

    def dfs(u, path):
        color[u] = 1
        for v in adj.get(u, []):
            if color.get(v, 0) == 1:
                try:
                    i = path.index(v)
                    cyc = path[i:] + [v]
                    if cyc not in cycles:
                        cycles.append(cyc)
                except ValueError:
                    pass
            elif color.get(v, 0) == 0:
                dfs(v, path + [v])
        color[u] = 2

    for u in sorted(adj.keys()):
        if color.get(u, 0) == 0:
            dfs(u, [u])
    return cycles


def analyze(rows):
    warnings, errors = [], []
    subjects = {}
    seen = {}
    total = 0
    for idx, row in enumerate(rows or [], start=2):
        sub = str(row.get(u"科目") or u"").strip()
        kp = str(row.get(u"知识点") or u"").strip()
        if not sub or not kp:
            errors.append(u"第 %d 行缺科目或知识点" % idx)
            continue
        total += 1
        status, known = norm_status(row.get(u"掌握状态"))
        if not known:
            warnings.append(u"第 %d 行掌握状态「%s」无法识别，按未掌握处理" % (idx, row.get(u"掌握状态") or u"空"))
        key = (sub, kp)
        if key in seen:
            warnings.append(u"科目「%s」知识点「%s」重复出现（第 %d 行）" % (sub, kp, idx))
        seen[key] = seen.get(key, 0) + 1
        node = {
            "subject": sub,
            "chapter": str(row.get(u"章节") or u"未分章").strip() or u"未分章",
            "kp": kp,
            "prereqs": split_pre(row.get(u"前置知识点")),
            "causes": [x.strip() for x in split_pre(row.get(u"常见错因"))],
            "status": status,
            "record": str(row.get(u"复测记录") or u"").strip(),
            "review_date": str(row.get(u"最近复核日期") or u"").strip(),
            "evidence": str(row.get(u"证据") or u"").strip(),
            "row": idx,
        }
        subjects.setdefault(sub, []).append(node)

    subject_out = []
    totals = dict((s, 0) for s in STATUSES)
    for sub in sorted(subjects.keys()):
        nodes = subjects[sub]
        names = set(n["kp"] for n in nodes)
        for n in nodes:
            n["missing_prereqs"] = [p for p in n["prereqs"] if p not in names]
            for p in n["missing_prereqs"]:
                warnings.append(u"科目「%s」知识点「%s」前置「%s」不存在" % (sub, n["kp"], p))
            n["unmet_prereqs"] = []
            for p in n["prereqs"]:
                if p not in names:
                    n["unmet_prereqs"].append(p)
                    continue
                matches = [m for m in nodes if m["kp"] == p]
                if not any(m["status"] == u"已掌握" for m in matches):
                    n["unmet_prereqs"].append(p)
            n["learnable"] = (n["status"] == u"未开始" and not n["unmet_prereqs"] and not n["missing_prereqs"])
            n["blocked"] = bool(n["unmet_prereqs"] or n["missing_prereqs"]) and n["status"] in (u"未开始", u"未掌握", u"模糊")
        counts = dict((s, 0) for s in STATUSES)
        for n in nodes:
            counts[n["status"]] += 1
            totals[n["status"]] += 1
        cycles = _find_cycles(nodes)
        for c in cycles:
            warnings.append(u"科目「%s」前置关系存在循环：%s" % (sub, u" → ".join(c)))
        next_learnable = [{"kp": n["kp"], "chapter": n["chapter"], "prereqs": n["prereqs"]} for n in nodes if n["learnable"]]
        review_queue = [{"kp": n["kp"], "chapter": n["chapter"], "status": n["status"],
                         "review_date": n["review_date"], "causes": n["causes"]}
                        for n in nodes if n["status"] in (u"模糊", u"未掌握")]
        blocked = [{"kp": n["kp"], "chapter": n["chapter"], "status": n["status"],
                    "unmet_prereqs": n["unmet_prereqs"]} for n in nodes if n["blocked"]]
        weak_kps = [{"kp": n["kp"], "chapter": n["chapter"], "status": n["status"], "causes": n["causes"]}
                    for n in nodes if n["status"] in (u"未掌握", u"模糊")]
        mastered = counts[u"已掌握"]
        pct = round(mastered * 100.0 / len(nodes), 1) if nodes else 0.0
        subject_out.append({
            "subject": sub,
            "total": len(nodes),
            "counts": counts,
            "mastery_pct": pct,
            "next_learnable": next_learnable,
            "review_queue": review_queue,
            "blocked": blocked,
            "weak_kps": weak_kps,
            "cycles": cycles,
            "nodes": [{"chapter": n["chapter"], "kp": n["kp"], "prereqs": n["prereqs"],
                       "status": n["status"], "review_date": n["review_date"],
                       "learnable": n["learnable"], "blocked": n["blocked"]} for n in nodes],
        })
    grand = len(subjects) and sum(len(v) for v in subjects.values()) or 0
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total_nodes": grand,
        "subjects": subject_out,
        "summary": {
            "mastered": totals[u"已掌握"], "vague": totals[u"模糊"],
            "weak": totals[u"未掌握"], "not_started": totals[u"未开始"],
            "mastery_pct": round(totals[u"已掌握"] * 100.0 / grand, 1) if grand else 0.0,
            "learnable_count": sum(len(s["next_learnable"]) for s in subject_out),
            "review_count": sum(len(s["review_queue"]) for s in subject_out),
            "blocked_count": sum(len(s["blocked"]) for s in subject_out),
        },
        "warnings": warnings,
        "errors": errors,
        "data_quality": "ok" if (grand > 0 and not errors) else "empty_or_invalid",
    }


def render_md(doc):
    sm = doc["summary"]
    L = [u"# 知识图谱与掌握度", u"",
         u"- 生成时间：%s" % doc["generated_at"],
         u"- 总节点：%d｜已掌握 %d｜模糊 %d｜未掌握 %d｜未开始 %d｜整体掌握率 %s%%" % (
             doc["total_nodes"], sm["mastered"], sm["vague"], sm["weak"], sm["not_started"], sm["mastery_pct"]),
         u"- 可学新节点 %d｜待复测 %d｜前置阻塞 %d" % (sm["learnable_count"], sm["review_count"], sm["blocked_count"]),
         u""]
    for s in doc.get("subjects") or []:
        L += [u"## %s（%d 个知识点，掌握率 %s%%）" % (s["subject"], s["total"], s["mastery_pct"]), u"",
              u"| 章节 | 知识点 | 前置 | 掌握状态 | 最近复核 | 可学/阻塞 |",
              u"| --- | --- | --- | --- | --- | --- |"]
        for n in s["nodes"]:
            flag = u"可学" if n["learnable"] else (u"阻塞：%s" % u"、".join(
                [p for p in n["prereqs"] if p not in [x["kp"] for x in s["nodes"] if x["status"] == u"已掌握"]] or []) if n["blocked"] else u"—")
            L.append(u"| %s | %s | %s | %s | %s | %s |" % (
                n["chapter"], n["kp"], u"、".join(n["prereqs"]) or u"—", n["status"],
                n["review_date"] or u"—", flag))
        if s["next_learnable"]:
            L += [u"", u"- 下一批可学：%s" % u"、".join(x["kp"] for x in s["next_learnable"])]
        if s["weak_kps"]:
            L += [u"- 待复测/薄弱：%s" % u"；".join(
                u"%s（%s）" % (x["kp"], x["status"]) for x in s["weak_kps"])]
        L.append(u"")
    if doc.get("warnings"):
        L += [u"## 校验提示", u""] + [u"- %s" % w for w in doc["warnings"][:20]] + [u""]
    if doc.get("errors"):
        L += [u"## 数据错误", u""] + [u"- %s" % e for e in doc["errors"][:20]] + [u""]
    return u"\n".join(L)


def write_template(dest):
    d = os.path.dirname(os.path.abspath(dest))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    if os.path.isfile(TPL_ASSET):
        shutil.copy2(TPL_ASSET, dest)
    else:
        with io.open(dest, "w", encoding="utf-8-sig", newline="") as f:
            f.write(u",".join(FIELDS) + u"\n")
    return dest


def run_selftest():
    print(u"=== 知识图谱 回归集（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_kg_")
    bad = 0
    try:
        rows = [
            {"科目": u"数学", "章节": u"第一章", "知识点": u"有理数", "前置知识点": u"", "掌握状态": u"已掌握", "最近复核日期": "2026-12-20"},
            {"科目": u"数学", "章节": u"第二章", "知识点": u"一元一次方程", "前置知识点": u"有理数", "掌握状态": u"未开始", "最近复核日期": ""},
            {"科目": u"数学", "章节": u"第三章", "知识点": u"方程应用题", "前置知识点": u"一元一次方程", "掌握状态": u"未开始", "最近复核日期": ""},
            {"科目": u"数学", "章节": u"第三章", "知识点": u"几何初步", "前置知识点": u"一元一次方程", "掌握状态": u"未掌握", "常见错因": u"概念不清;审题", "最近复核日期": "2026-12-18"},
            {"科目": u"语文", "章节": u"阅读", "知识点": u"记叙文", "前置知识点": u"", "掌握状态": u"模糊", "最近复核日期": "2026-12-19"},
        ]
        doc = analyze(rows)
        m = [s for s in doc["subjects"] if s["subject"] == u"数学"][0]
        ok1 = (doc["schema"] == SCHEMA and m["counts"][u"已掌握"] == 1
               and m["counts"][u"未掌握"] == 1 and m["counts"][u"未开始"] == 2
               and doc["total_nodes"] == 5)
        print(u"案例1 掌握状态归一与分科统计：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        ok2 = ([x["kp"] for x in m["next_learnable"]] == [u"一元一次方程"]
               and [x["kp"] for x in m["review_queue"]] == [u"几何初步"]
               and set(x["kp"] for x in m["blocked"]) == {u"方程应用题", u"几何初步"})
        print(u"案例2 可学/待复测/阻塞分层正确：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        rows2 = list(rows) + [{"科目": u"数学", "章节": u"第四章", "知识点": u"二次函数", "前置知识点": u"一次函数", "掌握状态": u"未开始"}]
        d2 = analyze(rows2)
        ok3 = any(u"不存在" in w and u"一次函数" in w for w in d2["warnings"])
        print(u"案例3 缺失前置知识点被提示且不伪造：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        rows3 = [
            {"科目": u"数学", "章节": u"甲", "知识点": u"A", "前置知识点": u"B", "掌握状态": u"未开始"},
            {"科目": u"数学", "章节": u"乙", "知识点": u"B", "前置知识点": u"A", "掌握状态": u"未开始"},
            {"科目": u"数学", "章节": u"甲", "知识点": u"A", "前置知识点": u"B", "掌握状态": u"未开始"},
        ]
        d3 = analyze(rows3)
        ok4 = any(u"循环" in w for w in d3["warnings"]) and any(u"重复" in w for w in d3["warnings"])
        print(u"案例4 前置循环与重复节点记警告：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        cp = write_template(os.path.join(tmp, CSV_NAME))
        txt = io.open(cp, "r", encoding="utf-8-sig").readline().strip()
        d4 = analyze([{"科目": u"数学", "知识点": u"X", "掌握状态": u"差不多"}])
        ok5 = (u"知识点" in txt and u"前置知识点" in txt and d4["subjects"][0]["counts"][u"未掌握"] == 1
               and any(u"无法识别" in w for w in d4["warnings"]) and d4["warnings"])
        print(u"案例5 模板字段与未知状态降级：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
        d5 = analyze([])
        if d5["total_nodes"] != 0 or d5["data_quality"] != "empty_or_invalid":
            bad += 1
            print(u"案例6 空输入不伪造节点：不合格")
        else:
            print(u"案例6 空输入不伪造节点：过")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 知识图谱 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", u"")
    if ledger is True:
        ledger = u""
    if "--template" in sys.argv:
        val = arg("--template", None)
        if isinstance(val, str) and val:
            dest = val
        elif ledger and os.path.isdir(ledger):
            dest = os.path.join(ledger, CSV_NAME)
        else:
            dest = os.path.join(os.getcwd(), CSV_NAME)
        print(u"知识图谱模板已写入：%s" % write_template(dest))
        return 0
    inp = arg("--input", u"")
    if (not inp or inp is True) and ledger and os.path.isfile(os.path.join(ledger, CSV_NAME)):
        inp = os.path.join(ledger, CSV_NAME)
    if not inp or inp is True or not os.path.isfile(inp):
        print(u"需要 --input <知识图谱.csv> 或台账下存在 知识图谱.csv；可先加 --template 生成模板。")
        return 3
    rows = load_csv(inp)
    if not rows:
        print(u"输入为空或无法读取：%s" % inp)
        return 3
    doc = analyze(rows)
    if ledger and os.path.isdir(ledger):
        try:
            with io.open(os.path.join(ledger, OUT_JSON), "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            with io.open(os.path.join(ledger, OUT_MD), "w", encoding="utf-8", newline="\n") as f:
                f.write(render_md(doc))
        except Exception as e:
            print(u"写入知识图谱状态失败：%s" % e)
            return 4
        if "--json" in sys.argv:
            print(json.dumps(doc, ensure_ascii=False, indent=2))
        else:
            print(render_md(doc))
        print(u"已写入：%s / %s" % (os.path.join(ledger, OUT_JSON), os.path.join(ledger, OUT_MD)))
        return 0
    print(json.dumps(doc, ensure_ascii=False, indent=2) if "--json" in sys.argv else render_md(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())