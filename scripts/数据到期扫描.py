# -*- coding: utf-8 -*-
"""edu-tutor 数据到期扫描与清理回执
VERSION: R1（R2.8.0，2026-12-15）
为什么有它：第 34 条写了留存期（S 档至本学年结束、D 档至开学后 30 天、中考后 90 天内删），
但没人定时去看——结果「该删的」一直躺在台账里，隐私承诺变成一句空话。
本脚本只做扫描与回执，**默认一条都不删**：
  --scan   扫出错过了留存期的条目，出《数据到期清单》（带依据列，家长能自己核）
  --clean  出《清理回执》，逐条列出「可删 N 条」，仍然不删
  --clean --apply  才真动手：把原表先备份，再把到期行移到 _待删-日期/（可恢复，不硬删）
用法：
  python scripts\\数据到期扫描.py --scan  --ledger "D:\\学情台账"
  python scripts\\数据到期扫描.py --clean --ledger "D:\\学情台账" [--apply]
  python scripts\\数据到期扫描.py --status --ledger "D:\\学情台账"
  python scripts\\数据到期扫描.py --zhongkao 2027-06-20 --scan --ledger "D:\\学情台账"
  python scripts\\数据到期扫描.py --rules / --selftest
退出码：0 正常｜2 有到期条目未处理（提醒用）｜3 参数错
"""
import io, os, sys, csv, shutil, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
TODAY = datetime.date.today()

def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default

def flag(n):
    return n in sys.argv

def w(p, t):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)

def parse_date(s):
    """能认 2026-12-14 / 2026/12/14 / 2026.12.14 / 12月14日 / 20261214。认不出返回 None。"""
    s = (s or u"").strip()
    if not s:
        return None
    s = s.replace(u"年", u"-").replace(u"月", u"-").replace(u"日", u"").replace(u".", u"-").replace(u"/", u"-")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y%m%d", "%m-%d"):
        try:
            d = datetime.datetime.strptime(s, fmt).date()
            if fmt == "%m-%d":
                d = d.replace(year=TODAY.year)
            return d
        except Exception:
            continue
    return None

def school_year_end(d):
    """S 档：到本学年结束（学年 9/1 起，次年 8/31 止）。"""
    y = d.year if d.month >= 9 else d.year - 1
    return datetime.date(y + 1, 8, 31)

def d_due(d):
    """D 档：开学后 30 天。暑假条目→当年 9/30；寒假条目→当年 3/30；其余按学年末。"""
    if d.month in (7, 8):
        return datetime.date(d.year, 9, 30)
    if d.month in (1, 2):
        return datetime.date(d.year, 3, 30)
    return school_year_end(d)

def find_col(head, names):
    for n in names:
        for i, h in enumerate(head):
            if h.strip() == n:
                return i
    return -1

def scan_csv(path, kind, zk=None):
    """返回 [(行号, 编号或出处, 日期, 到期日, 依据)]"""
    out = []
    if not os.path.exists(path):
        return out
    with io.open(path, "r", encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    if len(rows) < 2:
        return out
    head = rows[0]
    i_date = find_col(head, [u"录入时间", u"日期"])
    i_no = find_col(head, [u"记录编号", u"具体出处", u"题号"])
    i_state = find_col(head, [u"掌握状态"])
    for k, r in enumerate(rows[1:], start=2):
        if not any(x.strip() for x in r):
            continue
        raw = r[i_date] if 0 <= i_date < len(r) else u""
        d = parse_date(raw)
        if not d:
            continue
        st = (r[i_state] if 0 <= i_state < len(r) else u"").strip()
        if st in (u"已稳", u"已核销"):
            continue  # 已稳/已核销的题不按时限清，保留作长期追踪
        if zk:
            due = zk + datetime.timedelta(days=90)
            why = u"中考后 90 天"
        elif kind == "S":
            due = school_year_end(d)
            why = u"S 档至本学年结束"
        else:
            due = d_due(d)
            why = u"D 档至开学后 30 天"
        if due < TODAY:
            no = (r[i_no] if 0 <= i_no < len(r) else u"第%d行" % k) or (u"第%d行" % k)
            out.append((k, no.strip() or u"第%d行" % k, d.isoformat(), due.isoformat(), why))
    return out

def collect(led, zk):
    tasks = []
    s1 = os.path.join(led, u"S卷-学期", u"错题库-S.csv")
    d1 = os.path.join(led, u"D卷-假期", u"错题库-D.csv")
    tasks.append((s1, "S"))
    tasks.append((d1, "D"))
    res = []
    for p, kind in tasks:
        for row in scan_csv(p, kind, zk):
            res.append((p,) + row)
    return res

def do_scan(led, zk, clean=False, apply_=False):
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % led)
        return 3
    res = collect(led, zk)
    ts = TODAY.strftime("%Y%m%d")
    if not clean:
        p = os.path.join(led, u"_数据到期清单-%s.md" % ts)
        if not res:
            body = (u"# 数据到期清单（%s）\n\n> 没有条目超过留存期。\n" % TODAY.isoformat())
            w(p, body)
            print(u"没有到期条目。清单已写：%s" % p)
            return 0
        L = [u"# 数据到期清单（%s）" % TODAY.isoformat(), u"",
             u"> 依据第 34 条⑧：S 档至本学年结束、D 档至开学后 30 天、中考后 90 天内删。",
             u"> 本单只列不删。要出清理回执跑 `--clean`，要真清跑 `--clean --apply`。", u"",
             u"| 文件 | 行 | 编号/出处 | 日期 | 到期日 | 依据 |", u"|---|---|---|---|---|---|"]
        for pth, row, no, d, due, why in res:
            L.append(u"| %s | %d | %s | %s | %s | %s |" % (
                os.path.basename(pth), row, no, d, due, why))
        L += [u"", u"合计 **%d 条**超过留存期。" % len(res), u""]
        w(p, u"\n".join(L))
        print(u"到期 %d 条｜清单：%s" % (len(res), p))
        return 2
    # ---- 清理回执 ----
    rp = os.path.join(led, u"_清理回执-%s.md" % ts)
    L = [u"# 清理回执（%s）" % TODAY.isoformat(), u"",
         u"- 脚本版本：%s" % VERSION,
         u"- 台账：%s" % os.path.abspath(led),
         u"- 可删条目：%d 条" % len(res), u""]
    if res:
        L += [u"| 文件 | 行 | 编号/出处 | 日期 | 到期日 |", u"|---|---|---|---|---|"]
        for pth, row, no, d, due, why in res:
            L.append(u"| %s | %d | %s | %s | %s |" % (os.path.basename(pth), row, no, d, due))
        L.append(u"")
    if apply_ and res:
        moved = []
        by_file = {}
        for pth, row, no, d, due, why in res:
            by_file.setdefault(pth, []).append(row)
        for pth, rows in by_file.items():
            bak = os.path.join(led, u"_待删-%s" % ts, u"原表备份", os.path.basename(pth))
            if not os.path.isdir(os.path.dirname(bak)):
                os.makedirs(os.path.dirname(bak))
            shutil.copy2(pth, bak)
            with io.open(pth, "r", encoding="utf-8-sig", newline="") as f:
                all_rows = list(csv.reader(f))
            head, keep, moved_rows = all_rows[0], [], []
            for i, r in enumerate(all_rows[1:], start=2):
                if i in rows:
                    moved_rows.append(r)
                else:
                    keep.append(r)
            with io.open(pth, "w", encoding="utf-8", newline="") as f:
                cw = csv.writer(f, lineterminator="\n")
                cw.writerow(head)
                cw.writerows(keep)
            mv = os.path.join(led, u"_待删-%s" % ts, os.path.basename(pth))
            with io.open(mv, "w", encoding="utf-8", newline="") as f:
                cw = csv.writer(f, lineterminator="\n")
                cw.writerow(head)
                cw.writerows(moved_rows)
            moved.append((os.path.basename(pth), len(moved_rows)))
        L += [u"## 执行结果（--apply）", u""]
        for name, n in moved:
            L.append(u"- %s：移出 %d 行 → `_待删-%s/`（原表已备份，可整表退回）" % (name, n, ts))
        L += [u"", u"> 不是硬删：默认存 30 天，家长确认没问题再把 `_待删-%s/` 整个删掉。" % ts, u""]
    else:
        L += [u"## 结果", u"",
              u"本次**未动任何文件**。确认要清就跑：", u"",
              u"```", u"python scripts\\数据到期扫描.py --clean --apply --ledger \"%s\"" % os.path.abspath(led),
              u"```", u""]
    w(rp, u"\n".join(L))
    print(u"检索到 %d 条可删｜回执：%s" % (len(res), rp))
    return 0 if not res else (0 if apply_ else 2)

def do_status(led):
    print(u"=== 数据到期状态 ===")
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % (led or u"（未指定）"))
        return 3
    best, bt = None, 0
    for fn in os.listdir(led):
        if fn.startswith(u"_数据到期清单-") or fn.startswith(u"_清理回执-"):
            p = os.path.join(led, fn)
            if os.path.getmtime(p) > bt:
                best, bt = p, os.path.getmtime(p)
    if not best:
        print(u"  从没扫过：跑 --scan 先看一眼有多少条到期")
        return 2
    days = (datetime.datetime.now() - datetime.datetime.fromtimestamp(bt)).days
    print(u"  上次扫描：%s（%d 天前）" % (os.path.basename(best), days))
    if days > 30:
        print(u"  ⚠ 超过 30 天没扫了：到期数据会一直堆着")
        return 2
    return 0

def do_rules():
    print(u"=== 数据到期扫描 %s · 规则清单 ===" % VERSION)
    for t in [
        u"R01 S 档：留存到本学年结束（8 月 31 日）。",
        u"R02 D 档：开学后 30 天（暑假条目→9/30，寒假条目→3/30）。",
        u"R03 中考后：给了 --zhongkao 就按「中考日 + 90 天」统一到期。",
        u"R04 「已稳」「已核销」的题不按时限清，留作长期追踪。",
        u"R05 默认只扫不删；--clean 只出回执；--clean --apply 才动手，且先备份原表。",
        u"R06 移出的行进 _待删-日期/，可整表退回，30 天后由家长自己删。",
        u"R07 清单与回执带「依据」列，家长能自己核，不靠 AI 一句话。",
        u"R08 读 CSV 用 utf-8-sig，兼容 Excel 存出来的带 BOM 文件。",
    ]:
        print(u"  " + t)
    return 0

def do_selftest():
    print(u"=== 数据到期扫描 %s · 自测 ===" % VERSION)
    import tempfile
    bad = 0
    tmp = tempfile.mkdtemp(prefix="edu-tutor-dx-")
    led = os.path.join(tmp, u"学情台账")
    os.makedirs(os.path.join(led, u"S卷-学期"))
    os.makedirs(os.path.join(led, u"D卷-假期"))
    head = u"科目,具体出处,掌握状态,录入时间"
    old = (TODAY - datetime.timedelta(days=800)).isoformat()
    new = (TODAY - datetime.timedelta(days=3)).isoformat()
    w(os.path.join(led, u"S卷-学期", u"错题库-S.csv"),
      head + u"\n数学,第1题,在学," + old + u"\n数学,第2题,在学," + new + u"\n语文,第3题,已稳," + old + u"\n")
    w(os.path.join(led, u"D卷-假期", u"错题库-D.csv"), head + u"\n英语,第4题,在学," + old + u"\n")
    try:
        res = collect(led, None)
        ok1 = len(res) == 2  # 老 S 一条 + 老 D 一条；已稳与近期的都不算
        print(u"  [1] 到期判定：%s  应 2 实 %d" % (u"PASS" if ok1 else u"FAIL", len(res)))
        bad += 0 if ok1 else 1

        rc = do_scan(led, None)
        ok2 = rc == 2
        print(u"  [2] 只扫不删：%s  rc=%d" % (u"PASS" if ok2 else u"FAIL", rc))
        bad += 0 if ok2 else 1

        before = io.open(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), encoding="utf-8").read()
        rc2 = do_scan(led, None, clean=True)
        after = io.open(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), encoding="utf-8").read()
        ok3 = rc2 == 2 and before == after
        print(u"  [3] 回执不动文件：%s  %s" % (u"PASS" if ok3 else u"FAIL",
                                              u"原表未变" if before == after else u"原表被改了"))
        bad += 0 if ok3 else 1

        rc3 = do_scan(led, None, clean=True, apply_=True)
        after2 = io.open(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), encoding="utf-8").read()
        ok4 = rc3 == 0 and (u"第1题" not in after2) and (u"第2题" in after2)
        print(u"  [4] apply 只移到期行：%s  %s" % (u"PASS" if ok4 else u"FAIL",
                                                  u"到期行移出、其余保留" if ok4 else u"行数不对"))
        bad += 0 if ok4 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2

def main():
    if flag("--rules"):
        return do_rules()
    if flag("--selftest"):
        return do_selftest()
    led = arg("--ledger", u"") or u""
    zkraw = arg("--zhongkao", u"") or u""
    zk = parse_date(zkraw) if zkraw else None
    if flag("--scan"):
        return do_scan(led, zk)
    if flag("--clean"):
        return do_scan(led, zk, clean=True, apply_=flag("--apply"))
    if flag("--status"):
        return do_status(led)
    print(u"用法：--scan｜--clean [--apply]｜--status，都要带 --ledger；另有 --zhongkao YYYY-MM-DD｜--rules｜--selftest")
    return 3

if __name__ == "__main__":
    sys.exit(main())