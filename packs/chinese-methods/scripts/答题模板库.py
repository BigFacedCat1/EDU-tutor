# -*- coding: utf-8 -*-
"""edu-tutor 语文外挂包 · 答题模板库（题型检索 / 检索校验）
VERSION: R1

用法（在 edu-tutor 根目录）：
  python packs/chinese-methods/scripts/答题模板库.py --list [--genre 记叙文] [--type 标题含义] [--query 采分点] [--limit 5] [--all]
  python packs/chinese-methods/scripts/答题模板库.py --show 3
  python packs/chinese-methods/scripts/答题模板库.py --check
  python packs/chinese-methods/scripts/答题模板库.py --rules
  python packs/chinese-methods/scripts/答题模板库.py --selftest

规则：
  R01 只读本包 assets/语文答题模板.json（由 构建语文答题模板.py 从 v3 xlsx 同源生成）；
  R02 默认只返回「可直接套」模板；「非模板」5 条不进入答题模板推荐，须转知识卡/方法卡；
  R03 按「文体·卷区 + 题型」取 1 条，不整库投喂；批改对照「必含采分点」逐项打勾；
  R04 同一模板连用 3 次仍漏同一采分点 -> 判定理解缺失，转阅读方法卡，停练模板；
  R05 缺数据或字段不全时明说，不编造模板；--selftest 自带 6 个案例。
"""
import argparse
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
PACK_DIR = os.path.dirname(HERE)
DATA_PATH = os.path.join(PACK_DIR, "assets", u"语文答题模板.json")

REQUIRED = [u"序号", u"文体·卷区", u"题型", u"裁定", u"固定句式（{}为填空位）", u"必含采分点"]
USABLE = u"可直接套"
NONTEMPLATE = u"非模板"

AI_RULES = [
    u"① 先判题型，再按「文体·卷区 + 题型」只取 1 条，不整库投喂；",
    u"② 学生作答后逐项对照「必含采分点」打勾，缺哪项说哪项；",
    u"③ 同一模板连用 3 次仍漏同一采分点，判定为理解缺失，转阅读方法卡，停练模板；",
    u"④ 「不给分写法」用作反例：先指认学生写的是哪一种，再给正确句式；",
    u"⑤ 「非模板」5 条（人称作用/断句/字音字形/成语/句子排序）不按模板用，转知识卡或方法卡。",
]


def load_data(path=None):
    with open(path or DATA_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def rows_of(doc):
    return doc.get("rows") if isinstance(doc.get("rows"), list) else []


def usable_rows(doc):
    return [r for r in rows_of(doc) if r.get(u"裁定") == USABLE]


def validate(doc):
    errs = []
    rows = rows_of(doc)
    if not rows:
        return [u"rows 缺失或为空"]
    if doc.get("subject") != u"语文":
        errs.append(u"subject 不是 语文")
    seqs = []
    for i, r in enumerate(rows):
        tag = r.get(u"序号") or (u"第%d行" % (i + 1))
        for k in REQUIRED:
            v = r.get(k)
            if v is None or (isinstance(v, str) and not v.strip()):
                errs.append(u"%s 缺字段 %s" % (tag, k))
        if r.get(u"序号") in seqs:
            errs.append(u"序号重复：%s" % r.get(u"序号"))
        seqs.append(r.get(u"序号"))
        if r.get(u"裁定") not in (USABLE, NONTEMPLATE):
            errs.append(u"%s 裁定不在 可直接套/非模板" % tag)
    usable = sum(1 for r in rows if r.get(u"裁定") == USABLE)
    non = sum(1 for r in rows if r.get(u"裁定") == NONTEMPLATE)
    cnt = doc.get("counts") or {}
    if len(rows) != 108:
        errs.append(u"总条数不是 108（实际 %d）" % len(rows))
    if usable != 103:
        errs.append(u"可直接套不是 103（实际 %d）" % usable)
    if non != 5:
        errs.append(u"非模板不是 5（实际 %d）" % non)
    if cnt.get("total") != len(rows) or cnt.get(USABLE) != usable or cnt.get(NONTEMPLATE) != non:
        errs.append(u"counts 与 rows 不一致")
    if len(seqs) != len(set(seqs)):
        errs.append(u"序号存在重复")
    return errs


def filter_rows(doc, genre=None, typ=None, query=None, include_nontemplate=False):
    out = []
    for r in rows_of(doc):
        if not include_nontemplate and r.get(u"裁定") != USABLE:
            continue
        if genre and genre not in (r.get(u"文体·卷区") or u""):
            continue
        if typ and typ not in (r.get(u"题型") or u""):
            continue
        if query:
            hay = u" ".join(str(r.get(k) or u"") for k in (u"原条目（摘要）", u"题型", u"固定句式（{}为填空位）", u"必含采分点", u"常见漏点"))
            if query not in hay:
                continue
        out.append(r)
    return out


def find_by_seq(doc, seq):
    for r in rows_of(doc):
        if str(r.get(u"序号")) == str(seq):
            return r
    return None


def cmd_list(doc, args):
    rs = filter_rows(doc, args.genre, args.type, args.query, args.all)
    if args.limit and args.limit > 0:
        rs = rs[:args.limit]
    if not rs:
        print(u"未找到匹配模板；请换关键词，或先用 --list 看可用题型。")
        return 0
    print(u"匹配 %d 条（默认仅「可直接套」%s）：" % (len(rs), u"；含非模板" if args.all else u"，非模板 5 条已排除"))
    for r in rs:
        print(u"%s｜%s｜%s｜%s" % (r.get(u"序号"), r.get(u"文体·卷区"), r.get(u"题型"), r.get(u"原条目（摘要）")))
    return 0


def cmd_show(doc, args):
    r = find_by_seq(doc, args.show)
    if not r:
        print(u"未找到序号 %s。" % args.show)
        return 2
    if r.get(u"裁定") != USABLE:
        print(u"序号 %s「%s」裁定=%s，不按答题模板使用；请转知识卡/方法卡。判定理由：%s" % (
            r.get(u"序号"), r.get(u"题型"), r.get(u"裁定"), r.get(u"判定理由") or u""))
        return 0
    print(u"【%s】%s｜%s｜%s" % (r.get(u"序号"), r.get(u"文体·卷区"), r.get(u"题型"), r.get(u"原条目（摘要）")))
    print(u"固定句式：%s" % r.get(u"固定句式（{}为填空位）"))
    print(u"必含采分点：%s" % r.get(u"必含采分点"))
    print(u"不给分写法：%s" % (r.get(u"不给分写法") or u"—"))
    print(u"分值对应：%s" % (r.get(u"分值对应") or u"—"))
    print(u"常见漏点：%s" % (r.get(u"常见漏点") or u"—"))
    print(u"自检提醒：作答缺任一必含采分点，按项扣分；同一模板连用 3 次仍漏同一点，停练并转阅读方法卡。")
    return 0


def cmd_check(doc):
    errs = validate(doc)
    if errs:
        print(u"校验不通过：")
        for e in errs[:10]:
            print(u"- " + e)
        return 1
    print(u"校验通过：语文答题模板 %d 条（可直接套 %d、非模板 %d），字段齐、序号唯一。" % (
        len(rows_of(doc)), len(usable_rows(doc)), len(rows_of(doc)) - len(usable_rows(doc))))
    return 0


def cmd_rules():
    print(u"答题模板库使用规则（R01–R05）：")
    for line in AI_RULES:
        print(u"- " + line)
    return 0


def cmd_selftest():
    cases = []
    doc = load_data()
    cases.append((u"数据可读且无校验错误", not validate(doc), validate(doc)))
    cases.append((u"总数 108=可直接套 103+非模板 5", len(rows_of(doc)) == 108 and len(usable_rows(doc)) == 103 and len(rows_of(doc)) - len(usable_rows(doc)) == 5, u"计数"))
    a = filter_rows(doc, genre=u"记叙文")
    cases.append((u"按文体筛选仅返回同文体且可直接套", bool(a) and all(u"记叙文" in r[u"文体·卷区"] and r[u"裁定"] == USABLE for r in a), u"筛选"))
    b = filter_rows(doc, typ=u"标题含义")
    cases.append((u"按题型筛选命中标题含义模板", len(b) >= 1 and all(r[u"题型"] == u"标题含义" for r in b), u"题型"))
    r1 = find_by_seq(doc, 1)
    cases.append((u"按序号取模板含固定句式与采分点", bool(r1 and u"本文记叙了" in r1[u"固定句式（{}为填空位）"] and r1[u"必含采分点"]), u"详情"))
    c = filter_rows(doc, include_nontemplate=False)
    non_in = any(r.get(u"裁定") != USABLE for r in c)
    cases.append((u"默认列表排除非模板", not non_in and len(c) == 103, u"排除"))
    ok = sum(1 for _, good, _ in cases if good)
    for name, good, _ in cases:
        print((u"[PASS] " if good else u"[FAIL] ") + name)
    print(u"全部通过（%d/%d）" % (ok, len(cases)) if ok == len(cases) else u"通过 %d/%d，存在失败" % (ok, len(cases)))
    return 0 if ok == len(cases) else 1


def main():
    p = argparse.ArgumentParser(description=u"语文外挂包答题模板库（R1）")
    p.add_argument("--list", action="store_true", help=u"列出匹配模板（默认只列可直接套）")
    p.add_argument("--show", metavar="序号", help=u"显示单条模板详情")
    p.add_argument("--check", action="store_true", help=u"校验数据文件")
    p.add_argument("--rules", action="store_true", help=u"打印使用规则")
    p.add_argument("--selftest", action="store_true", help=u"跑 6 个自测案例")
    p.add_argument("--genre", default=None, help=u"按文体·卷区筛选（子串）")
    p.add_argument("--type", default=None, help=u"按题型筛选（子串）")
    p.add_argument("--query", default=None, help=u"在摘要/句式/采分点/漏点中搜关键词")
    p.add_argument("--limit", type=int, default=0, help=u"最多输出条数")
    p.add_argument("--all", action="store_true", help=u"包含非模板（仅排查用）")
    args = p.parse_args()
    if args.selftest:
        return cmd_selftest()
    if args.rules:
        return cmd_rules()
    if not os.path.exists(DATA_PATH):
        print(u"缺少语文答题模板数据：%s" % DATA_PATH)
        return 2
    doc = load_data()
    if args.check:
        return cmd_check(doc)
    if args.show:
        return cmd_show(doc, args)
    if args.list:
        return cmd_list(doc, args)
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
