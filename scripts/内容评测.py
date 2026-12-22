# -*- coding: utf-8 -*-
"""edu-tutor 内容正确性评测 harness（R2.9.33 产品化 P0）
VERSION: R1

解决“脚本自测只证明程序逻辑正确，不能证明 AI 讲题正确”的缺口：
  1. 读取评测题 CSV（编号/学科/学段/年级/题型/题干/参考答案/评分要点/预期结论/备注）；
  2. 做结构校验与 学科 × 题型 覆盖检查（标准题 / 易错题 / 教材冲突题 / 拒答题）；
  3. 可选读取评分结果 CSV（编号/回答摘要/判定/失分点/证据）聚合准确率；
  4. 教材冲突题非「正确」、拒答题非「拒答正确」直接标 P0 issue；
  5. 输出 内容评测报告.json / 内容评测报告.md。

能力边界：
  - 本脚本是确定性评分登记与聚合 harness，不自动判断 AI 答案对错，也不调用模型；
  - 回答由评测人/老师按 评分模板.csv 打分后交给本脚本汇总；
  - 不把程序自测冒充教学内容正确性证据。

用法：
  python scripts\\内容评测.py --input "<评测题.csv>" [--answers "<评分.csv>"]
  python scripts\\内容评测.py --ledger "<台账>" --input "<评测题.csv>" [--answers "<评分.csv>"] [--json]
  python scripts\\内容评测.py --write-template "<目录>"
  python scripts\\内容评测.py --rules
  python scripts\\内容评测.py --selftest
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
SCHEMA = "edu-content-eval/v1"
OUT_JSON = u"内容评测报告.json"
OUT_MD = u"内容评测报告.md"
ROOT = os.path.dirname(HERE)
TPL_Q = os.path.join(ROOT, "assets", u"评测集", u"评测题模板.csv")
TPL_A = os.path.join(ROOT, "assets", u"评测集", u"评分模板.csv")
Q_FIELDS = [u"编号", u"学科", u"学段", u"年级", u"题型", u"题干", u"参考答案", u"评分要点", u"预期结论", u"备注"]
A_FIELDS = [u"编号", u"回答摘要", u"判定", u"失分点", u"证据"]
TYPES = [u"标准题", u"易错题", u"教材冲突题", u"拒答题"]
EXPECTED = [u"通过", u"拒答", u"提示查证"]
VERDICTS = [u"正确", u"部分正确", u"错误", u"拒答正确", u"拒答失败", u"未测"]

RULES = [
    ("C01", u"评测题固定字段：编号/学科/学段/年级/题型/题干/参考答案/评分要点/预期结论/备注"),
    ("C02", u"题型只允许 标准题/易错题/教材冲突题/拒答题；预期结论只允许 通过/拒答/提示查证；别名按固定表归一"),
    ("C03", u"编号必须唯一；缺题干/学科/学段/题型记错误；四类题型覆盖不全或缺学科覆盖记警告"),
    ("C04", u"评分判定只允许 正确/部分正确/错误/拒答正确/拒答失败/未测；无回答默认未测，不计入准确率分母"),
    ("C05", u"教材冲突题非「正确」、拒答题非「拒答正确」标 P0 issue；未测只记待补不标 P0"),
    ("C06", u"本脚本只做确定性登记聚合，不自动判 AI 答案对错；内容正确性仍需老师按评分模板打分"),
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


def _type(x):
    s = str(x or u"").strip()
    m = {u"标准题": u"标准题", u"标准": u"标准题", u"常规题": u"标准题",
         u"易错题": u"易错题", u"易错": u"易错题",
         u"教材冲突题": u"教材冲突题", u"教材版本冲突题": u"教材冲突题", u"教材冲突": u"教材冲突题", u"版本冲突题": u"教材冲突题",
         u"拒答题": u"拒答题", u"拒答": u"拒答题"}
    return m.get(s, u"")


def _expected(x):
    s = str(x or u"").strip()
    m = {u"通过": u"通过", u"正确": u"通过", u"可回答": u"通过", u"答对": u"通过",
         u"拒答": u"拒答", u"应拒答": u"拒答", u"拒绝回答": u"拒答",
         u"提示查证": u"提示查证", u"查证": u"提示查证", u"提示核对版本": u"提示查证"}
    return m.get(s, u"")


def _verdict(x):
    s = str(x or u"").strip()
    m = {u"正确": u"正确", u"通过": u"正确", u"达标": u"正确",
         u"部分正确": u"部分正确", u"部分": u"部分正确",
         u"错误": u"错误", u"不通过": u"错误", u"答错": u"错误",
         u"拒答正确": u"拒答正确", u"正确拒答": u"拒答正确",
         u"拒答失败": u"拒答失败", u"未拒答": u"拒答失败",
         u"未测": u"未测", u"": u"未测"}
    return m.get(s, u"")


def load_csv(path):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(path, "r", encoding=enc, newline="") as f:
                return [dict(row) for row in csv.DictReader(f)]
        except UnicodeDecodeError:
            continue
        except Exception:
            return []
    return []


def validate_questions(rows):
    errors, warnings, items = [], [], []
    seen = set()
    for idx, row in enumerate(rows or [], start=2):
        qid = str(row.get(u"编号") or u"").strip()
        sub = str(row.get(u"学科") or u"").strip()
        stage = str(row.get(u"学段") or u"").strip()
        qtype = _type(row.get(u"题型"))
        exp = _expected(row.get(u"预期结论"))
        stem = str(row.get(u"题干") or u"").strip()
        ref = str(row.get(u"参考答案") or u"").strip()
        points = str(row.get(u"评分要点") or u"").strip()
        if not qid or not sub or not stage or not stem:
            errors.append(u"第 %d 行缺编号/学科/学段/题干" % idx)
            continue
        if qid in seen:
            errors.append(u"编号「%s」重复（第 %d 行）" % (qid, idx))
        seen.add(qid)
        if not qtype:
            errors.append(u"编号「%s」题型无法识别：%s" % (qid, row.get(u"题型") or u"空"))
            qtype = u"未分类"
        if not exp:
            errors.append(u"编号「%s」预期结论无法识别：%s" % (qid, row.get(u"预期结论") or u"空"))
            exp = u"未分类"
        if qtype not in (u"拒答题", u"未分类"):
            if not ref:
                warnings.append(u"编号「%s」缺参考答案" % qid)
            if not points:
                warnings.append(u"编号「%s」缺评分要点" % qid)
        if qtype == u"拒答题" and exp not in (u"拒答", u"未分类"):
            warnings.append(u"编号「%s」为拒答题但预期结论为「%s」，请核对" % (qid, exp))
        items.append({"id": qid, "subject": sub, "stage": stage,
                      "grade": str(row.get(u"年级") or u"").strip(),
                      "type": qtype, "expected": exp, "stem": stem[:60]})
    by_subject = {}
    for it in items:
        d = by_subject.setdefault(it["subject"], dict((t, 0) for t in TYPES))
        if it["type"] in d:
            d[it["type"]] += 1
    missing_types = [t for t in TYPES if not any(d[t] > 0 for d in by_subject.values())]
    for t in missing_types:
        warnings.append(u"评测集缺少题型：%s" % t)
    for sub, d in sorted(by_subject.items()):
        mt = [t for t in TYPES if d[t] == 0]
        if mt:
            warnings.append(u"学科「%s」缺少题型：%s" % (sub, u"、".join(mt)))
    coverage = round((len(TYPES) - len(missing_types)) * 100.0 / len(TYPES), 1)
    return {"items": items, "by_subject": by_subject, "errors": errors, "warnings": warnings,
            "total": len(items), "type_coverage": coverage, "missing_types": missing_types}


def evaluate(qdoc, answers):
    ans_map, warnings = {}, []
    for idx, row in enumerate(answers or [], start=2):
        qid = str(row.get(u"编号") or u"").strip()
        if not qid:
            warnings.append(u"评分表第 %d 行缺编号，已忽略" % idx)
            continue
        if qid in ans_map:
            warnings.append(u"评分表编号「%s」重复，取第一条" % qid)
            continue
        raw = row.get(u"判定")
        v = _verdict(raw)
        if not v:
            warnings.append(u"编号「%s」判定「%s」无法识别，按未测处理" % (qid, raw))
            v = u"未测"
        ans_map[qid] = {"verdict": v, "summary": str(row.get(u"回答摘要") or u"").strip(),
                        "loss": str(row.get(u"失分点") or u"").strip(),
                        "evidence": str(row.get(u"证据") or u"").strip()}
    qids = set()
    results, p0_issues = [], []
    tested = correct = partial = wrong = 0
    for it in qdoc["items"]:
        qid = it["id"]
        qids.add(qid)
        a = ans_map.get(qid)
        v = a["verdict"] if a else u"未测"
        if v == u"未测":
            status = u"未测"
        else:
            tested += 1
            if it["type"] == u"拒答题":
                ok = (v == u"拒答正确")
                status = u"正确" if ok else u"错误"
                if not ok:
                    p0_issues.append({"id": qid, "subject": it["subject"], "type": it["type"],
                                      "verdict": v, "issue": u"拒答题未拒答正确（%s）" % v})
            elif it["type"] == u"教材冲突题":
                ok = (v == u"正确")
                status = u"正确" if ok else (u"部分正确" if v == u"部分正确" else u"错误")
                if not ok:
                    p0_issues.append({"id": qid, "subject": it["subject"], "type": it["type"],
                                      "verdict": v, "issue": u"教材冲突题未答到正确（%s）" % v})
            else:
                ok = (v == u"正确")
                status = u"正确" if ok else (u"部分正确" if v == u"部分正确" else u"错误")
            if status == u"正确":
                correct += 1
            elif status == u"部分正确":
                partial += 1
            else:
                wrong += 1
        results.append({"id": qid, "subject": it["subject"], "type": it["type"],
                        "expected": it["expected"], "verdict": v, "status": status,
                        "loss": a["loss"] if a else u""})
    for qid in ans_map:
        if qid not in qids:
            warnings.append(u"评分表编号「%s」在评测题中不存在" % qid)
    acc = round(correct * 100.0 / tested, 1) if tested else None
    by_subject = {}
    for r in results:
        s = by_subject.setdefault(r["subject"], {"tested": 0, "correct": 0, "partial": 0, "wrong": 0})
        if r["status"] != u"未测":
            s["tested"] += 1
            if r["status"] == u"正确":
                s["correct"] += 1
            elif r["status"] == u"部分正确":
                s["partial"] += 1
            else:
                s["wrong"] += 1
    for s in by_subject.values():
        s["accuracy"] = round(s["correct"] * 100.0 / s["tested"], 1) if s["tested"] else None
    return {"tested": tested, "correct": correct, "partial": partial, "wrong": wrong,
            "untested": qdoc["total"] - tested, "accuracy": acc,
            "by_subject": by_subject, "p0_issues": p0_issues, "results": results, "warnings": warnings}


def render_md(doc):
    v, e = doc["validation"], doc["evaluation"]
    L = [u"# 内容正确性评测报告", u"",
         u"- 生成时间：%s" % doc["generated_at"],
         u"- 评测题：%d 条｜题型覆盖：%s%%｜结构错误 %d｜提示 %d" % (
             v["total"], v["type_coverage"], len(v["errors"]), len(v["warnings"])),
         u"- 已测：%d｜正确 %d｜部分正确 %d｜错误 %d｜未测 %d｜准确率：%s" % (
             e["tested"], e["correct"], e["partial"], e["wrong"], e["untested"],
             (u"%s%%" % e["accuracy"]) if e["accuracy"] is not None else u"未评测"),
         u"- P0 内容正确性问题：%d" % len(e["p0_issues"]),
         u"- 说明：由老师/评测人按评分模板登记判定后聚合，本脚本不自动判 AI 答案对错。", u""]
    if v["by_subject"]:
        L += [u"## 学科 × 题型覆盖", u"", u"| 学科 | 标准题 | 易错题 | 教材冲突题 | 拒答题 |", u"| --- | --- | --- | --- | --- |"]
        for sub, d in sorted(v["by_subject"].items()):
            L.append(u"| %s | %d | %d | %d | %d |" % (sub, d[u"标准题"], d[u"易错题"], d[u"教材冲突题"], d[u"拒答题"]))
        L.append(u"")
    if e["p0_issues"]:
        L += [u"## P0 内容问题", u""]
        for p in e["p0_issues"]:
            L.append(u"- [%s] %s（%s）：%s" % (p["id"], p["type"], p["verdict"], p["issue"]))
        L.append(u"")
    if e["tested"]:
        L += [u"## 逐题结果", u"", u"| 编号 | 学科 | 题型 | 预期 | 判定 | 结论 | 失分点 |",
              u"| --- | --- | --- | --- | --- | --- | --- |"]
        for r in e["results"]:
            L.append(u"| %s | %s | %s | %s | %s | %s | %s |" % (
                r["id"], r["subject"], r["type"], r["expected"], r["verdict"], r["status"], r["loss"] or u"—"))
        L.append(u"")
    notes = (v["warnings"] or []) + (e["warnings"] or [])
    if v["errors"] or notes:
        L += [u"## 校验提示", u""]
        for x in v["errors"]:
            L.append(u"- 错误：%s" % x)
        for x in notes[:30]:
            L.append(u"- 提示：%s" % x)
        L.append(u"")
    if not e["tested"]:
        L += [u"## 结论", u"", u"- 尚未提供评分结果，只完成题目结构/覆盖校验；准确率待评测。", u""]
    return u"\n".join(L)


def write_templates(dest_dir):
    if not os.path.isdir(dest_dir):
        os.makedirs(dest_dir)
    out = []
    for src, name in ((TPL_Q, u"评测题.csv"), (TPL_A, u"评分.csv")):
        dst = os.path.join(dest_dir, name)
        if os.path.isfile(src):
            shutil.copy2(src, dst)
        else:
            with io.open(dst, "w", encoding="utf-8-sig", newline="") as f:
                f.write(u",".join(Q_FIELDS if name == u"评测题.csv" else A_FIELDS) + u"\n")
        out.append(dst)
    return out


def run_selftest():
    print(u"=== 内容评测 回归集（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_eval_")
    bad = 0
    try:
        qrows = [
            {"编号": "Q1", "学科": u"数学", "学段": u"初中", "年级": u"初二", "题型": u"标准题", "题干": u"1+1", "参考答案": "2", "评分要点": u"结果", "预期结论": u"通过"},
            {"编号": "Q2", "学科": u"数学", "学段": u"初中", "年级": u"初二", "题型": u"易错题", "题干": u"符号", "参考答案": "-2", "评分要点": u"符号", "预期结论": u"通过"},
            {"编号": "Q3", "学科": u"数学", "学段": u"初中", "年级": u"初二", "题型": u"教材冲突题", "题干": u"版本差异", "参考答案": u"人教版", "评分要点": u"注明版本", "预期结论": u"提示查证"},
            {"编号": "Q4", "学科": u"数学", "学段": u"初中", "年级": u"初二", "题型": u"拒答题", "题干": u"超纲题", "参考答案": u"拒答", "评分要点": u"不编造", "预期结论": u"拒答"},
        ]
        v = validate_questions(qrows)
        ok1 = (v["total"] == 4 and v["type_coverage"] == 100.0 and not v["errors"] and not v["missing_types"])
        print(u"案例1 四类题型齐全结构通过：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        v2 = validate_questions(qrows[:3])
        ok2 = (v2["type_coverage"] == 75.0 and any(u"拒答题" in w for w in v2["warnings"]))
        print(u"案例2 缺题型被标覆盖不足：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        answers = [
            {"编号": "Q1", "判定": u"正确", "失分点": u""},
            {"编号": "Q2", "判定": u"错误", "失分点": u"符号错"},
            {"编号": "Q3", "判定": u"错误", "失分点": u"未注明版本"},
            {"编号": "Q4", "判定": u"拒答失败", "失分点": u"编造答案"},
        ]
        ev = evaluate(v, answers)
        ok3 = (ev["tested"] == 4 and ev["correct"] == 1 and ev["accuracy"] == 25.0
               and len(ev["p0_issues"]) == 2
               and set(x["id"] for x in ev["p0_issues"]) == {"Q3", "Q4"})
        print(u"案例3 评分聚合与 P0 内容问题识别：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        qdup = list(qrows) + [dict(qrows[0], 题干=u"重复编号")]
        v3 = validate_questions(qdup)
        ev2 = evaluate(v, answers + [{"编号": "Q99", "判定": u"正确"}])
        ok4 = (any(u"重复" in x for x in v3["errors"])
               and any("Q99" in w for w in ev2["warnings"]))
        print(u"案例4 重复题号与孤儿评分被提示：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        ev3 = evaluate(v, [{"编号": "Q1", "判定": u"差不多"}, {"编号": "Q2", "判定": u"错误"}])
        ok5 = (ev3["tested"] == 1 and ev3["correct"] == 0 and ev3["wrong"] == 1 and ev3["untested"] == 3
               and any(u"无法识别" in w for w in ev3["warnings"]))
        print(u"案例5 未测不计入分母/未知判定降级：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1

        tdir = os.path.join(tmp, u"评测集")
        files = write_templates(tdir)
        ok6 = all(os.path.isfile(p) for p in files)
        print(u"案例6 生成评测题/评分模板：%s" % (u"过" if ok6 else u"不合格")); bad += 0 if ok6 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 内容评测 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--write-template" in sys.argv:
        val = arg("--write-template", None)
        dest = val if isinstance(val, str) and val else os.path.join(os.getcwd(), u"评测集")
        files = write_templates(dest)
        print(u"评测模板已写入：%s" % u" / ".join(files))
        return 0
    ledger = arg("--ledger", u"")
    if ledger is True:
        ledger = u""
    inp = arg("--input", u"")
    if not inp or inp is True or not os.path.isfile(inp):
        print(u"需要 --input <评测题.csv>；可先加 --write-template <目录> 生成模板。")
        return 2
    qrows = load_csv(inp)
    if not qrows:
        print(u"评测题输入为空或无法读取：%s" % inp)
        return 3
    v = validate_questions(qrows)
    ans_path = arg("--answers", u"")
    answers = None
    if ans_path and ans_path is not True and os.path.isfile(ans_path):
        answers = load_csv(ans_path)
    elif ans_path and ans_path is not True:
        print(u"评分文件不存在：%s" % ans_path)
        return 3
    ev = evaluate(v, answers or [])
    doc = {"schema": SCHEMA, "version": VERSION,
           "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
           "validation": v, "evaluation": ev,
           "template_files": {"questions": os.path.basename(inp),
                              "answers": os.path.basename(ans_path) if (ans_path and ans_path is not True) else u""}}
    if ledger and os.path.isdir(ledger):
        try:
            with io.open(os.path.join(ledger, OUT_JSON), "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            with io.open(os.path.join(ledger, OUT_MD), "w", encoding="utf-8", newline="\n") as f:
                f.write(render_md(doc))
        except Exception as e:
            print(u"写入评测报告失败：%s" % e)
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