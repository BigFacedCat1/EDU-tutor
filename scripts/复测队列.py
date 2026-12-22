# -*- coding: utf-8 -*-
"""edu-tutor 复测队列（R2.9.30 第 40 条脚本化，P1-7）
VERSION: R1

把第 40 条的复测治理从“靠提示词判断”收成确定性脚本：
  1. 积压判定与到期未复测计数；
  2. 积压模式自动阀门（积压>10 / 到期未复测>10 / 连续 3 天净增）；
  3. A/B/C 分流：A 核心漏洞、B 同错因组（一组占 1 个名额）、C 观察池；
  4. C 类每日新增占比上限 20%，超出全进 A；积压模式关闭 C 入口；
  5. 每日复测名额 2/3/4 条，封顶 4 条，按保底→积压→超期→7天变式排序；
  6. 输出尾行「到期未复测 X｜积压 Y[｜积压模式]」。

输入：17 列错题 CSV（不新增列；标签只追加进「关联深度追踪」）。
用法：
  python scripts\\复测队列.py --input "<错题.csv>" --today 2026-12-22
  python scripts\\复测队列.py --input "<错题.csv>" --today 2026-12-22 --json
  python scripts\\复测队列.py --input "<错题.csv>" --today 2026-12-22 --tag-out "<带标签.csv>"
  python scripts\\复测队列.py --rules
  python scripts\\复测队列.py --selftest
退出码：0 成功｜2 输入/参数错｜3 无可用行
"""
import io, os, sys, csv, json, re, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
FIELDS = [u"记录编号", u"科目", u"维度", u"来源", u"具体出处", u"教材定位", u"页码",
          u"教材锚点", u"错因类别", u"错因摘要", u"掌握状态", u"关联深度追踪",
          u"数据状态(Q档)", u"数据可信度(考试性质)", u"录入时间", u"复测日期", u"最后动作日期"]
EXIT_STATES = (u"7天变式通过", u"稳定", u"观察稳定", u"已退出")
TRACE = u"关联深度追踪"

RULES = [
    ("Q01", "按 17 列错题 CSV 读取，不新增列；分流/组号/改判只追加进「关联深度追踪」"),
    ("Q02", "积压判定：最后动作日期距今>7天且掌握状态仍为「短期通过」或空；到期未复测另算：复测日期≤今天且未退出"),
    ("Q03", "积压模式进入：积压>10 或 到期未复测>10 或 连续3天净增（新到期+新错>当天完成复测）；退出：连续2天积压=0且到期未复测≤2"),
    ("Q04", "C 类必须同时满足四条：近14天无同点前错、属操作性失误、当天已讲清并独立做对同型、不是考试题；满足任一条 A 类特征即进 A"),
    ("Q05", "C 类每天最多占当天新增错题 20%（向下取整），超出全部进 A；积压模式关闭 C 入口"),
    ("Q06", "B 类同科同知识点/错因 7 天内≥2 道合并成组；一组只占 1 个每日名额，组内每题编号与掌握状态不变"),
    ("Q07", "每日名额：积压0且到期≤2→2条；积压1-10或到期3-10→3条；积压>10或到期>10→4条封顶；积压模式直接4条"),
    ("Q08", "名额排序：保底1条（24小时到期新错/当堂清待确认）→积压优先→超期从长到短→今日7天变式；同科尽量≤2个名额"),
    ("Q09", "C 类不进每日队列，只进周检观察池；7天变式通过/稳定/观察稳定退出每日队列"),
    ("Q10", "尾行固定「到期未复测 X｜积压 Y」，积压模式追加「｜积压模式」；0 写 0 不写无"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def pd(s):
    t = (u"%s" % (s or u"")).strip()[:10]
    if not t:
        return None
    try:
        return datetime.datetime.strptime(t, "%Y-%m-%d").date()
    except Exception:
        return None


def truthy(v):
    return (u"%s" % (v or u"")).strip().lower() in (u"是", u"true", u"1", u"y", u"yes", u"有")


def tags_of(row):
    t = row.get(TRACE) or u""
    cls = None
    grp = u""
    for m in re.finditer(u"分流=([ABC])", t):
        cls = m.group(1)
    for m in re.finditer(u"组=([^｜|\\s]+)", t):
        grp = m.group(1)
    return cls, grp


def is_exit(row):
    st = (row.get(u"掌握状态") or u"").strip()
    return st in EXIT_STATES or any(x in st for x in (u"已退出", u"观察稳定", u"稳定"))


def is_backlog(row, today):
    if is_exit(row):
        return False
    st = (row.get(u"掌握状态") or u"").strip()
    if st not in (u"", u"短期通过"):
        return False
    last = pd(row.get(u"最后动作日期"))
    return bool(last and (today - last).days > 7)


def is_overdue(row, today):
    if is_exit(row):
        return False
    due = pd(row.get(u"复测日期"))
    return bool(due and due <= today)


def is_baodi(row, today):
    if truthy(row.get(u"当堂清待确认")):
        return True
    due = pd(row.get(u"复测日期"))
    enter = pd(row.get(u"录入时间"))
    return bool(due == today and enter and 0 <= (today - enter).days <= 1)


def daily_quota(backlog, overdue, backlog_mode):
    if backlog_mode or backlog > 10 or overdue > 10:
        return 4
    if backlog == 0 and overdue <= 2:
        return 2
    if (1 <= backlog <= 10) or (3 <= overdue <= 10):
        return 3
    return 4 if (backlog > 10 or overdue > 10) else 2


def backlog_mode_of(backlog, overdue, net_history=None):
    if backlog > 10 or overdue > 10:
        return True
    if net_history and len(net_history) >= 3 and all(x > 0 for x in net_history[-3:]):
        return True
    return False


def _same_key(row):
    return (row.get(u"科目") or u"", (row.get(u"错因类别") or u"").strip(),
            (row.get(u"知识点") or u"").strip())


def classify_auto(row, rows, today):
    """无显式分流标签时按规则给候选类（保守：事实不全进 A）。"""
    sub = row.get(u"科目") or u""
    cause = (row.get(u"错因类别") or u"").strip()
    kp = (row.get(u"知识点") or u"").strip()
    enter = pd(row.get(u"录入时间")) or today
    recent14 = False
    group7 = 0
    for r in rows:
        if r is row or (r.get(u"记录编号") == row.get(u"记录编号")):
            continue
        if (r.get(u"科目") or u"") != sub:
            continue
        same = ((kp and (r.get(u"知识点") or u"").strip() == kp)
                or (cause and (r.get(u"错因类别") or u"").strip() == cause))
        if not same:
            continue
        d = pd(r.get(u"录入时间"))
        if not d:
            continue
        delta = (enter - d).days
        if -14 <= delta <= 14:
            recent14 = True
        if -7 <= delta <= 7:
            group7 += 1
    source = (row.get(u"来源") or u"").strip()
    exam = truthy(row.get(u"是考试题")) or source in (u"校考", u"周检", u"月检")
    a_flag = (truthy(row.get(u"概念没懂")) or truthy(row.get(u"前置不会"))
              or truthy(row.get(u"学生说不会")) or exam or recent14)
    if a_flag:
        return u"A", u""
    if group7 >= 1:
        return u"B", u""
    c_ok = (truthy(row.get(u"操作性失误")) and truthy(row.get(u"当天已讲清独立做对"))
            and not exam and not recent14)
    if c_ok:
        return u"C", u""
    return u"A", u""


def resolve_classes(rows, today, new_ids=None, backlog_mode=False):
    """给每行写 _class/_group；返回统计 dict。new_ids 为空则按录入时间=今天认新错。"""
    if new_ids is None:
        new_ids = set(r.get(u"记录编号") for r in rows
                      if pd(r.get(u"录入时间")) == today)
    else:
        new_ids = set(new_ids)
    out = []
    for r in rows:
        rr = dict(r)
        c, g = tags_of(rr)
        rr["_explicit"] = bool(c)
        rr["_is_new"] = rr.get(u"记录编号") in new_ids
        if not c:
            c, g = classify_auto(rr, rows, today)
        rr["_class"] = c
        rr["_group"] = g
        out.append(rr)

    # B 组编号：同科同错因/知识点在 7 天内≥2 的 B 行合并
    b_groups = {}
    for rr in out:
        if rr["_class"] != u"B":
            continue
        key = _same_key(rr)
        b_groups.setdefault(key, []).append(rr)
    gseq = 1
    for key in sorted(b_groups.keys()):
        members = b_groups[key]
        if len(members) >= 2:
            gid = u"G%02d" % gseq
            gseq += 1
            for m in members:
                m["_group"] = gid
        else:
            for m in members:
                m["_group"] = u""

    # C 类上限 20%，向下取整；积压模式关闭 C
    new_rows = sorted([r for r in out if r["_is_new"]], key=lambda x: x.get(u"记录编号") or u"")
    c_candidates = [r for r in new_rows if r["_class"] == u"C"]
    c_cap = 0 if backlog_mode else (len(new_rows) * 20 // 100)
    c_kept = []
    if not backlog_mode:
        for r in c_candidates[:c_cap]:
            r["_class"] = u"C"
            c_kept.append(r.get(u"记录编号"))
        for r in c_candidates[c_cap:]:
            r["_class"] = u"A"
    else:
        for r in c_candidates:
            r["_class"] = u"A"
    c_candidates_set = set(r.get(u"记录编号") for r in new_rows if r["_class"] == u"C")
    return {"rows": out, "new_count": len(new_rows), "c_cap": c_cap,
            "c_accepted": len(c_candidates_set), "c_candidates": len(c_candidates),
            "backlog_mode": bool(backlog_mode)}


def _due_reason(r, today):
    due = pd(r.get(u"复测日期"))
    if not due:
        return u"未排复测日期"
    days = (today - due).days
    if days > 0:
        return u"超期 %d 天" % days
    if days == 0:
        return u"今天到期"
    return u"%s 到期" % due.strftime("%Y-%m-%d")


def run_queue(rows, today, new_ids=None, net_history=None):
    """核心确定性入口：返回队列 dict。"""
    backlog = sum(1 for r in rows if is_backlog(r, today))
    overdue = sum(1 for r in rows if is_overdue(r, today))
    mode = backlog_mode_of(backlog, overdue, net_history)
    quota = daily_quota(backlog, overdue, mode)
    cls = resolve_classes(rows, today, new_ids=new_ids, backlog_mode=mode)
    out_rows = cls["rows"]
    class_counts = {u"A": 0, u"B": 0, u"C": 0}
    for r in out_rows:
        c = r.get("_class") or u"A"
        class_counts[c] = class_counts.get(c, 0) + 1

    # 组队：A 单题、B 组占 1 个名额；C 不进每日队列
    items = []
    b_seen = {}
    for r in out_rows:
        if is_exit(r):
            continue
        c = r.get("_class") or u"A"
        if c == u"C":
            continue
        due = pd(r.get(u"复测日期"))
        if not due or due > today:
            continue
        g = r.get("_group") or u""
        if c == u"B" and g:
            if g not in b_seen:
                b_seen[g] = {"type": u"B组", "group": g, "rows": []}
                items.append(b_seen[g])
            b_seen[g]["rows"].append(r)
        else:
            items.append({"type": u"单题", "group": u"", "rows": [r]})

    def item_key(it):
        rr = it["rows"]
        any_baodi = any(is_baodi(x, today) for x in rr)
        any_backlog = any(is_backlog(x, today) for x in rr)
        due_dates = [pd(x.get(u"复测日期")) for x in rr if pd(x.get(u"复测日期"))]
        earliest = min(due_dates) if due_dates else today
        overdue_days = max([(today - d).days for d in due_dates] or [0])
        return (0 if any_baodi else 1, 0 if any_backlog else 1, -overdue_days,
                earliest, rr[0].get(u"记录编号") or u"")

    items.sort(key=item_key)
    chosen, deferred, sub_count = [], [], {}
    for it in items:
        if len(chosen) >= quota:
            break
        r0 = it["rows"][0]
        sub = r0.get(u"科目") or u"—"
        if sub_count.get(sub, 0) >= 2:
            deferred.append(it)
            continue
        chosen.append(it)
        sub_count[sub] = sub_count.get(sub, 0) + 1
    for it in deferred:
        if len(chosen) >= quota:
            break
        chosen.append(it)

    def fmt_item(it, idx):
        rr = it["rows"]
        r0 = rr[0]
        ids = u"、".join(x.get(u"记录编号") or u"—" for x in rr)
        reason = _due_reason(r0, today)
        tags = [u"保底"] if any(is_baodi(x, today) for x in rr) else []
        if any(is_backlog(x, today) for x in rr):
            tags.append(u"积压")
        if it["type"] == u"B组":
            tags.append(u"组=%s（%d题占1名额）" % (it["group"], len(rr)))
        return {"slot": idx, "type": it["type"], "group": it["group"],
                "id": ids, "subject": r0.get(u"科目") or u"—",
                "reason": reason, "tags": tags}
    queue = [fmt_item(it, i + 1) for i, it in enumerate(chosen)]

    c_pool = []
    for r in out_rows:
        if (r.get("_class") or u"") == u"C" and not is_exit(r):
            c_pool.append({"id": r.get(u"记录编号") or u"—",
                           "subject": r.get(u"科目") or u"—",
                           "due": r.get(u"复测日期") or u""})
    tail = u"到期未复测 %d｜积压 %d%s" % (overdue, backlog, u"｜积压模式" if mode else u"")
    return {"version": VERSION, "today": today.strftime("%Y-%m-%d"),
            "backlog": backlog, "overdue": overdue, "backlog_mode": mode,
            "quota": quota, "class_counts": class_counts,
            "new_count": cls["new_count"], "c_cap": cls["c_cap"],
            "c_accepted": cls["c_accepted"], "c_candidates": cls["c_candidates"],
            "queue": queue, "c_pool": c_pool, "tail": tail, "rows": out_rows}


def write_tags_csv(rows, path, today):
    """只写 17 列原结构，把分流标签追加进「关联深度追踪」。"""
    out_rows = []
    for r in rows:
        rr = dict((f, r.get(f) or u"") for f in FIELDS)
        c = r.get("_class") or u"A"
        g = r.get("_group") or u""
        trace = rr.get(TRACE) or u""
        if u"分流=" not in trace:
            tag = u"分流=%s" % c
            if c == u"B" and g:
                tag += u"｜组=%s" % g
            trace = (trace.rstrip(u"｜|") + (u"｜" if trace.strip() else u"") + tag)
        elif c == u"B" and g and u"组=" not in trace:
            trace = trace.rstrip(u"｜|") + u"｜组=%s" % g
        rr[TRACE] = trace
        out_rows.append(rr)
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=FIELDS)
        wr.writeheader()
        for rr in out_rows:
            wr.writerow(rr)


def render_md(q):
    L = [u"# 复测队列（脚本 %s）" % q["version"], u"",
         u"- 日期：%s" % q["today"],
         u"- 积压：%d｜到期未复测：%d｜积压模式：%s｜每日名额：%d 条（封顶 4 条）" % (
             q["backlog"], q["overdue"], u"是" if q["backlog_mode"] else u"否", q["quota"]),
         u"- 今日新增：%d｜C 类上限：%d（20%% 向下取整）｜C 类实际：%d" % (
             q["new_count"], q["c_cap"], q["c_accepted"]),
         u"- 分流计数：A=%d｜B=%d｜C=%d" % (
             q["class_counts"].get(u"A", 0), q["class_counts"].get(u"B", 0),
             q["class_counts"].get(u"C", 0)), u"",
         u"## 今晚复测队列（最多 %d 条）" % q["quota"]]
    if q["queue"]:
        for it in q["queue"]:
            tag = (u"（%s）" % u"，".join(it["tags"])) if it["tags"] else u""
            L.append(u"%d. [%s] %s ｜ %s ｜ %s%s" % (
                it["slot"], it["type"], it["id"], it["subject"], it["reason"], tag))
    else:
        L.append(u"- 今晚没有到期复测项")
    L.append(u"")
    L.append(u"## C 类观察池（周检抽检，不占每日名额）")
    if q["c_pool"]:
        for it in q["c_pool"]:
            L.append(u"- %s ｜ %s ｜ 复测日期 %s" % (it["id"], it["subject"], it["due"] or u"未写"))
    else:
        L.append(u"- 无")
    L.append(u"")
    L.append(u"尾行：%s" % q["tail"])
    L.append(u"")
    L.append(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    L.append(u"- 是什么：")
    L.append(u"- 哪一次升级：")
    L.append(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return u"\n".join(L) + u"\n"


def run_selftest():
    print(u"=== 复测队列 回归集（%s）===" % VERSION)
    today = datetime.date(2026, 12, 22)
    bad = 0
    def mk(rid, sub=u"数学", status=u"短期通过", due="2026-12-22", last="2026-12-20",
           cause=u"计算", enter="2026-12-20", trace=u"", **kw):
        r = dict((f, u"") for f in FIELDS)
        r.update({u"记录编号": rid, u"科目": sub, u"掌握状态": status,
                  u"复测日期": due, u"最后动作日期": last, u"错因类别": cause,
                  u"录入时间": enter, TRACE: trace, u"具体出处": rid})
        for k, v in kw.items():
            r[k] = v
        return r

    # 案例1 每日名额 2/3/4 封顶
    ok1 = (daily_quota(0, 2, False) == 2 and daily_quota(1, 2, False) == 3
           and daily_quota(5, 2, False) == 3 and daily_quota(11, 0, False) == 4
           and daily_quota(0, 11, False) == 4 and daily_quota(0, 0, True) == 4)
    print(u"案例1 每日名额 2/3/4 封顶：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

    # 案例2 积压模式阀门：>10 或连续3天净增
    ok2 = (backlog_mode_of(11, 0) is True and backlog_mode_of(0, 11) is True
           and backlog_mode_of(0, 0, [1, 2, 1]) is True
           and backlog_mode_of(0, 0, [1, 0, 1]) is False)
    print(u"案例2 积压模式自动阀门：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

    # 案例3 C 类 20% 上限：4 条全超→全 A；10 条留 2 条 C
    rows4 = [mk(u"XK-1222-%02d" % i, trace=u"分流=C", enter="2026-12-22") for i in range(1, 5)]
    c4 = resolve_classes(rows4, today, new_ids=[r[u"记录编号"] for r in rows4], backlog_mode=False)
    rows10 = [mk(u"XK-1222-%02d" % i, trace=u"分流=C", enter="2026-12-22") for i in range(1, 11)]
    c10 = resolve_classes(rows10, today, new_ids=[r[u"记录编号"] for r in rows10], backlog_mode=False)
    ok3 = (c4["c_cap"] == 0 and c4["c_accepted"] == 0
           and all(r["_class"] == u"A" for r in c4["rows"])
           and c10["c_cap"] == 2 and c10["c_accepted"] == 2
           and sum(1 for r in c10["rows"] if r["_class"] == u"C") == 2)
    print(u"案例3 C 类 20%% 上限：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

    # 案例4 积压模式关闭 C 入口
    c4b = resolve_classes(rows4, today, new_ids=[r[u"记录编号"] for r in rows4], backlog_mode=True)
    ok4 = (c4b["c_cap"] == 0 and all(r["_class"] == u"A" for r in c4b["rows"]))
    print(u"案例4 积压模式关闭 C 类入口：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

    # 案例5 B 组占 1 个名额、每日队列封顶 4 条
    rb = [mk(u"XK-1222-01", trace=u"分流=B｜组=G01"),
          mk(u"XK-1222-02", trace=u"分流=B｜组=G01")]
    ra = [mk(u"XK-1222-%02d" % i) for i in range(3, 14)]
    q5 = run_queue(rb + ra, today)
    ok5 = (len(q5["queue"]) == 4 and any(it["type"] == u"B组" for it in q5["queue"])
           and q5["quota"] == 4)
    print(u"案例5 B 组占 1 名额且队列封顶 4：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1

    # 案例6 尾行：0 写 0；积压模式追加
    q6a = run_queue([mk(u"XK-1222-09", due="2026-12-23", last="2026-12-22")], today)
    q6b = run_queue([mk(u"XK-1222-%02d" % i, last="2026-12-01") for i in range(1, 12)], today)
    ok6 = (q6a["tail"] == u"到期未复测 0｜积压 0"
           and u"｜积压模式" in q6b["tail"] and q6b["backlog_mode"] is True
           and q6b["quota"] == 4)
    print(u"案例6 尾行与积压模式输出：%s" % (u"过" if ok6 else u"不合格")); bad += 0 if ok6 else 1
    print(u"-" * 40)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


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


def main():
    if "--rules" in sys.argv:
        print(u"=== 复测队列 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    inp = arg("--input", u"")
    if not inp or inp is True or not os.path.isfile(inp):
        print(u"需要 --input <17列错题.csv>")
        return 2
    t = arg("--today", u"")
    try:
        today = datetime.datetime.strptime(t[:10], "%Y-%m-%d").date() if t and t is not True \
            else datetime.date.today()
    except Exception:
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    nh = arg("--net-history", u"")
    net_history = None
    if nh and nh is not True:
        try:
            net_history = [int(x) for x in nh.split(",") if x.strip() != u""]
        except Exception:
            print(u"--net-history 应为逗号分隔整数，如 1,2,1")
            return 2
    rows = load_csv(inp)
    if not rows:
        print(u"错题 CSV 读不到或没有行：%s" % inp)
        return 3
    q = run_queue(rows, today, net_history=net_history)
    tag_out = arg("--tag-out", u"")
    if tag_out and tag_out is not True:
        write_tags_csv(q["rows"], tag_out, today)
    if "--json" in sys.argv:
        clean = dict((k, v) for k, v in q.items() if k != "rows")
        print(json.dumps(clean, ensure_ascii=False, indent=2))
    else:
        md = render_md(q)
        out = arg("--out", u"")
        if out and out is not True:
            d = os.path.dirname(os.path.abspath(out))
            if d and not os.path.isdir(d):
                os.makedirs(d)
            with io.open(out, "w", encoding="utf-8", newline="\n") as f:
                f.write(md)
            print(u"复测队列已写入：%s" % out)
        print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())