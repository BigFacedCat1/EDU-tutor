# -*- coding: utf-8 -*-
"""隐私权限验收（P0-4）· edu-tutor

把「关闭公开分享 / 访问名单 / 导出审批 / 删除留痕 / 备份位置」这五件事
分成能自动查的和必须家长亲自确认的两类：
  A 类（脚本查）：台账不在技能目录、授权留痕表四节齐、备份在且异盘、无明文敏感串、导出目录在。
  H 类（人确认）：公开分享已关、访问名单是家里人、导出审批开着、删除留痕有人记、备份异地或加密。

判据：A 类有 FAIL → 退出 2；H 类未确认 → 退出 2；全过 → 退出 0。
任何非 0 状态都意味着「不得录入学生真实数据」。

用法：
  python scripts\\隐私权限验收.py --ledger "〈学情台账路径〉" [--report]
  python scripts\\隐私权限验收.py --ledger "..." --confirm H1 --confirm H2 ...
  python scripts\\隐私权限验收.py --status --ledger "..."
  python scripts\\隐私权限验收.py --rules | --selftest
"""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import os
import re
import io
import json
import glob
import argparse
import datetime

VERSION = "R1"

AUTH_FILE = u"_数据授权与留痕.md"
REPORT_FILE = u"_隐私权限验收.md"
STAMP = u"_隐私验收戳.json"

A_ITEMS = [
    ("A1", u"台账不在技能目录内"),
    ("A2", u"授权与留痕表四节齐（访问者名单／导出审批／删除留痕／撤回登记）"),
    ("A3", u"备份存在且不在同一块磁盘"),
    ("A4", u"台账内无明文口令／验证码／密钥"),
    ("A5", u"导出目录存在"),
]

H_ITEMS = [
    ("H1", u"飞书五张表已关闭公开分享（没有「互联网上获得链接的人可阅读」）"),
    ("H2", u"访问名单只有家里人，没有外部协作者"),
    ("H3", u"导出审批开着（导出前须家长确认）"),
    ("H4", u"删除留痕有人记（删行前先在授权表登记）"),
    ("H5", u"备份在另一块磁盘或加密离线副本，且知道放哪儿"),
]

SENS = [u"密码", u"验证码", u"token", u"身份证号", u"银行卡", u"secret", u"passwd"]
SENS_RE = re.compile(u"|".join(SENS), re.I)


def norm(p):
    return os.path.abspath(os.path.expanduser(p))


def in_skill_dir(p):
    q = norm(p).lower().replace("/", "\\")
    marks = [u"\\.user_skills", u"agent_mode\\workspace", u"\\skills\\edu-tutor"]
    return any(m in q for m in marks)


def read(p):
    try:
        with io.open(p, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return u""


def write(p, t):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def check_a(led):
    res = []
    # A1
    if in_skill_dir(led):
        res.append(("A1", "FAIL", u"台账在技能目录里：覆盖升级会把数据一起冲掉，先挪到包外"))
    else:
        res.append(("A1", "PASS", u"台账在包外"))
    # A2
    ap = os.path.join(led, AUTH_FILE)
    if not os.path.isfile(ap):
        res.append(("A2", "FAIL", u"缺 %s：没有访问者名单／导出审批／删除留痕／撤回登记" % AUTH_FILE))
    else:
        t = read(ap)
        need = [u"访问者名单", u"导出审批", u"删除留痕", u"撤回登记"]
        lack = [x for x in need if x not in t]
        if lack:
            res.append(("A2", "FAIL", u"授权表缺 %d 节：%s" % (len(lack), u"、".join(lack))))
        else:
            res.append(("A2", "PASS", u"授权表四节齐"))
    # A3
    bdir = os.path.join(led, u"_备份")
    zips = glob.glob(os.path.join(bdir, u"*.zip")) if os.path.isdir(bdir) else []
    if not zips:
        res.append(("A3", "FAIL", u"没找到备份：装完先跑 python scripts\\备份.py --backup --to \"另一块盘\" --ledger \"…\""))
    else:
        zips.sort(key=lambda x: os.path.getmtime(x))
        last = max(zips, key=os.path.getmtime)
        age = (datetime.datetime.now() - datetime.datetime.fromtimestamp(os.path.getmtime(last))).days
        same = os.path.splitdrive(norm(bdir))[0].lower() == os.path.splitdrive(norm(led))[0].lower()
        if same:
            res.append(("A3", "FAIL", u"备份和目标在同一块磁盘（%s）：硬盘坏了会一起没" % (os.path.splitdrive(norm(bdir))[0] or u"同盘")))
        elif age > 90:
            res.append(("A3", "FAIL", u"最近一次备份是 %d 天前（超过 90 天）：跑一次 --backup" % age))
        else:
            res.append(("A3", "PASS", u"备份在另一块盘，最后一次 %d 天前：%s" % (age, os.path.basename(last))))
    # A4
    hits = []
    for root, _dirs, files in os.walk(led):
        if u"_备份" in root:
            continue
        for fn in files:
            if not fn.lower().endswith((u".md", u".csv", u".txt", u".json")):
                continue
            p = os.path.join(root, fn)
            try:
                if os.path.getsize(p) > 2 * 1024 * 1024:
                    continue
            except Exception:
                continue
            t = read(p)
            for m in SENS_RE.finditer(t):
                seg = t[max(0, m.start() - 12):m.end() + 12].replace("\n", " ")
                if u"：" in seg or u":" in seg or u"=" in seg:
                    hits.append(u"%s：…%s…" % (fn, seg.strip()))
                    break
    if hits:
        res.append(("A4", "FAIL", u"疑似明文敏感信息 %d 处（只报文件名，不回显内容）：%s" % (
            len(hits), u"；".join(sorted(set([h.split(u"：")[0] for h in hits]))[:5]))))
    else:
        res.append(("A4", "PASS", u"没扫到明文口令／验证码／密钥"))
    # A5
    exp = os.path.join(led, u"导出")
    if os.path.isdir(exp):
        res.append(("A5", "PASS", u"导出目录在：%s" % exp))
    else:
        res.append(("A5", "FAIL", u"缺 导出\\ 目录：导出先落这里再发出去，好追溯"))
    return res


def load_confirmed(led):
    p = os.path.join(led, STAMP)
    if not os.path.isfile(p):
        return {}
    try:
        with io.open(p, "r", encoding="utf-8", errors="replace") as f:
            return json.load(f)
    except Exception:
        return {}


def save_confirmed(led, d):
    write(os.path.join(led, STAMP), json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True))


def render(led, a, h, conf):
    L = [u"# 隐私权限验收（P0-4）", u"",
         u"> 由 scripts/隐私权限验收.py %s 于 %s 生成。" % (
             VERSION, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
         u"> **A 类有 FAIL、或有 H 类未确认 → 不得录入学生真实数据。**", u"",
         u"## A 类 · 脚本已查", u"", u"| 项 | 判 | 说明 |", u"|---|---|---|"]
    for k, st, msg in a:
        L.append(u"| %s | %s | %s |" % (k, st, msg))
    L += [u"", u"## H 类 · 须家长亲自确认（回 --confirm H1 这类，或在这里手写已确认）", u"",
          u"| 项 | 状态 | 要确认什么 |", u"|---|---|---|"]
    for k, txt in H_ITEMS:
        L.append(u"| %s | %s | %s |" % (k, u"已确认（%s）" % conf[k] if k in conf else u"待确认", txt))
    L += [u"", u"## 确认方法", u"",
          u"- 逐条核对后在窗口说一句，例如「隐私 H1 H2 已确认」，或直接跑：",
          u"  `python scripts\\隐私权限验收.py --ledger \"〈台账〉\" --confirm H1 --confirm H2`",
          u"- 五张表都是自家孩子的学情，**默认就是私密的**；任何一次开了外链分享，都算 H1 失效，要重新确认。", u""]
    return u"\n".join(L)


def do_check(led, confirms, report):
    if not os.path.isdir(led):
        print(u"台账目录不存在：%s" % led)
        return 4
    if in_skill_dir(led):
        print(u"阻断：台账在技能目录里，先挪到包外再验（覆盖升级会冲掉数据）")
        return 2
    conf = load_confirmed(led)
    for c in confirms or []:
        conf[c.strip().upper()] = datetime.date.today().isoformat()
    save_confirmed(led, conf)
    a = check_a(led)
    print(u"=== 隐私权限验收 %s ===" % VERSION)
    for k, st, msg in a:
        print(u"[%s] %s %s" % (st, k, msg))
    afail = [k for k, st, _ in a if st == "FAIL"]
    hwait = [k for k, _ in H_ITEMS if k not in conf]
    print(u"-")
    print(u"H 类：已确认 %d / %d%s" % (5 - len(hwait), 5, u"" if not hwait else u"，待确认：" + u"、".join(hwait)))
    for k, txt in H_ITEMS:
        print(u"  %s %s  %s" % (u"[PASS]" if k in conf else u"[待确认]", k, txt))
    if report:
        p = os.path.join(led, REPORT_FILE)
        write(p, render(led, a, H_ITEMS, conf))
        print(u"报告：%s" % p)
    print(u"-")
    if afail or hwait:
        print(u"结论：未通过（A 类不合格 %d 项、H 类待确认 %d 项）——**不得录入学生真实数据**" % (len(afail), len(hwait)))
        return 2
    print(u"结论：通过（A 类 %d 项全过、H 类 5 项已确认）" % len(a))
    return 0


def do_status(led):
    conf = load_confirmed(led) if os.path.isdir(led) else {}
    print(u"=== 隐私权限验收 %s · 状态 ===" % VERSION)
    print(u"台账：%s" % led)
    print(u"H 类已确认：%s" % (u"、".join(sorted(conf.keys())) or u"无"))
    print(u"报告：%s" % (u"有" if os.path.isfile(os.path.join(led, REPORT_FILE)) else u"无"))
    return 0


def do_rules():
    print(u"=== 隐私权限验收 %s · 规则清单 ===" % VERSION)
    for i, t in enumerate([
        u"R01 台账在技能目录内 → 直接阻断（退出码 2），先挪包外。",
        u"R02 A 类任一项 FAIL → 退出码 2，且打印「不得录入学生真实数据」。",
        u"R03 H 类必须家长亲自确认，脚本不代点；未确认即未通过。",
        u"R04 A4 只报文件名、不回显敏感内容原文。",
        u"R05 备份同盘一律不算备份（与 scripts\\备份.py 同口径）。",
        u"R06 确认留痕写包外 _隐私验收戳.json，不进技能目录、不进包。",
        u"R07 只读不写业务数据；只写报告与戳两个文件。",
        u"R08 不联网、不上传、不推断分享设置（网络侧设置只能人确认）。",
    ], 1):
        print(u"  " + t)
    return 0


def do_selftest():
    print(u"=== 隐私权限验收 %s · 自测 ===" % VERSION)
    import tempfile
    import shutil
    bad = 0
    tmp = tempfile.mkdtemp(prefix="edu-privacy-")
    try:
        # 场景 1：空台账 → A2/A3/A5 FAIL
        led = os.path.join(tmp, u"台账1")
        os.makedirs(led)
        r = do_check(led, [], False)
        ok = (r == 2)
        print(u"场景1 空台账应退出 2：%s（实际 %d）" % (u"过" if ok else u"不合格", r))
        bad += 0 if ok else 1
        # 场景 2：补齐 A 类 + 五条确认 → 0
        write(os.path.join(led, AUTH_FILE), u"## 访问者名单\n## 导出审批\n## 删除留痕\n## 撤回登记\n")
        os.makedirs(os.path.join(led, u"导出"))
        bd = os.path.join(led, u"_备份")
        os.makedirs(bd)
        write(os.path.join(bd, u"备份-自测.zip"), u"x")
        # 同盘备份 → A3 仍 FAIL（预期）
        r2 = do_check(led, ["H1", "H2", "H3", "H4", "H5"], False)
        ok2 = (r2 == 2)   # 同盘备份应判不合格
        print(u"场景2 同盘备份应仍退出 2：%s（实际 %d）" % (u"过" if ok2 else u"不合格", r2))
        bad += 0 if ok2 else 1
        # 场景 3：技能目录 → 阻断
        sk = os.path.join(tmp, u".user_skills", u"edu-tutor", u"台账")
        os.makedirs(sk)
        r3 = do_check(sk, [], False)
        ok3 = (r3 == 2)
        print(u"场景3 台账在技能目录应退出 2：%s（实际 %d）" % (u"过" if ok3 else u"不合格", r3))
        bad += 0 if ok3 else 1
        # 场景 4：明文敏感 → A4 FAIL
        led4 = os.path.join(tmp, u"台账4")
        os.makedirs(led4)
        write(os.path.join(led4, u"笔记.md"), u"飞书密码：abc123\n")
        a = check_a(led4)
        a4 = [st for k, st, _ in a if k == "A4"][0]
        ok4 = (a4 == "FAIL")
        print(u"场景4 明文口令应判 A4 不合格：%s" % (u"过" if ok4 else u"不合格"))
        bad += 0 if ok4 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-")
    print(u"结论：自测 %d 项不合格" % bad)
    return 0 if bad == 0 else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", default="")
    ap.add_argument("--confirm", action="append", default=[])
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--rules", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.rules:
        return do_rules()
    if a.selftest:
        return do_selftest()
    if not a.ledger:
        print(u"缺 --ledger：指向包外 学情台账 目录")
        return 4
    led = norm(a.ledger)
    if a.status:
        return do_status(led)
    return do_check(led, a.confirm, a.report)


if __name__ == "__main__":
    sys.exit(main())