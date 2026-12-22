# -*- coding: utf-8 -*-
"""edu-tutor 跨窗待办扫描（R2：接入确定性复测队列）
VERSION: R2（R2.9.31，2026-12-22）
用途：窗口开工前跑一条命令，得到“本窗有几件待办、分别是什么”。
      窗口 3 / --all 还会直接调用 复测队列.py，给出今晚 A/B/C 队列、名额、
      C 类 20% 上限与积压模式；不靠模型临场判断今天接多少、复测多少。
      只读不写，不改任何台账。
用法：
  python scripts\\待办扫描.py --ledger "D:\\孩子学习\\学情台账" --win 3
  python scripts\\待办扫描.py --ledger "..." --all
  python scripts\\待办扫描.py --ledger "..." --queue
  python scripts\\待办扫描.py --rules
  python scripts\\待办扫描.py --selftest
不查什么：飞书表内的行（脚本读不到飞书表）；定时任务是否真触发。
"""
import io, os, sys, datetime, csv, json, tempfile, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R2"

RULES = [
    ("W01", "只读不写台账；复测调度只计算并打印，不改错题 CSV、不新增列"),
    ("W02", "窗口 3 或 --all / --queue 必须调用 复测队列.py 计算 A/B/C 分流、C 类 20% 上限、每日名额 2/3/4 封顶 4 条、积压模式，不靠临场估计"),
    ("W03", "到期日期优先读 17 列错题库-S.csv 的「复测日期」，旧表兼容「复查日期」"),
    ("W04", "输出固定：到期/积压/积压模式/今日名额、今晚只做这 N 条、C 类观察池、尾行；超过名额的不排入今晚"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
try:
    import 复测队列 as _queue_mod
except Exception:
    _queue_mod = None


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default

LEDGER = arg("--ledger", "")
WIN = arg("--win", "3")
ALL = "--all" in sys.argv
SHOW_QUEUE = "--queue" in sys.argv
TODAY = datetime.date.today()
TODAY_S = TODAY.strftime("%Y-%m-%d")

def rd(p):
    if not os.path.exists(p):
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""

def rows(txt):
    return [x for x in txt.split("\n") if x.strip()]

def d(s):
    s = (s or "").strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(s[:len(TODAY_S)] if len(s) >= 10 else s, "%Y-%m-%d").date()
        except Exception:
            pass
    return None

def days_since(s):
    x = d(s)
    return None if x is None else (TODAY - x).days

# ---------- 数据格 → 物理位置（与 assets/跨窗接口清单.md 一致） ----------
LOG   = os.path.join(LEDGER, "_共享层变更日志.md")
CROSS = os.path.join(LEDGER, "_跨窗转交单.md")
S2    = os.path.join(LEDGER, "S卷-学期", "错题库-S.csv")
D2    = os.path.join(LEDGER, "D卷-假期", "错题库-D.csv")
TXT   = os.path.join(LEDGER, "教材", "教材页码对照表.md")

tasks = {k: [] for k in ("1", "2", "3", "4", "5", "6")}

def add(w, kind, text, age=None):
    tasks[w].append((kind, text, age))

# ---------- 1) 跨窗转交单 ----------
t = rows(rd(CROSS))
done = set()
for ln in t:
    if "已办" in ln or "作废" in ln:
        for tok in ln.replace("｜", " ").replace("|", " ").split():
            if tok.startswith("T-"):
                done.add(tok)
for ln in t:
    if "待办" not in ln and "待处理" not in ln:
        continue
    p = [x.strip() for x in ln.replace("|", "｜").split("｜") if x.strip()]
    if not p:
        continue
    tok = next((x for x in p if x.startswith("T-")), None)
    if tok and tok in done:
        continue
    age = None
    for x in p:
        dx = d(x)
        if dx:
            age = (TODAY - dx).days
            break
    add("1", "转交单", ln[:140], age)

# ---------- 2) 共享层日志里的「待补推」 ----------
for ln in rows(rd(LOG)):
    p = [x.strip() for x in ln.replace("|", "｜").split("｜") if x.strip()]
    if len(p) < 4:
        continue
    no = p[1] if len(p) > 1 else ""
    if not no.startswith("HL-"):
        continue
    if "待补推" in ln or ("飞书" in ln and "待" in ln and "已补" not in ln):
        age = days_since(p[2]) if len(p) > 2 else None
        add("3", "待推", "%s 飞书补推（%s）" % (no,
            p[3] if len(p) > 3 else "推飞书失败待补"), age)

# ---------- 3) 复查到期（S2 表；优先复测日期，兼容旧表复查日期） ----------
if os.path.exists(S2):
    try:
        with io.open(S2, "r", encoding="utf-8-sig") as f:
            rd2 = list(csv.DictReader(f))
        for r in rd2:
            key = None
            for k in ("复测日期", "复查日期", "复查"):
                if k in r:
                    key = k
                    break
            if not key:
                continue
            v = (r.get(key) or "").strip()
            if not d(v):
                continue
            if d(v) <= TODAY:
                add("3", "到期", "%s %s %s（%s 到期）" % (
                    r.get("科目", ""), r.get("维度", ""), r.get("具体出处", ""), v),
                    (TODAY - d(v)).days)
    except Exception as e:
        add("3", "提示", "错题库-S.csv 读取失败：%s" % e)

# ---------- 4) 教材页码对照表是否为空 ----------
tv = rows(rd(TXT))
if os.path.exists(TXT) and len(tv) <= 3:
    add("3", "待填", "教材页码对照表几乎没有内容（后续查页码会转交）", None)


def build_daily_queue(ledger, today):
    """调用 复测队列.py 计算确定性每日队列；返回 (q, err)。"""
    if _queue_mod is None:
        return None, "复测队列.py 读不到，无法给出确定性名额"
    p = os.path.join(ledger or "", "S卷-学期", "错题库-S.csv")
    if not ledger or not os.path.isfile(p):
        return None, "没有错题库-S.csv，今日队列按 0 条处理"
    try:
        raw = _queue_mod.load_csv(p)
        return _queue_mod.run_queue(raw, today), ""
    except Exception as e:
        return None, "复测队列计算失败：%s" % e


def render_daily_queue(q, err=""):
    if not q:
        return [u"今日复测调度：%s" % err]
    L = []
    L.append(u"到期未复测 %d｜积压 %d｜积压模式：%s｜每日名额 %d 条（封顶 4 条）" % (
        q.get("overdue", 0), q.get("backlog", 0),
        u"是" if q.get("backlog_mode") else u"否", q.get("quota", 0)))
    cc = q.get("class_counts") or {}
    L.append(u"分流计数：A=%d B=%d C=%d；C 类今日名额 %d 条（占新增 20%%）" % (
        cc.get("A", 0), cc.get("B", 0), cc.get("C", 0), q.get("c_cap", 0)))
    queue = q.get("queue") or []
    L.append(u"今晚只做这 %d 条：" % len(queue))
    if not queue:
        L.append(u"  （今日无到期/积压，按正常新课走）")
    for it in queue:
        L.append(u"  %s. %s ｜ %s ｜ %s ｜ %s" % (
            it.get("slot", "?"), it.get("id") or it.get("group") or "-",
            it.get("subject") or "-", it.get("type") or "-", it.get("reason") or "-"))
    cpool = q.get("c_pool") or []
    L.append(u"C 类观察池（周检抽检，不占每日名额）：%s" % (
        u"、".join([str(x.get("id") or x) for x in cpool]) if cpool else u"无"))
    L.append(u"尾行：%s" % (q.get("tail") or ""))
    L.append(u"执行边界：超过名额的不排入今晚；脚本输出为准，不许临场加题。")
    return L


def run_selftest():
    print(u"=== 待办扫描 自测（%s）===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_todo_")
    bad = 0
    total = 5
    try:
        os.makedirs(os.path.join(tmp, u"S卷-学期"))
        p = os.path.join(tmp, u"S卷-学期", u"错题库-S.csv")
        head = [u"记录编号", u"科目", u"维度", u"来源", u"具体出处", u"教材定位", u"页码",
                u"教材锚点", u"错因类别", u"错因摘要", u"掌握状态", u"关联深度追踪",
                u"数据状态(Q档)", u"数据可信度(考试性质)", u"录入时间", u"复测日期", u"最后动作日期"]
        today = datetime.date(2026, 12, 22)
        rowsx = []
        for i in range(1, 4):
            rowsx.append([u"XK-1222-%02d" % i, u"数学", u"计算能力", u"作业", u"第%d题" % i,
                          u"七上｜人教｜2024.7第1版｜偏移+%d" % i, u"12", u"七上｜人教｜2024.7第1版",
                          u"计算错误", u"符号错", u"短期通过", u"", u"A", u"作业",
                          u"2026-12-20", u"2026-12-22", u"2026-12-20"])
        rowsx.append([u"XK-1222-04", u"英语", u"阅读", u"作业", u"第4题",
                      u"七上｜人教｜2024.7第1版｜偏移+4", u"20", u"七上｜人教｜2024.7第1版",
                      u"理解偏差", u"细节漏看", u"", u"", u"A", u"作业",
                      u"2026-12-20", u"2026-12-30", u"2026-12-20"])
        with io.open(p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rowsx)
        raw_before = rd(p)
        q, err = build_daily_queue(tmp, today)
        ok1 = q is not None and not err and q.get("overdue", 0) >= 3
        print(u"案例1 待办扫描能调用复测队列并统计到期：%s" % (u"过" if ok1 else u"不合格"))

        ok2 = bool(q) and 0 < q.get("quota", 0) <= 4
        print(u"案例2 每日名额由脚本算出且封顶 4 条：%s" % (u"过" if ok2 else u"不合格"))

        ok3 = bool(q) and isinstance(q.get("class_counts"), dict) and "tail" in q
        print(u"案例3 输出含 A/B/C 计数与固定尾行：%s" % (u"过" if ok3 else u"不合格"))

        txt = u"\n".join(render_daily_queue(q, err))
        ok4 = (u"今晚只做这" in txt and u"尾行：" in txt and u"C 类观察池" in txt
               and (u"积压模式" in txt))
        print(u"案例4 人读输出含名额/队列/观察池/尾行：%s" % (u"过" if ok4 else u"不合格"))

        ok5 = (rd(p) == raw_before and len(head) == 17)
        print(u"案例5 只读不写且仍为 17 列：%s" % (u"过" if ok5 else u"不合格"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5))
    print(u"-" * 44)
    print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 待办扫描 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if not LEDGER or not os.path.isdir(LEDGER):
        print(u"未找到台账目录：%s" % (LEDGER or u"(未传 --ledger)"))
        print(u"用法：python scripts\\待办扫描.py --ledger \"D:\\孩子学习\\学情台账\" --win 3")
        return 0

    print(u"=== edu-tutor 待办扫描  %s  [%s] ===" % (TODAY_S, VERSION))
    print(u"台账：%s" % LEDGER)
    print(u"")

    def show(w, name):
        lst = tasks[w]
        tag = u"窗口 %s · %s" % (w, name)
        if not lst:
            print(u"%s：待办 0 件" % tag)
            return
        over = [x for x in lst if x[2] is not None and x[2] > 0]
        print(u"%s：待办 %d 件%s" % (tag, len(lst), (u"（其中过期 %d 件）" % len(over)) if over else u""))
        for kind, text, age in lst:
            flag = u" ⚠超%d天" % age if (age is not None and age > 0) else u""
            print(u"   [%s] %s%s" % (kind, text, flag))
        print(u"")

    NAMES = {"1": u"今日学习", "2": u"课堂答疑", "3": u"晚间日检", "4": u"周月检", "5": u"校考分析", "6": u"系统规则"}
    if ALL:
        for w in ("1", "2", "3", "4", "5", "6"):
            show(w, NAMES[w])
        print(u"合计 %d 件。开工第一句照实报，不许只说「已开启」。" % sum(len(v) for v in tasks.values()))
    else:
        w = str(WIN)
        show(w, NAMES.get(w, u"?"))
        print(u"照实报：有就第一句说「有 N 件待办」，逐件问「现在办，还是作废」。")

    if ALL or SHOW_QUEUE or str(WIN) == "3":
        q, err = build_daily_queue(LEDGER, TODAY)
        print(u"")
        print(u"--- 今日复测调度（确定性，不靠临场估计）---")
        for ln in render_daily_queue(q, err):
            print(ln)
    print(u"")
    print(u"注：飞书表内的行、定时是否真触发，脚本查不到，需在窗口里看。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
