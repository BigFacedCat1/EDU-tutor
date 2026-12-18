# -*- coding: utf-8 -*-
"""edu-tutor 外挂包 math-models · 基线诊断（出测评卷骨架 / 汇总）
VERSION: R1（P1.0，2026-12-18；内核 R2.9.23 第 63 条）

它解决什么：
  「先建基线再选方法」不能靠 AI 口说——本脚本把基线/月度测评的落盘骨架生成好：
    1) --new：按 模型卡库.csv 抽样（或指定 --models），在包外 学情台账/基线测评/ 下：
       - 追加一行《测评批次.csv》（测评ID 形如 JC-20261218-01，同日自动续号）
       - 生成《作答明细-<测评ID>.csv》：每个模型预填 标准题 + 一步变式（无变式题只填标准题），
         作答区留空由窗口/家长按学生真实作答填，禁止脚本代填、禁止 AI 编答案
    2) --summary：汇总一份作答明细的完成情况（已填/未填/缺模型ID），不替评分
能力边界（诚实）：
  脚本不出题、不判对错、不改旧行；题目文本取模型卡库/教材，作答与评分必须由真人真做后落表。
  写盘在包外台账目录，不写进技能目录；进飞书仍走内核共享层与实例校验口径。

用法：
  python packs/math-models/scripts/基线诊断.py --new --ledger "<学情台账>" --cards "<模型卡库.csv>" [--date YYYY-MM-DD] [--type 入学基线] [--per-model 2] [--models ID1,ID2]
  python packs/math-models/scripts/基线诊断.py --summary "<作答明细.csv>"
  python packs/math-models/scripts/基线诊断.py --rules / --selftest

退出码：0 成功｜2 校验不合格｜3 无数据｜4 文件读不到或参数错
"""
import io, os, sys, csv, re, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(HERE)
ASSETS = os.path.join(PACK, "assets")
SUB = u"基线测评"
BATCH_CSV = u"测评批次.csv"
BATCH_COLS = [u"测评ID", u"测评类型", u"测评日期", u"科目", u"年级学期", u"覆盖范围",
              u"题量", u"时限（分钟）", u"施测方式", u"独立完成", u"数据质量(Q档)",
              u"测评生成人", u"题库来源", u"录入时间", u"备注"]
ITEM_COLS = [u"作答ID", u"测评ID", u"题号", u"模型ID", u"题型层级", u"难度", u"满分", u"得分",
             u"作答结果", u"提示次数", u"是否独立", u"用时（秒）", u"错因类别", u"卡点环节",
             u"是否复测", u"录入时间", u"原始作答"]
ID_RE = re.compile(u"^JC-[0-9]{8}-[0-9]{2}$")

RULES = [
    ("B01", "测评ID 规则 JC-YYYYMMDD-NN：同日续号从 01 起，不复用、不覆盖已有测评"),
    ("B02", "作答明细逐题预填 模型ID/题型层级/满分，作答区（得分/作答结果/提示/是否独立/用时/错因）必须留空"),
    ("B03", "每模型默认 2 题：标准题 + 一步变式；模型卡无变式题时只出标准题，不凭空造题编号"),
    ("B04", "数据只写包外 学情台账/基线测评/，不写进技能目录；批次表只追加行不改旧行"),
    ("B05", "脚本不判对错、不替填分；--summary 只统计填报进度，不产出掌握度结论"),
    ("B06", "退出码唯一：0 成功／2 不合格／3 无数据／4 文件读不到或参数错"),
]


def rd(p):
    if not p or not os.path.exists(p):
        return u""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return u""


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def read_csv(p):
    t = rd(p)
    if not t:
        return None, None, u"读不到文件：%s" % p
    rows = [r for r in csv.reader(io.StringIO(t)) if any((c or u"").strip() for c in r)]
    if not rows:
        return [], [], u"文件为空：%s" % p
    hdr = [(c or u"").strip() for c in rows[0]]
    out = []
    for r in rows[1:]:
        out.append(dict((h, (r[i].strip() if i < len(r) and r[i] is not None else u""))
                        for i, h in enumerate(hdr)))
    return hdr, out, u""


def next_test_id(batches, date_compact):
    mx = 0
    for d in batches:
        m = re.match(u"^JC-%s-([0-9]{2})$" % date_compact, d.get(u"测评ID", u""))
        if m:
            mx = max(mx, int(m.group(1)))
    return u"JC-%s-%02d" % (date_compact, mx + 1)


def cmd_new(ledger, cards_path, date_str, ttype, per_model, models_csv):
    if not ledger or not os.path.isdir(ledger):
        return 4, u"--new 需要 --ledger 指向已存在的台账目录"
    hdr, cards, err = read_csv(cards_path)
    if err:
        return 4, err
    need = [u"模型ID", u"模型名称", u"变式题", u"年级学期"]
    if any(c not in (hdr or []) for c in need):
        return 4, u"模型卡库缺列：%s" % u"、".join(c for c in need if c not in (hdr or []))
    cards = [c for c in cards if c.get(u"状态", u"在用") != u"停用"]
    if models_csv:
        want = [x.strip() for x in models_csv.split(u",") if x.strip()]
        by = dict((c[u"模型ID"], c) for c in cards)
        miss = [x for x in want if x not in by]
        if miss:
            return 4, u"--models 里有不存在的模型ID：%s" % u"、".join(miss)
        cards = [by[x] for x in want]
    if not cards:
        return 3, u"没有可出题的模型卡（全停用或空表）"
    try:
        per_model = int(per_model or 2)
    except Exception:
        per_model = 2
    if per_model not in (1, 2):
        return 4, u"--per-model 只支持 1 或 2"
    dc = date_str.replace(u"-", u"")
    sub = os.path.join(ledger, SUB)
    bp = os.path.join(sub, BATCH_CSV)
    bh, batches, berr = read_csv(bp) if os.path.exists(bp) else (BATCH_COLS[:], [], u"")
    if bh and any(c not in bh for c in BATCH_COLS):
        return 2, u"已有 %s 缺列：%s" % (BATCH_CSV, u"、".join(c for c in BATCH_COLS if c not in bh))
    tid = next_test_id(batches, dc)
    ip = os.path.join(sub, u"作答明细-%s.csv" % tid)
    if os.path.exists(ip):
        return 2, u"作答明细已存在，不覆盖：%s" % ip
    # 生成明细行
    items = []
    qn = 0
    for c in cards:
        levels = [u"标准题"]
        if per_model == 2 and (c.get(u"变式题") or u"").strip():
            levels.append(u"一步变式")
        for lv in levels:
            qn += 1
            items.append({
                u"作答ID": u"%s-T%02d" % (tid, qn), u"测评ID": tid, u"题号": str(qn),
                u"模型ID": c[u"模型ID"], u"题型层级": lv, u"难度": u"", u"满分": u"5",
                u"得分": u"", u"作答结果": u"", u"提示次数": u"", u"是否独立": u"", u"用时（秒）": u"",
                u"错因类别": u"", u"卡点环节": u"", u"是否复测": (u"首次" if ttype == u"入学基线" else u"首次"),
                u"录入时间": u"", u"原始作答": u"",
            })
    buf = io.StringIO(); cw = csv.writer(buf, lineterminator="\n"); cw.writerow(ITEM_COLS)
    for it in items:
        cw.writerow([it[c] for c in ITEM_COLS])
    wr(ip, buf.getvalue())
    # 追加批次行
    grades = sorted(set(c.get(u"年级学期", u"") for c in cards if c.get(u"年级学期")))
    batch = {
        u"测评ID": tid, u"测评类型": ttype, u"测评日期": date_str, u"科目": u"数学",
        u"年级学期": u"/".join(grades) or u"七上",
        u"覆盖范围": u"模型库抽样 %d 张：%s" % (len(cards), u",".join(c[u"模型ID"] for c in cards)),
        u"题量": str(len(items)), u"时限（分钟）": u"20" if ttype == u"入学基线" else u"10",
        u"施测方式": u"纸笔闭卷", u"独立完成": u"是", u"数据质量(Q档)": u"Q1",
        u"测评生成人": u"窗口3", u"题库来源": u"模型卡库变式题", u"录入时间": date_str,
        u"备注": u"骨架由 基线诊断.py R1 生成，作答区留空待真人填写",
    }
    buf = io.StringIO(); cw = csv.writer(buf, lineterminator="\n")
    cols = bh if (bh and all(c in bh for c in BATCH_COLS)) else BATCH_COLS
    cw.writerow(cols)
    for b in batches:
        cw.writerow([b.get(c, u"") for c in cols])
    cw.writerow([batch.get(c, u"") for c in cols])
    wr(bp, buf.getvalue())
    print(u"=== 基线诊断 · 新测评（%s）===" % VERSION)
    print(u"测评ID：%s｜类型：%s｜题量：%d｜模型：%d 张" % (tid, ttype, len(items), len(cards)))
    print(u"批次表：%s（已追加一行）" % bp)
    print(u"作答明细：%s（作答区留空，真做后再填）" % ip)
    print(u"下一步：家长/学生真实作答 → 填 得分/作答结果/提示次数/是否独立 → 模型库.py --snapshot")
    print(u"本次沉淀（记 references/数学-模型法-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次：")
    print(u"- 够不够转正：")
    return 0, u""


def cmd_summary(path):
    hdr, rows, err = read_csv(path)
    if err:
        print(err); return 4
    if not rows:
        return 3
    total = len(rows)
    filled = sum(1 for r in rows if (r.get(u"得分", u"") or u"").strip() != u"")
    nomid = [r.get(u"作答ID", u"?") for r in rows if not (r.get(u"模型ID", u"") or u"").strip() or r.get(u"模型ID") == u"待复核"]
    print(u"=== 基线作答明细汇总（只统计填报进度，不判分）===")
    print(u"题数=%d 已填得分=%d 未填=%d" % (total, filled, total - filled))
    if nomid:
        print(u"模型ID 空缺/待复核：%d 行（%s）" % (len(nomid), u"、".join(nomid[:8])))
    return 0


def run_selftest():
    import tempfile, shutil
    print(u"=== 基线诊断 回归集（%s）===" % VERSION)
    bad = 0
    def ck(n, ok):
        nonlocal bad
        print(u"案例 %s：%s" % (n, u"过" if ok else u"不合格"))
        if not ok: bad += 1
    tmp = tempfile.mkdtemp(prefix="jzdiag_")
    led = os.path.join(tmp, u"学情台账"); os.makedirs(led)
    cards = os.path.join(ASSETS, u"七上数学-前两章-候选模型清单-15.csv")
    c1, m1 = cmd_new(led, cards, u"2026-12-18", u"入学基线", 2, u"MX-SX-7上-001,MX-SX-7上-002")
    sub = os.path.join(led, SUB)
    ip1 = os.path.join(sub, u"作答明细-JC-20261218-01.csv")
    irows = list(csv.reader(io.StringIO(rd(ip1)))) if os.path.exists(ip1) else []
    # 2 models × (标准题 + 一步变式) = 4 rows + header; 作答区留空
    ok1 = (c1 == 0 and len(irows) == 5 and irows[1][7] == u"" and irows[1][3] == u"MX-SX-7上-001" and irows[2][4] == u"一步变式")
    ck(u"1 建卷(2模型×2层级=4题，作答区留空)", ok1)
    c2, m2 = cmd_new(led, cards, u"2026-12-18", u"入学基线", 1, u"MX-SX-7上-003")
    brows = list(csv.reader(io.StringIO(rd(os.path.join(sub, BATCH_CSV)))))
    ck(u"2 同日续号 JC-20261218-02 且批次只追加(1表头+2行=3)", c2 == 0 and len(brows) == 3 and brows[2][0] == u"JC-20261218-02")
    c3, _m3 = cmd_new(led, cards, u"2026-12-18", u"入学基线", 2, u"MX-SX-7上-999")
    ck(u"3 不存在模型ID 退4", c3 == 4)
    c4, _m4 = cmd_new(os.path.join(tmp, u"不存在"), cards, u"2026-12-18", u"入学基线", 2, u"")
    ck(u"4 台账目录不存在 退4", c4 == 4)
    ck(u"5 测评ID 规则与续号", ID_RE.match(u"JC-20261218-02") is not None and next_test_id([{u"测评ID": u"JC-20261218-02"}, {u"测评ID": u"JC-20261218-01"}], u"20261218") == u"JC-20261218-03")
    shutil.rmtree(tmp, ignore_errors=True)
    total = 5; good = total - bad
    print(u"结论：%s（%d/%d）" % (u"全部通过" if bad == 0 else u"有不合格", good, total))
    return 0 if bad == 0 else 2


def main():
    a = sys.argv[1:]
    if "--rules" in a:
        print(u"=== 基线诊断 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in a:
        return run_selftest()
    def val(flag, default=None):
        if flag in a:
            i = a.index(flag)
            if i + 1 < len(a) and not a[i + 1].startswith("--"):
                return a[i + 1]
            return True
        return default
    if "--new" in a:
        ledger = val("--ledger", u"") or u""
        cards = val("--cards", u"") or u""
        if not ledger or not cards:
            print(u"用法：--new --ledger <学情台账> --cards <模型卡库.csv> [--date] [--type] [--per-model 1|2] [--models a,b]")
            return 4
        date_str = val("--date") or datetime.datetime.now().strftime("%Y-%m-%d")
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date_str):
            print(u"--date 需为 YYYY-MM-DD"); return 4
        ttype = val("--type") or u"入学基线"
        try:
            pm = int(val("--per-model", 2))
        except Exception:
            pm = 2
        models = val("--models", u"") or u""
        code, msg = cmd_new(ledger, cards, date_str, ttype, pm, models)
        if code != 0:
            print(msg)
        return code
    if "--summary" in a:
        p = val("--summary")
        if not p: print(u"用法：--summary <作答明细.csv>"); return 4
        return cmd_summary(p)
    print(u"用法：--new --ledger <台账> --cards <卡库>｜--summary <作答明细.csv>｜--rules｜--selftest")
    return 4


if __name__ == "__main__":
    sys.exit(main())
