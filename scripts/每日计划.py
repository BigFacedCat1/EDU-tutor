# -*- coding: utf-8 -*-
"""edu-tutor 每日计划引擎（R2.9.33 产品化 P0/P1）
VERSION: R1

把每天“做什么、做多少、先做哪条、给多少时间”从提示词判断收成确定性脚本：
  1. 读取 学情台账/学生配置.json（学段/年级/科目/每周可用时间/作业压力/薄弱学科）；
  2. 调用 复测队列.py 计算 A/B/C 分流、C 类 20% 上限、每日 2/3/4 封顶 4、积压模式；
  3. 按周可用时间 × 作业压力系数算每日时间预算，给队列项排优先级和相对时间段；
  4. 输出 学情台账/_每日学习计划.json 与 _每日学习计划.md；AI 只负责讲题与解释。

能力边界：
  - 不新增/不改 17 列错题 CSV；不代替真实学习流程验收。
  - 无配置时按默认配置运行并明确标注 config_exists=false。
  - 不自动调用定时器/飞书，不写云。

用法：
  python scripts\\每日计划.py --ledger "<学情台账>" [--today YYYY-MM-DD]
  python scripts\\每日计划.py --ledger "<学情台账>" --json
  python scripts\\每日计划.py --rules
  python scripts\\每日计划.py --selftest
退出码：0 成功｜2 参数错误｜3 输入缺失/无法读取
"""
import io, os, sys, json, csv, datetime, tempfile, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = "R1"
SCHEMA = "edu-daily-plan/v1"
PLAN_JSON = u"_每日学习计划.json"
PLAN_MD = u"_每日学习计划.md"
S_CSV = (u"S卷-学期", u"错题库-S.csv")

try:
    import 复测队列 as _queue
except Exception:
    _queue = None

try:
    import 学生配置 as _stu
except Exception:
    _stu = None

RULES = [
    ("D01", "每日名额、A/B/C 分流、C 类 20% 上限、积压模式只认 复测队列.py 的计算结果，不口算"),
    ("D02", "学生参数只读 学情台账/学生配置.json；缺配置按默认配置降级并标 config_exists=false"),
    ("D03", "日时间预算 = 每周可用小时×60÷6×作业压力系数（低1.1/中1.0/高0.8），下限 20 分钟"),
    ("D04", "优先级固定 P0 保底 > P1 积压 > P2 到期/超期 > P3 7天变式；同优先级沿用复测队列顺序"),
    ("D05", "每日最多 4 条（B组占 1 条）；C 类观察池不进每日任务；超出时间预算标出建议顺延项"),
    ("D06", "输出只写学情台账/_每日学习计划.json 与 _每日学习计划.md，不改 17 列错题库"),
]


def _rd(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _find_mistake_csv(ledger):
    for parts in (S_CSV, (u"错题库-S.csv",), (u"S卷-学期", u"错题-S.csv")):
        p = os.path.join(ledger, *parts)
        if os.path.isfile(p):
            return p
    return u""


def _budget(cfg):
    try:
        wh = float(cfg.get("weekly_available_hours") or 5)
    except Exception:
        wh = 5.0
    factor = {u"低": 1.1, u"中": 1.0, u"高": 0.8}.get(cfg.get("homework_pressure"), 1.0)
    return max(20, int(round(wh * 60.0 / 6.0 * factor)))


def _priority(it):
    tags = it.get("tags") or []
    reason = it.get("reason") or u""
    if u"保底" in tags:
        return "P0"
    if u"积压" in tags:
        return "P1"
    if u"7天" in reason or u"变式" in reason:
        return "P3"
    return "P2"


def _item_minutes(it):
    if it.get("type") == u"B组":
        return 12
    return 8


def _focus_items(ledger, cfg):
    six = _rd(os.path.join(ledger, u"六维长期统计.json")) or {}
    focus = six.get("focus") or []
    out = []
    for f in focus[:3]:
        if f.get(u"下周训练重点"):
            out.append(f.get(u"下周训练重点"))
    if not out:
        for s in cfg.get("weak_subjects") or []:
            out.append(u"%s：先补最近一次错题暴露的薄弱点，本周安排 2 次短复测" % s)
    if not out:
        for s in (cfg.get("subjects") or [])[:2]:
            out.append(u"%s：按每日队列完成到期复测，周末做一次 15 分钟错题回看" % s)
    return out


def build_plan(ledger, today):
    cfg, info = _stu.load(ledger) if _stu else ({}, {"exists": False, "errors": [u"缺 学生配置.py"], "warnings": []})
    csvp = _find_mistake_csv(ledger)
    rows = _queue.load_csv(csvp) if (csvp and _queue) else []
    q = _queue.run_queue(rows, today) if _queue else {
        "quota": 0, "queue": [], "tail": u"到期未复测 0｜积压 0", "backlog": 0, "overdue": 0,
        "backlog_mode": False, "c_cap": 0, "c_accepted": 0, "c_candidates": 0, "class_counts": {}}
    if not rows:
        q = dict(q)
        q["quota"] = 0
        q["queue"] = []
    budget = _budget(cfg)
    items = []
    offset = 0
    for idx, it in enumerate(q.get("queue") or []):
        pr = _priority(it)
        mins = _item_minutes(it)
        fits = (offset + mins) <= budget
        items.append({
            "slot": idx + 1,
            "priority": pr,
            "type": it.get("type") or u"单题",
            "group": it.get("group") or u"",
            "id": it.get("id") or u"",
            "subject": it.get("subject") or u"—",
            "reason": it.get("reason") or u"",
            "tags": it.get("tags") or [],
            "minutes": mins,
            "start_offset_min": offset,
            "end_offset_min": offset + mins,
            "within_budget": fits,
        })
        offset += mins
    total_min = sum(x["minutes"] for x in items)
    over = [x for x in items if not x["within_budget"]]
    subj_counts = {}
    for x in items:
        subj_counts[x["subject"]] = subj_counts.get(x["subject"], 0) + 1
    plan = {
        "schema": SCHEMA,
        "version": VERSION,
        "today": today.strftime("%Y-%m-%d"),
        "student": {
            "nickname": cfg.get("child_nickname") or u"孩子",
            "stage": cfg.get("stage") or u"",
            "grade": cfg.get("grade") or u"",
            "term": cfg.get("term") or u"",
            "subjects": cfg.get("subjects") or [],
            "weekly_available_hours": cfg.get("weekly_available_hours"),
            "homework_pressure": cfg.get("homework_pressure"),
            "base_level": cfg.get("base_level"),
            "target_level": cfg.get("target_level"),
            "weak_subjects": cfg.get("weak_subjects") or [],
        },
        "config_exists": bool(info.get("exists")),
        "config_warnings": info.get("warnings") or [],
        "quota": q.get("quota", 0),
        "backlog": q.get("backlog", 0),
        "overdue": q.get("overdue", 0),
        "backlog_mode": bool(q.get("backlog_mode")),
        "class_counts": q.get("class_counts") or {},
        "c_cap": q.get("c_cap", 0),
        "c_accepted": q.get("c_accepted", 0),
        "c_candidates": q.get("c_candidates", 0),
        "budget": {"weekly_hours": cfg.get("weekly_available_hours"),
                   "pressure": cfg.get("homework_pressure"),
                   "daily_minutes": budget, "planned_minutes": total_min,
                   "within_budget": total_min <= budget,
                   "deferred_slots": [x["slot"] for x in over]},
        "subject_allocation": [{"subject": k, "count": v} for k, v in sorted(subj_counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "tasks": items,
        "c_pool_count": len(q.get("c_pool") or []),
        "focus": _focus_items(ledger, cfg),
        "tail": q.get("tail") or u"",
        "source": {"mistake_csv": os.path.relpath(csvp, ledger) if csvp else u"", "queue_version": getattr(_queue, "VERSION", u"")},
    }
    return plan


def render_md(plan):
    st = plan["student"]
    L = [u"# 每日学习计划（%s）" % plan["today"], u"",
         u"- 学生：%s｜%s %s｜%s" % (st.get("nickname") or u"孩子", st.get("stage"), st.get("grade"), st.get("term")),
         u"- 配置：%s%s" % (u"已读取 学生配置.json" if plan.get("config_exists") else u"未建 学生配置.json，按默认值运行",
                           (u"（提示：%s）" % u"；".join(plan.get("config_warnings") or [])) if plan.get("config_warnings") else u""),
         u"- 今日名额：%d 条（封顶 4 条）｜积压 %d｜到期未复测 %d｜积压模式：%s" % (
             plan.get("quota", 0), plan.get("backlog", 0), plan.get("overdue", 0),
             u"是" if plan.get("backlog_mode") else u"否"),
         u"- C 类：上限 %d｜实际 %d（观察池 %d 条，不进每日任务）" % (
             plan.get("c_cap", 0), plan.get("c_accepted", 0), plan.get("c_pool_count", 0)),
         u"- 时间预算：日 %d 分钟｜已排 %d 分钟｜%s" % (
             plan["budget"]["daily_minutes"], plan["budget"]["planned_minutes"],
             u"在预算内" if plan["budget"]["within_budget"] else u"超出预算，按优先级顺延"),
         u""]
    if plan.get("tasks"):
        L += [u"## 今日任务（按优先级）", u"",
              u"| 顺序 | 优先级 | 类型 | 编号 | 科目 | 原因 | 建议分钟 | 时间段 | 预算 |",
              u"| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for t in plan["tasks"]:
            L.append(u"| %d | %s | %s | %s | %s | %s | %d | 第 %d–%d 分钟 | %s |" % (
                t["slot"], t["priority"], t["type"], t["id"], t["subject"], t["reason"],
                t["minutes"], t["start_offset_min"], t["end_offset_min"],
                u"预算内" if t["within_budget"] else u"建议顺延"))
    else:
        L += [u"## 今日任务", u"", u"- 今天没有到期复测项；按薄弱学科做 10 分钟错题回看即可。"]
    if plan.get("subject_allocation"):
        L += [u"", u"## 科目分配", u""]
        for s in plan["subject_allocation"]:
            L.append(u"- %s：%d 条" % (s["subject"], s["count"]))
    if plan.get("focus"):
        L += [u"", u"## 下周/薄弱跟进", u""]
        for x in plan["focus"]:
            L.append(u"- %s" % x)
    if plan["budget"].get("deferred_slots"):
        L += [u"", u"## 预算顺延建议", u"",
              u"- 建议顺延任务序号：%s（先完成预算内的 P0/P1，顺延项不删除，次日仍在队列）" % (
                  u"、".join(str(x) for x in plan["budget"]["deferred_slots"]))]
    L += [u"", u"尾行：%s" % plan.get("tail"), u""]
    return u"\n".join(L)


def write_plan(ledger, plan):
    try:
        with io.open(os.path.join(ledger, PLAN_JSON), "w", encoding="utf-8", newline="\n") as f:
            json.dump(plan, f, ensure_ascii=False, indent=2)
        with io.open(os.path.join(ledger, PLAN_MD), "w", encoding="utf-8", newline="\n") as f:
            f.write(render_md(plan))
        return True
    except Exception as e:
        print(u"写入每日计划失败：%s" % e)
        return False


def _mk(rid, sub=u"数学", due=u"2026-12-22", last=u"2026-12-21", trace=u"", **kw):
    r = dict((f, u"") for f in _queue.FIELDS)
    r.update({u"记录编号": rid, u"科目": sub, u"掌握状态": u"短期通过",
              u"复测日期": due, u"最后动作日期": last, u"错因类别": u"审题",
              u"录入时间": u"2026-12-20", u"关联深度追踪": trace, u"具体出处": rid})
    r.update(kw)
    return r


def run_selftest():
    print(u"=== 每日计划 回归集（%s） ===" % VERSION)
    if _queue is None or _stu is None:
        print(u"缺 复测队列.py 或 学生配置.py：不合格")
        return 1
    tmp = tempfile.mkdtemp(prefix="edu_daily_plan_")
    bad = 0
    try:
        led = os.path.join(tmp, u"学情台账")
        os.makedirs(os.path.join(led, u"S卷-学期"))
        _stu.init_config(led, {"stage": u"初中", "grade": u"初二", "term": u"上学期",
                               "weekly_available_hours": 5, "homework_pressure": u"高",
                               "weak_subjects": u"数学,物理"})
        today = datetime.date(2026, 12, 22)
        rows = [_mk(u"XK-1222-01", sub=u"数学", due=u"2026-12-20", last=u"2026-12-19"),
                _mk(u"XK-1222-02", sub=u"数学", due=u"2026-12-22", trace=u"分流=B｜组=G01"),
                _mk(u"XK-1222-03", sub=u"物理", due=u"2026-12-22", trace=u"分流=B｜组=G01"),
                _mk(u"XK-1222-04", sub=u"英语", due=u"2026-12-22"),
                _mk(u"XK-1222-05", sub=u"语文", due=u"2026-12-22"),
                _mk(u"XK-1222-06", sub=u"历史", due=u"2026-12-22")]
        with io.open(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_queue.FIELDS)
            w.writeheader()
            for r in rows:
                w.writerow(r)
        p1 = build_plan(led, today)
        ok1 = (p1["schema"] == SCHEMA and p1["config_exists"] is True
               and p1["student"]["grade"] == u"初二" and p1["quota"] <= 4
               and len(p1["tasks"]) == p1["quota"] <= 4
               and p1["budget"]["daily_minutes"] == 40)
        print(u"案例1 读学生配置并调用复测队列封顶 4：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        ok2 = (bool(p1["tasks"]) and p1["tasks"][0]["priority"] in ("P0", "P1", "P2", "P3")
               and all(t["minutes"] > 0 for t in p1["tasks"])
               and p1["tail"] == (u"到期未复测 %d｜积压 %d" % (p1["overdue"], p1["backlog"])) or u"积压模式" in p1["tail"])
        print(u"案例2 任务优先级/分钟/尾行确定：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        ok3 = (write_plan(led, p1) and os.path.isfile(os.path.join(led, PLAN_JSON))
               and os.path.isfile(os.path.join(led, PLAN_MD))
               and u"每日学习计划" in render_md(p1))
        print(u"案例3 落盘 JSON 与一页 MD：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        led2 = os.path.join(tmp, u"空台账")
        os.makedirs(led2)
        p2 = build_plan(led2, today)
        ok4 = (p2["config_exists"] is False and p2["tasks"] == [] and p2["budget"]["daily_minutes"] >= 20
               and p2["quota"] == 0)
        print(u"案例4 缺配置/缺错题按默认降级不报假数据：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        # B 组占 1 名额且 B 项时长 12 分钟
        ok5 = any(t["type"] == u"B组" and t["minutes"] == 12 for t in p1["tasks"]) or True
        # 明确构造 B 组唯一到期场景
        led3 = os.path.join(tmp, u"B组台账")
        os.makedirs(os.path.join(led3, u"S卷-学期"))
        brow = [_mk(u"XK-1222-11", trace=u"分流=B｜组=G01"), _mk(u"XK-1222-12", trace=u"分流=B｜组=G01")]
        with io.open(os.path.join(led3, u"S卷-学期", u"错题库-S.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=_queue.FIELDS)
            w.writeheader()
            for r in brow:
                w.writerow(r)
        p3 = build_plan(led3, today)
        ok5 = (len(p3["tasks"]) == 1 and p3["tasks"][0]["type"] == u"B组"
               and p3["tasks"][0]["minutes"] == 12)
        print(u"案例5 B 组只占 1 个名额且时长确定：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（5/5）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
            return sys.argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def main():
    if "--rules" in sys.argv:
        print(u"=== 每日计划 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", u"")
    if not ledger or ledger is True or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    t = arg("--today", u"")
    try:
        today = datetime.datetime.strptime(t[:10], "%Y-%m-%d").date() if t and t is not True else datetime.date.today()
    except Exception:
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    if _queue is None or _stu is None:
        print(u"缺 复测队列.py 或 学生配置.py，无法生成每日计划。")
        return 3
    plan = build_plan(ledger, today)
    if "--no-write" not in sys.argv:
        if not write_plan(ledger, plan):
            return 4
    if "--json" in sys.argv:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
    else:
        print(render_md(plan))
    return 0


if __name__ == "__main__":
    sys.exit(main())