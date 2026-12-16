# -*- coding: utf-8 -*-
"""edu-tutor 定时体检（判五条定时是新的还是老的）
VERSION: R2（R2.6.36，2026-12-15）

它解决什么：
  升级只换磁盘文件，五条定时任务里那段 query 是建的时候烤进去的。不重建就永远是老文本，
  新加的动作（扫待办、挂转单、补填／复测排期标记）永远不会触发；可它时间点又是对的，
  所以看列表会误以为「已经是对的、不用动」。这个脚本把「旧」判出来，不靠眼睛。
  R2.6.36 起推送时间由家长按第 46 条设定，建议 cron 只作参考、家长实际时间可能不同，
  体检更不能拿 cron 对不对当判据，只认特征句。

能力边界（必须说清）：
  本脚本**改不了**定时任务。定时绑在豆包客户端的调度上，只有窗口 6 用定时工具能改。
  它只做三件事：读特征句清单 → 读本机戳 → 判每条新／旧 → 出「要重建哪几条」的单子。

用法：
  python scripts\\定时体检.py --ledger "<学情台账路径>"
  python scripts\\定时体检.py --ledger "<同一路径>" --json     # 给升级器读
  python scripts\\定时体检.py --rules
  python scripts\\定时体检.py --selftest                       # 回归集

退出码：0 全齐／2 有要重建的／3 本机还没戳（首次，按旧处理）／4 清单读不到
"""
import io, os, sys, json, re

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R2"

RULES = [
    ("T01", "判据只认特征句，不认时间点：五条时点全对也可能是老文本，看时间一律不算体检"),
    ("T02", "特征句清单唯一来源是 assets/定时任务特征句.md；脚本不内置句子，避免两处各说一套"),
    ("T03", "戳在包外 学情台账/_定时任务戳.md，一行一条；脚本只读不写，写戳是窗口 6 的活"),
    ("T04", "没戳＝首次，按「旧」处理并出模板，不判合格——宁可让人白跑一次，不许放过老任务"),
    ("T05", "只判不修：本脚本不改定时、不改台账、不删任何文件，退出码把结论交给升级器和窗口 6"),
    ("T06", "标题老式两段名（学习台·今晚清单 这类）直接判旧，先改名再重建"),
    ("T07", "R2.6.36 起时间家长自定义：建议 cron 不作判据，家长实际 cron 不同也不判旧，只看 must_contain"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SPEC = os.path.join(ROOT, "assets", "定时任务特征句.md")

# 条号推断顺序：先命中更专的，再命中泛的
ORDER = [("D", ["睡前阅读"]),
         ("E", ["今日学习"]),
         ("A", ["课堂答疑"]),
         ("C", ["周"]),
         ("B", ["晚间日检"])]
WNAME = {"E": u"今日学习", "A": u"课堂答疑", "B": u"晚间日检", "C": u"周 · 月检", "D": u"睡前阅读"}
# 建议念法：R2.6.36 起时间家长定，这里只是建议基线；戳模板默认填它，实际以家长设定的时间为准
SPOKEN = {"E": u"工作日 17:00（建议）", "A": u"工作日 18:30（建议）",
          "B": u"周一到周四 18:45（建议）", "C": u"周五 19:00（建议）",
          "D": u"每天 21:40（建议）"}


def arg(name, default=None):
    v = default
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            v = sys.argv[i + 1]
        elif a.startswith(name + "="):
            v = a[len(name) + 1:]
    return v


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


def spec_ver(text):
    m = re.search(u"版本\\s*=\\s*(R[\\d.]+)", text)
    return m.group(1) if m else u""


def current_skill_version():
    # 当前技能版本唯一来源是同目录 版本.py 的 SKILL_VERSION，不读特征句里手写的版本号：
    # 手写版本号发版漏更新，体检就会把好端端的任务误判成五条旧（R2.9.12 实测，首行停在 R2.6.36）。
    p = os.path.join(HERE, u"版本.py")
    m = re.search(r'(?m)^SKILL_VERSION\s*=\s*["\']([^"\']+)["\']', rd(p))
    return m.group(1) if m else u""


def parse_spec(text):
    """解析特征句清单表格 -> [(条号, 标题, cron, [must_contain...])]"""
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) != 4:
            continue
        no = cells[0]
        if no not in ("E", "A", "B", "C", "D"):
            continue
        cues = re.findall(u"`([^`]+)`", cells[3])
        if not cues:
            cues = [c.strip() for c in cells[3].split(u"、") if c.strip()]
        out.append((no, cells[1], cells[2], cues))
    return out


def guess_no(title):
    for no, keys in ORDER:
        for k in keys:
            if k in title:
                return no
    return u""


def parse_stamp(text):
    """解析戳表格 -> {条号: dict}。按表头找列，兼容旧 8 列与新 9 列（加了「念法」列）。"""
    rows = {}
    hdr = None
    for line in text.split("\n"):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if hdr is None:
            if cells and cells[0] == u"条":
                hdr = cells
            continue
        if not cells or cells[0] not in ("E", "A", "B", "C", "D"):
            continue

        def get(*keys):
            for i, h in enumerate(hdr):
                for k in keys:
                    if k in h:
                        return cells[i] if i < len(cells) else u""
            return u""

        rows[cells[0]] = {"title": get(u"标题"), "cron": get(u"cron"), "jid": get(u"job"),
                          "head": get(u"query"), "cues": get(u"特征句"), "ver": get(u"版本"),
                          "date": get(u"日期")}
    return rows


def judge(specs, stamps, cur):
    res = []
    for no, title, cron, cues in specs:
        st = stamps.get(no)
        if not st:
            res.append({"no": no, "name": WNAME.get(no, title), "state": "none",
                        "ver": "", "miss": len(cues), "cues": cues, "stamp": None,
                        "why": u"本机戳里没这条"})
            continue
        miss = 0
        cs = st.get("cues") or u""
        if u"全" not in cs:
            m = re.search(u"缺\\s*(\\d+)", cs)
            miss = int(m.group(1)) if m else len(cues)
        old_ver = (st.get("ver") or u"") and cur and (st.get("ver") != cur)
        if miss or old_ver:
            why = (u"缺 %d 句" % miss) if miss else (u"戳记版本 %s，落后于 %s" % (st.get("ver"), cur))
            res.append({"no": no, "name": WNAME.get(no, title), "state": "old",
                        "ver": st.get("ver") or u"", "miss": miss, "cues": cues,
                        "stamp": st, "why": why})
        else:
            res.append({"no": no, "name": WNAME.get(no, title), "state": "new",
                        "ver": st.get("ver") or u"", "miss": 0, "cues": cues,
                        "stamp": st, "why": u""})
    return res


def stamp_tpl(specs, cur):
    L = [u"# 定时任务戳（本机五条定时的新旧记录，由系统规则窗写）", u"",
         u"版本=%s" % cur, u"",
         u"| 条 | 任务标题 | 时点（念法） | cron 原文（只给机器看，不念） | cron_job_id | query 前 20 字 | 含特征句 | 版本 | 日期 |",
         u"|---|---|---|---|---|---|---|---|---|"]
    for no, title, cron, cues in specs:
        L.append(u"| %s | %s | %s | `%s` | （读回填） | （读回填） | 全 %d 句 | %s | YYYY-MM-DD |"
                 % (no, title, SPOKEN.get(no, u""), cron, len(cues), cur))
    L.append(u"")
    L.append(u"写这一行的时间是「你回读 query 原文、确认特征句都在」之后；没回读不许写「全」。")
    L.append(u"「时点（念法）」列默认是建议时间，家长按第 46 条设了别的时间就改写家长实际念法；cron 列也填家长实际 cron。")
    return "\n".join(L)


def run_selftest():
    spec_txt = u"""
| 条 | 任务标题 | 时点 | must_contain |
|---|---|---|---|
| E | 大脸猫 AI 家教 · 今日学习（今晚清单） | 0 17 * * 1-5 | `全窗待办`、`待办扫描.py --all` |
| B | 大脸猫 AI 家教 · 晚间日检 | 45 18 * * 1-4 | `--win 3`、`本窗待办` |
"""
    specs = parse_spec(spec_txt)
    ok1 = (len(specs) == 2 and specs[0][3] == [u"全窗待办", u"待办扫描.py --all"])
    stamp_ok = u"""
| 条 | 任务标题 | cron | cron_job_id | query 前 20 字 | 含特征句 | 版本 | 日期 |
|---|---|---|---|---|---|---|---|
| E | 大脸猫 AI 家教 · 今日学习（今晚清单） | 0 17 * * 1-5 | 11 | 【E 大脸猫 AI 家教 · 今日学习】 | 全 2 句 | R2.6.21 | 2026-12-13 |
| B | 大脸猫 AI 家教 · 晚间日检 | 45 18 * * 1-4 | 12 | 【B 大脸猫 AI 家教 · 晚间日检】 | 缺 2 句 | R2.6.21 | 2026-12-13 |
"""
    r = judge(specs, parse_stamp(stamp_ok), u"R2.6.21")
    ok2 = (r[0]["state"] == "new" and r[1]["state"] == "old" and r[1]["miss"] == 2)
    stamp_none = u""
    r2 = judge(specs, parse_stamp(stamp_none), u"R2.6.21")
    ok3 = all(x["state"] == "none" for x in r2)
    print(u"=== 定时体检 回归集（%s）===" % VERSION)
    print(u"案例1 解析特征句表：%s" % (u"过" if ok1 else u"不合格"))
    print(u"案例2 一全一缺：%s（E=%s B=%s 缺%d）" % (u"过" if ok2 else u"不合格",
                                                r[0]["state"], r[1]["state"], r[1]["miss"]))
    print(u"案例3 无戳全判旧：%s" % (u"过" if ok3 else u"不合格"))
    return 0 if (ok1 and ok2 and ok3) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 定时体检 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    ledger = arg("--ledger") or arg("--led")
    spec_txt = rd(SPEC)
    if not spec_txt:
        print(u"读不到特征句清单：%s" % SPEC)
        return 4
    cur = current_skill_version()
    specs = parse_spec(spec_txt)
    if not specs:
        print(u"特征句清单里没解析出五条：%s" % SPEC)
        return 4

    stamp_p = os.path.join(ledger, u"_定时任务戳.md") if ledger else u""
    stamps = parse_stamp(rd(stamp_p)) if (stamp_p and os.path.isfile(stamp_p)) else {}
    res = judge(specs, stamps, cur)
    old = [x for x in res if x["state"] != "new"]

    if "--json" in sys.argv:
        print(json.dumps({"version": VERSION, "spec_version": cur,
                          "ledger": ledger or u"", "stamp": stamp_p,
                          "has_stamp": bool(stamps), "total": len(res),
                          "rebuild": [x["no"] for x in old],
                          "items": [{"no": x["no"], "state": x["state"],
                                     "ver": x["ver"], "miss": x["miss"],
                                     "why": x["why"]} for x in res]},
                         ensure_ascii=False))
        return 0 if not old else 2

    print(u"=== edu-tutor 定时体检 %s（当前版本以版本.py 为准：%s）===" % (VERSION, cur or u"未写"))
    print(u"台账：%s" % (ledger or u"未给（--ledger 缺失，戳读不到，全部按旧）"))
    print(u"戳　：%s" % (stamp_p or u"—"))
    print(u"")
    for x in res:
        line = u"%-2s %-10s %s" % (x["no"], x["name"], u"新" if x["state"] == "new" else
                                   (u"未登记" if x["state"] == "none" else u"旧（%s）" % x["why"]))
        if x["state"] != "new":
            line += u"　← 要重建"
        print(line)
    print(u"")
    if old:
        print(u"结论：要重建 %d 条（%s），其余 %d 条是新的。" %
              (len(old), u"、".join(x["no"] for x in old), len(res) - len(old)))
        print(u"怎么修：用 update 把这几条的 query 换成 assets/启动口令与定时任务话术.md 第四节对应那条全文，")
        print(u"        时间是家长设定的，修 query 时不动；改完回读 query 原文，逐条回写 %s" % (stamp_p or u"学情台账/_定时任务戳.md"))
        if not stamps:
            print(u"")
            print(u"—— 首次没有戳，照这份写（窗口 6 回读原文后填）——")
            print(stamp_tpl(specs, cur))
    else:
        print(u"结论：五条全是新版，不用重建。")
    print(u"")
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return 0 if not old else 2


if __name__ == "__main__":
    sys.exit(main())
