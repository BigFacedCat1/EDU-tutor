# -*- coding: utf-8 -*-
"""播报整理：把台账行 / 变更日志行 / 一段数字串，转成「念得清」的口播稿。

VERSION: R2（2026-12-13）
用途：解决语音播报念不清的问题——「12、10 / 13、69」「92-97」「12-14」这类写法，
      听的人分不出哪是页码、哪是日期、哪是题号。本脚本把它们整成带量词的句子。

规则清单（--rules 可看）：
R01 只读：不改原文件；--file 只读进来，--text 走命令行。
R02 编号保护：HL-03 / L1214-1 / R1214-2 / A1-2 这类连字符一律不动。
R03 先分句再判上下文：按「；;。」切句，每句单独判「页码句 / 日期句 / 普通句」，
    不再拿整行判断（否则一句带「页」会把整行的日期都判成页码，这是 R1 的病）。
R04 页码句：92-97 →「第 92 页到 97 页」；裸并列 12、10 →「第 12 页、第 10 页」；
    斜杠串 12/10 →「第 12 页、第 10 页」。
R05 日期句：12-14 →「12月14日」；12-16/17/18 →「12月16日、17日、18日」。
R06 普通句（多半是题号）：05/06/08/09 →「05 号、06 号、08 号、09 号」；92-97 →「92 到 97」。
R07 一句一行，不把一句拆成碎行；超过三个数字簇时只在「，」「、」级分号处断。
R08 末尾给一行口播摘要（条数→批次→每批科数条数→待定）。

不查什么：不判断页码对不对、不校验日期真假——它只管「念得清」，不管「对不对」。
用法：
  python scripts\\播报整理.py --text "数学 12、10 / 13、69"
  python scripts\\播报整理.py --file "学情台账\\_共享层变更日志.md"
  python scripts\\播报整理.py --rules
"""
from __future__ import print_function
import io
import os
import re
import sys

# Windows 默认编码（cp936）编不了 ㊳㊴ 这类符号，先锁 UTF-8，编码不对就替换
for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"

RULES = [
    ("R01", "只读，不改原文件；--file 只读进来，--text 走命令行"),
    ("R02", "编号保护：HL-03 / L1214-1 / R1214-2 / A1-2 这类连字符不动"),
    ("R03", "先按「；;。」分句，每句单独判页码句／日期句／普通句"),
    ("R04", "页码句：92-97→第 92 页到 97 页；12、10→第 12 页、第 10 页；12/10 同上"),
    ("R05", "日期句：12-14→12月14日；12-16/17/18→12月16日、17日、18日"),
    ("R06", "普通句（题号）：05/06/08→05 号、06 号、08 号；92-97→92 到 97"),
    ("R07", "一句一行；不把一句拆成碎行"),
    ("R08", "末尾给一行口播摘要（条数→批次→每批科数条数→待定）"),
]

DATE_WORDS = [u"日期", u"复测", u"复查", u"录入", u"到期", u"顺延", u"截止", u"提醒", u"排期", u"下次"]
PAGE_WORDS = [u"页", u"页码", u"书页"]
ID_RE = re.compile(r"(?<![A-Za-z0-9])((?:[A-Za-z]{1,4}|#R|#L)\d{1,4}-\d{1,4})(?!\d)")
RANGE_RE = re.compile(r"(?<![\dA-Za-z])(\d{2,3})-(\d{2,3})(?![\d-])")
DATE_RE = re.compile(r"(?<![\dA-Za-z])(\d{1,2})-(\d{1,2})(?![\d-])")
SLASH_RUN = re.compile(r"(?<![\dA-Za-z])(\d{1,4}(?:\s*/\s*\d{1,4})+)(?![\dA-Za-z])")
BARE_RUN = re.compile(r"(?<![\dA-Za-z页])(\d{1,4}(?:\s*、\s*\d{1,4})+)(?![\dA-Za-z])")


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def has_flag(name):
    return name in sys.argv


def rd(p):
    with io.open(p, "r", encoding="utf-8", errors="ignore") as f:
        return f.read()


def kind_of(sentence):
    if any(k in sentence for k in PAGE_WORDS):
        return u"page"
    if any(k in sentence for k in DATE_WORDS):
        return u"date"
    return u"plain"


def protect_ids(t):
    store = []

    def rep(m):
        store.append(m.group(1))
        return u"@@ID%d@@" % (len(store) - 1)

    return ID_RE.sub(rep, t), store


def restore_ids(t, store):
    for i, v in enumerate(store):
        t = t.replace(u"@@ID%d@@" % i, v)
    return t


def fix_sentence(sent, hint=u"plain"):
    kind = kind_of(sent)
    if kind == u"plain" and hint != u"plain":
        kind = hint          # 同一行里已判成页码句/日期句的，分句跟着走（「历史 92-97」这种丢上下文的）
    t, ids = protect_ids(sent)
    hold = []

    def keep(s, tag=u""):
        hold.append(s)
        return u"@@H%d%s@@" % (len(hold) - 1, tag)

    if kind == u"page":
        # 1) 范围 → 第 A 页到 B 页（必须先于斜杠，否则 59-64 会被拆开）
        def rng_p(m):
            return keep(u"第 %s 页到 %s 页" % (m.group(1), m.group(2)))
        t = RANGE_RE.sub(rng_p, t)
        # 2) 斜杠串 → 第 N 页、…
        def slash_p(m):
            nums = [x.strip() for x in m.group(1).split(u"/") if x.strip()]
            return keep(u"、".join(u"第 %s 页" % n for n in nums))
        t = SLASH_RUN.sub(slash_p, t)
        # 3) 裸并列 → 第 N 页、…
        def bare_p(m):
            nums = [x.strip() for x in m.group(1).split(u"、") if x.strip()]
            return keep(u"、".join(u"第 %s 页" % n for n in nums))
        t = BARE_RUN.sub(bare_p, t)
        # 4) 剩下单个裸数字
        def one_p(m):
            return keep(u"第 %s 页" % m.group(1))
        t = re.sub(r"(?<![\dA-Za-z@])(\d{1,4})(?![\dA-Za-z@])", one_p, t)

    elif kind == u"date":
        # 日期句：D-D 一律读成「M月D日」，不许读成范围
        def dt(m):
            return keep(u"%d月%d日" % (int(m.group(1)), int(m.group(2))), u"日")
        t = DATE_RE.sub(dt, t)
        # 斜杠串：紧跟「…日」的是同月日（12月16日/17/18）；否则是题号／编号（05/06/08/09）
        def slash_d(m):
            nums = [x.strip() for x in m.group(1).split(u"/") if x.strip()]
            before = m.string[max(0, m.start() - 8):m.start()]
            same_month = (u"日" in before) or (u"月" in before)
            if same_month:
                return keep(u"、".join(u"%s 日" % n for n in nums))
            return keep(u"、".join(u"%s 号" % n for n in nums))
        t = SLASH_RUN.sub(slash_d, t)

    else:
        def rng_o(m):
            return keep(u"%s 到 %s" % (m.group(1), m.group(2)))
        t = RANGE_RE.sub(rng_o, t)

        def slash_o(m):
            nums = [x.strip() for x in m.group(1).split(u"/") if x.strip()]
            return keep(u"、".join(u"%s 号" % n for n in nums))
        t = SLASH_RUN.sub(slash_o, t)

        def bare_o(m):
            nums = [x.strip() for x in m.group(1).split(u"、") if x.strip()]
            return keep(u"、".join(u"%s 号" % n for n in nums))
        t = BARE_RUN.sub(bare_o, t)

    t = restore_ids(t, ids)
    for i, v in enumerate(hold):
        t = re.sub(r"@@H%d[^@]*@@" % i, v.replace(u"\\", u"\\\\"), t)
    t = t.replace(u"/", u"、").replace(u" 、", u"、").replace(u"、 ", u"、")
    return t


def split_sentences(line):
    parts = re.split(u"([；;。])", line)
    out, buf = [], u""
    for p in parts:
        if p in (u"；", u";", u"。", u""):
            if buf.strip():
                out.append(buf.strip())
            buf = u""
        else:
            buf += p
    if buf.strip():
        out.append(buf.strip())
    return out


def main():
    if has_flag("--rules"):
        print(u"=== 播报整理 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    text = arg("--text")
    fp = arg("--file")
    if fp:
        if not os.path.exists(fp):
            print(u"找不到文件：%s" % fp)
            return 3
        text = rd(fp)
    if not text:
        print(u"用法：--text \"...\" 或 --file <路径> 或 --rules")
        return 2

    print(u"=== 播报稿（%s）===" % VERSION)
    total = 0
    for raw in text.split("\n"):
        if not raw.strip():
            continue
        if raw.strip().startswith(u"|"):
            continue          # 表格行不念，画面看
        hint = u"plain"
        for sent in split_sentences(raw):
            k = kind_of(sent)
            if k != u"plain":
                hint = k
            fixed = fix_sentence(sent, hint)
            print(u"- " + fixed)
        m = re.search(u"(\\d+)\\s*条", raw)
        if m:
            total += int(m.group(1))
    print(u"")
    print(u"—— 口播摘要（照这行念）——")
    if total:
        print(u"一共 %d 条；分几批、哪天、每批几条哪几科，照上面各行念；没写日期的念「待定」。" % total)
    else:
        print(u"条数没标；照上面各行念，遇到「待定」就念待定。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
