# -*- coding: utf-8 -*-
"""edu-tutor 一页式总报告（把各环节机器态收成一页，家长只看要做什么）
VERSION: R1（R2.9.18，2026-12-17）

它解决什么：
  R2.9.15 飞书建表、R2.9.16 教材识别、R2.9.17 自动验收各自落一份回执，加上真机验收、
  备份、身份卡，包外散落六七个机器态文件，家长（和交付的人）没法一眼判断「装到哪了、
  还差什么」。本脚本只读这些回执，聚合成一页：
    1) 一句话总状态：全部完成 / 有没通过 / 还有没开始；
    2) 各环节进度：大白话标签，不甩路径、不出现文件名与技术编号；
    3) 家长待办最多三条，按「先救不通过、再补没开始」排序，照着做即可。

能力边界（诚实）：
  只读聚合，不建定时、不写飞书、不改任何回执、不替任何环节判过；缺文件就标「未开始」，
  绝不硬造成功。各环节的真假仍以对应回执与真机验收为准。

用法：
  python scripts\\总报告.py --ledger "<学情台账路径>"
  python scripts\\总报告.py --ledger "<路径>" --json   # 同时落机器态 JSON
  python scripts\\总报告.py --rules
  python scripts\\总报告.py --selftest
"""
import io, os, sys, json, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R1"
REPORT_MD = u"_总报告.md"
REPORT_JSON = u"_总报告.json"
CARD_NAME = u"_实例身份卡.json"
TABLES_RECEIPT = u"_飞书建表回执.json"
TEXTBOOK_RECEIPT = u"_教材识别回执.json"
ACCEPT_RECEIPT = u"_自动验收回执.json"
REAL_NAME = u"_真机验收.json"
MANIFEST_GLOB = u"_备份manifest.json"

# 环节顺序即交付顺序；key 同时用于 JSON，label 给家长看
MODULES = [
    ("identity", u"实例身份登记"),
    ("tables", u"飞书五张表"),
    ("textbook", u"教材照片建档"),
    ("accept", u"定时自动验收"),
    ("real", u"真机验收"),
    ("backup", u"异盘加密备份"),
]

# 每个环节给家长的动作句（不出现路径、文件名、编号）
TODO_SENTENCE = {
    "identity": u"先在系统规则窗跑安装编排，生成这台机器的实例身份卡",
    "tables": u"到系统规则窗，按点名缺的表或字段补齐，再验一次",
    "textbook": u"按点名的科目重拍教材照片（封面、版权页、目录、当前单元页），再识别",
    "accept": u"重新建一条一次性定时，到点等它自动回执，不要手动补发",
    "real": u"照真机验收单把没做的项逐项做完并贴证据",
    "backup": u"建一个异盘或加密备份，照备份协议做",
}

RULES = [
    ("G01", "总报告只读各环节回执做聚合，不替任何环节判过、不修改任何回执"),
    ("G02", "缺文件一律标「未开始」，不报错、不硬造成功；回执 status=fail 标「未通过」"),
    ("G03", "真机验收按 items 实际通过数计 x/10，全过才算完成，部分完成算未通过"),
    ("G04", "家长待办最多三条：先列未通过项、再列未开始项，按环节顺序取，不甩路径"),
    ("G05", "报告不出现绝对路径、回执文件名与技术字段；机器态另落 _总报告.json"),
    ("G06", "总状态三档：全部完成可使用 / 有未通过先救 / 仅未开始按序往下做"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        elif a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


LEDGER = arg("--ledger", "") or arg("--led", "")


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


def load_json(name):
    txt = rd(os.path.join(LEDGER, name)) if LEDGER else ""
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except Exception:
        return {}


def latest_backup():
    best = None
    if LEDGER and os.path.isdir(LEDGER):
        for dp, dns, fns in os.walk(LEDGER):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git")]
            for fn in fns:
                if fn == MANIFEST_GLOB:
                    p = os.path.join(dp, fn)
                    if best is None or os.path.getmtime(p) > os.path.getmtime(best):
                        best = p
    return best is not None


# ---------- 各环节状态采集（pass / fail / missing） ----------
def receipt_status(name):
    """读 R2.9.15/16/17 三类回执：有文件按其 status，没文件算 missing。"""
    r = load_json(name)
    if not r:
        return "missing", u""
    return ("pass" if r.get("status") == "pass" else "fail"), r.get("verified_at", u"")


def collect_states():
    states = {}

    card = load_json(CARD_NAME)
    states["identity"] = ("pass" if card.get("instance_id") else "missing", u"")

    states["tables"] = receipt_status(TABLES_RECEIPT)
    states["textbook"] = receipt_status(TEXTBOOK_RECEIPT)
    states["accept"] = receipt_status(ACCEPT_RECEIPT)

    real = load_json(REAL_NAME)
    items = real.get("items", {})
    if not items:
        states["real"] = ("missing", u"")
    else:
        n_pass = sum(1 for x in items.values() if x.get("status") == "pass")
        n_total = len(items)
        if n_pass == n_total:
            states["real"] = ("pass", u"%d/%d" % (n_pass, n_total))
        else:
            states["real"] = ("fail", u"%d/%d" % (n_pass, n_total))

    states["backup"] = ("pass" if latest_backup() else "missing", u"")
    return states


def overall(states):
    statuses = [states[k][0] for k, _ in MODULES]
    if all(s == "pass" for s in statuses):
        return "ready"
    if any(s == "fail" for s in statuses):
        return "blocked"
    return "not_started"


def build_todos(states):
    """先 fail 后 missing，按环节顺序，最多三条。"""
    out = []
    for want in ("fail", "missing"):
        for key, _ in MODULES:
            if states[key][0] == want and key not in ("identity",):
                out.append(TODO_SENTENCE[key])
                if len(out) == 3:
                    return out
    if not out and states["identity"][0] != "pass":
        out.append(TODO_SENTENCE["identity"])
    return out[:3]


HEADLINE = {
    "ready": u"全部环节已完成，系统可以正常使用。",
    "blocked": u"有环节没通过，先照下面待办处理完再交付。",
    "not_started": u"还有环节没开始，按各环节顺序往下做。",
}
LABEL = {"pass": u"已完成", "fail": u"未通过", "missing": u"未开始"}


def build_report(states, now=None):
    now = now or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    ov = overall(states)
    card = load_json(CARD_NAME)
    instance = card.get("instance_id", u"")

    L = [u"# 大脸猫 AI 家教 · 总报告", u"", u"更新时间：%s" % now, u""]
    if instance:
        L.append(u"本机实例：%s" % instance)
        L.append(u"")
    L.append(u"## 一句话状态")
    L.append(HEADLINE[ov])
    L.append(u"")
    L.append(u"## 各环节进度")
    for key, label in MODULES:
        st, detail = states[key]
        line = u"- %s：%s" % (label, LABEL[st])
        if detail:
            line += u"（%s）" % detail
        L.append(line)
    L.append(u"")
    L.append(u"## 需要您做的（最多三条）")
    todos = build_todos(states)
    if todos:
        for i, t in enumerate(todos, 1):
            L.append(u"%d. %s" % (i, t))
    else:
        L.append(u"暂无，照常使用即可。")
    L.append(u"")
    L.append(u"> 本页只讲进度和您要做的事；各环节细节看对应回执，需要时再查。")
    return "\n".join(L), ov, todos


# ---------- 回归集 ----------
def run_selftest():
    print(u"=== 总报告 回归集（%s）===" % VERSION)

    pass_states = {k: ("pass", u"") for k, _ in MODULES}
    ok1 = overall(pass_states) == "ready" and build_todos(pass_states) == []
    print(u"案例1 六环节全过判可使用且无待办：%s" % (u"过" if ok1 else u"不合格"))

    blocked = dict(pass_states)
    blocked["tables"] = ("fail", u"")
    blocked["backup"] = ("missing", u"")
    todos = build_todos(blocked)
    ok2 = (overall(blocked) == "blocked" and todos[0] == TODO_SENTENCE["tables"]
           and TODO_SENTENCE["backup"] in todos and len(todos) <= 3)
    print(u"案例2 未通过排在未开始前且最多三条：%s" % (u"过" if ok2 else u"不合格"))

    fresh = {k: ("missing", u"") for k, _ in MODULES}
    md, ov, _ = build_report(fresh, now=u"2026-12-17 09:00")
    ok3 = (ov == "not_started" and u"未开始" in md and u"未通过" not in md)
    print(u"案例3 全缺标未开始、不报错不硬造：%s" % (u"过" if ok3 else u"不合格"))

    partial = dict(pass_states)
    partial["real"] = ("fail", u"6/10")
    md2, _, _ = build_report(partial, now=u"2026-12-17 09:00")
    ok4 = (u"真机验收：未通过（6/10）" in md2)
    print(u"案例4 真机验收部分完成算未通过并带计数：%s" % (u"过" if ok4 else u"不合格"))

    dirty = dict(pass_states)
    dirty["textbook"] = ("fail", u"")
    md3, _, _ = build_report(dirty, now=u"2026-12-17 09:00")
    ok5 = (u"C:\\" not in md3 and u".json" not in md3 and u"/home" not in md3)
    print(u"案例5 报告不甩路径与文件名：%s" % (u"过" if ok5 else u"不合格"))
    return 0 if (ok1 and ok2 and ok3 and ok4 and ok5) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 总报告 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if not LEDGER:
        print(u"需要 --ledger 指向学情台账目录（路径由安装流程给出）。")
        return 4

    states = collect_states()
    md, ov, todos = build_report(states)
    md_path = os.path.join(LEDGER, REPORT_MD)
    wr(md_path, md)
    print(u"总报告：%s" % md_path)
    print(u"总状态：%s" % HEADLINE[ov])
    if "--json" in sys.argv:
        payload = {
            "schema": "edu-overall-report/v1",
            "version": VERSION,
            "overall": ov,
            "modules": {k: {"status": states[k][0], "detail": states[k][1]}
                        for k, _ in MODULES},
            "todos": todos,
            "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        jp = os.path.join(LEDGER, REPORT_JSON)
        wr(jp, json.dumps(payload, ensure_ascii=False, indent=2))
        print(u"机器态：%s" % jp)
    print(u"")
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正（同一坑再现 2 次就改规则）：")
    return 0


if __name__ == "__main__":
    sys.exit(main())
