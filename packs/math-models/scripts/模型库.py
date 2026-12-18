# -*- coding: utf-8 -*-
"""edu-tutor 外挂包 math-models · 模型库（模型卡校验 / 掌握度快照聚合 / 方法决策）
VERSION: R1（P1.0，2026-12-18；内核 R2.9.23 第 63 条）

它解决什么：
  模型学习法/模型解题法要落地，必须有「能干活的库」而不是一堆讲义——
    1) --check：逐行校验 模型卡库.csv（列齐、ID 唯一合规、必填、枚举、来源=教材须有页码）
    2) --snapshot：从 作答明细-*.csv 聚合 模型掌握度快照.csv（只增行不改旧行，Q4 不进统计）
    3) --advise：按 方法选择决策表.json 规则给出每个模型该用哪种学习方法（规则算，AI 只解释）
    4) --list：人读模型清单

能力边界（诚实）：
  脚本只用标准库、不联网、不调用大模型；输入靠窗口如实落表，录入造假统计必错。
  不做 OCR、不自动出题、不自动写飞书——写盘一律回内核共享层（共享层写入/实例校验）口径。

用法：
  python packs/math-models/scripts/模型库.py --check <模型卡库.csv>
  python packs/math-models/scripts/模型库.py --snapshot <作答明细.csv> [--out <快照.csv>] [--date YYYY-MM-DD]
  python packs/math-models/scripts/模型库.py --advise <快照.csv>
  python packs/math-models/scripts/模型库.py --list <模型卡库.csv>
  python packs/math-models/scripts/模型库.py --rules / --selftest

退出码：0 通过｜2 校验不合格｜3 无数据｜4 文件读不到或参数错
"""
import io, os, sys, re, csv, json, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(HERE)
ASSETS = os.path.join(PACK, "assets")

CARD_COLS = [u"模型ID", u"模型名称", u"科目", u"年级学期", u"模型类别", u"教材定位",
             u"适用条件", u"核心结论／公式", u"推导要点", u"易错点", u"典型例题", u"变式题",
             u"来源可信度", u"关联错题", u"当前掌握状态", u"最近测评ID", u"状态",
             u"录入时间", u"上次复核日期"]
CARD_REQUIRED = [u"模型ID", u"模型名称", u"科目", u"年级学期", u"模型类别", u"教材定位",
                 u"适用条件", u"核心结论／公式", u"推导要点", u"典型例题", u"来源可信度",
                 u"状态", u"录入时间"]
ID_RE = re.compile(u"^MX-(SX|WL|HX|YW|YY|LS|DF|DL|SW)-[0-9][上下]-[0-9]{3}$")
ENUMS = {
    u"模型类别": set([u"代数模型", u"几何模型", u"应用模型", u"统计概率模型", u"函数模型"]),
    u"来源可信度": set([u"教材", u"课标", u"校考真题", u"教研自建"]),
    u"状态": set([u"在用", u"合并", u"停用"]),
}
MASTERY = set([u"未测", u"未判定", u"未掌握", u"短期通过", u"当堂通过",
               u"24 小时独立通过", u"7 天变式通过", u"15–30 天综合复测"])
ITEM_REQUIRED = [u"作答ID", u"测评ID", u"题号", u"模型ID", u"题型层级", u"满分", u"得分"]
SNAP_COLS = [u"快照日期", u"测评ID", u"模型ID", u"题数", u"标准题正确率", u"变式通过率",
             u"独立完成率", u"平均提示次数", u"平均用时（秒）", u"掌握状态", u"置信度",
             u"失分贡献率", u"未归因值"]
VAR_LEVELS = set([u"一步变式", u"迁移题"])

RULES = [
    ("M01", "模型卡库 19 列冻结只增不改；缺列即不合格（新列只许加末尾）"),
    ("M02", "模型ID 唯一、符合 MX-<学科>-<年级><上下>-<三位>；建后不改，合并/停用只改状态不删除"),
    ("M03", "必填 13 列缺任一不合格；模型类别/来源可信度/状态 必须在枚举内"),
    ("M04", "来源可信度=教材 时，教材定位必须含页码（P 加数字）；否则须标「待核」不得冒称教材"),
    ("M05", "快照只增不改；Q4 不进统计；题数<2 不判掌握（未判定，置信度低），不硬编百分比"),
    ("M06", "题数 2–4 置信度中，≥5 置信度高；标准题正确率=得分合计÷满分合计"),
    ("M07", "变式通过率只统计 题型层级=一步变式/迁移题 的题目；无变式题记「无数据」，不按 0 算"),
    ("M08", "失分贡献率=该模型失分÷本次全部模型失分合计；模型ID=待复核 记为 未归因值=是"),
    ("M09", "方法选择只认 方法选择决策表.json 的规则顺序（D01 优先）；脚本算、AI 只解释，不许凭印象改判"),
    ("M10", "退出码唯一：0 通过／2 不合格／3 无数据／4 文件读不到或参数错"),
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
    rows = list(csv.reader(io.StringIO(t)))
    rows = [r for r in rows if any((c or u"").strip() for c in r)]
    if not rows:
        return [], [], u"文件为空：%s" % p
    hdr = [(c or u"").strip() for c in rows[0]]
    out = []
    for r in rows[1:]:
        d = {}
        for i, h in enumerate(hdr):
            d[h] = (r[i].strip() if i < len(r) and r[i] is not None else u"")
        d[u"_raw"] = r
        out.append(d)
    return hdr, out, u""


def pct(a, b):
    if b <= 0:
        return u"无数据"
    return u"%.1f%%" % (a * 100.0 / b)


def num(x):
    s = (x or u"").strip().replace(u"％", u"%").rstrip(u"%")
    try:
        return float(s)
    except Exception:
        return None


# ---------- 1. 模型卡库校验 ----------
def check_cards(path):
    hdr, rows, err = read_csv(path)
    if err:
        return 4, [err], {}
    issues = []
    miss = [c for c in CARD_COLS if c not in hdr]
    for c in miss:
        issues.append(u"缺列：%s" % c)
    extra = [c for c in hdr if c and c not in CARD_COLS]
    warn = []
    if extra:
        warn.append(u"多出列（只提示不阻断）：%s" % u"、".join(extra))
    seen = {}
    for i, d in enumerate(rows, 2):
        mid = d.get(u"模型ID", u"")
        if not ID_RE.match(mid):
            issues.append(u"第%d行 模型ID 不合规：%r" % (i, mid))
        if mid in seen:
            issues.append(u"第%d行 模型ID 重复：%s（首见第%d行）" % (i, mid, seen[mid]))
        else:
            seen[mid] = i
        for c in CARD_REQUIRED:
            if not (d.get(c) or u"").strip():
                issues.append(u"第%d行 %s 缺必填：%s" % (i, mid or u"?", c))
        for c, ok in ENUMS.items():
            v = d.get(c, u"")
            if v and v not in ok:
                issues.append(u"第%d行 %s 不在枚举内：%r" % (i, mid or u"?", c, v))
        ms = d.get(u"当前掌握状态", u"")
        if ms and ms not in MASTERY:
            issues.append(u"第%d行 当前掌握状态 不在枚举内：%r" % (i, mid or u"?", ms))
        if d.get(u"来源可信度") == u"教材":
            loc = d.get(u"教材定位", u"")
            if not re.search(r"P\s*\d+", loc, re.I):
                issues.append(u"第%d行 来源=教材 但教材定位无页码：%r" % (i, loc))
        if d.get(u"来源可信度") in (u"课标", u"教研自建", u"校考真题") and u"待核" not in d.get(u"教材定位", u""):
            # 非教材来源不强制页码，仅要求定位非空（已在必填）
            pass
    ok = 1 if not issues else 0
    return (0 if not issues else 2), issues, {"rows": len(rows), "warn": warn}


# ---------- 2. 掌握度快照聚合 ----------
def build_snapshot(item_path, date_str):
    hdr, rows, err = read_csv(item_path)
    if err:
        return 4, err, None, None
    if not hdr or any(c not in hdr for c in ITEM_REQUIRED):
        return 4, u"作答明细缺必需列（需：%s）" % u"、".join(ITEM_REQUIRED), None, None
    rows = [r for r in rows if (r.get(u"数据质量(Q档)", u"") or u"Q1") != u"Q4"]
    if not rows:
        return 3, u"没有可统计的作答明细（空或全为 Q4）", None, None
    tids = sorted(set(r.get(u"测评ID", u"") for r in rows if r.get(u"测评ID")))
    tid = tids[0] if len(tids) == 1 else u"多测评:" + u",".join(tids)
    agg = {}
    total_lost = 0.0
    for r in rows:
        mid = r.get(u"模型ID") or u"待复核"
        a = agg.setdefault(mid, {"n": 0, "std_full": 0.0, "std_got": 0.0, "std_n": 0,
                                 "var_full": 0.0, "var_got": 0.0, "var_n": 0,
                                 "indep": 0, "hint": 0.0, "time": 0.0, "time_n": 0})
        full, got = num(r.get(u"满分", u"")), num(r.get(u"得分", u""))
        if full is None or got is None:
            continue
        a["n"] += 1
        lvl = r.get(u"题型层级", u"")
        if lvl in VAR_LEVELS:
            a["var_n"] += 1
            a["var_full"] += full
            a["var_got"] += got
        else:
            a["std_n"] += 1
            a["std_full"] += full
            a["std_got"] += got
        if r.get(u"是否独立", u"") == u"是":
            a["indep"] += 1
        h = num(r.get(u"提示次数", u"0"))
        a["hint"] += (h if h is not None else 0)
        tm = num(r.get(u"用时（秒）", u""))
        if tm is not None:
            a["time"] += tm
            a["time_n"] += 1
        total_lost += max(0.0, full - got)
    out_rows = []
    for mid, a in sorted(agg.items()):
        n = a["n"]
        std_rate = (a["std_got"] / a["std_full"]) if a["std_full"] > 0 else None
        var_rate = (a["var_got"] / a["var_full"]) if a["var_full"] > 0 else None
        if n < 2:
            mastery = u"未判定"
            conf = u"低"
        else:
            conf = u"高" if n >= 5 else u"中"
            if std_rate is None or std_rate < 1.0 - 1e-9:
                mastery = u"未掌握"
            elif a["var_n"] == 0:
                mastery = u"短期通过"
            elif var_rate is not None and var_rate >= 0.8 - 1e-9:
                mastery = u"7 天变式通过"
            else:
                mastery = u"未掌握"
        lost = max(0.0, a["std_full"] + a["var_full"] - a["std_got"] - a["var_got"])
        contrib = (u"%.1f%%" % (lost * 100.0 / total_lost)) if total_lost > 0 else u"0.0%"
        out_rows.append({
            u"快照日期": date_str, u"测评ID": tid, u"模型ID": mid, u"题数": str(n),
            u"标准题正确率": pct(a["std_got"], a["std_full"]) if a["std_n"] else u"无数据",
            u"变式通过率": pct(a["var_got"], a["var_full"]) if a["var_n"] else u"无数据",
            u"独立完成率": pct(a["indep"], n), u"平均提示次数": u"%.1f" % (a["hint"] / n),
            u"平均用时（秒）": (u"%.0f" % (a["time"] / a["time_n"])) if a["time_n"] else u"无数据",
            u"掌握状态": mastery, u"置信度": conf, u"失分贡献率": contrib,
            u"未归因值": (u"是" if mid == u"待复核" else u"否"),
            u"_std_num": std_rate, u"_var_num": var_rate, u"_n": n,
            u"_lost": lost,
        })
    # 保持快照列序输出（去掉内部字段）
    for o in out_rows:
        for k in ("_std_num", "_var_num", "_n", "_lost"):
            o.pop(k, None)
    return 0, u"", out_rows, {"total_lost": total_lost, "n_rows": len(out_rows)}


def snapshot_text(rows, existing_text=u""):
    cols = SNAP_COLS
    if existing_text.strip():
        er = list(csv.reader(io.StringIO(existing_text)))
        if er:
            cols = [(c or u"").strip() for c in er[0]]
            for r in er[1:]:
                d = dict((cols[i], r[i] if i < len(r) else u"") for i in range(len(cols)))
                rows.append(d)
            rows_out = []
            for d in rows:
                rows_out.append([d.get(c, u"") for c in cols])
            return cols, rows_out
    return cols, [[r.get(c, u"") for c in cols] for r in rows]


def cmd_snapshot(item_path, out_path, date_str):
    code, err, rows, meta = build_snapshot(item_path, date_str)
    if code != 0:
        return code, err
    existing = rd(out_path) if out_path and os.path.exists(out_path) else u""
    cols, allrows = snapshot_text(rows, existing)
    buf = io.StringIO()
    cw = csv.writer(buf, lineterminator="\n")
    cw.writerow(cols)
    for r in allrows:
        cw.writerow(r)
    if out_path:
        wr(out_path, buf.getvalue())
    print(u"=== 模型掌握度快照（%s）===" % date_str)
    print(u"测评=%s 模型数=%d 失分合计=%.1f（只增行不改旧行）" % (
        rows[0][u"测评ID"] if rows else u"—", len(rows), meta["total_lost"]))
    for r in rows:
        print(u"  %s 题数=%s 标准=%s 变式=%s 掌握=%s 置信=%s 失分贡献=%s" % (
            r[u"模型ID"], r[u"题数"], r[u"标准题正确率"], r[u"变式通过率"],
            r[u"掌握状态"], r[u"置信度"], r[u"失分贡献率"]))
    if out_path:
        print(u"快照：%s" % out_path)
    print(u"本次沉淀（记 references/数学-模型法-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次：")
    print(u"- 够不够转正：")
    return 0, u""


# ---------- 3. 方法决策（规则算） ----------
def load_decision(path=None):
    p = path or os.path.join(ASSETS, u"方法选择决策表.json")
    t = rd(p)
    try:
        return json.loads(t), u""
    except Exception as e:
        return None, u"决策表读不到或损坏：%s（%s）" % (p, e)


def advise_one(rec, decision):
    """按决策表规则顺序给出 method。返回 (rule_id, method, action)。"""
    if rec["题数"] < 2:
        rid = u"D01"
    else:
        std = rec["标准题正确率"]
        var = rec["变式通过率"]
        if std != u"无数据" and num(std) is not None and num(std) < 100.0:
            rid = u"D02"
        elif var == u"无数据":
            rid = u"D04"  # 没测变式不判高，按需补间隔/变式复测
        elif num(var) is not None and num(var) < 80.0:
            rid = u"D03"
        elif rec["置信度"] == u"高":
            rid = u"D05"
        else:
            rid = u"D04"
    for r in decision.get("rules", []):
        if r.get("id") == rid:
            return r["id"], r["method"], r["action"]
    return u"?", u"未匹配规则", u"检查决策表"


def cmd_advise(path):
    hdr, rows, err = read_csv(path)
    if err:
        print(err); return 4
    if not rows:
        return 3
    dec, derr = load_decision()
    if derr:
        print(derr); return 4
    print(u"=== 方法选择建议（由 %s 规则算，AI 只解释）===" % dec.get("schema"))
    for d in rows:
        rec = {"题数": num(d.get(u"题数", u"0")) or 0, "标准题正确率": d.get(u"标准题正确率", u""),
               "变式通过率": d.get(u"变式通过率", u""), "置信度": d.get(u"置信度", u"")}
        rid, method, action = advise_one(rec, dec)
        print(u"  %s｜%s → 方法：%s（%s）｜%s" % (d.get(u"模型ID", u"?"), rid, method, u"规则命中", action))
    print(u"本次沉淀（记 references/数学-模型法-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次：")
    print(u"- 够不够转正：")
    return 0


def cmd_list(path):
    hdr, rows, err = read_csv(path)
    if err:
        print(err); return 4
    print(u"=== 模型卡库清单（共 %d 张）===" % len(rows))
    for d in rows:
        print(u"  %s %s｜%s｜掌握=%s｜状态=%s" % (
            d.get(u"模型ID", u""), d.get(u"模型名称", u""), d.get(u"模型类别", u""),
            d.get(u"当前掌握状态", u"未测"), d.get(u"状态", u"")))
    return 0


# ---------- 4. 自测 ----------
def run_selftest():
    import tempfile
    print(u"=== 模型库 回归集（%s）===" % VERSION)
    bad = 0
    tmp = tempfile.mkdtemp(prefix="mxlib_")

    def ck(name, ok):
        nonlocal bad
        print(u"案例 %s：%s" % (name, u"过" if ok else u"不合格"))
        if not ok:
            bad += 1

    # 1 候选清单 15 张通过校验
    cand = os.path.join(ASSETS, u"七上数学-前两章-候选模型清单-15.csv")
    code, iss, meta = check_cards(cand)
    ck(u"1 候选15张通过校验(0错误)", code == 0 and meta.get("rows") == 15)

    # 2 坏卡：ID 不合规 + 重复 + 缺必填 + 教材无页码
    hdr, rows, _ = read_csv(cand)
    badrows = [dict(r) for r in rows[:2]]
    badrows[0][u"模型ID"] = u"BAD-ID"
    badrows[1][u"模型ID"] = u"BAD-ID"
    badrows[0][u"推导要点"] = u""
    badrows[1][u"来源可信度"] = u"教材"
    p2 = os.path.join(tmp, "bad.csv")
    buf = io.StringIO(); cw = csv.writer(buf, lineterminator="\n"); cw.writerow(hdr)
    for r in badrows: cw.writerow([r.get(c, u"") for c in hdr])
    wr(p2, buf.getvalue())
    code2, iss2, _ = check_cards(p2)
    txt2 = u"\n".join(iss2)
    ck(u"2 坏卡被拦(ID不合规/重复/缺推导/教材无页码)", code2 == 2 and u"不合规" in txt2 and u"重复" in txt2 and u"推导要点" in txt2 and u"无页码" in txt2)

    # 3 快照聚合：3 个模型，含 Q4 行不计
    item_cols = [u"作答ID", u"测评ID", u"题号", u"模型ID", u"题型层级", u"满分", u"得分",
                 u"作答结果", u"提示次数", u"是否独立", u"用时（秒）", u"数据质量(Q档)"]
    def irow(t, mid, lvl, full, got, hint=u"0", indep=u"是", tm=u"30", q=u"Q1"):
        return [t, u"JC-20261218-01", u"1", mid, lvl, full, got, u"", hint, indep, tm, q]
    items = [
        irow("T01", u"MX-SX-7上-001", u"标准题", u"5", u"5"),
        irow("T02", u"MX-SX-7上-001", u"一步变式", u"5", u"5"),
        irow("T03", u"MX-SX-7上-002", u"标准题", u"5", u"5"),
        irow("T04", u"MX-SX-7上-002", u"一步变式", u"5", u"0", hint=u"2", indep=u"否"),
        irow("T05", u"MX-SX-7上-003", u"标准题", u"5", u"3"),
        irow("T06", u"MX-SX-7上-003", u"标准题", u"5", u"5", q=u"Q4"),
        irow("T07", u"待复核", u"标准题", u"5", u"2"),
    ]
    p3 = os.path.join(tmp, "items.csv")
    buf = io.StringIO(); cw = csv.writer(buf, lineterminator="\n"); cw.writerow(item_cols)
    for r in items: cw.writerow(r)
    wr(p3, buf.getvalue())
    code3, err3, m, _meta3 = build_snapshot(p3, u"2026-12-18")
    rmap = dict((x[u"模型ID"], x) for x in (m or []))
    ok3 = (code3 == 0 and len(rmap) == 4 and rmap[u"MX-SX-7上-001"][u"掌握状态"] == u"7 天变式通过"
           and rmap[u"MX-SX-7上-001"][u"置信度"] == u"中"
           and rmap[u"MX-SX-7上-002"][u"掌握状态"] == u"未掌握"
           and rmap[u"MX-SX-7上-003"][u"题数"] == u"1" and rmap[u"MX-SX-7上-003"][u"掌握状态"] == u"未判定"
           and rmap[u"待复核"][u"未归因值"] == u"是")
    ck(u"3 快照聚合(Q4剔除/变式通过/未判定/未归因)", ok3)

    # 4 快照只增行不改旧行
    p4 = os.path.join(tmp, "snap.csv")
    c1, _ = cmd_snapshot(p3, p4, u"2026-12-18")
    c2, _ = cmd_snapshot(p3, p4, u"2026-12-19")
    rr = list(csv.reader(io.StringIO(rd(p4))))
    ck(u"4 快照追加不改旧行(两次=8行+表头)", c1 == 0 and c2 == 0 and len(rr) == 9)

    # 5 决策表：五条规则各命中
    dec, _ = load_decision()
    adv = [
        ({"题数": 1, "标准题正确率": u"100.0%", "变式通过率": u"无数据", "置信度": u"低"}, u"D01"),
        ({"题数": 3, "标准题正确率": u"66.7%", "变式通过率": u"无数据", "置信度": u"中"}, u"D02"),
        ({"题数": 3, "标准题正确率": u"100.0%", "变式通过率": u"40.0%", "置信度": u"中"}, u"D03"),
        ({"题数": 3, "标准题正确率": u"100.0%", "变式通过率": u"100.0%", "置信度": u"中"}, u"D04"),
        ({"题数": 5, "标准题正确率": u"100.0%", "变式通过率": u"100.0%", "置信度": u"高"}, u"D05"),
    ]
    ok5 = True
    for rec, exp in adv:
        rid, _mth, _act = advise_one(rec, dec)
        if rid != exp:
            ok5 = False
    ck(u"5 决策表 D01–D05 各命中", ok5)

    # 6 空/全Q4 退 3
    p6 = os.path.join(tmp, "q4.csv")
    buf = io.StringIO(); cw = csv.writer(buf, lineterminator="\n"); cw.writerow(item_cols)
    cw.writerow(irow("T01", u"MX-SX-7上-001", u"标准题", u"5", u"5", q=u"Q4")); wr(p6, buf.getvalue())
    c6, _e6, _r6, _m6 = build_snapshot(p6, u"2026-12-18")
    ck(u"6 全Q4无数据退3不硬编", c6 == 3)

    total = 6
    good = total - bad
    print(u"结论：%s（%d/%d）" % (u"全部通过" if bad == 0 else u"有不合格", good, total))
    return 0 if bad == 0 else 2


def main():
    a = sys.argv[1:]
    if "--rules" in a:
        print(u"=== 模型库 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in a:
        return run_selftest()
    def val(flag):
        if flag in a:
            i = a.index(flag)
            if i + 1 < len(a):
                return a[i + 1]
        return None
    if "--check" in a:
        p = val("--check")
        if not p: print(u"用法：--check <模型卡库.csv>"); return 4
        code, iss, meta = check_cards(p)
        print(u"=== 模型卡库校验（%s）===" % os.path.basename(p))
        for w in (meta or {}).get("warn", []): print(u"提示：" + w)
        if iss:
            for x in iss[:50]: print(u"  ✗ " + x)
            print(u"结论：不合格（%d 处）" % len(iss))
        else:
            print(u"结论：通过（%d 张卡）" % (meta or {}).get("rows", 0))
        return code
    if "--snapshot" in a:
        p = val("--snapshot")
        if not p: print(u"用法：--snapshot <作答明细.csv> [--out <快照.csv>]"); return 4
        out = val("--out")
        d = val("--date") or datetime.datetime.now().strftime("%Y-%m-%d")
        code, msg = cmd_snapshot(p, out, d)
        if code != 0: print(msg)
        return code
    if "--advise" in a:
        p = val("--advise")
        if not p: print(u"用法：--advise <快照.csv>"); return 4
        return cmd_advise(p)
    if "--list" in a:
        p = val("--list")
        if not p: print(u"用法：--list <模型卡库.csv>"); return 4
        return cmd_list(p)
    print(u"用法：--check <卡库.csv>｜--snapshot <明细.csv> [--out <快照.csv>]｜--advise <快照.csv>｜--list <卡库.csv>｜--rules｜--selftest")
    return 4


if __name__ == "__main__":
    sys.exit(main())
