# -*- coding: utf-8 -*-
"""edu-tutor 升级前同步与备份门禁
VERSION: R1（R2.9.8，2026-12-16）

它防什么事故：
  覆盖升级只换技能目录的文件。若本地台账里有「已登记但没推飞书」的错题，或根本没备份，
  一旦升级过程或云实例出意外，最近的学习数据可能找不回——R2.9.3 真机就发现过
  本地比飞书多 7 行（HL-1214-01~06、HL-1215-01）。本脚本在覆盖动手前强制回答三件事：
    1) 本地台账有没有一份可用备份？
    2) 本地错题/考卷与飞书是否对齐（缺行、冲突、飞书多出）？
    3) 现在能不能安全进入覆盖升级？

诚实边界（与 升级核对.py 同一原则）：
  独立脚本读不到飞书。飞书实况由系统规则窗的 agent 用连接器回读后，经 --readback <json>
  传入；没传回读就标 pending，绝不把本地清单冒充成云端实况。
  自动补推飞书这一动作仍由 agent 经连接器做，脚本只出「待追加清单」并核对回读结果。

readback 文件结构（schema edu-preupgrade-readback/v1）：
  {
    "schema": "edu-preupgrade-readback/v1",
    "feishu_available": true,
    "read_at": "2026-12-16T09:40:00",
    "table2_ids": ["HL-1203-01", "..."],
    "table4_ids": ["KJ-2026秋-数学-校考期中-001"],
    "conflicts": [{"id": "HL-1203-02", "reason": "掌握状态与本地不一致"}]
  }

用法：
  python scripts\\升级前同步.py --ledger "<学情台账>"
  python scripts\\升级前同步.py --ledger "<台账>" --readback "<回读.json>"
  python scripts\\升级前同步.py --ledger "<台账>" --ensure-backup --to "<备份目标>" [--password 口令]
  python scripts\\升级前同步.py --json
  python scripts\\升级前同步.py --rules / --selftest
退出码：0 ready（已备份且对齐，可升级）／2 blocked（冲突/缺行/无备份/飞书不可用）
        ／3 pending（待平台回读）
"""
import io, os, sys, csv, json, subprocess, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
REPORT_SCHEMA = "edu-preupgrade-report/v1"
READBACK_SCHEMA = "edu-preupgrade-readback/v1"
STATE_NAME = u"_升级前同步报告.json"
CARD_NAME = u"_实例身份卡.json"
BACKUP_DIR = u"_备份"
BACKUP_MANIFEST = u"_备份manifest.json"
ID_COL_NAMES = [u"记录编号", u"编号", u"错题编号", u"题号编号"]
ERROR_CSVS = [
    [u"S卷-学期", u"错题库-S.csv"],
    [u"D卷-假期", u"错题库-D.csv"],
]
PAPER_DIRS = [u"校考六维", os.path.join(u"S卷-学期", u"校考档案")]

RULES = [
    ("P01", "覆盖升级动手前必过本门禁：备份已做、本地与飞书对齐，缺一不进入覆盖"),
    ("P02", "脚本读不到飞书：云端实况只认 --readback，没传回读标 pending，不假装读云"),
    ("P03", "只补「飞书缺的号」（本地有、飞书无），由 agent 经连接器追加，脚本不直接写飞书"),
    ("P04", "同号内容冲突立即阻断、标冲突待裁交窗6，禁止自动覆盖；错题「飞书多出」同样阻断"),
    ("P05", "飞书不可用/未授权：如实报 blocked、仅做本地备份，待推清单交人，不谎报已同步"),
    ("P06", "无备份即阻断；给 --ensure-backup 时自动调 备份.py 落一份，rc 0/2 均算备份已建"),
    ("P07", "报告落包外台账 _升级前同步报告.json，含待追加/冲突/备份状态，可被脚本读取"),
    ("P08", "退出码唯一：0 ready、2 blocked、3 pending，调用方只认退出码与报告 status"),
    ("P09", "本地执行副本不建考卷 CSV（飞书主数据模式，第52条）：考卷以飞书表4 为准、「飞书多出」不阻断但留清单，考卷冲突仍阻断"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        elif a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LEDGER = arg("--ledger", "") or arg("--led", "")
READBACK_P = arg("--readback", "")
BACKUP_TO = arg("--to", "")
PASSWORD = arg("--password", "")
MEDIA = arg("--media", "internal")
ENSURE_BACKUP = "--ensure-backup" in sys.argv
AS_JSON = "--json" in sys.argv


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


def find_col(header, candidates):
    for name in candidates:
        if name in header:
            return header.index(name)
    return -1


def read_csv_ids(path):
    """读一个错题 csv，返回记录号集合（兼容老列名）。文件不存在返回空集。"""
    out = set()
    if not os.path.exists(path):
        return out
    try:
        with io.open(path, "r", encoding="utf-8-sig", newline="") as f:
            rdr = csv.reader(f)
            rows = list(rdr)
    except Exception:
        return out
    if not rows:
        return out
    header = rows[0]
    idx = find_col(header, ID_COL_NAMES)
    if idx < 0:
        return out
    for r in rows[1:]:
        if idx < len(r):
            v = r[idx].strip()
            if v:
                out.add(v)
    return out


def local_error_ids(ledger):
    ids, sources = set(), []
    for parts in ERROR_CSVS:
        p = os.path.join(ledger, *parts)
        got = read_csv_ids(p)
        if got:
            sources.append({u"文件": os.path.join(*parts), u"条数": len(got)})
        ids |= got
    return sorted(ids), sources


def read_paper_ids_from_csv(path):
    out = set()
    if not os.path.exists(path):
        return out
    try:
        with io.open(path, "r", encoding="utf-8-sig", newline="") as f:
            rdr = csv.reader(f)
            rows = list(rdr)
    except Exception:
        return out
    if not rows:
        return out
    header = rows[0]
    idx = find_col(header, [u"考卷编号", u"考卷", u"编号"])
    if idx < 0:
        return out
    for r in rows[1:]:
        if idx < len(r):
            v = r[idx].strip()
            if v.startswith("KJ-"):
                out.add(v)
    return out


def local_paper_ids(ledger):
    ids = set()
    for d in PAPER_DIRS:
        base = os.path.join(ledger, d)
        if not os.path.isdir(base):
            continue
        for dp, _dns, fns in os.walk(base):
            for fn in fns:
                if fn.lower().endswith(".csv"):
                    ids |= read_paper_ids_from_csv(os.path.join(dp, fn))
    return sorted(ids)


def has_backup(ledger):
    """R2.9.4 起 _备份/ 留独立 manifest；或台账根有备份回执。返回 (是否有, 依据)。"""
    m = os.path.join(ledger, BACKUP_DIR, BACKUP_MANIFEST)
    if os.path.exists(m):
        return True, m
    if os.path.isdir(ledger):
        for fn in os.listdir(ledger):
            if fn.startswith(u"_备份回执-") and fn.endswith(".md"):
                return True, os.path.join(ledger, fn)
    return False, u""


def run_backup(ledger, to, password, media):
    """调 备份.py 落一份。rc 0=灾难恢复级、2=非灾难恢复但包已建，两者都算备份已建。"""
    script = os.path.join(ROOT, u"scripts", u"备份.py")
    if not os.path.exists(script):
        return False, u"找不到 备份.py：%s" % script
    cmd = [sys.executable, script, "--backup", "--to", to,
           "--ledger", ledger, "--media", media]
    if password:
        cmd += ["--password", password]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180)
    except Exception as e:
        return False, u"调备份脚本异常：%s" % e
    if r.returncode in (0, 2):
        return True, (u"备份.py rc=%d" % r.returncode)
    return False, u"备份.py rc=%d：%s" % (r.returncode,
                                       (r.stdout or r.stderr or "").strip()[-160:])


def load_readback(path):
    txt = rd(path)
    if not txt:
        return None
    try:
        return json.loads(txt)
    except Exception:
        return None


def compare_sets(local_ids, feishu_ids, conflict_ids):
    local_set, feishu_set = set(local_ids), set(feishu_ids)
    return {
        u"待追加": sorted(local_set - feishu_set),       # 本地有、飞书无
        u"飞书多出": sorted(feishu_set - local_set),     # 飞书有、本地无
        u"冲突": sorted(set(conflict_ids)),
    }


def instance_id(ledger):
    card = rd(os.path.join(ledger, CARD_NAME))
    if card:
        try:
            return json.loads(card).get("instance_id", u"")
        except Exception:
            return u""
    return u""


def build_report(ledger=None, readback_p=None, ensure_backup=None,
                 backup_to=None, password=None, media=None):
    ledger = LEDGER if ledger is None else ledger
    readback_p = READBACK_P if readback_p is None else readback_p
    ensure_backup = ENSURE_BACKUP if ensure_backup is None else ensure_backup
    backup_to = BACKUP_TO if backup_to is None else backup_to
    password = PASSWORD if password is None else password
    media = MEDIA if media is None else media

    local_err, err_src = local_error_ids(ledger)
    local_papers = local_paper_ids(ledger)
    rb = load_readback(readback_p)

    report = {
        u"schema": REPORT_SCHEMA,
        u"script_version": VERSION,
        u"instance_id": instance_id(ledger),
        u"generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        u"ledger": ledger or "",
        u"local": {
            u"错题记录号": local_err,
            u"错题数": len(local_err),
            u"来源": err_src,
            u"考卷编号": local_papers,
        },
        u"readback_used": bool(rb),
        u"blocking_issues": [],
        u"sync": {},
        u"backup": {},
    }

    # ---- 备份门禁 ----
    backed, basis = has_backup(ledger)
    if not backed and ensure_backup and backup_to:
        ok, note = run_backup(ledger, backup_to, password, media)
        backed, basis = ok, note
    report[u"backup"] = {u"已备份": backed, u"依据": basis}
    if not backed:
        if ensure_backup and not backup_to:
            report[u"blocking_issues"].append(u"自动备份缺 --to 目标，无法落备份")
        else:
            report[u"blocking_issues"].append(
                u"没有可用备份：先跑 备份.py --backup --to \"〈目标〉\" --ledger \"%s\"" % ledger)

    # ---- 同步门禁 ----
    if rb is None:
        report[u"status"] = "pending"
        report[u"sync"][u"note"] = u"待系统窗 agent 回读飞书后用 --readback 传入"
        report[u"sync"][u"待回读"] = {u"错题": local_err, u"考卷": local_papers}
        return report

    if not rb.get("feishu_available", False):
        report[u"status"] = "blocked"
        report[u"sync"][u"feishu_available"] = False
        report[u"blocking_issues"].append(
            u"飞书连接器不可用/未授权：仅做本地备份，待推清单交人，未完成云端同步")
        report[u"sync"][u"待人工补推"] = {u"错题": local_err, u"考卷": local_papers}
        return report

    feishu_err = rb.get("table2_ids") or []
    cmp_err = compare_sets(local_err, feishu_err,
                           [c.get("id") for c in rb.get("conflicts", []) if c.get("id")])
    report[u"sync"][u"错题"] = cmp_err

    feishu_papers = rb.get("table4_ids")
    if feishu_papers is not None:
        paper_conflicts = [c.get("id") for c in rb.get("conflicts", [])
                           if c.get("id", "").startswith("KJ-")]
        paper_cmp = compare_sets(local_papers, feishu_papers, paper_conflicts)
        if not local_papers:
            # R2.9.10：本地执行副本不建考卷 CSV（飞书主数据模式，第 52 条），
            # 考卷以飞书表4 为准：保留清单与冲突，「飞书多出」不阻断，留可复核 note。
            paper_cmp[u"飞书考卷清单"] = sorted(feishu_papers)
            paper_cmp[u"飞书多出"] = []
            paper_cmp[u"note"] = (
                u"本地执行副本不建考卷 CSV，考卷以飞书表4 为准（共 %d 份）；冲突仍阻断"
                % len(feishu_papers))
        report[u"sync"][u"考卷"] = paper_cmp
    else:
        report[u"sync"][u"考卷"] = {u"note": u"回读未含 table4_ids，跳过考卷比对"}

    for kind in (u"错题", u"考卷"):
        seg = report[u"sync"].get(kind)
        if not isinstance(seg, dict):
            continue
        for key in (u"待追加", u"飞书多出", u"冲突"):
            for item in seg.get(key, []):
                report[u"blocking_issues"].append(u"%s %s：%s" % (kind, key, item))

    report[u"status"] = "blocked" if report[u"blocking_issues"] else "ready"
    return report


# ---------------- 回归集 ----------------
def w(p, t):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)


def run_selftest():
    print(u"=== 升级前同步门禁 回归集（%s）===" % VERSION)
    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="edu-tutor-preup-")
    bad = 0

    def chk(name, ok):
        print(u"案例 %s：%s" % (name, u"PASS" if ok else u"FAIL"))
        return 0 if ok else 1

    try:
        led = os.path.join(tmp, u"台账")
        os.makedirs(os.path.join(led, u"S卷-学期"))
        w(os.path.join(led, u"S卷-学期", u"错题库-S.csv"),
          u"记录编号,科目,掌握状态\nHL-1203-01,数学,短期通过\nHL-1203-02,数学,当堂通过\n")

        # 1) 无回读、无备份 → pending（退出码3）
        rep = build_report(ledger=led, readback_p="")
        bad += chk(u"1 无回读判 pending", rep[u"status"] == "pending"
                   and rep[u"local"][u"错题数"] == 2)

        # 2) 飞书缺行 + 无备份 → blocked，待追加含缺号
        rb = os.path.join(tmp, u"rb1.json")
        w(rb, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                          u"table2_ids": [u"HL-1203-01"], u"table4_ids": [],
                          u"conflicts": []}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb)
        seg = rep[u"sync"][u"错题"]
        ok = rep[u"status"] == "blocked" and seg[u"待追加"] == [u"HL-1203-02"] \
            and any(u"没有可用备份" in x for x in rep[u"blocking_issues"])
        bad += chk(u"2 飞书缺行且无备份阻断", ok)

        # 3) 造一份备份回执，再给完全对齐回读 → ready（退出码0）
        w(os.path.join(led, u"_备份回执-20261216-0900.md"), u"备份回执占位\n")
        rb2 = os.path.join(tmp, u"rb2.json")
        w(rb2, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                           u"table2_ids": [u"HL-1203-01", u"HL-1203-02"],
                           u"table4_ids": [], u"conflicts": []}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb2)
        bad += chk(u"3 已备份且对齐判 ready",
                   rep[u"status"] == "ready" and rep[u"backup"][u"已备份"])

        # 4) 飞书不可用 → blocked
        rb3 = os.path.join(tmp, u"rb3.json")
        w(rb3, json.dumps({u"schema": READBACK_SCHEMA,
                           u"feishu_available": False}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb3)
        bad += chk(u"4 飞书不可用阻断",
                   rep[u"status"] == "blocked"
                   and any(u"飞书连接器不可用" in x for x in rep[u"blocking_issues"]))

        # 5) 同号冲突 → blocked
        rb4 = os.path.join(tmp, u"rb4.json")
        w(rb4, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                           u"table2_ids": [u"HL-1203-01", u"HL-1203-02"],
                           u"table4_ids": [],
                           u"conflicts": [{u"id": u"HL-1203-02",
                                           u"reason": u"掌握状态不一致"}]}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb4)
        bad += chk(u"5 同号冲突阻断",
                   rep[u"status"] == "blocked"
                   and rep[u"sync"][u"错题"][u"冲突"] == [u"HL-1203-02"])

        # 6) 飞书多出本地没有 → blocked
        rb5 = os.path.join(tmp, u"rb5.json")
        w(rb5, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                           u"table2_ids": [u"HL-1203-01", u"HL-1203-02", u"HL-1203-03"],
                           u"table4_ids": [], u"conflicts": []}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb5)
        bad += chk(u"6 飞书多出阻断",
                   rep[u"status"] == "blocked"
                   and rep[u"sync"][u"错题"][u"飞书多出"] == [u"HL-1203-03"])

        # 7) 纯函数：集合差集方向正确
        c = compare_sets([u"a", u"b"], [u"b", u"c"], [])
        bad += chk(u"7 集合差集方向",
                   c[u"待追加"] == [u"a"] and c[u"飞书多出"] == [u"c"])

        # 8) 本地无考卷 CSV、飞书有考卷（飞书主数据模式，第52条）→ 不阻断判 ready
        rb6 = os.path.join(tmp, u"rb6.json")
        w(rb6, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                           u"table2_ids": [u"HL-1203-01", u"HL-1203-02"],
                           u"table4_ids": [u"KJ-2026秋-数学-校考期中-001"],
                           u"conflicts": []}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb6)
        pse = rep[u"sync"][u"考卷"]
        ok8 = rep[u"status"] == "ready" and pse[u"飞书多出"] == [] \
            and pse[u"飞书考卷清单"] == [u"KJ-2026秋-数学-校考期中-001"] \
            and bool(pse.get(u"note"))
        bad += chk(u"8 飞书主数据考卷不阻断", ok8)

        # 9) 同一模式下考卷冲突仍阻断（豁免不掩盖冲突）
        rb7 = os.path.join(tmp, u"rb7.json")
        w(rb7, json.dumps({u"schema": READBACK_SCHEMA, u"feishu_available": True,
                           u"table2_ids": [u"HL-1203-01", u"HL-1203-02"],
                           u"table4_ids": [u"KJ-2026秋-数学-校考期中-001"],
                           u"conflicts": [{u"id": u"KJ-2026秋-数学-校考期中-001",
                                           u"reason": u"考卷字段不一致"}]}, ensure_ascii=False))
        rep = build_report(ledger=led, readback_p=rb7)
        bad += chk(u"9 考卷冲突仍阻断",
                   rep[u"status"] == "blocked"
                   and rep[u"sync"][u"考卷"][u"冲突"] == [u"KJ-2026秋-数学-校考期中-001"])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过（9/9）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 升级前同步门禁 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    if not LEDGER or not os.path.isdir(LEDGER):
        print(u"台账目录不存在：%s" % (LEDGER or u"(未传 --ledger)"))
        return 2

    report = build_report()
    out = os.path.join(LEDGER, STATE_NAME)
    with io.open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))

    if AS_JSON:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(u"=== 升级前同步门禁 %s · 结论：%s ===" % (VERSION, report[u"status"]))
        bk = report.get(u"backup", {})
        print(u"  备份：%s%s" % (u"已备份" if bk.get(u"已备份") else u"无备份",
                                (u"（" + bk.get(u"依据", u"") + u"）") if bk.get(u"依据") else u""))
        if report[u"blocking_issues"]:
            print(u"\n阻断项：")
            for x in report[u"blocking_issues"]:
                print(u"  - " + x)
        if report[u"status"] == "pending":
            print(u"\n待回读：请系统窗 agent 回读飞书，生成 %s 后用 --readback 传入" % READBACK_SCHEMA)
        print(u"\n报告：%s\n" % out)

    return {u"ready": 0, u"blocked": 2, u"pending": 3}[report[u"status"]]


if __name__ == "__main__":
    sys.exit(main())
