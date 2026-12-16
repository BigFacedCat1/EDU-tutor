# -*- coding: utf-8 -*-
"""edu-tutor 跨窗待办扫描
VERSION: R1（2026-12-12）
用途：窗口开工前跑一条命令，直接得到"本窗有几件待办、分别是什么"，不用凭记忆翻表。
      它只读不写，不改任何台账。
用法：
  python scripts\\待办扫描.py --ledger "D:\\孩子学习\\学情台账" --win 3
  python scripts\\待办扫描.py --ledger "..." --all      # 六窗全看
不查什么：飞书表内的行（脚本读不到飞书表）；定时任务是否真触发。
"""
import io, os, sys, datetime, csv

def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default

LEDGER = arg("--ledger", "")
WIN = arg("--win", "3")
ALL = "--all" in sys.argv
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
    if u"已结" in ln or ln.startswith(u"| —"):
        continue
for ln in t:
    if not ln.startswith(u"|"):
        continue
    f = [x.strip() for x in ln.strip("|").split("|")]
    if len(f) < 8 or not f[0].startswith("#"):
        continue
    no, when, frm, to, item, _say, state, due = f[0], f[1], f[2], f[3], f[4], f[5], f[6], f[7]
    if u"待认领" not in state and u"已认领" not in state:
        continue
    n = (to.replace(u"窗口", u"").strip() or "?")
    age = days_since(when)
    add(n, u"转交", u"%s %s（来自%s，%s）" % (no, item, frm, state), age)

# ---------- 2) 共享层日志里的状态位 ----------
tl = rows(rd(LOG))
落表配对, 补填配对, 复测配对 = set(), set(), set()
for ln in tl:
    if ln.startswith(u"进度落表"):
        for x in ln.split(u"｜"):
            if x.startswith(u"对应线索="):
                落表配对.add(x.split(u"=", 1)[1])
    elif ln.startswith(u"补填完成"):
        p = ln.split(u"｜")
        if len(p) > 1:
            补填配对.add(p[1])
    elif ln.startswith(u"复测已排"):
        p = ln.split(u"｜")
        if len(p) > 1:
            复测配对.add(p[1])

for ln in tl:
    p = ln.split(u"｜")
    # B 类：进度线索待落表
    if ln.startswith(u"进度线索") and u"状态=待落表" in ln:
        no = p[1] if len(p) > 1 else u"?"
        if no not in 落表配对:
            age = days_since(p[2]) if len(p) > 2 else None
            add("3", u"落表", u"%s %s %s" % (no,
                p[4] if len(p) > 4 else u"", p[7] if len(p) > 7 else u""), age)
    # B 类：S2 待补填
    elif (ln.startswith(u"S2 新增") or u"补填=待窗3" in ln) and u"补填=待窗3" in ln:
        no = p[1] if len(p) > 1 else u"?"
        if no not in 补填配对:
            age = days_since(p[2]) if len(p) > 2 else None
            add("3", u"补填", u"%s %s" % (no, p[4] if len(p) > 4 else u""), age)
    # C 类：S3 待排复测
    elif ln.startswith(u"S3 入库") and u"复测排期=待窗3" in ln:
        no = p[1] if len(p) > 1 else u"?"
        if no not in 复测配对:
            age = days_since(p[2]) if len(p) > 2 else None
            add("3", u"复测", u"%s %s" % (no, p[5] if len(p) > 5 else u""), age)
    # C 类：教材变更 → 窗口 3 换册次
    elif ln.startswith(u"教材变更"):
        add("3", u"换册", u"｜".join(p[1:5]), days_since(p[1]) if len(p) > 1 else None)
    # C 类：规则变更 → 只报给窗口 1（汇总口），避免六窗各刷一遍同样的提示
    elif ln.startswith(u"规则变更"):
        add("1", u"口径", u"规则变更 %s（%s）：请各窗发一句口令（或贴切换头）" % (p[2] if len(p) > 2 else u"?", p[1] if len(p) > 1 else u""),
            days_since(p[1]) if len(p) > 1 else None)
    # D 类：登记即推飞书失败 → 待补推，归窗口 3（数据收口窗）日检时补上，不允许一直挂着
    elif ln.startswith(u"待推飞书"):
        no = p[1] if len(p) > 1 else u"?"
        age = days_since(p[2]) if len(p) > 2 else None
        add("3", u"待推", u"%s 飞书补推（%s）" % (no,
            p[3] if len(p) > 3 else u"推飞书失败待补"), age)

# ---------- 3) 复查到期（S2 表） ----------
if os.path.exists(S2):
    try:
        with io.open(S2, "r", encoding="utf-8-sig") as f:
            rd2 = list(csv.DictReader(f))
        for r in rd2:
            key = None
            for k in ("复查日期", "复查"):
                if k in r:
                    key = k
                    break
            if not key:
                continue
            v = (r.get(key) or "").strip()
            if not d(v):
                continue
            if d(v) <= TODAY:
                add("3", u"复查", u"%s %s %s（%s 到期）" % (
                    r.get("科目", ""), r.get("维度", ""), r.get("具体出处", ""), v),
                    (TODAY - d(v)).days)
    except Exception as e:
        add("3", u"提示", u"错题库-S.csv 读取失败：%s" % e)

# ---------- 输出 ----------
if not LEDGER or not os.path.isdir(LEDGER):
    print(u"未找到台账目录：%s" % (LEDGER or u"(未传 --ledger)"))
    print(u"用法：python scripts\\待办扫描.py --ledger \"D:\\孩子学习\\学情台账\" --win 3")
    sys.exit(0)

print(u"=== edu-tutor 待办扫描  %s ===" % TODAY_S)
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
print(u"注：飞书表内的行、定时是否真触发，脚本查不到，需在窗口里看。")
