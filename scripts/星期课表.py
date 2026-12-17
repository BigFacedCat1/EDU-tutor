# -*- coding: utf-8 -*-
"""edu-tutor 星期课表（R2.9.20 按星期课表规则配套）
VERSION: R1

它解决什么：
  课堂答疑曾按「印象里的课表顺序」瞎列科目——今天星期四却念了别的星期的课。
  本脚本只认《学情台账/星期课表.md》里「当天那一列」，先取系统日期与星期，
  再按节次逐科给出；当天列缺或空一律不猜，返回退出码 2 并提示问学生＋挂转交单给窗口 6。
  课表属主是窗口 6（建档、改表、换周课表、读家长照片落表）；窗口 2、3 只读。

用法：
  python scripts\\星期课表.py --init --ledger "<台账>"           # 建空表（模板）
  python scripts\\星期课表.py --ledger "<台账>" [--date 2026-12-17] [--json]
  python scripts\\星期课表.py --ledger "<台账>" --check          # 只查表在不在、格式对不对
  python scripts\\星期课表.py --rules
  python scripts\\星期课表.py --selftest
退出码：0 有当天列且非空｜2 缺表/缺当天列/当天列空（不猜）｜3 参数错
"""
import io, os, sys, re, json, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TPL = os.path.join(ROOT, "assets", u"台账模板", u"星期课表.md")
FILE_NAME = u"星期课表.md"
DAYS = (u"周一", u"周二", u"周三", u"周四", u"周五", u"周六", u"周日")
HEAD = u"| 星期 | 节次 | 科目 | 单双周 | 备注 | 更新日期 | 来源 |"
SEP = u"|---|---|---|---|---|---|---|"

RULES = [
    ("W01", "课表唯一载体：学情台账/星期课表.md；属主窗口 6，窗口 2、3 只读不写"),
    ("W02", "窗口 2 每次课堂答疑开场必须先用日期工具取系统当前日期与星期，不许凭印象；再按当天那一列逐节次问"),
    ("W03", "当天列有的逐节问，没课不问；不加科、不跳科、不换序；回执写成「12月17日 星期四｜第1节 历史…」带日期星期"),
    ("W04", "缺当天列或当天列为空：不猜、不编、不拿别的星期顶替——问学生并把缺项挂《_跨窗转交单》给窗口 6 补"),
    ("W05", "单双周列写「单周/双周」的按 ISO 周奇偶过滤；写「每周」或空的不过滤"),
    ("W06", "家长课表照片优先：由窗口 6 读图落表并在 _共享层变更日志.md 写「课表更新｜日期｜来源=家长照片」；以家长提供为准不推算"),
    ("W07", "每周日或周一第一条消息问「这周课表跟上周一样吗？」；临时调课靠家长说，家长说了才改"),
    ("W08", "诚实边界：脚本只对表取列；表没录或录错，脚本给不出对的结果——表真不真靠窗口 6 落表与家长确认"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default


def rd(p):
    with io.open(p, "r", encoding="utf-8-sig") as f:
        return f.read()


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def parse_rows(text):
    rows, probs = [], []
    for ln in (text or u"").splitlines():
        s = ln.strip()
        if not s.startswith(u"|"):
            continue
        cells = [c.strip() for c in s.strip(u"|").split(u"|")]
        if not cells or cells[0] in (u"星期", u"") or set(cells[0]) <= set(u"-: "):
            continue
        if len(cells) < 6:
            probs.append(u"列数不足 6：%s" % s[:40])
            continue
        day = cells[0]
        if day not in DAYS:
            probs.append(u"星期写法不认：%s（只认 周一…周日）" % day[:8])
            continue
        subj = cells[2].strip()
        if (not subj) or u"填写" in subj or set(subj) <= set(u"—-/ "):
            continue  # 模板占位／空科：不算有课，防把空表当排好的课表
        rows.append({"day": day, "period": cells[1], "subject": subj,
                     "parity": cells[3], "note": cells[4], "updated": cells[5],
                     "source": cells[6] if len(cells) > 6 else u""})
    return rows, probs


def _pk(p):
    m = re.search(r"\d+", p or u"")
    return int(m.group()) if m else 0


def day_plan(rows, d):
    """d=date。返回 (星期名, 当天[{period,subject,...}])，已按节次排序并做单双周过滤。"""
    wd = DAYS[d.weekday()]
    week_no = d.isocalendar()[1]
    parity = u"单周" if week_no % 2 == 1 else u"双周"
    out = []
    for r in rows:
        if r["day"] != wd:
            continue
        p = r["parity"]
        if p in (u"单周", u"双周") and p != parity:
            continue
        out.append(r)
    out.sort(key=lambda r: _pk(r["period"]))
    return wd, out


def cmd_plan(ledger, d):
    p = os.path.join(ledger, FILE_NAME)
    if not os.path.exists(p):
        return None, u"缺《%s》——不猜课表；请窗口 6 建档落表（或问家长要课表照片）" % FILE_NAME
    rows, probs = parse_rows(rd(p))
    wd, items = day_plan(rows, d)
    if not items:
        return None, u"%s 没有课（表里缺「%s」列或该列为空）——不猜，问学生并把缺项挂转交单给窗口 6 补" % (
            d.strftime("%Y-%m-%d"), wd)
    return {"date": d.strftime("%Y-%m-%d"), "weekday": wd, "iso_week": d.isocalendar()[1],
            "items": [{"period": r["period"], "subject": r["subject"],
                       "note": r["note"], "source": r["source"]} for r in items],
            "problems": probs}, u""


def run(ledger, date_s=None):
    if date_s:
        try:
            d = datetime.datetime.strptime(date_s[:10], "%Y-%m-%d").date()
        except Exception:
            print(u"--date 格式应为 YYYY-MM-DD")
            return 3
    else:
        d = datetime.date.today()
    res, err = cmd_plan(ledger, d)
    if err:
        print(u"[不猜] " + err)
        return 2
    if "--json" in sys.argv:
        print(json.dumps(res, ensure_ascii=False, sort_keys=True))
        return 0
    print(u"%d月%d日 %s（第%d周）｜按当天课表逐节问：" % (d.month, d.day, res["weekday"], res["iso_week"]))
    for i, it in enumerate(res["items"], 1):
        extra = (u"（%s）" % it["note"]) if it["note"] else u""
        print(u"  %d. 第%s节 %s%s" % (i, it["period"], it["subject"], extra))
    for p in res["problems"]:
        print(u"  ！表格式问题：" + p)
    return 0


def run_selftest():
    print(u"=== 星期课表 回归集（%s）===" % VERSION)
    import tempfile, shutil
    d = tempfile.mkdtemp(prefix="edu_wk_")
    bad = 0
    try:
        # 表里只写周四 8 节 + 一行周五
        lines = [u"# 星期课表", u"", HEAD, SEP]
        subs = [u"历史", u"语文", u"数学", u"英语", u"物理", u"道法", u"生物", u"地理"]
        for i, s in enumerate(subs, 1):
            lines.append(u"| 周四 | %d | %s | 每周 | | 2026-12-17 | 家长照片 |" % (i, s))
        lines.append(u"| 周五 | 1 | 语文 | 每周 | | 2026-12-17 | 家长照片 |")
        tpl = u"\n".join(lines) + u"\n"
        wr(os.path.join(d, FILE_NAME), tpl)
        # 案例1 周四日期→取周四列，顺序 1–8 科
        r1, e1 = cmd_plan(d, datetime.date(2026, 12, 17))
        ok1 = (not e1) and r1["weekday"] == u"周四" and [x["subject"] for x in r1["items"]] == subs
        print(u"案例1 2026-12-17 星期四取周四列、按节次 8 科：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1
        # 案例2 周日（表里没周日）→ 不猜，报缺
        r2, e2 = cmd_plan(d, datetime.date(2026, 12, 20))
        ok2 = r2 is None and u"不猜" in e2
        print(u"案例2 缺当天列不猜：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1
        # 案例3 另一周的周四（2026-12-24 也是周四）照取周四列，不串成别的星期
        r3, e3 = cmd_plan(d, datetime.date(2026, 12, 24))
        ok3 = (not e3) and r3["weekday"] == u"周四" and len(r3["items"]) == 8
        print(u"案例3 换周四仍取周四列：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1
        # 案例4 表不存在→不猜
        d2 = os.path.join(d, u"空台账")
        os.makedirs(d2)
        r4, e4 = cmd_plan(d2, datetime.date(2026, 12, 17))
        ok4 = r4 is None and u"不猜" in e4
        print(u"案例4 缺表不猜：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1
        # 案例5 单双周过滤：ISO 第 51 周为单周；标「双周」的行应被滤掉
        wr(os.path.join(d2, FILE_NAME), HEAD + u"\n" + SEP + u"\n"
           + u"| 周四 | 1 | 历史 | 每周 | | 2026-12-17 | 家长照片 |\n"
           + u"| 周四 | 2 | 社团 | 双周 | | 2026-12-17 | 家长照片 |\n")
        r5, _ = cmd_plan(d2, datetime.date(2026, 12, 17))
        ok5 = [x["subject"] for x in r5["items"]] == [u"历史"]
        print(u"案例5 单双周过滤：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
        # 案例6 模板可解析且首行表头正确
        tpl_ok = os.path.exists(TPL) and (HEAD in rd(TPL))
        print(u"案例6 仓库模板在且表头正确：%s" % (u"过" if tpl_ok else u"不合格")); bad += 0 if tpl_ok else 1
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print(u"-" * 40)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 星期课表 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", u"")
    if not ledger or ledger is True:
        print(u"缺 --ledger <台账目录>")
        return 3
    p = os.path.join(ledger, FILE_NAME)
    if "--init" in sys.argv:
        if os.path.exists(p):
            print(u"已存在，不覆盖：%s" % p)
            return 0
        wr(p, rd(TPL) if os.path.exists(TPL) else (u"# 星期课表\n\n" + HEAD + u"\n" + SEP + u"\n"))
        print(u"已建空课表：%s（由窗口 6 按家长课表照片/口述填列）" % p)
        return 0
    if "--check" in sys.argv:
        if not os.path.exists(p):
            print(u"[不猜] 缺《%s》" % FILE_NAME)
            return 2
        rows, probs = parse_rows(rd(p))
        print(u"课表在：%d 行，覆盖星期：%s%s" % (
            len(rows), u"、".join(sorted(set(r["day"] for r in rows), key=DAYS.index)) or u"无",
            (u"；格式问题 %d 处" % len(probs)) if probs else u""))
        return 0 if rows else 2
    return run(os.path.abspath(ledger), arg("--date", u"") if arg("--date", u"") is not True else u"")


if __name__ == "__main__":
    sys.exit(main())