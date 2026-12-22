# -*- coding: utf-8 -*-
"""edu-tutor 家长向导（一次性向导 + 状态页 + 一页式家长报告）
VERSION: R5（R2.9.32：--report/--all 自动刷新 家长报告.json/.md/-同步.txt，供小程序同步）
R4/R3（R2.9.22：新增 --next 单步引导——一次只推进一步、只给一件要做的事，
             做完回执后再看下一步；不再一次甩一整张清单）

它解决什么：
  六窗、五条定时、五表、真机验收这些骨架对开发者清楚，对家长却是一堆要记的路径、编号和
  流程。本脚本把「人要做的事」收成选择题和大白话：
    1) 一次性向导：只问几个选择题，路径自动推导，答案存包外，问过不再问。
    2) 状态页：一页看清现在到哪一步、还差什么，不用记路径编号。
    3) 一页式家长报告：一句话系统状态 + 最多三条家长待办，不出现技术词。

能力边界（诚实）：
  脚本不替家长建定时、不替家长开窗口、不写飞书（这些绑在客户端/平台上）；它只生成
  「照着做就行」的清单，并把核对报告/真机验收/备份的机器态翻译成家长能懂的话。

用法：
  python scripts\\家长向导.py --ledger "<学情台账路径>" --all
  python scripts\\家长向导.py --ledger "<路径>" --wizard --defaults   # 非交互，全用建议值
  python scripts\\家长向导.py --ledger "<路径>" --status
  python scripts\\家长向导.py --ledger "<路径>" --report
  python scripts\\家长向导.py --next            # 单步引导：只给当前要做的这一件事
  python scripts\\家长向导.py --rules
  python scripts\\家长向导.py --selftest
"""
import io, os, sys, json, datetime, subprocess

try:
    import 备份 as _backup_mod
except Exception:
    _backup_mod = None

try:
    import 六维统计 as _six_mod
except Exception:
    _six_mod = None

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R5"
ANSWER_NAME = u"_家长向导答案.json"
STATUS_NAME = u"_状态页.md"
REPORT_NAME = u"_一页式家长报告.md"
HANDOFF_NAME = u"_升级交接报告.json"
REAL_NAME = u"_真机验收.json"
CARD_NAME = u"_实例身份卡.json"
MANIFEST_GLOB = u"_备份manifest.json"
SIX_JSON = u"六维长期统计.json"

GRADES = [u"初一", u"初二", u"初三"]
DEFAULT_CRON = {
    "E": u"工作日 17:00（今日学习，建议）",
    "A": u"工作日 18:30（课堂答疑，建议）",
    "B": u"周一到周四 18:45（晚间日检，建议）",
    "C": u"周五 19:00（周月检，建议）",
    "D": u"每天 21:40（睡前阅读，建议；可选择不建）",
}
CRON_WINDOW = {"E": u"今日学习", "A": u"课堂答疑", "B": u"晚间日检",
               "C": u"周月检", "D": u"晚间日检（睡前阅读）"}

RULES = [
    ("W01", "一次性向导只问选择题，路径自动推导；家长不填路径、不记编号"),
    ("W02", "向导答案落包外 _家长向导答案.json，问过不再问；--reopen 才重开，幂等"),
    ("W03", "非交互环境用 --defaults 或 --answers 也能跑，不卡在等待输入"),
    ("W04", "脚本不建定时/不开窗/不写飞书，只生成照着做的清单，不假装平台动作已完成"),
    ("W05", "状态页把核对、真机验收、备份的机器态翻译成大白话，缺文件就标待处理不报错"),
    ("W06", "一页式报告只给一句话状态和最多三条家长待办，不出现绝对路径与技术编号"),
    ("W07", "R3：--next 单步引导一次只推进一件事：按机器态自动算当前第几步（完成的不再提），只给这一步的动作和做完信号"),
    ("W08", "R3：安装全程拆成可先后完成的步骤（向导→五表→定时→真机验收→备份），每步有机器可查的完成判据，不靠家长自己记"),
    ("W09", "W4：备份按真实性分级，同盘只显示「防误删备份」，不写成灾难恢复；状态页区分普通/异盘/加密异盘/已完成恢复演练"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        elif a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LEDGER = arg("--ledger", "") or arg("--led", "")
ANSWERS_P = arg("--answers", "")
USE_DEFAULTS = "--defaults" in sys.argv
REOPEN = "--reopen" in sys.argv


def rd(p):
    if not p or not os.path.exists(p):
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def ask(prompt, default):
    """交互提问；非交互/管道 EOF 时回退默认值。"""
    if USE_DEFAULTS:
        return default
    try:
        s = input(prompt)
        return s.strip() or default
    except Exception:
        return default


# ---------- 一次性向导 ----------
def default_answer():
    return {
        "child_nickname": u"孩子",
        "grade": GRADES[0],
        "cron_times": dict(DEFAULT_CRON),
        "d_skip": False,
        "backup_target": u"",
        "daily_screenshot": True,
        "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def run_wizard():
    ap = os.path.join(LEDGER, ANSWER_NAME) if LEDGER else os.path.join(ROOT, ANSWER_NAME)
    if ANSWERS_P:
        data = json.loads(rd(ANSWERS_P))
        wr(ap, json.dumps(data, ensure_ascii=False, indent=2))
        return data, u"已用答案文件 %s" % ANSWERS_P
    existing = rd(ap)
    if existing and not REOPEN:
        return json.loads(existing), u"向导已答过，沿用原答案（--reopen 可重开）"

    data = default_answer()
    if not USE_DEFAULTS:
        print(u"大脸猫·一次性向导（直接回车＝采用括号里的建议）")
        data["child_nickname"] = ask(u"1) 怎么称呼孩子（孩子）：", u"孩子")
        g = ask(u"2) 孩子几年级？回 1 初一/2 初二/3 初三（1）：", u"1")
        data["grade"] = {"1": GRADES[0], "2": GRADES[1], "3": GRADES[2]}.get(g, GRADES[0])
        d = ask(u"3) 睡前阅读定时要不要？回 y 要/n 不建（y）：", u"y")
        data["d_skip"] = (d.lower() == u"n")
        if data["d_skip"]:
            data["cron_times"]["D"] = u"未建（家长选择）"
        b = ask(u"4) 备份放哪？可回车稍后再定（稍后）：", u"")
        data["backup_target"] = b
        s = ask(u"5) 以后每天把班级群作业通知截图发到课堂答疑窗吗？回 y 要/n 不要（y）：", u"y")
        data["daily_screenshot"] = (s.lower() != u"n")
        data["saved_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    wr(ap, json.dumps(data, ensure_ascii=False, indent=2))
    return data, u"向导完成，答案已存（五条定时时间为建议值，可在客户端自行调整）"


def cron_todo(data):
    """生成建定时的人读清单（脚本不建，只列动作）。"""
    out = []
    for no in ("E", "A", "B", "C", "D"):
        if no == "D" and data.get("d_skip"):
            continue
        out.append(u"%s 窗发「设定推送时间」，时间：%s" % (CRON_WINDOW[no], data["cron_times"][no]))
    return out


# ---------- 机器态读取（容错） ----------
def load_json(name):
    txt = rd(os.path.join(LEDGER, name)) if LEDGER else ""
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except Exception:
        return {}


def latest_backup():
    """在 ledger 内找最近的备份 manifest，返回摘要 dict。"""
    best = None
    if LEDGER and os.path.isdir(LEDGER):
        for dp, dns, fns in os.walk(LEDGER):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git")]
            for fn in fns:
                if fn == MANIFEST_GLOB:
                    p = os.path.join(dp, fn)
                    if best is None or os.path.getmtime(p) > os.path.getmtime(best):
                        best = p
    if not best:
        return {}
    try:
        m = json.loads(rd(best))
        cls = (_backup_mod.classify_manifest(m, LEDGER) if _backup_mod is not None
               else {"level": u"备份状态未知", "disaster_ready": False, "encrypted": bool(m.get("encrypted")),
                     "same_disk": None, "drill_done": False, "complete": False})
        return {"created_at": m.get("created_at") or m.get("created"),
                "file_count": m.get("file_count"),
                "media": m.get("media"),
                "encrypted": bool(m.get("encrypted")) or bool(m.get("encrypted_media")),
                "encrypted_media": bool(m.get("encrypted_media")),
                "instance_id": m.get("instance_id"),
                "archive_name": m.get("archive_name") or u"",
                "same_disk": cls.get("same_disk"),
                "disaster_ready": cls.get("disaster_ready"),
                "drill_done": cls.get("drill_done"),
                "complete": cls.get("complete"),
                "level": cls.get("level")}
    except Exception:
        return {}


def backup_complete():
    b = latest_backup()
    return bool(b and b.get("complete"))


def six_focus():
    """读六维长期统计.json 的自动训练重点；缺文件返回空，不硬编。"""
    d = load_json(SIX_JSON)
    focus = d.get("focus") or []
    if not focus and d.get("rows") and _six_mod is not None:
        try:
            focus = _six_mod.build_focus(d.get("rows") or [])
        except Exception:
            focus = []
    return focus if isinstance(focus, list) else []


def word(status):
    return {"pass": u"已完成", "fail": u"待处理", "pending": u"待回读"}.get(status, status)


# ---------- 状态页 ----------
def build_status(data):
    handoff = load_json(HANDOFF_NAME)
    real = load_json(REAL_NAME)
    card = load_json(CARD_NAME)
    backup = latest_backup()
    checks = handoff.get("checks", {})
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    L = [u"# 大脸猫·状态页", u"", u"更新时间：%s" % now, u""]
    L.append(u"孩子：%s（%s）" % (data.get("child_nickname"), data.get("grade")))
    if card.get("instance_id"):
        L.append(u"本机实例：%s" % card.get("instance_id"))
    L.append(u"")
    L.append(u"## 一、系统核对")
    if checks:
        name_map = {"version": u"版本是否一致", "cron_queries": u"五条定时文本",
                    "table_fields": u"五张表字段", "window_prompts": u"六窗提示词"}
        for k, label in name_map.items():
            c = checks.get(k, {})
            line = u"- %s：%s" % (label, word(c.get("status", u"")))
            if c.get("issues"):
                line += u"（%s）" % u"；".join(c["issues"])[:80]
            L.append(line)
    else:
        L.append(u"- 还没跑升级核对：开系统规则窗发口令跑一次，即生成核对结果")
    L.append(u"")

    L.append(u"## 二、真机验收（给孩子用的机器上做）")
    items = real.get("items", {})
    if items:
        n_pass = sum(1 for x in items.values() if x.get("status") == "pass")
        n_total = len(items)
        L.append(u"- 已完成 %d／%d 项" % (n_pass, n_total))
        pending = [k for k, v in items.items() if v.get("status") == "pending"]
        if pending:
            L.append(u"- 待做项：%s" % u"、".join(pending))
    else:
        L.append(u"- 还没开始：照真机验收单逐项做并贴证据")
    L.append(u"")

    L.append(u"## 三、备份")
    if backup:
        enc = u"已加密" if backup.get("encrypted") else u"未加密"
        L.append(u"- 最近备份：%s（%s 个文件，%s，介质 %s）" %
                 (backup.get("created_at"), backup.get("file_count"), enc,
                  backup.get("media") or u"未标注"))
        L.append(u"- 备份等级：%s" % (backup.get("level") or u"备份等级未知"))
        L.append(u"- 恢复演练：%s" % (u"已完成（可恢复）" if backup.get("drill_done") else u"未完成"))
        if backup.get("same_disk") is True:
            L.append(u"- 说明：这份备份和台账在同一块盘，只能在误删后找回，请另建一份异盘加密备份")
        elif not backup.get("complete"):
            L.append(u"- 说明：还缺异盘加密或恢复演练，补齐后才算完整备份")
    else:
        L.append(u"- 还没备份：建议建异盘加密备份并完成一次恢复演练，照备份协议做")
    L.append(u"")

    L.append(u"## 四、六维长期统计与训练重点")
    focus = six_focus()
    if focus:
        for f in focus[:5]:
            L.append(u"- %s：薄弱「%s」（得分率 %s，失分贡献率 %s）；下周训练重点：%s" % (
                f.get(u"科目") or u"—", f.get(u"薄弱维度") or u"—",
                f.get(u"薄弱维度得分率") or u"—", f.get(u"薄弱维度失分贡献率") or u"—",
                f.get(u"下周训练重点") or u"—"))
    else:
        L.append(u"- 暂无六维长期统计（完整校考卷或月检后自动生成）")
    L.append(u"")
    L.append(u"## 五、下一步（照着做，不用记路径）")
    todos = collect_todos(handoff, data)
    if todos:
        for i, t in enumerate(todos, 1):
            L.append(u"%d. %s" % (i, t))
    else:
        L.append(u"1. 暂无待办，照常使用即可")
    L.append(u"")
    return "\n".join(L)


def collect_todos(handoff, data, has_backup=None):
    """把核对报告里的阻断/待回读翻译成家长动作句。
    has_backup 默认真实检测；自测时显式传入，避免依赖文件系统。"""
    if has_backup is None:
        has_backup = backup_complete()
    out = []
    checks = handoff.get("checks", {})
    if checks.get("cron_queries", {}).get("status") in ("pending", "fail"):
        out.append(u"开系统规则窗，回读五条定时并按清单更新（时间沿用你设定的）")
    if checks.get("table_fields", {}).get("status") in ("pending", "fail"):
        out.append(u"开系统规则窗，回读五张飞书表字段，缺的字段补齐")
    if not has_backup:
        out.append(u"建一个异盘或加密备份（照备份协议，向导里可填备份位置）")
    if not out and handoff.get("status") == "ready":
        return []
    return out[:3]


# ---------- 单步引导（R3） ----------
# 五步主线，一步一判据；只按机器态走，不靠家长自报。
STEPS = [
    ("wizard", u"回答一次性向导（孩子称呼、年级、定时时间、截图习惯）",
     u"已存答案文件即可；直接回车会用建议值"),
    ("tables", u"建五张飞书表并在系统规则窗绑定（五表齐才算这步完成）",
     u"绑定成功后状态页会显示本机实例编号"),
    ("cron", u"建五条定时（今日学习、课堂答疑、晚间日检、周月检、睡前阅读可选）",
     u"四条主定时 E/A/B/C 回读登记后就完成，睡前阅读可跳过"),
    ("acceptance", u"给孩子用的机器做十项真机验收（照单逐项做并贴证据）",
     u"十项全过（云实例专属项可写 N/A）产生 PASS 结论"),
    ("backup", u"建一份异盘加密备份并完成一次恢复演练（照备份协议）",
     u"异盘加密备份已完成该包的恢复演练（状态页显示已完成恢复演练）"),
]


def compute_next(state):
    """state: {wizard_done, tables_bound, cron_done, acceptance_pass, has_backup}。
    返回 (序号从1起, 键, 标题, 动作, 完成信号)；全部完成返回 (None, None, 完成语, "", "")。"""
    keys = ["wizard", "tables", "cron", "acceptance", "backup"]
    skeys = ["wizard_done", "tables_bound", "cron_done", "acceptance_pass", "has_backup"]
    for i, (k, title, sig) in enumerate(STEPS):
        if not state.get(skeys[i]):
            return (i + 1, keys[i], title, sig, u"第 %d 步（共 %d 步）" % (i + 1, len(STEPS)))
    return (None, None, u"五步已全部完成：照常使用即可", u"", u"全部完成（共 5 步）")


def state_from_machine():
    """从台账里的文件推五步状态，缺文件即未完成，不报错。"""
    card = load_json(CARD_NAME) or {}
    feishu = card.get("feishu") or {}
    tables = feishu.get("tables") or {}
    r = card.get("cron") or {}
    real = load_json(REAL_NAME) or {}
    items = real.get("items") or {}
    n_ok = sum(1 for x in items.values() if isinstance(x, dict)
               and x.get("status") in ("pass", "na", "N/A"))
    return {
        "wizard_done": bool(load_json(ANSWER_NAME)),
        "tables_bound": bool(feishu.get("base_id")) and all(tables.get(k) for k in
                                                          (u"学习记录", u"错题", u"周月检", u"校考", u"教材")),
        "cron_done": all(r.get(k) for k in ("E", "A", "B", "C")),
        "acceptance_pass": bool(items) and n_ok >= len(items),
        "has_backup": backup_complete(),
    }


def render_next(state=None):
    st = state if state is not None else state_from_machine()
    no, key, title, sig, head = compute_next(st)
    L = [head]
    if no is None:
        L.append(u"下一步做什么：暂无，照常使用。")
        return "\n".join(L)
    L.append(u"这一步只做这一件事：" + title)
    L.append(u"做到什么程度算完：" + sig)
    L.append(u"做完后再开一次单步引导（口令：--next），会直接跳到这里之后的下一件事。")
    return "\n".join(L)


# ---------- 一页式家长报告 ----------
def build_report(data):
    handoff = load_json(HANDOFF_NAME)
    real = load_json(REAL_NAME)
    status = handoff.get("status", "")
    now = datetime.datetime.now().strftime("%Y-%m-%d")
    state_line = {
        "ready": u"系统运行正常，新规则已在跑。",
        "blocked": u"有几处还没到位，需要照下面处理后才算升级完成。",
        "pending_readback": u"文件已更新，还有两处需要回读确认，确认后才放心。",
        "": u"还没跑升级核对，先跑一次确认状态。",
    }.get(status, status)

    L = [u"# 大脸猫·一页式家长报告", u"", u"日期：%s" % now, u""]
    L.append(u"孩子：%s（%s）" % (data.get("child_nickname"), data.get("grade")))
    L.append(u"")
    L.append(u"## 系统状态")
    L.append(state_line)
    focus = six_focus()
    if focus:
        L.append(u"")
        L.append(u"下周训练重点：%s" % u"；".join(
            (f.get(u"下周训练重点") or u"").strip() for f in focus[:3] if f.get(u"下周训练重点")))
    L.append(u"")
    L.append(u"## 需要您做的（最多三条）")
    todos = collect_todos(handoff, data)
    if todos:
        for i, t in enumerate(todos, 1):
            L.append(u"%d. %s" % (i, t))
    else:
        L.append(u"暂无，照常使用即可。")
    L.append(u"")
    items = real.get("items", {})
    if items:
        n_pass = sum(1 for x in items.values() if x.get("status") == "pass")
        L.append(u"真机验收进度：%d／%d 项（详细见状态页）。" % (n_pass, len(items)))
        L.append(u"")
    L.append(u"> 本页只讲您要做的事；技术细节和路径在状态页，需要时再看。")
    return "\n".join(L)


# ---------- 回归集 ----------
def run_selftest():
    print(u"=== 家长向导 回归集（%s）===" % VERSION)
    d = default_answer()
    ok1 = (d["grade"] == u"初一" and len(d["cron_times"]) == 5)
    print(u"案例1 默认答案结构：%s（五条定时齐）" % (u"过" if ok1 else u"不合格"))

    todos = cron_todo(d)
    d_skip = dict(d); d_skip["d_skip"] = True
    todos_skip = cron_todo(d_skip)
    ok2 = (len(todos) == 5 and len(todos_skip) == 4)
    print(u"案例2 定时清单含 D/不建 D：%s（5 条与 4 条）" % (u"过" if ok2 else u"不合格"))

    h_ready = {"status": "ready", "checks": {}}
    h_pend = {"status": "pending_readback",
              "checks": {"cron_queries": {"status": "pending"},
                         "table_fields": {"status": "pending"}}}
    ok3 = (collect_todos(h_ready, d, True) == [] and len(collect_todos(h_pend, d, True)) == 2)
    print(u"案例3 家长待办翻译：%s（就绪无待办、待回读给两条）" % (u"过" if ok3 else u"不合格"))

    status_md = build_status(d)
    report_md = build_report(d)
    ok4 = (u"状态页" in status_md and u"一页式家长报告" in report_md
           and u"C:\\" not in report_md and u"/" not in report_md.split(u"需要您做的")[1][:60])
    print(u"案例4 状态页与报告生成且报告不甩路径：%s" % (u"过" if ok4 else u"不合格"))
    # 案例5 单步引导（R3）：只推进一步，已完成的不再提；全完成给完成语
    s0 = {}
    n0, k0, t0, _, h0 = compute_next(s0)
    s1 = {"wizard_done": True}
    n1, k1, _, _, _ = compute_next(s1)
    s_all = dict((k, True) for k in ("wizard_done", "tables_bound", "cron_done",
                                     "acceptance_pass", "has_backup"))
    n_all, k_all, t_all, _, _ = compute_next(s_all)
    txt1 = render_next(s1)
    ok5 = (n0 == 1 and k0 == "wizard" and n1 == 2 and k1 == "tables"
           and n_all is None and u"完成" in t_all and u"这一步只做这一件事" in txt1
           and u"五张飞书表" in txt1 and u"五条定时" not in txt1)
    print(u"案例5 单步引导一次只推进一步：%s" % (u"过" if ok5 else u"不合格"))

    # 案例6/7：备份真实性分级展示（同盘只标防误删；异盘加密+演练才完整）
    import tempfile, shutil
    global LEDGER
    old_ledger = LEDGER
    tmpd = tempfile.mkdtemp(prefix="edu_wiz_bk_")
    try:
        os.makedirs(os.path.join(tmpd, u"_备份"))
        LEDGER = tmpd

        def put_manifest(m, drill=False):
            wr(os.path.join(tmpd, u"_备份", MANIFEST_GLOB), json.dumps(m, ensure_ascii=False))
            dp = os.path.join(tmpd, u"_恢复演练.md")
            if drill:
                wr(dp, u"2026-12-22｜恢复演练｜来源=%s｜清单=有｜比对 1 件｜一致 1｜不一致 0｜结论=可恢复\n"
                   % m.get("archive_name"))
            elif os.path.exists(dp):
                os.remove(dp)

        put_manifest({"created_at": "2026-12-22 10:00:00", "file_count": 3,
                      "media": "internal", "same_disk": True, "encrypted": False,
                      "encrypted_media": False, "disaster_ready": False,
                      "archive_name": u"同盘.zip", "files": []})
        md6 = build_status(d)
        ok6 = (u"防误删备份" in md6 and u"灾难恢复" not in md6 and backup_complete() is False)
        print(u"案例6 同盘备份状态页只标防误删：%s" % (u"过" if ok6 else u"不合格"))

        put_manifest({"created_at": "2026-12-22 10:00:00", "file_count": 3,
                      "media": "removable", "same_disk": False, "encrypted": True,
                      "encrypted_media": False, "disaster_ready": True,
                      "archive_name": u"异盘加密.zip", "files": []}, drill=True)
        md7 = build_status(d)
        ok7 = (u"加密异盘备份" in md7 and u"已完成恢复演练" in md7 and backup_complete() is True)
        print(u"案例7 异盘加密且演练完成状态页闭环：%s" % (u"过" if ok7 else u"不合格"))

        wr(os.path.join(tmpd, SIX_JSON), json.dumps({
            "schema": "edu-six-dim-long-stats/v1", "focus": [{
                "科目": u"数学", "时间窗": u"累计", "薄弱维度": u"应用能力",
                "薄弱维度得分率": u"60.0%", "薄弱维度失分贡献率": u"44.4%",
                "最大失分维度": u"应用能力", "最大失分贡献率": u"44.4%", "置信度": u"中",
                "下周训练重点": u"数学先补「应用能力」（得分率 60.0%，失分贡献率 44.4%）：每天 1 组同类题"}],
            "rows": []}, ensure_ascii=False))
        md8 = build_status(d)
        rp8 = build_report(d)
        ok8 = (u"六维长期统计与训练重点" in md8 and u"应用能力" in md8 and u"44.4%" in md8
               and u"下周训练重点" in rp8 and u"应用能力" in rp8)
        print(u"案例8 六维统计接入家长看板与一页式报告：%s" % (u"过" if ok8 else u"不合格"))
    finally:
        LEDGER = old_ledger
        shutil.rmtree(tmpd, ignore_errors=True)
    return 0 if (ok1 and ok2 and ok3 and ok4 and ok5 and ok6 and ok7 and ok8) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 家长向导 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--next" in sys.argv:
        print(render_next())
        return 0
    if not LEDGER:
        print(u"需要 --ledger 指向学情台账目录（路径由安装流程给出）。")
        return 4

    do_all = "--all" in sys.argv
    data, note = run_wizard()
    print(note)

    if do_all or "--status" in sys.argv or "--report" in sys.argv:
        if do_all or "--status" in sys.argv:
            sp = os.path.join(LEDGER, STATUS_NAME)
            wr(sp, build_status(data))
            print(u"状态页：%s" % sp)
        if do_all or "--report" in sys.argv:
            rp = os.path.join(LEDGER, REPORT_NAME)
            wr(rp, build_report(data))
            print(u"一页式家长报告：%s" % rp)
            _parent = os.path.join(HERE, u"家长报告.py")
            if os.path.isfile(_parent):
                try:
                    _prc = subprocess.run([sys.executable, _parent, "--ledger", LEDGER, "--from-six", "--quiet"],
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
                    if _prc.returncode == 0:
                        print(u"家长报告同步包：%s" % os.path.join(LEDGER, u"家长报告-同步.txt"))
                except Exception as _e:
                    print(u"[家长报告] 自动刷新失败：%s" % _e)
    else:
        # 默认只跑向导时，顺带把建定时清单打印出来
        print(u"\n接下来建五条定时（照念，脚本不替你建）：")
        for t in cron_todo(data):
            print(u"- " + t)
    print(u"")
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正（同一坑再现 2 次就改规则）：")
    return 0


if __name__ == "__main__":
    sys.exit(main())
