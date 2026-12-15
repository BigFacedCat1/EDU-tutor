# -*- coding: utf-8 -*-
"""
编号迁移.py —— R2.6.15「一题一号、四前缀隔离」的老数据迁移器

VERSION: R1（2026-12-13）
RULES:
R01 前缀只管窗：HL（课堂答疑）／RJ（晚间日检）／ZY（周月检）／XK（校考分析）
R02 号形三段：前缀-月日-当日流水，如 HL-1214-01；第三段是本窗当天第几条，不是卷内题号
R03 已有合规号一律不动（幂等）：形如 ^(HL|RJ|ZY|XK)-\\d{4}-\\d{2,3}$
R04 旧号（HL-03 / 无前缀号 / 别的格式）按「来源」列分配前缀，按「录入时间」补月日
R05 流水按（前缀+月日）分组续号：取组内已用最大流水 +1，不与他人抢号
R06 录入时间为空的行按该文件修改日期补月日，并在迁移表「依据」列写明，不静默臆造
R07 深度层「关联轻量记录」列里的旧号同步替换成新号，不断链
R08 迁移留痕写 学情台账/_编号迁移表.md（旧号→新号）；已记录过的组合不重复追加
R09 只碰「文件名含错题」的 csv；其它 csv、pdf、图片一律不读不写
R10 默认预演（--apply 才写盘）；编码按 utf-8-sig → utf-8 → gbk 依次试，写回沿用原编码

用法：
  python scripts\\编号迁移.py --ledger "〈学情台账路径〉"            # 预演
  python scripts\\编号迁移.py --ledger "〈学情台账路径〉" --apply     # 真跑
  python scripts\\编号迁移.py --rules                                # 看规则
"""
import os
import re
import sys
import csv
import io
import datetime

# Windows 默认编码（cp936）编不了 ㊳㊴ 这类符号，先锁 UTF-8，编码不对就替换
for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
RULES = [
    ("R01", "前缀只管窗：HL（课堂答疑）／RJ（晚间日检）／ZY（周月检）／XK（校考分析）；HL 是沿用的老标头，不再解释成别的词"),
    ("R02", "号形三段：前缀-月日-当日流水，如 HL-1214-01；第三段是本窗当天第几条，不是卷内题号"),
    ("R03", "已有合规号一律不动（幂等）：^(HL|RJ|ZY|XK)-[0-9]{4}-[0-9]{2,3}$"),
    ("R04", "旧号按「来源」列分配前缀，按「录入时间」补月日"),
    ("R05", "流水按（前缀+月日）分组续号：组内已用最大流水 +1"),
    ("R06", "录入时间为空按文件修改日期补月日，迁移表「依据」列写明，不静默臆造"),
    ("R07", "深度层「关联轻量记录」里的旧号同步替换成新号"),
    ("R08", "留痕写 学情台账/_编号迁移表.md，已记录过的组合不重复追加"),
    ("R09", "只碰文件名含「错题」的 csv"),
    ("R10", "默认预演；编码 utf-8-sig→utf-8→gbk 依次试，写回沿用原编码"),
]

ID_RE = re.compile(r"^(HL|RJ|ZY|XK)-(\d{4})-(\d{2,3})$")
OLD_PREFIX_RE = re.compile(r"^(HL|RJ|ZY|XK)-(\d{1,3})$")
ANY_CODE_RE = re.compile(r"^(HL|RJ|ZY|XK)-[0-9]{1,4}(-[0-9]{1,4}){0,2}$")
DATE_PATS = [
    re.compile(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})"),
    re.compile(r"(\d{1,2})[-/月](\d{1,2})"),
]

ID_COL_NAMES = [u"记录编号", u"编号", u"错题编号", u"题号编号"]
SRC_COL_NAMES = [u"来源"]
TIME_COL_NAMES = [u"录入时间", u"登记时间", u"录入日期"]
DEP_COL_NAMES = [u"关联轻量记录", u"关联轻量层", u"轻量记录编号"]


def rd_text(p):
    raw = open(p, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8"


def find_col(header, names):
    for i, h in enumerate(header):
        hh = (h or "").strip().strip(u"\ufeff")
        for n in names:
            if n in hh:
                return i
    return -1


def mmdd_from(s):
    s = s or ""
    for pat in DATE_PATS:
        m = pat.search(s)
        if not m:
            continue
        g = m.groups()
        if len(g) == 3:
            mo, da = int(g[1]), int(g[2])
        else:
            mo, da = int(g[0]), int(g[1])
        if 1 <= mo <= 12 and 1 <= da <= 31:
            return "%02d%02d" % (mo, da)
    return ""


def prefix_from_src(src, old_prefix=""):
    s = src or ""
    # 顺序要紧：校考先判，否则「月考」里的「月」会被当成周月检
    if u"校考" in s or u"考卷" in s or u"月考" in s or u"期中" in s or u"期末" in s \
            or u"测验" in s or u"小测" in s:
        return "XK", u"来源=校考"
    if u"答疑" in s or u"课堂" in s or u"回炉" in s:
        return "HL", u"来源=答疑"
    if u"日检" in s or u"晚间" in s:
        return "RJ", u"来源=日检"
    if u"周" in s or u"月" in s:
        return "ZY", u"来源=周月检"
    if old_prefix:
        return old_prefix, u"沿用原前缀"
    return "HL", u"来源空，默认归课堂答疑"


def scan_files(ledger):
    out = []
    for dp, dns, fns in os.walk(ledger):
        if os.path.basename(dp).startswith("_升级快照") or os.path.basename(dp).startswith("_快照"):
            continue
        for fn in fns:
            if fn.lower().endswith(".csv") and u"错题" in fn:
                out.append(os.path.join(dp, fn))
    return sorted(out)


def main():
    args = sys.argv[1:]
    if "--rules" in args:
        print(u"=== 编号迁移器 %s · 全部规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    ledger = ""
    for i, a in enumerate(args):
        if a == "--ledger" and i + 1 < len(args):
            ledger = args[i + 1]
    apply_ = "--apply" in args
    if not ledger or not os.path.isdir(ledger):
        print(u"没找到学情台账目录：%s" % (ledger or u"（未给 --ledger）"))
        return 2

    files = scan_files(ledger)
    if not files:
        print(u"没找到「错题*.csv」，跳过")
        return 0

    print(u"=== 编号迁移器 %s（%s）===" % (VERSION, u"真跑" if apply_ else u"预演，不写盘"))
    total_fix = total_ok = 0
    mapping = {}          # 旧号 -> 新号（本次）
    mig_rows = []         # 迁移表新增行
    deep_files = []       # (path, enc, rows, header, dep_idx)

    for path in files:
        txt, enc = rd_text(path)
        rows = list(csv.reader(io.StringIO(txt)))
        if not rows:
            continue
        file_fix = 0
        header = rows[0]
        id_idx = find_col(header, ID_COL_NAMES)
        src_idx = find_col(header, SRC_COL_NAMES)
        time_idx = find_col(header, TIME_COL_NAMES)
        if id_idx < 0 and find_col(header, DEP_COL_NAMES) >= 0:
            # 这是深度层（只有「关联轻量记录」），不插编号列
            deep_files.append((path, enc, rows, header))
            continue
        if id_idx < 0:
            # 没有编号列：插到第一列，插完必须重算列索引（否则来源/录入时间全部错一格）
            header.insert(0, u"记录编号")
            for r in rows[1:]:
                r.insert(0, "")
            id_idx = 0
            src_idx = find_col(header, SRC_COL_NAMES)
            time_idx = find_col(header, TIME_COL_NAMES)
        fdate = datetime.date.fromtimestamp(os.path.getmtime(path)).strftime("%m%d")

        used = {}
        for r in rows[1:]:
            v = (r[id_idx] if id_idx < len(r) else "").strip()
            m = ID_RE.match(v)
            if m:
                key = (m.group(1), m.group(2))
                used[key] = max(used.get(key, 0), int(m.group(3)))

        for n, r in enumerate(rows[1:], start=2):
            while len(r) <= id_idx:
                r.append("")
            cur = (r[id_idx] or "").strip()
            if ID_RE.match(cur):
                total_ok += 1
                continue
            src = r[src_idx] if (0 <= src_idx < len(r)) else ""
            tval = r[time_idx] if (0 <= time_idx < len(r)) else ""
            old_prefix = ""
            m0 = OLD_PREFIX_RE.match(cur)
            if m0:
                old_prefix = m0.group(1)
            prefix, why = prefix_from_src(src, old_prefix)
            d = mmdd_from(tval)
            if d:
                why += u"，日期=录入时间"
            else:
                d = fdate
                why += u"，日期=文件日期（录入时间空）"
            key = (prefix, d)
            used[key] = used.get(key, 0) + 1
            new = "%s-%s-%02d" % (prefix, d, used[key])
            r[id_idx] = new
            if cur:
                mapping[cur] = new
            mig_rows.append((os.path.basename(path), str(n), cur or u"（空）", new, why))
            total_fix += 1
            file_fix += 1

        if file_fix and apply_:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            for r in rows:
                w.writerow(r)
            with io.open(path, "w", encoding=enc, newline="") as f:
                f.write(buf.getvalue())
        deep_files.append((path, enc, rows, header))

    # 深度层引用替换
    deep_fix = 0
    for path, enc, rows, header in deep_files:
        dep_idx = find_col(header, DEP_COL_NAMES)
        if dep_idx < 0:
            continue
        f_fix = 0
        for r in rows[1:]:
            if dep_idx >= len(r):
                continue
            v = (r[dep_idx] or "").strip()
            if v in mapping:
                r[dep_idx] = mapping[v]
                f_fix += 1
                deep_fix += 1
        if f_fix and apply_:
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            for r in rows:
                w.writerow(r)
            with io.open(path, "w", encoding=enc, newline="") as f:
                f.write(buf.getvalue())

    print(u"错题库     : 合规 %d 条（幂等未动），本次迁移 %d 条" % (total_ok, total_fix))
    if deep_fix:
        print(u"深度层     : 关联编号同步 %d 处" % deep_fix)
    if not total_fix and not deep_fix:
        print(u"结论       : 全是合规号，没动任何一行")
        return 0

    if apply_:
        mp = os.path.join(ledger, u"_编号迁移表.md")
        head = (u"# 错题记录编号迁移表（R2.6.15 起：一题一号，四前缀隔离）\n\n"
                u"| 迁移日期 | 文件 | 行号 | 旧号 | 新号 | 依据 |\n|---|---|---|---|---|---|\n")
        old = rd_text(mp)[0] if os.path.exists(mp) else head
        if u"| 迁移日期 |" not in old:
            old = head + old
        today = datetime.date.today().strftime("%Y-%m-%d")
        add = []
        for fn, ln, o, nw, why in mig_rows:
            line = u"| %s | %s | %s | %s | %s | %s |" % (today, fn, ln, o, nw, why)
            if line not in old:
                add.append(line)
        if add:
            with io.open(mp, "w", encoding="utf-8", newline="\n") as f:
                f.write(old.rstrip("\n") + "\n" + "\n".join(add) + "\n")
            print(u"留痕       : %s（+%d 行）" % (u"_编号迁移表.md", len(add)))
    else:
        print(u"预演       : 真跑加 --apply；会写 _编号迁移表.md 并改 csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
