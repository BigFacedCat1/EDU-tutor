# -*- coding: utf-8 -*-
"""edu-tutor 初始能力诊断（R2.9.33 产品化 P0）
VERSION: R1

解决“开课前没有标准诊断，只能等错题和考试慢慢调整”的缺口：
  1. 读取统一作答明细 CSV（科目/题号/知识点/能力层级/满分/得分/用时秒/过程证据/错因）；
  2. 按 基础/标准/提高 三层计算得分率、证据覆盖率、薄弱知识点；
  3. 给出每科建议起始层级与整体基础水平，可写回 学生配置.json 的 base_level 与 weak_subjects；
  4. 输出 学情台账/初始能力诊断.json 与 初始能力诊断.md。

能力边界：
  - 这是确定性评分与分层脚本，不替家长出诊断卷；作答明细由家长/老师按模板填写。
  - 不与 六维统计 混用：六维看考试失分，本脚本看开课前三层能力起点。
  - 证据不足时明确标「证据不足」，不假装诊断完成。

用法：
  python scripts\\能力诊断.py --ledger "<台账>" --write-template
  python scripts\\能力诊断.py --ledger "<台账>" --input "<作答.csv>" [--apply] [--today YYYY-MM-DD]
  python scripts\\能力诊断.py --input "<作答.csv>" --json
  python scripts\\能力诊断.py --rules
  python scripts\\能力诊断.py --selftest
退出码：0 成功｜2 参数错｜3 输入不足｜4 写入失败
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
SCHEMA = "edu-initial-diagnostic/v1"
OUT_JSON = u"初始能力诊断.json"
OUT_MD = u"初始能力诊断.md"
TEMPLATE_NAME = u"初始能力诊断作答.csv"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TPL_ASSET = os.path.join(ROOT, "assets", u"台账模板", u"能力诊断作答模板.csv")
LEVELS = [u"基础", u"标准", u"提高"]

try:
    import 学生配置 as _stu
except Exception:
    _stu = None

RULES = [
    ("A01", u"输入只认作答明细 CSV：科目/题号/知识点/能力层级/满分/得分/用时秒/过程证据/错因"),
    ("A02", u"能力层级只允许 基础/标准/提高；得分不得大于满分；Q4/空证据不得算有效证据"),
    ("A03", u"建议层级：提高层≥85% 且标准层≥75% → 提高；标准层≥70% → 标准；其余 → 基础（薄弱）"),
    ("A04", u"薄弱知识点按得分率<60%判定；整体基础水平取各科已测建议层级中最低一层（保守起点）"),
    ("A05", u"只有 --apply 才把诊断结果写回 学生配置.json；不改其他配置字段；证据覆盖率低仍标证据不足"),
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


def _f(x):
    try:
        return float(str(x or u"").replace(u"％", u"%").replace(u"%", u"").strip())
    except Exception:
        return None


def _level(x):
    s = str(x or u"").strip()
    if s in (u"基础", u"基础层", u"基础级"):
        return u"基础"
    if s in (u"标准", u"标准层", u"标准级"):
        return u"标准"
    if s in (u"提高", u"提高层", u"提高级", u"高阶"):
        return u"提高"
    return u""


def _has_ev(x):
    s = str(x or u"").strip()
    return bool(s) and s not in (u"无", u"0", u"没有", u"否", u"待核", u"待补")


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


def analyze(rows, cfg=None, today=None):
    today = today or datetime.date.today()
    cfg = cfg or {}
    data_errors, subjects = [], {}
    total_rows = 0
    for idx, row in enumerate(rows or [], start=2):
        sub = str(row.get(u"科目") or u"").strip()
        lv = _level(row.get(u"能力层级"))
        full = _f(row.get(u"满分"))
        score = _f(row.get(u"得分"))
        if not sub or not lv or full is None or score is None or full <= 0:
            data_errors.append(u"第 %d 行缺科目/能力层级/满分/得分或不合法" % idx)
            continue
        if score < 0 or score > full:
            data_errors.append(u"第 %d 行得分超出 0–满分" % idx)
            continue
        total_rows += 1
        kp = str(row.get(u"知识点") or u"未分类").strip() or u"未分类"
        cause = str(row.get(u"错因") or u"").strip()
        ev = _has_ev(row.get(u"过程证据"))
        s = subjects.setdefault(sub, {"layers": {}, "kps": {}, "rows": 0, "ev": 0})
        s["rows"] += 1
        s["ev"] += 1 if ev else 0
        L = s["layers"].setdefault(lv, {"full": 0.0, "score": 0.0, "count": 0, "ev": 0})
        L["full"] += full
        L["score"] += score
        L["count"] += 1
        L["ev"] += 1 if ev else 0
        K = s["kps"].setdefault(kp, {"full": 0.0, "score": 0.0, "count": 0, "causes": []})
        K["full"] += full
        K["score"] += score
        K["count"] += 1
        if cause and cause not in K["causes"]:
            K["causes"].append(cause)

    def rate(v):
        return round(v["score"] / v["full"] * 100.0, 1) if v["full"] else None

    subject_out = []
    for sub in sorted(subjects.keys()):
        s = subjects[sub]
        layers = []
        for lv in LEVELS:
            v = s["layers"].get(lv)
            if not v:
                layers.append({"layer": lv, "count": 0, "score_rate": None, "evidence_coverage": u"未测"})
                continue
            r = rate(v)
            layers.append({"layer": lv, "count": v["count"],
                           "score_rate": r,
                           "evidence_coverage": u"%.1f%%" % (v["ev"] * 100.0 / v["count"]) if v["count"] else u"0.0%"})
        by = dict((x["layer"], x) for x in layers)
        r_base = by[u"基础"].get("score_rate")
        r_std = by[u"标准"].get("score_rate")
        r_hi = by[u"提高"].get("score_rate")
        if r_hi is not None and r_hi >= 85 and (r_std is None or r_std >= 75):
            suggested = u"提高"
        elif r_std is not None and r_std >= 70:
            suggested = u"标准"
        else:
            suggested = u"基础"
        weak_kps = []
        for kp, v in s["kps"].items():
            r = rate(v)
            if r is not None and r < 60:
                weak_kps.append({"kp": kp, "score_rate": r, "count": v["count"],
                                 "causes": v["causes"]})
        weak_kps.sort(key=lambda x: (x["score_rate"], x["kp"]))
        ev_cov = round(s["ev"] * 100.0 / s["rows"], 1) if s["rows"] else 0.0
        note = u"证据覆盖率 %.1f%%" % ev_cov
        if ev_cov < 60:
            note += u"；证据不足，建议补过程证据后再确认层级"
        subject_out.append({
            "subject": sub,
            "suggested_level": suggested,
            "layers": layers,
            "weak_kps": weak_kps,
            "evidence_coverage": u"%.1f%%" % ev_cov,
            "evidence_enough": ev_cov >= 60.0,
            "note": note,
            "next_step": (u"先补「%s」等薄弱知识点，再做 1 次同型复测" % weak_kps[0]["kp"]) if weak_kps
                         else (u"从「%s」层开始，保持每周 2 次短测" % suggested),
        })

    rank = {u"基础": 0, u"标准": 1, u"提高": 2}
    if subject_out:
        overall = min((s["suggested_level"] for s in subject_out), key=lambda x: rank.get(x, 0))
    else:
        overall = cfg.get("base_level") or u"标准"
    ev_total = sum(s["ev"] for s in subjects.values())
    overall_ev = round(ev_total * 100.0 / total_rows, 1) if total_rows else 0.0
    next_steps = [u"%s：%s" % (s["subject"], s["next_step"]) for s in subject_out]
    if not subject_out:
        next_steps = [u"先按模板填写作答明细，至少每科覆盖基础/标准/提高三层"]
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "today": today.strftime("%Y-%m-%d"),
        "student": {"grade": cfg.get("grade") or u"", "stage": cfg.get("stage") or u"",
                    "term": cfg.get("term") or u"", "target_level": cfg.get("target_level") or u""},
        "overall_level": overall,
        "subject_levels": dict((s["subject"], s["suggested_level"]) for s in subject_out),
        "subjects": subject_out,
        "next_steps": next_steps,
        "evidence_coverage": u"%.1f%%" % overall_ev,
        "data_quality": "ok" if (subject_out and not data_errors and overall_ev >= 60) else "insufficient_or_partial",
        "data_errors": data_errors,
        "total_rows": total_rows,
    }


def render_md(doc):
    st = doc.get("student") or {}
    L = [u"# 初始能力诊断", u"",
         u"- 生成时间：%s｜年级：%s %s｜目标水平：%s" % (
             doc.get("generated_at"), st.get("stage") or u"—", st.get("grade") or u"—", st.get("target_level") or u"—"),
         u"- 整体建议起点：%s｜证据覆盖率：%s｜数据质量：%s" % (
             doc.get("overall_level"), doc.get("evidence_coverage"), doc.get("data_quality")),
         u"- 说明：本报告按基础/标准/提高三层作答明细计算，不代替老师面诊；证据不足会明确标注。", u""]
    for s in doc.get("subjects") or []:
        L += [u"## %s（建议起点：%s）" % (s["subject"], s["suggested_level"]), u"",
              u"- %s" % s.get("note", u""),
              u"- 三层得分率：" + u"｜".join(
                  u"%s %s" % (x["layer"], ("%s%%" % x["score_rate"]) if x.get("score_rate") is not None else u"未测")
                  for x in s.get("layers", [])),
              u"- 薄弱知识点：%s" % (u"；".join(
                  u"%s（%s%%，%s）" % (k["kp"], k["score_rate"], u"、".join(k.get("causes") or []) or u"未填错因")
                  for k in s.get("weak_kps") or []) or u"无"),
              u"- 下一步：%s" % s.get("next_step", u"")]
        L.append(u"")
    L += [u"## 下一步安排", u""]
    for x in doc.get("next_steps") or []:
        L.append(u"- %s" % x)
    if doc.get("data_errors"):
        L += [u"", u"## 数据问题", u""]
        for e in doc["data_errors"][:10]:
            L.append(u"- %s" % e)
    L.append(u"")
    return u"\n".join(L)


def write_template(dest):
    d = os.path.dirname(os.path.abspath(dest))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    if os.path.isfile(TPL_ASSET):
        shutil.copy2(TPL_ASSET, dest)
    else:
        with io.open(dest, "w", encoding="utf-8-sig", newline="") as f:
            f.write(u"科目,题号,知识点,能力层级,满分,得分,用时秒,过程证据,错因\n")
    return dest


def apply_to_config(ledger, doc):
    if _stu is None:
        return False, [u"缺 学生配置.py"]
    cfg, info = _stu.load(ledger)
    cfg["base_level"] = doc.get("overall_level") or cfg.get("base_level") or u"标准"
    weak = list(cfg.get("weak_subjects") or [])
    for s in doc.get("subjects") or []:
        if s.get("weak_kps") or s.get("suggested_level") == u"基础":
            if s["subject"] not in weak:
                weak.append(s["subject"])
    cfg["weak_subjects"] = weak
    cfg["subject_levels"] = doc.get("subject_levels") or {}
    cfg["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    norm, errs, warns = _stu.normalize(cfg, strict=False)
    if errs:
        return False, errs
    try:
        _stu._wr(info["path"], norm)
    except Exception as e:
        return False, [u"写入学生配置失败：%s" % e]
    return True, warns


def run_selftest():
    print(u"=== 初始能力诊断 回归集（%s） ===" % VERSION)
    if _stu is None:
        print(u"缺 学生配置.py：不合格")
        return 1
    tmp = tempfile.mkdtemp(prefix="edu_diag_")
    bad = 0
    try:
        led = os.path.join(tmp, u"学情台账")
        os.makedirs(led)
        _stu.init_config(led, {"grade": u"初二", "target_level": u"提高"})
        cfg, _ = _stu.load(led)
        rows = [
            {"科目": u"数学", "题号": "1", "知识点": u"有理数", "能力层级": u"基础", "满分": "10", "得分": "9", "过程证据": u"有", "错因": u""},
            {"科目": u"数学", "题号": "2", "知识点": u"一元一次方程", "能力层级": u"标准", "满分": "10", "得分": "7", "过程证据": u"草稿", "错因": u"审题"},
            {"科目": u"数学", "题号": "3", "知识点": u"方程应用题", "能力层级": u"提高", "满分": "10", "得分": "4", "过程证据": u"无", "错因": u"方法不会"},
            {"科目": u"语文", "题号": "1", "知识点": u"记叙文阅读", "能力层级": u"基础", "满分": "10", "得分": "9", "过程证据": u"有", "错因": u""},
            {"科目": u"语文", "题号": "2", "知识点": u"记叙文阅读", "能力层级": u"标准", "满分": "10", "得分": "8", "过程证据": u"有", "错因": u""},
            {"科目": u"语文", "题号": "3", "知识点": u"记叙文阅读", "能力层级": u"提高", "满分": "10", "得分": "9", "过程证据": u"有", "错因": u""},
        ]
        doc = analyze(rows, cfg)
        ok1 = (doc["schema"] == SCHEMA and doc["subject_levels"].get(u"数学") == u"标准"
               and doc["subject_levels"].get(u"语文") == u"提高" and doc["overall_level"] == u"标准")
        print(u"案例1 三层得分率生成学科/整体起点：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        m = [s for s in doc["subjects"] if s["subject"] == u"数学"][0]
        ok2 = (len(m["weak_kps"]) >= 1 and m["weak_kps"][0]["kp"] == u"方程应用题"
               and any(x["layer"] == u"提高" and x["score_rate"] == 40.0 for x in m["layers"]))
        print(u"案例2 薄弱知识点与三层得分率正确：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        ok3 = apply_to_config(led, doc)[0]
        cfg2, _ = _stu.load(led)
        ok3 = ok3 and cfg2.get("base_level") == u"标准" and u"数学" in (cfg2.get("weak_subjects") or [])
        print(u"案例3 --apply 回写基础水平与薄弱学科：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        cp = write_template(os.path.join(led, TEMPLATE_NAME))
        ok4 = os.path.isfile(cp) and u"能力层级" in io.open(cp, "r", encoding="utf-8-sig").readline()
        print(u"案例4 生成作答明细模板：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        badrows = [{"科目": u"数学", "能力层级": u"基础", "满分": "10", "得分": "12"}]
        d2 = analyze(badrows, cfg)
        ok5 = (d2["data_quality"] == "insufficient_or_partial" and len(d2["data_errors"]) == 1
               and d2["subjects"] == [])
        print(u"案例5 非法得分不硬算并标数据问题：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（5/5）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 初始能力诊断 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", u"")
    if ledger is True:
        ledger = u""
    if "--write-template" in sys.argv:
        val = arg("--write-template", None)
        if isinstance(val, str) and val:
            dest = val
        elif ledger and os.path.isdir(ledger):
            dest = os.path.join(ledger, TEMPLATE_NAME)
        else:
            dest = os.path.join(os.getcwd(), TEMPLATE_NAME)
        print(u"作答模板已写入：%s" % write_template(dest))
        return 0
    inp = arg("--input", u"")
    if not inp or inp is True or not os.path.isfile(inp):
        print(u"需要 --input <能力诊断作答.csv>；可先加 --write-template 生成模板。")
        return 2
    t = arg("--today", u"")
    try:
        today = datetime.datetime.strptime(t[:10], "%Y-%m-%d").date() if t and t is not True else datetime.date.today()
    except Exception:
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    cfg, info = _stu.load(ledger) if (ledger and _stu) else ({}, {"exists": False})
    rows = load_csv(inp)
    if not rows:
        print(u"输入为空或无法读取：%s" % inp)
        return 3
    doc = analyze(rows, cfg, today)
    if ledger and os.path.isdir(ledger):
        try:
            with io.open(os.path.join(ledger, OUT_JSON), "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            with io.open(os.path.join(ledger, OUT_MD), "w", encoding="utf-8", newline="\n") as f:
                f.write(render_md(doc))
        except Exception as e:
            print(u"写入诊断结果失败：%s" % e)
            return 4
        if "--apply" in sys.argv:
            ok, msgs = apply_to_config(ledger, doc)
            if not ok:
                print(u"回写学生配置失败：%s" % u"；".join(msgs))
                return 4
            print(u"已回写学生配置：base_level=%s｜weak_subjects=%s" % (
                doc.get("overall_level"), u"、".join(load_cfg_weak(ledger)) or u"无"))
        if "--json" in sys.argv:
            print(json.dumps(doc, ensure_ascii=False, indent=2))
        else:
            print(render_md(doc))
        print(u"已写入：%s / %s" % (os.path.join(ledger, OUT_JSON), os.path.join(ledger, OUT_MD)))
        return 0
    if "--json" in sys.argv:
        print(json.dumps(doc, ensure_ascii=False, indent=2))
    else:
        print(render_md(doc))
    return 0


def load_cfg_weak(ledger):
    if _stu is None:
        return []
    cfg, _ = _stu.load(ledger)
    return cfg.get("weak_subjects") or []


if __name__ == "__main__":
    sys.exit(main())