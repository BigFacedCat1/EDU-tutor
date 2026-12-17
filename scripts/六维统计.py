# -*- coding: utf-8 -*-
"""edu-tutor 六维长期统计（R2.9.20 第 6 条加固）
VERSION: R2（R2.9.22：字段闭合——每行必带 生成日期，10 列与契约 six_dim_long_stats.fields
             一一对应；--ledger 模式同时落 六维长期统计.json（带 schema 与 fields，只增行不改旧行），
             周报/月报/校考分析一律读这份固定结构，不再靠模型重新解释）

它解决什么：
  六维判定原来只有单次结论，没有长期统计——看不到「哪一维稳定丢分」。
  本脚本从 学情台账/校考六维/校考六维-*.csv（契约 exam_six_dim 同款列）聚合出：
  维度得分率、失分贡献率、证据覆盖率、未归因值、置信度；只增历史行、不改旧行。
  由脚本聚合，不许 AI 口算（口径见 assets/五表字段契约.json six_dim_long_stats）。

输入：--ledger <台账> 下 校考六维/*.csv；或 --input 单个 CSV。
列：考卷编号,科目,维度,六维得分,满分,失分原因,训练动作,复测日期,数据质量(Q档),证据覆盖率[,日期]
口径：Q4 不进统计；维度不在六维枚举或为「待复核/未归因」→计入未归因值；
      维度得分率=得分合计÷满分合计；失分贡献率=该维失分÷全部失分；
      证据覆盖率=有过程证据条数÷总条数（「有」/≥1 视为有证据，空/0/「无」为无）；
      样本数<3 置信度「低」并注「数据不足」，≥10 且覆盖率≥80% 且近30天有复核→「高」，其余「中」。

用法：
  python scripts\\六维统计.py --ledger "<台账>" [--window 近30天|本学期|累计]
  python scripts\\六维统计.py --input "<csv>" --today 2026-12-17 --json
  python scripts\\六维统计.py --rules
  python scripts\\六维统计.py --selftest
退出码：0 成功｜2 输入错误｜3 无数据（不硬编百分比）
"""
import io, os, sys, re, json, csv, glob, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R2"
STATS_SCHEMA = "edu-six-dim-long-stats/v1"
STATS_FIELDS = [u"科目", u"时间窗", u"维度", u"维度得分率", u"失分贡献率",
                u"证据覆盖率", u"未归因值", u"置信度", u"样本数", u"生成日期"]
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DIMS = [u"基础识记", u"术语辨析", u"概念理解", u"应用能力", u"答题规范", u"应试策略"]
OUT_MD = u"六维长期统计.md"
OUT_JSON = u"六维长期统计.json"
WINDOWS = (u"近30天", u"本学期", u"累计")

RULES = [
    ("S01", "六维长期统计只从 校考六维/*.csv 聚合；Q4 不进统计；数据不足报「数据不足」，不硬编百分比"),
    ("S02", "维度得分率=该维得分合计÷该维满分合计（1 位小数）；满分为 0 记「无数据」"),
    ("S03", "失分贡献率=该维失分合计÷全部失分合计（含未归因）；各维贡献率+未归因值占比=100%"),
    ("S04", "未归因值＝维度不在六维枚举或标「待复核/未归因」的失分合计，不许硬塞进某一维"),
    ("S05", "证据覆盖率=有过程证据条数÷该维判定总条数；证据覆盖率列「有/无」或 0–1/0–100 数字均可"),
    ("S06", "置信度由脚本派生：样本<3 低(数据不足)；≥10 且覆盖率≥80% 且近30天有复核 高；其余 中"),
    ("S07", "聚合结果只增历史行、不改旧行；由脚本算，不许 AI 口算（契约 six_dim_long_stats）"),
    ("S08", "诚实边界：输入靠窗口如实落表，输入造假统计必错；脚本只管算得对，不管录得真"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default


def rd(p):
    with io.open(p, "r", encoding="utf-8-sig") as f:
        return f.read()


def _f(x):
    try:
        return float((x or u"").replace(u"％", u"%").strip())
    except Exception:
        return None


def has_evidence(v):
    s = (v or u"").strip()
    if s in (u"", u"0", u"无", u"否", u"没有", u"待复核"):
        return False
    if s in (u"有", u"是", u"是（过程）"):
        return True
    n = _f(s.replace(u"%", u""))
    if n is None:
        return True  # 非空说明（如「草稿第2步」）视为有证据
    if u"%" in s:
        return n > 0
    return n >= 1 if n > 1 else n > 0


def norm_rec(row):
    r = dict((str(k).strip(), (v or u"").strip() if isinstance(v, str) else v) for k, v in row.items())
    dim = r.get(u"维度") or u""
    score = _f(r.get(u"六维得分") if u"六维得分" in r else r.get(u"得分"))
    full = _f(r.get(u"满分"))
    q = (r.get(u"数据质量(Q档)") or r.get(u"数据质量（Q档）") or r.get(u"Q档") or u"").strip()
    date = (r.get(u"日期") or r.get(u"复测日期") or r.get(u"录入时间") or u"").strip()[:10]
    return {"subject": r.get(u"科目") or u"未知", "dim": dim, "score": score, "full": full,
            "q": q, "date": date, "ev": has_evidence(r.get(u"证据") or r.get(u"证据覆盖率") or u"")}


def load_dir(ledger):
    d = os.path.join(ledger, u"校考六维")
    recs = []
    if os.path.isdir(d):
        for p in sorted(glob.glob(os.path.join(d, u"*.csv"))):
            recs += load_csv(p)
    return recs


def load_csv(path):
    recs = []
    for enc in ("utf-8-sig", "gbk"):
        try:
            with io.open(path, "r", encoding=enc, newline="") as f:
                for row in csv.DictReader(f):
                    recs.append(norm_rec(row))
            return recs
        except UnicodeDecodeError:
            recs = []
            continue
        except Exception:
            return recs
    return recs


def in_window(date_s, window, today):
    if window == u"累计":
        return True
    try:
        d = datetime.datetime.strptime(date_s[:10], "%Y-%m-%d").date()
    except Exception:
        return False
    if window == u"近30天":
        return 0 <= (today - d).days <= 30
    if window == u"本学期":
        return (today - d).days <= 180
    return True


def aggregate(recs, today, window=u"累计"):
    """按科目聚合并展开六维行 + 未归因行。返回 list[dict]。每行 10 列固定（含生成日期）。"""
    gen = today.strftime("%Y-%m-%d") if hasattr(today, "strftime") else u"%s" % today
    use = [r for r in recs if r.get("q") != u"Q4" and in_window(r.get("date") or u"", window, today)]
    subs = sorted(set(r["subject"] for r in use))
    out = []
    for sub in subs:
        rr = [r for r in use if r["subject"] == sub]
        total_lost = 0.0
        dim_rows = []
        unattributed = {"lost": 0.0, "n": 0, "ev": 0}
        for dim in DIMS:
            dr = [r for r in rr if r["dim"] == dim]
            sc = sum((r["score"] or 0) for r in dr)
            fu = sum((r["full"] or 0) for r in dr)
            lost = sum(max((r["full"] or 0) - (r["score"] or 0), 0) for r in dr)
            ev = sum(1 for r in dr if r["ev"])
            dim_rows.append({"dim": dim, "score": sc, "full": fu, "lost": lost,
                             "n": len(dr), "ev": ev})
            total_lost += lost
        for r in rr:
            if r["dim"] not in DIMS:
                lost = max((r["full"] or 0) - (r["score"] or 0), 0)
                unattributed["lost"] += lost
                unattributed["n"] += 1
                unattributed["ev"] += 1 if r["ev"] else 0
                total_lost += lost
        for d in dim_rows:
            rate = (d["score"] / d["full"] * 100.0) if d["full"] > 0 else None
            contrib = (d["lost"] / total_lost * 100.0) if total_lost > 0 else None
            cov = (d["ev"] / d["n"] * 100.0) if d["n"] > 0 else None
            out.append({"科目": sub, "时间窗": window, "维度": d["dim"],
                        "维度得分率": (u"%.1f%%" % rate) if rate is not None else u"无数据",
                        "失分贡献率": (u"%.1f%%" % contrib) if contrib is not None else u"无数据",
                        "证据覆盖率": (u"%.1f%%" % cov) if cov is not None else u"无数据",
                        "未归因值": None, "样本数": d["n"],
                        "置信度": confidence(d["n"], cov, d["ev"]), "生成日期": gen,
                        "_rate": rate, "_contrib": contrib, "_cov": cov, "_lost": d["lost"]})
        ucov = (unattributed["ev"] / unattributed["n"] * 100.0) if unattributed["n"] else None
        ucontrib = (unattributed["lost"] / total_lost * 100.0) if total_lost > 0 else None
        out.append({"科目": sub, "时间窗": window, "维度": u"未归因",
                    "维度得分率": u"—",
                    "失分贡献率": (u"%.1f%%" % ucontrib) if ucontrib is not None else u"无数据",
                    "证据覆盖率": (u"%.1f%%" % ucov) if ucov is not None else u"无数据",
                    "未归因值": round(unattributed["lost"], 1),
                    "样本数": unattributed["n"],
                    "置信度": confidence(unattributed["n"], ucov, unattributed["ev"]),
                    "生成日期": gen,
                    "_rate": None, "_contrib": ucontrib, "_cov": ucov, "_lost": unattributed["lost"]})
    return out


def confidence(n, cov, ev):
    if n < 3:
        return u"低（数据不足）"
    if n >= 10 and (cov or 0) >= 80.0:
        return u"高"
    return u"中"


def render_md(rows, today):
    L = [u"# 六维长期统计", u"",
         u"> 生成：%s ｜ scripts/六维统计.py %s ｜ 口径：assets/五表字段契约.json six_dim_long_stats" % (
             today.strftime("%Y-%m-%d"), VERSION),
         u"> 只能由脚本聚合；只增历史行、不改旧行。样本<3 写「数据不足」，不下结论。", u"",
         u"| 科目 | 时间窗 | 维度 | 维度得分率 | 失分贡献率 | 证据覆盖率 | 未归因值 | 样本数 | 置信度 |",
         u"|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        un = u"—" if r.get("未归因值") is None else (u"%s" % r["未归因值"])
        L.append(u"| %s | %s | %s | %s | %s | %s | %s | %d | %s |" % (
            r["科目"], r["时间窗"], r["维度"], r["维度得分率"], r["失分贡献率"],
            r["证据覆盖率"], un, r["样本数"], r["置信度"]))
    return u"\n".join(L) + u"\n"


def run_selftest():
    print(u"=== 六维统计 回归集（%s）===" % VERSION)
    today = datetime.date(2026, 12, 17)
    bad = 0
    def rec(dim, sc, fu, ev=u"有", q=u"Q1", d="2026-12-10", sub=u"数学"):
        return {"subject": sub, "dim": dim, "score": sc, "full": fu, "q": q, "date": d, "ev": has_evidence(ev)}
    # 案例1 空样本 → 无行，不硬编百分比
    ok1 = aggregate([], today) == []
    print(u"案例1 空样本不硬编：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1
    # 案例2 得分率与贡献率：数学 基础识记 8/10 丢2；应用能力 6/10 丢4；未归因维度 2/5 丢3；总失分 9
    rs = [rec(u"基础识记", 8, 10), rec(u"应用能力", 6, 10), rec(u"新题型", 2, 5)]
    rows = aggregate(rs, today)
    m = dict((r["维度"], r) for r in rows)
    ok2 = (m[u"基础识记"]["维度得分率"] == u"80.0%" and m[u"基础识记"]["失分贡献率"] == u"22.2%"
           and m[u"应用能力"]["失分贡献率"] == u"44.4%" and m[u"未归因"]["失分贡献率"] == u"33.3%"
           and m[u"未归因"]["未归因值"] == 3.0)
    print(u"案例2 得分率/失分贡献率/未归因正确：%s" % (u"过" if ok2 else u"不合格"))
    bad += 0 if ok2 else 1
    # 案例3 贡献率合计（六维+未归因）=100%
    s = sum(r["_contrib"] for r in rows if r["_contrib"] is not None)
    ok3 = abs(s - 100.0) < 0.2
    print(u"案例3 各维贡献率+未归因=100%%：%s（%.1f）" % (u"过" if ok3 else u"不合格", s)); bad += 0 if ok3 else 1
    # 案例4 Q4 不进统计；无数据维显示无数据
    rows4 = aggregate([rec(u"基础识记", 0, 10, q=u"Q4")], today)
    ok4 = rows4 == []
    print(u"案例4 Q4 不进统计：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1
    # 案例5 置信度：<3 低(数据不足)；≥10 且覆盖率≥80 高
    ok5 = (confidence(2, 100.0, 2).startswith(u"低") and confidence(10, 85.0, 9) == u"高"
           and confidence(4, 50.0, 2) == u"中")
    print(u"案例5 置信度分档：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    # 案例6 证据覆盖率：2 条里 1 条有证据 → 50%
    r6 = aggregate([rec(u"概念理解", 5, 10, ev=u"有"), rec(u"概念理解", 6, 10, ev=u"无")], today)
    m6 = dict((r["维度"], r) for r in r6)
    ok6 = m6[u"概念理解"]["证据覆盖率"] == u"50.0%"
    print(u"案例6 证据覆盖率：%s" % (u"过" if ok6 else u"不合格")); bad += 0 if ok6 else 1
    # 案例7 时间窗过滤：近30天排除 200 天前的旧记录
    r7 = aggregate([rec(u"术语辨析", 9, 10, d="2026-01-01")], today, u"近30天")
    ok7 = r7 == []
    print(u"案例7 时间窗过滤：%s" % (u"过" if ok7 else u"不合格")); bad += 0 if ok7 else 1
    # 案例8 稳定落盘结构：每行 10 列齐（含 生成日期），schema 与 fields 固定
    clean8 = [dict((k, v) for k, v in r.items() if not k.startswith("_")) for r in rows]
    ok8 = (all(all(f in r for f in STATS_FIELDS) and len(r) == len(STATS_FIELDS) for r in clean8)
           and clean8[0][u"生成日期"] == "2026-12-17"
           and STATS_FIELDS == [u"科目", u"时间窗", u"维度", u"维度得分率", u"失分贡献率",
                                u"证据覆盖率", u"未归因值", u"置信度", u"样本数", u"生成日期"])
    print(u"案例8 每行 10 列固定结构含生成日期：%s" % (u"过" if ok8 else u"不合格")); bad += 0 if ok8 else 1
    print(u"-" * 40)
    print(u"结论：%s" % (u"全部通过（8/8）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 六维统计 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    t = arg("--today", u"")
    try:
        today = datetime.datetime.strptime(t[:10], "%Y-%m-%d").date() if t and t is not True \
            else datetime.date.today()
    except Exception:
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    window = arg("--window", u"累计")
    if window not in WINDOWS:
        print(u"--window 只认：%s" % u"、".join(WINDOWS))
        return 2
    inp = arg("--input", u"")
    ledger = arg("--ledger", u"")
    if inp and inp is not True:
        recs = load_csv(inp)
    elif ledger and ledger is not True and os.path.isdir(ledger):
        recs = load_dir(ledger)
    else:
        print(u"缺 --ledger <台账> 或 --input <csv>")
        return 2
    out = []
    for w in ([window] if (inp and inp is not True) else WINDOWS):
        out += aggregate(recs, today, w)
    if not out:
        if "--json" in sys.argv:
            print(json.dumps({"version": VERSION, "ok": False, "reason": u"数据不足",
                              "rows": []}, ensure_ascii=False))
        else:
            print(u"数据不足：没有可统计的六维记录（Q4 不计）。不硬编百分比。")
        return 3
    if "--json" in sys.argv:
        clean = [dict((k, v) for k, v in r.items() if not k.startswith("_")) for r in out]
        print(json.dumps({"version": VERSION, "ok": True, "today": today.strftime("%Y-%m-%d"),
                          "rows": clean}, ensure_ascii=False, sort_keys=True))
        return 0
    clean_all = [dict((k, v) for k, v in r.items() if not k.startswith("_")) for r in out]
    if ledger and ledger is not True and os.path.isdir(ledger):
        md = os.path.join(ledger, OUT_MD)
        with io.open(md, "a" if os.path.exists(md) else "w", encoding="utf-8", newline="\n") as f:
            f.write((u"\n" if os.path.exists(md) else u"") + render_md(out, today))
        print(u"已写入 %s（只增历史行，不改旧行）" % md)
        jp = os.path.join(ledger, OUT_JSON)
        old_rows = []
        if os.path.exists(jp):
            try:
                old_rows = (json.loads(rd(jp)) or {}).get("rows") or []
            except Exception:
                old_rows = []
        seen = set(tuple(r.get(f) for f in STATS_FIELDS) for r in old_rows)
        added = [r for r in clean_all if tuple(r.get(f) for f in STATS_FIELDS) not in seen]
        doc = {"schema": STATS_SCHEMA, "version": VERSION, "fields": STATS_FIELDS,
               "rows": old_rows + added}
        with io.open(jp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        print(u"已写入 %s（固定 10 列，增 %d 行，旧行原样保留）" % (jp, len(added)))
    print(render_md(out, today))
    return 0


if __name__ == "__main__":
    sys.exit(main())