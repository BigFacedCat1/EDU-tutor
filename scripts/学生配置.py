# -*- coding: utf-8 -*-
"""edu-tutor 学生配置模型（R2.9.33 产品化 P0）
VERSION: R1

把散落在家长向导、学情台账、教材表和脚本里的学生参数，收成一份统一的
学情台账/学生配置.json，供每日计划、能力诊断、家长报告、内容评测共同读取。

字段（至少）：
  stage 学段 / grade 年级 / term 学期 / region 地区 / textbook_version 教材版本 /
  exam_mode 考试模式 / subjects 科目 / weekly_available_hours 每周可用时间 /
  homework_pressure 作业压力 / base_level 基础水平 / target_level 目标水平 /
  weak_subjects 薄弱学科 / parent_support 家长可配合事项

能力边界：
  - 只读写本机 学情台账/学生配置.json，不写云、不写飞书。
  - 默认值来自 assets/学段年级适配矩阵.json；年级变化时只在原科目仍是默认科目时更新默认科目，
    家长自定义科目不会被覆盖。
  - 本脚本做配置归一与校验，不替代真实教学效果验证。

用法：
  python scripts\\学生配置.py --ledger "<台账>" --init --stage 初中 --grade 初二 --term 上学期
  python scripts\\学生配置.py --ledger "<台账>" --show
  python scripts\\学生配置.py --ledger "<台账>" --json
  python scripts\\学生配置.py --ledger "<台账>" --validate
  python scripts\\学生配置.py --rules
  python scripts\\学生配置.py --selftest
退出码：0 成功｜2 参数/校验错误｜4 写入失败
"""
import io, os, sys, json, datetime, tempfile, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
SCHEMA = "edu-student-config/v1"
CONFIG_NAME = u"学生配置.json"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MATRIX_PATH = os.path.join(ROOT, "assets", u"学段年级适配矩阵.json")

LEVELS = [u"基础", u"标准", u"提高"]
PRESSURES = [u"低", u"中", u"高"]
TERMS = [u"上学期", u"下学期"]

FALLBACK_GRADES = {
    u"一年级": (u"小学", [u"语文", u"数学", u"道法", u"科学"], u"校内检测"),
    u"二年级": (u"小学", [u"语文", u"数学", u"道法", u"科学"], u"校内检测"),
    u"三年级": (u"小学", [u"语文", u"数学", u"英语", u"道法", u"科学"], u"校内检测"),
    u"四年级": (u"小学", [u"语文", u"数学", u"英语", u"道法", u"科学"], u"校内检测"),
    u"五年级": (u"小学", [u"语文", u"数学", u"英语", u"道法", u"科学"], u"校内检测"),
    u"六年级": (u"小学", [u"语文", u"数学", u"英语", u"道法", u"科学"], u"小升初"),
    u"初一": (u"初中", [u"语文", u"数学", u"英语", u"道法", u"历史", u"地理", u"生物"], u"中考"),
    u"初二": (u"初中", [u"语文", u"数学", u"英语", u"物理", u"道法", u"历史", u"地理", u"生物"], u"中考"),
    u"初三": (u"初中", [u"语文", u"数学", u"英语", u"物理", u"化学", u"道法", u"历史"], u"中考"),
    u"高一": (u"高中", [u"语文", u"数学", u"英语", u"物理", u"化学", u"生物", u"政治", u"历史", u"地理"], u"高考"),
    u"高二": (u"高中", [u"语文", u"数学", u"英语", u"物理", u"化学", u"生物", u"政治", u"历史", u"地理"], u"高考"),
    u"高三": (u"高中", [u"语文", u"数学", u"英语", u"物理", u"化学", u"生物", u"政治", u"历史", u"地理"], u"高考"),
}
GRADE_STAGE = dict((g, v[0]) for g, v in FALLBACK_GRADES.items())
STAGE_GRADES = {u"小学": [u"一年级", u"二年级", u"三年级", u"四年级", u"五年级", u"六年级"],
                u"初中": [u"初一", u"初二", u"初三"],
                u"高中": [u"高一", u"高二", u"高三"]}

RULES = [
    ("C01", u"学生配置.json 是学段/年级/学期/地区/教材/考试模式/科目/时间/压力/基础/目标/薄弱/家长配合的统一事实源"),
    ("C02", u"年级与学段必须匹配；term 只允许 上学期/下学期；base/target 只允许 基础/标准/提高"),
    ("C03", u"年级变化时，只有原科目仍是旧年级默认科目才自动换新默认科目；家长自定义科目保留"),
    ("C04", u"脚本只改写 学情台账/学生配置.json，幂等、不覆盖未传入字段；不写云、不写飞书"),
    ("C05", u"配置缺失时读取方按默认值降级并标明 config_exists=false，不假装已配置"),
]


def _rd(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _wr(path, doc):
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)


def load_matrix():
    m = _rd(MATRIX_PATH)
    if m and isinstance(m.get("grades"), dict):
        return m
    grades = {}
    for g, (st, subs, em) in FALLBACK_GRADES.items():
        grades[g] = {"stage": st, "subjects": subs, "exam_mode": em, "focus": "", "risks": ""}
    return {"schema": "edu-stage-grade-matrix/v1", "stages": STAGE_GRADES,
            "grades": grades, "subject_packs_status": {}}


def grade_info(grade):
    m = load_matrix()
    g = m.get("grades", {}).get(grade)
    if g:
        return g
    st, subs, em = FALLBACK_GRADES.get(grade, (u"初中", FALLBACK_GRADES[u"初一"][1], u"中考"))
    return {"stage": st, "subjects": list(subs), "exam_mode": em, "focus": "", "risks": ""}


def default_config(grade=u"初一"):
    info = grade_info(grade)
    return {
        "schema": SCHEMA,
        "child_nickname": u"孩子",
        "stage": info["stage"],
        "grade": grade,
        "term": u"上学期",
        "region": u"",
        "textbook_version": u"人教版",
        "exam_mode": info.get("exam_mode") or u"中考",
        "subjects": list(info.get("subjects") or FALLBACK_GRADES[u"初一"][1]),
        "weekly_available_hours": 5,
        "homework_pressure": u"中",
        "base_level": u"标准",
        "target_level": u"提高",
        "weak_subjects": [],
        "parent_support": u"每天固定 10 分钟复盘，周末一起看一次周报",
    }


def _list(v):
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    if isinstance(v, str):
        s = v.replace(u"，", u",").replace(u"、", u",").replace(u";", u",").replace(u"；", u",")
        return [x.strip() for x in s.split(",") if x.strip()]
    return []


def _term(v):
    s = str(v or u"").strip()
    if s in (u"上", u"上册", u"上学期", u"第一学期", u"上期"):
        return u"上学期"
    if s in (u"下", u"下册", u"下学期", u"第二学期", u"下期"):
        return u"下学期"
    return s


def normalize(raw, strict=False):
    """归一化配置。返回 (config, errors, warnings)。strict=True 时学段/年级不匹配记错误。"""
    m = load_matrix()
    c = default_config()
    if isinstance(raw, dict):
        c.update(raw)
    errs, warns = [], []

    grade = str(c.get("grade") or u"").strip()
    if grade not in m.get("grades", {}) and grade not in FALLBACK_GRADES:
        errs.append(u"未知年级：%s（允许：%s）" % (grade, u"、".join(FALLBACK_GRADES.keys())))
        grade = u"初一"
        c["grade"] = grade
    info = grade_info(grade)
    stage = str(c.get("stage") or u"").strip()
    if stage not in STAGE_GRADES:
        errs.append(u"未知学段：%s（允许：小学/初中/高中）" % stage)
        stage = info["stage"]
    if stage != info["stage"]:
        msg = u"学段与年级不匹配：%s 属于 %s，不属于 %s" % (grade, info["stage"], stage)
        if strict:
            errs.append(msg)
        else:
            warns.append(msg + u"；已按年级归到 %s" % info["stage"])
            stage = info["stage"]
    c["stage"] = stage
    c["grade"] = grade

    term = _term(c.get("term"))
    if term not in TERMS:
        errs.append(u"term 只允许 上学期/下学期，收到：%s" % c.get("term"))
        term = u"上学期"
    c["term"] = term

    subs = _list(c.get("subjects"))
    if not subs:
        subs = list(info.get("subjects") or FALLBACK_GRADES[grade][1])
    c["subjects"] = subs

    weak = _list(c.get("weak_subjects"))
    c["weak_subjects"] = weak
    support = _list(c.get("parent_support"))
    c["parent_support"] = support if support else [u"每天固定 10 分钟复盘，周末一起看一次周报"]

    try:
        wh = float(c.get("weekly_available_hours"))
        if wh <= 0 or wh > 80:
            raise ValueError
        c["weekly_available_hours"] = int(wh) if abs(wh - int(wh)) < 1e-9 else round(wh, 1)
    except Exception:
        errs.append(u"weekly_available_hours 必须是 0–80 的正数")
        c["weekly_available_hours"] = 5

    hp = str(c.get("homework_pressure") or u"").strip()
    if hp not in PRESSURES:
        errs.append(u"homework_pressure 只允许 低/中/高，收到：%s" % hp)
        hp = u"中"
    c["homework_pressure"] = hp

    for key, fallback in (("base_level", u"标准"), ("target_level", u"提高")):
        lv = str(c.get(key) or u"").strip()
        if lv not in LEVELS:
            errs.append(u"%s 只允许 基础/标准/提高，收到：%s" % (key, lv))
            lv = fallback
        c[key] = lv

    for key, default in (("region", u""), ("textbook_version", u"人教版"), ("exam_mode", info.get("exam_mode") or u"中考"),
                         ("child_nickname", u"孩子")):
        val = c.get(key)
        if not isinstance(val, str):
            val = u"" if val is None else str(val)
        val = val.strip()
        c[key] = val or default
    c["schema"] = SCHEMA
    c["updated_at"] = str(c.get("updated_at") or u"")
    return c, errs, warns


def load(ledger):
    """读取并归一配置；缺失时返回默认配置 + exists=False。"""
    p = os.path.join(ledger or u"", CONFIG_NAME)
    raw = _rd(p)
    exists = isinstance(raw, dict)
    cfg, errs, warns = normalize(raw if exists else {}, strict=False)
    return cfg, {"exists": exists, "path": p, "errors": errs, "warnings": warns}


def init_config(ledger, flags=None, force=False):
    """幂等写入：未传入字段不覆盖；年级变化时仅在原科目为默认科目时换默认科目。"""
    flags = flags or {}
    p = os.path.join(ledger, CONFIG_NAME)
    raw = _rd(p)
    old_cfg = None
    if isinstance(raw, dict) and not force:
        old_cfg, _, _ = normalize(raw, strict=False)
    else:
        old_cfg = default_config()

    old_grade = old_cfg.get("grade") or u"初一"
    old_default = list(grade_info(old_grade).get("subjects") or [])
    old_subs = list(old_cfg.get("subjects") or [])

    new = dict(old_cfg)
    for k in ("child_nickname", "stage", "grade", "term", "region", "textbook_version", "exam_mode",
              "weekly_available_hours", "homework_pressure", "base_level", "target_level"):
        if k in flags and flags[k] is not None:
            new[k] = flags[k]
    if "subjects" in flags and flags["subjects"] is not None:
        new["subjects"] = _list(flags["subjects"])
    if "weak_subjects" in flags and flags["weak_subjects"] is not None:
        new["weak_subjects"] = _list(flags["weak_subjects"])
    if "parent_support" in flags and flags["parent_support"] is not None:
        new["parent_support"] = _list(flags["parent_support"])

    new_grade = str(new.get("grade") or old_grade).strip()
    old_exam = str(old_cfg.get("exam_mode") or u"")
    old_default_exam = grade_info(old_grade).get("exam_mode") or u""
    if new_grade != old_grade and not flags.get("subjects"):
        # 只有旧科目仍等于旧年级默认科目（或为空）才自动切到新年级默认科目；自定义保留。
        if not old_subs or old_subs == old_default:
            new["subjects"] = list(grade_info(new_grade).get("subjects") or [])
        # 学段未显式传时跟年级走
        if not flags.get("stage"):
            new["stage"] = grade_info(new_grade)["stage"]
        # 考试模式仍是旧年级默认值时，跟新年级走（小学→初中→高中）
        if not flags.get("exam_mode") and (not old_exam or old_exam == old_default_exam):
            new["exam_mode"] = grade_info(new_grade).get("exam_mode") or old_exam
    if flags.get("stage") and not flags.get("grade"):
        new["grade"] = STAGE_GRADES.get(str(flags["stage"]).strip(), [new_grade])[0]

    new["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    cfg, errs, warns = normalize(new, strict=False)
    if errs:
        return None, errs, warns
    try:
        _wr(p, cfg)
    except Exception as e:
        return None, [u"写入失败：%s" % e], warns
    return cfg, [], warns


def render_show(cfg, info):
    m = load_matrix()
    gi = m.get("grades", {}).get(cfg.get("grade"), {})
    L = [u"# 学生配置", u"",
         u"- 配置文件：%s" % info.get("path", u""),
         u"- 已建配置：%s" % (u"是" if info.get("exists") else u"否（当前按默认值）"),
         u"- 孩子：%s｜%s %s｜%s" % (cfg.get("child_nickname"), cfg.get("stage"), cfg.get("grade"), cfg.get("term")),
         u"- 地区：%s｜教材版本：%s｜考试模式：%s" % (cfg.get("region") or u"未填", cfg.get("textbook_version"), cfg.get("exam_mode")),
         u"- 科目：%s" % u"、".join(cfg.get("subjects") or []),
         u"- 每周可用时间：%s 小时｜作业压力：%s" % (cfg.get("weekly_available_hours"), cfg.get("homework_pressure")),
         u"- 基础水平：%s｜目标水平：%s" % (cfg.get("base_level"), cfg.get("target_level")),
         u"- 薄弱学科：%s" % (u"、".join(cfg.get("weak_subjects") or []) or u"未填"),
         u"- 家长配合：%s" % u"；".join(cfg.get("parent_support") or [])]
    if gi.get("focus"):
        L.append(u"- 本年级教学重点：%s" % gi.get("focus"))
    if gi.get("risks"):
        L.append(u"- 本年级适配风险：%s" % gi.get("risks"))
    if info.get("warnings"):
        L.append(u"- 提示：%s" % u"；".join(info["warnings"]))
    if info.get("errors"):
        L.append(u"- 错误：%s" % u"；".join(info["errors"]))
    return u"\n".join(L)


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
            return sys.argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def run_selftest():
    print(u"=== 学生配置 回归集（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_student_cfg_")
    bad = 0
    try:
        led = os.path.join(tmp, u"学情台账")
        os.makedirs(led)
        cfg, errs, _ = init_config(led, {"stage": u"初中", "grade": u"初二", "term": u"上学期"})
        ok1 = (not errs and cfg and cfg.get("stage") == u"初中" and cfg.get("grade") == u"初二"
               and u"物理" in cfg.get("subjects") and cfg.get("exam_mode") == u"中考"
               and os.path.isfile(os.path.join(led, CONFIG_NAME)))
        print(u"案例1 初始化初二配置并带物理：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        cfg2, errs2, _ = init_config(led, {"grade": u"高一"})
        ok2 = (not errs2 and cfg2.get("stage") == u"高中" and cfg2.get("grade") == u"高一"
               and u"化学" in cfg2.get("subjects") and cfg2.get("exam_mode") == u"高考")
        print(u"案例2 升到高一自动归学段并切九科/高考：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        # 自定义科目保留
        init_config(led, {"grade": u"初三", "subjects": u"数学,物理"})
        cfg3, _, _ = init_config(led, {"grade": u"高二"})
        ok3 = (cfg3.get("grade") == u"高二" and cfg3.get("subjects") == [u"数学", u"物理"])
        print(u"案例3 自定义科目不被年级切换覆盖：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        bad_cfg = dict(cfg)
        bad_cfg.update({"stage": u"高中", "grade": u"初二", "term": u"上"})
        _, errs4, _ = normalize(bad_cfg, strict=True)
        ok4 = any(u"不匹配" in e for e in errs4)
        print(u"案例4 学段/年级不匹配被校验拦住：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        missing = os.path.join(tmp, u"空台账")
        os.makedirs(missing)
        dcfg, dinfo = load(missing)
        req = (u"stage", u"grade", u"term", u"region", u"textbook_version", u"exam_mode", u"subjects",
               u"weekly_available_hours", u"homework_pressure", u"base_level", u"target_level",
               u"weak_subjects", u"parent_support")
        ok5 = (dinfo.get("exists") is False and all(k in dcfg for k in req))
        print(u"案例5 缺配置按默认值降级且必填字段齐全：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（5/5）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 学生配置 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", u"")
    if not ledger or ledger is True:
        print(u"需要 --ledger 指向学情台账目录。")
        return 2
    if "--init" in sys.argv:
        flags = {}
        for k, dst in (("--stage", "stage"), ("--grade", "grade"), ("--term", "term"),
                       ("--region", "region"), ("--textbook", "textbook_version"), ("--exam", "exam_mode"),
                       ("--subjects", "subjects"), ("--weekly-hours", "weekly_available_hours"),
                       ("--homework", "homework_pressure"), ("--base", "base_level"),
                       ("--target", "target_level"), ("--weak", "weak_subjects"),
                       ("--parent", "parent_support"), ("--nickname", "child_nickname")):
            v = arg(k, None)
            if v is not None and v is not True:
                flags[dst] = v
        cfg, errs, warns = init_config(ledger, flags, force="--force" in sys.argv)
        if errs:
            print(u"配置未写入：%s" % u"；".join(errs))
            return 2
        print(u"学生配置已写入：%s" % os.path.join(ledger, CONFIG_NAME))
        for w in warns:
            print(u"提示：" + w)
        cfg, info = load(ledger)
        print(render_show(cfg, info))
        return 0
    cfg, info = load(ledger)
    if "--validate" in sys.argv:
        raw = _rd(info["path"]) or {}
        _, errs, warns = normalize(raw, strict=True)
        if errs:
            print(u"校验不通过：%s" % u"；".join(errs))
            return 2
        print(u"校验通过：%s" % info["path"])
        for w in warns:
            print(u"提示：" + w)
        return 0
    if "--json" in sys.argv:
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        return 0
    if "--show" in sys.argv or len(sys.argv) == 3:
        print(render_show(cfg, info))
        return 0
    print(u"用法：python scripts\\学生配置.py --ledger \"<台账>\" --init [字段参数] | --show | --json | --validate | --rules | --selftest")
    return 2


if __name__ == "__main__":
    sys.exit(main())