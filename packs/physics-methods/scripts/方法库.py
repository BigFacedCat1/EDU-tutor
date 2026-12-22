# -*- coding: utf-8 -*-
"""edu-tutor 学科方法外挂包 · 方法库（V2.1 方法检索 / 校验 / 规则建议）
VERSION: R1

用法（在 edu-tutor 根目录）：
  python packs/<pack>/scripts/方法库.py --list [--type 教学法|做题法] [--tier 基础保分|中档抢分|压轴提分] [--priority P1] [--status 通过]
  python packs/<pack>/scripts/方法库.py --show CHN-01
  python packs/<pack>/scripts/方法库.py --check [数据包.json]
  python packs/<pack>/scripts/方法库.py --advise <方法掌握度.csv> [--limit 3]
  python packs/<pack>/scripts/方法库.py --rules
  python packs/<pack>/scripts/方法库.py --selftest

规则：
  R01 方法数据只读本包 assets/内容包数据.json，不从网络现抓、不改写教研正文
  R02 推荐只按规则 M01–M05 与方法字段算，AI 只解释结果，不自评已掌握
  R03 学生数据落包外 学情台账/学科方法/<科目>/，本脚本只读不写台账
  R04 缺数据/缺台账/样本不足时明说，不编造方法与结论
  R05 输出保持 UTF-8，人类可读；--selftest 自带 6 个案例
"""
import os
import sys
import json
import csv
import tempfile
import re

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
PACK_DIR = os.path.dirname(HERE)
DATA_PATH = os.path.join(PACK_DIR, "assets", u"内容包数据.json")
PACK_JSON = os.path.join(PACK_DIR, "pack.json")

TIERS = [u"基础保分", u"中档抢分", u"压轴提分"]
TYPES = [u"教学法", u"做题法"]
STATUSES = [u"通过", u"已修正", u"存疑待教研确认"]
PRIORITIES = [u"P1", u"P2", u"P3", u"P4"]
REQUIRED = ["id", "subject", "name", "type", "tier", "priority", "teach_how",
            "solve_how", "steps", "threshold", "fail_signal", "mistake",
            "sources", "evidence_ids", "status", "author_role", "reviewer_role"]


def load_pack():
    with open(PACK_JSON, "r", encoding="utf-8") as f:
        return json.load(f)


def load_data(path=None):
    with open(path or DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def validate(data):
    errs = []
    methods = data.get("methods")
    if not isinstance(methods, list) or not methods:
        return [u"methods 缺失或为空"]
    ids, names = [], []
    tier_cnt = {t: 0 for t in TIERS}
    for i, m in enumerate(methods):
        tag = m.get("id") or ("第%d条" % (i + 1))
        for k in REQUIRED:
            v = m.get(k)
            if v is None or (isinstance(v, (str, list)) and not v):
                errs.append(u"%s 缺字段 %s" % (tag, k))
        if m.get("id") in ids:
            errs.append(u"ID 重复：%s" % m.get("id"))
        ids.append(m.get("id"))
        if m.get("name") in names:
            errs.append(u"方法名重复：%s" % m.get("name"))
        names.append(m.get("name"))
        if m.get("type") not in TYPES:
            errs.append(u"%s type 非 教学法/做题法" % tag)
        if m.get("tier") not in TIERS:
            errs.append(u"%s tier 非三层" % tag)
        else:
            tier_cnt[m.get("tier")] += 1
        if m.get("priority") not in PRIORITIES:
            errs.append(u"%s priority 非 P1–P4" % tag)
        if m.get("status") not in STATUSES:
            errs.append(u"%s status 非法" % tag)
        if m.get("author_role") and m.get("reviewer_role") and m.get("author_role") == m.get("reviewer_role"):
            errs.append(u"%s 撰写=复核角色" % tag)
        steps = m.get("steps")
        if not isinstance(steps, list) or len(steps) < 3:
            errs.append(u"%s steps 少于 3 步" % tag)
        ev = m.get("evidence_ids")
        if not isinstance(ev, list) or not ev:
            errs.append(u"%s 缺证据编号" % tag)
        for e in ev or []:
            if not re.match(r"^E\d+$", str(e)):
                errs.append(u"%s 证据编号格式异常：%s" % (tag, e))
        if not re.search(r"\d|零|不|无|每|连续|≤|≥|＝|=", str(m.get("threshold", ""))):
            errs.append(u"%s 阈值缺可判定数字/条件" % tag)
    for t in TIERS:
        if tier_cnt[t] < 6:
            errs.append(u"%s 少于 6 条（现 %d）" % (t, tier_cnt[t]))
    pj = load_pack() if os.path.exists(PACK_JSON) else {}
    exp = pj.get("methods_count")
    if exp and len(methods) != exp:
        errs.append(u"方法数 %d 与 pack.json methods_count %s 不一致" % (len(methods), exp))
    return errs


def cmd_list(data, args):
    methods = data.get("methods", [])
    def opt(name):
        return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else None
    for key, field in (("--type", "type"), ("--tier", "tier"), ("--priority", "priority"), ("--status", "status")):
        val = opt(key)
        if val:
            methods = [m for m in methods if m.get(field) == val]
    print(u"%s · V2.1 方法库（%d 条）" % (data.get("package_meta", {}).get("subject", ""), len(methods)))
    print("ID\t类型\t层级\t优先级\t状态\t方法")
    for m in methods:
        print("%s\t%s\t%s\t%s\t%s\t%s" % (m["id"], m["type"], m["tier"], m["priority"], m["status"], m["name"]))
    return 0


def cmd_show(data, mid):
    for m in data.get("methods", []):
        if m.get("id") == mid:
            print(u"【%s】%s" % (m["id"], m["name"]))
            for k in ("subject", "type", "tier", "priority", "status", "problem", "principle",
                      "teach_how", "solve_how", "steps", "dose", "metric", "threshold",
                      "fail_signal", "mistake", "anchor", "evidence_ids", "sources", "residual_risk"):
                v = m.get(k)
                if isinstance(v, list):
                    v = u"；".join(str(x) for x in v)
                print(u"%s：%s" % (k, v))
            return 0
    print(u"找不到方法：%s" % mid)
    return 2


def _read_mastery(path):
    rows = {}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            mid = (r.get(u"方法ID") or r.get("method_id") or r.get("id") or "").strip()
            if not mid:
                continue
            rows[mid] = {
                "status": (r.get(u"掌握状态") or r.get("status") or "").strip(),
                "streak": (r.get(u"连续达标次数") or r.get("streak") or "0").strip(),
            }
    return rows


def advise(data, ledger=None, limit=3):
    methods = [m for m in data.get("methods", []) if m.get("status") != u"存疑待教研确认"]
    rows = {}
    if ledger and os.path.exists(ledger):
        rows = _read_mastery(ledger)
    if len(rows) < 3:
        picks = [m for m in methods if m["tier"] == u"基础保分"]
        picks.sort(key=lambda m: (PRIORITIES.index(m["priority"]), m["id"]))
        return "M02 样本不足·先做基础保分基线", picks[:limit]
    def state(m):
        r = rows.get(m["id"])
        if not r:
            return (1, 9)
        try:
            streak = int(r["streak"])
        except Exception:
            streak = 0
        if r["status"] != u"已掌握" or streak < 2:
            return (0, TIERS.index(m["tier"]))
        return (1, TIERS.index(m["tier"]))
    picks = sorted(methods, key=lambda m: (state(m), PRIORITIES.index(m["priority"]), m["id"]))
    label = "M03 重点回补优先" if any(state(m)[0] == 0 for m in picks[:limit]) else "M04 可推进下一层"
    return label, picks[:limit]


def cmd_advise(data, args):
    ledger = None
    limit = 3
    for i, a in enumerate(args):
        if a == "--advise" and i + 1 < len(args):
            ledger = args[i + 1]
        if a == "--limit" and i + 1 < len(args):
            limit = int(args[i + 1])
    rule, picks = advise(data, ledger, limit)
    print(rule)
    for m in picks:
        print("%s\t%s\t%s\t%s\t%s" % (m["id"], m["tier"], m["priority"], m["type"], m["name"]))
    return 0


RULES = [
    ("R01", "只读本包 assets/内容包数据.json，不从网络现抓、不改写教研正文"),
    ("R02", "推荐只按规则 M01–M05 与方法字段算，AI 只解释结果"),
    ("R03", "学生数据落包外 学情台账/学科方法/<科目>/，本脚本只读台账"),
    ("R04", "缺数据/缺台账/样本不足时明说，不编造方法与结论"),
    ("R05", "输出 UTF-8；--selftest 覆盖 6 个案例"),
]


def cmd_rules():
    print(u"=== 方法库 R1 规则 ===")
    for k, v in RULES:
        print("%s %s" % (k, v))
    return 0


def selftest():
    ok = 0
    total = 6
    data = load_data()
    errs = validate(data)
    if not errs:
        ok += 1
        print(u"案例1 内容包数据校验：过（%d 条方法）" % len(data.get("methods", [])))
    else:
        print(u"案例1 内容包数据校验：不合格 %s" % errs[:3])

    base = [m for m in data["methods"] if m["tier"] == u"基础保分"]
    type_ok = all(m["type"] in TYPES for m in data["methods"]) and len(base) >= 6
    if type_ok:
        ok += 1
        print(u"案例2 三层与两类方法齐全：过")
    else:
        print(u"案例2 三层与两类方法齐全：不合格")

    hit = cmd_show(data, data["methods"][0]["id"])
    miss = cmd_show(data, "NOT-EXIST")
    if hit == 0 and miss == 2:
        ok += 1
        print(u"案例3 --show 命中/缺失退出码：过")
    else:
        print(u"案例3 --show 命中/缺失退出码：不合格")

    broken = json.loads(json.dumps(data, ensure_ascii=False))
    broken["methods"][1]["id"] = broken["methods"][0]["id"]
    if validate(broken):
        ok += 1
        print(u"案例4 重复 ID 被拦截：过")
    else:
        print(u"案例4 重复 ID 被拦截：不合格")

    rule, picks = advise(data, None, 3)
    if rule.startswith("M02") and len(picks) == 3 and all(m["tier"] == u"基础保分" for m in picks):
        ok += 1
        print(u"案例5 无台账走基础保分基线：过")
    else:
        print(u"案例5 无台账走基础保分基线：不合格")

    fd, tmp = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow([u"方法ID", u"掌握状态", u"连续达标次数", u"上次复测日期"])
            for m in data["methods"]:
                w.writerow([m["id"], u"已掌握", "3", "2026-12-22"])
            w.writerow([data["methods"][0]["id"], u"未掌握", "0", "2026-12-22"])
        rule2, picks2 = advise(data, tmp, 1)
        if rule2.startswith("M03") and picks2[0]["id"] == data["methods"][0]["id"]:
            ok += 1
            print(u"案例6 未掌握方法优先回补：过")
        else:
            print(u"案例6 未掌握方法优先回补：不合格")
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass
    print(u"全部通过（%d/%d）" % (ok, total) if ok == total else u"未全部通过（%d/%d）" % (ok, total))
    return 0 if ok == total else 2


def main():
    args = sys.argv[1:]
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0
    if "--rules" in args:
        return cmd_rules()
    if "--selftest" in args:
        return selftest()
    data = load_data()
    if "--list" in args:
        return cmd_list(data, args)
    if "--show" in args:
        i = args.index("--show")
        if i + 1 >= len(args):
            print(u"缺方法 ID")
            return 2
        return cmd_show(data, args[i + 1])
    if "--check" in args:
        i = args.index("--check")
        path = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else None
        errs = validate(load_data(path))
        if errs:
            print(u"校验不合格：")
            for e in errs:
                print(u"- %s" % e)
            return 2
        print(u"校验通过：%d 条方法，ID/名称唯一，三层均≥6，类型与角色合规" % len(load_data(path).get("methods", [])))
        return 0
    if "--advise" in args:
        return cmd_advise(data, args)
    print(u"未知参数；用 --help 查看用法")
    return 2


if __name__ == "__main__":
    sys.exit(main())
