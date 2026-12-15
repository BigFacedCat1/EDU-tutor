# -*- coding: utf-8 -*-
"""edu-tutor 升级核对器（升级后自动核对，出机器可读交接报告）
VERSION: R1（R2.9.3，2026-12-15）

它解决什么：
  覆盖升级只换磁盘文件，换完不等于「新规则真的在跑」。过去靠人眼看版本号、看时间点，
  会漏掉四件事：版本号是否自洽、五条定时的 query 是不是新文本、五张飞书表字段有没有缺、
  六窗提示词是否齐。本脚本把这四项一次核对完，落一份机器可读报告，不一致即阻断，
  不把「升级成功」四个字轻易说出口。

能力边界（诚实，不假装）：
  本地能静态核对的——版本源（版本.py）、六窗提示词文件、五表字段契约本身。
  需要平台回读的——客户端里五条定时的 query 原文、飞书五张表的实际字段。
  平台回读通过 --readback <json> 传入（由系统规则窗回读后生成）；没传就标 pending，
  绝不把本地契约冒充成云端实况。

用法：
  python scripts\\升级核对.py --ledger "<学情台账路径>"
  python scripts\\升级核对.py --ledger "<路径>" --readback "<平台回读.json>"
  python scripts\\升级核对.py --json
  python scripts\\升级核对.py --rules
  python scripts\\升级核对.py --selftest

退出码：0 全部通过（ready）／2 有阻断项（blocked）／3 待平台回读（pending_readback）
"""
import io, os, sys, json, re, subprocess, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R1"
REPORT_SCHEMA = "edu-handoff-report/v1"
CONTRACT_NAME = u"五表字段契约.json"
PROMPT_FILE_PARTS = ["assets", u"启动口令与定时任务话术.md"]
SPEC_FILE_PARTS = ["assets", u"定时任务特征句.md"]
CARD_NAME = u"_实例身份卡.json"
CRON_NOS = ["E", "A", "B", "C", "D"]
WINDOW_NS = ["1", "2", "3", "4", "5", "6"]

RULES = [
    ("H01", "升级后必核对四项：版本、五条定时 query、五表字段、六窗提示词；一项不达标不判升级完成"),
    ("H02", "本地核对与平台回读严格分开：脚本不假装能读到客户端调度与飞书云端，平台实况只认 --readback"),
    ("H03", "版本核对调 版本.py --json：版本源自相矛盾或倒退即阻断"),
    ("H04", "定时核对：无平台回读时，有戳且五条全判新才过；没戳待回读，有旧条或漏条阻断"),
    ("H05", "表字段核对：契约字段必须都在平台回读的实际字段里，缺字段阻断；允许实际字段多出（只增不改）"),
    ("H06", "六窗提示词纯本地核对：六窗开场提示词六段都在且有正文，缺一段即阻断"),
    ("H07", "报告落包外 学情台账/_升级交接报告.json，含每项状态与阻断/待回读清单，可被脚本读取"),
    ("H08", "退出码唯一：0 ready、2 blocked、3 pending_readback，调用方只认退出码与报告 status"),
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
INST = arg("--inst", "") or ROOT
READBACK_P = arg("--readback", "")
OUT_P = arg("--out", "")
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


def run_json(script_rel, extra=None):
    """调同仓库脚本 --json，返回 dict（失败返回 {}）。"""
    p = os.path.join(ROOT, *script_rel)
    if not os.path.exists(p):
        return {}
    cmd = [sys.executable, p, "--json"] + (extra or [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=90)
        for ln in (r.stdout or "").split("\n"):
            if ln.strip().startswith("{"):
                return json.loads(ln.strip())
    except Exception:
        return {}
    return {}


# ---------- 1. 版本 ----------
def check_version():
    v = run_json(["scripts", u"版本.py"])
    issues = []
    if not v:
        issues.append(u"版本.py 没跑成或无 JSON 输出")
        return {"status": "fail", "issues": issues, "detail": {}}
    if not v.get("ok"):
        issues.extend(v.get("issues") or [u"版本源不一致"])
    return {
        "status": "pass" if not issues else "fail",
        "issues": issues,
        "detail": {
            "skill_version": v.get("skill_version"),
            "history_max": v.get("history_max"),
            "warn": v.get("warn") or [],
        },
    }


# ---------- 2. 定时 query ----------
def parse_cron_spec(text):
    """从特征句清单读 {条号: [特征句...]}。"""
    out = {}
    for line in text.split("\n"):
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) != 4 or cells[0] not in CRON_NOS:
            continue
        cues = re.findall(u"`([^`]+)`", cells[3])
        if not cues:
            cues = [c.strip() for c in cells[3].split(u"、") if c.strip()]
        out[cells[0]] = cues
    return out


def cron_from_readback(rb_cron, spec):
    """用平台回读的 query 原文逐条核对特征句。返回 (items, issues)。"""
    items, issues = {}, []
    for no in CRON_NOS:
        entry = rb_cron.get(no) if isinstance(rb_cron, dict) else None
        q = (entry or {}).get("query", "") if isinstance(entry, dict) else ""
        if not q and isinstance(entry, str):
            q = entry
        cues = spec.get(no, [])
        miss = [c for c in cues if c not in q]
        if not q:
            items[no] = {"state": "pending", "missing_cues": cues, "why": u"平台回读缺这条"}
            issues.append(u"%s 定时无平台回读原文" % no)
        elif miss:
            items[no] = {"state": "fail", "missing_cues": miss,
                         "why": u"query 缺特征句：%s" % u"、".join(miss)}
            issues.append(u"%s 定时 query 缺 %d 句" % (no, len(miss)))
        else:
            items[no] = {"state": "pass", "missing_cues": [], "why": u""}
    return items, issues


def check_cron(rb):
    spec = parse_cron_spec(rd(os.path.join(ROOT, *SPEC_FILE_PARTS)))
    rb_cron = (rb or {}).get("cron_queries")
    if rb_cron:
        items, issues = cron_from_readback(rb_cron, spec)
        status = "fail" if issues else "pass"
        return {"status": status, "issues": issues, "source": "platform_readback", "detail": items}

    local = run_json(["scripts", u"定时体检.py"],
                     ["--ledger", LEDGER or ""])
    has_stamp = bool(local.get("has_stamp"))
    items = {}
    for it in local.get("items", []):
        items[it["no"]] = {"state": it["state"], "why": it.get("why", ""),
                           "missing": it.get("miss", 0)}
    if not has_stamp:
        return {"status": "pending", "issues": [], "source": "local_stamp",
                "detail": items, "note": u"本机无定时戳，待平台回读 query 原文"}
    rebuild = local.get("rebuild") or []
    issues = [u"%s 定时需重建（%s）" % (no, (items.get(no, {}).get("why") or u"旧/漏"))
              for no in rebuild]
    return {"status": "fail" if issues else "pass", "issues": issues,
            "source": "local_stamp", "detail": items}


# ---------- 3. 五表字段 ----------
def load_contract():
    p = os.path.join(ROOT, "assets", CONTRACT_NAME)
    txt = rd(p)
    if not txt:
        return None, u"读不到字段契约：%s" % p
    try:
        return json.loads(txt), ""
    except Exception as e:
        return None, u"字段契约 JSON 损坏：%s" % e


def normalize_table_key(key, contract):
    """把回读里的表名/「表N」归一到契约表名。"""
    if not isinstance(key, str):
        return ""
    k = key.strip()
    for t in contract["tables"]:
        if k == t["name"] or k == u"表%d" % t["id"] or k == str(t["id"]):
            return t["name"]
    return ""


def diff_fields(expected, actual):
    """契约字段里没出现在实际字段中的（按列名，去空白）。"""
    actual_set = set(a.strip() for a in actual)
    return [f for f in expected if f.strip() not in actual_set]


def check_tables(rb):
    contract, err = load_contract()
    if err:
        return {"status": "fail", "issues": [err], "detail": {}}

    # 本地先核契约自身完整性：五表齐、每表字段非空
    local_issues = []
    if len(contract.get("tables", [])) != 5:
        local_issues.append(u"契约里表数量不是 5")
    for t in contract.get("tables", []):
        if not t.get("fields"):
            local_issues.append(u"%s 契约字段为空" % t.get("name"))
    if local_issues:
        return {"status": "fail", "issues": local_issues, "detail": {}}

    rb_tables = (rb or {}).get("table_fields")
    if not rb_tables:
        return {"status": "pending", "issues": [], "source": "contract_only",
                "note": u"待飞书回读五表实际字段",
                "expected": {t["name"]: t["fields"] for t in contract["tables"]}}

    detail, issues = {}, []
    for key, actual in rb_tables.items():
        name = normalize_table_key(key, contract)
        if not name:
            continue
        t = next(x for x in contract["tables"] if x["name"] == name)
        missing = diff_fields(t["fields"], actual or [])
        detail[name] = {"actual_count": len(actual or []), "missing": missing}
        if missing:
            issues.append(u"%s 缺字段：%s" % (name, u"、".join(missing)))
    seen = set(detail)
    for t in contract["tables"]:
        if t["name"] not in seen:
            issues.append(u"%s 平台回读里没有这张表" % t["name"])
    return {"status": "fail" if issues else "pass", "issues": issues,
            "source": "platform_readback", "detail": detail}


# ---------- 4. 六窗提示词 ----------
def parse_windows(text):
    """定位六窗开场提示词六段，返回 {窗口号: 正文长度}。"""
    # 只在「六窗开场提示词」节内找，避免误命中别处的 ### 窗口
    start = text.find(u"六窗开场提示词")
    seg = text[start:] if start >= 0 else text
    out = {}
    marks = [(m.start(), m.group(1)) for m in re.finditer(r"###\s*窗口\s*([1-6])\b", seg)]
    for i, (pos, n) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(seg)
        body = seg[pos:end]
        # 去掉标题行后的剩余字符数
        nl = body.find("\n")
        out[n] = len(body[nl + 1:].strip()) if nl >= 0 else 0
    return out


def check_windows():
    txt = rd(os.path.join(ROOT, *PROMPT_FILE_PARTS))
    if not txt:
        return {"status": "fail", "issues": [u"读不到启动口令与话术文件"], "detail": {}}
    found = parse_windows(txt)
    issues = []
    for n in WINDOW_NS:
        if n not in found:
            issues.append(u"缺窗口 %s 开场提示词" % n)
        elif found[n] < 20:
            issues.append(u"窗口 %s 提示词正文过短（疑似空段）" % n)
    return {"status": "fail" if issues else "pass", "issues": issues,
            "detail": {"window_body_len": found}}


# ---------- 汇总 ----------
def overall(checks):
    statuses = [c["status"] for c in checks.values()]
    if "fail" in statuses:
        return "blocked"
    if "pending" in statuses:
        return "pending_readback"
    return "ready"


def load_readback():
    txt = rd(READBACK_P)
    if not txt:
        return {}
    try:
        return json.loads(txt)
    except Exception:
        return {}


def instance_id():
    card = rd(os.path.join(LEDGER, CARD_NAME)) if LEDGER else ""
    if card:
        try:
            return json.loads(card).get("instance_id", "")
        except Exception:
            return ""
    return ""


def build_report():
    rb = load_readback()
    checks = {
        "version": check_version(),
        "cron_queries": check_cron(rb),
        "table_fields": check_tables(rb),
        "window_prompts": check_windows(),
    }
    status = overall(checks)
    blocking = []
    pending = []
    for name, c in checks.items():
        if c["status"] == "fail":
            blocking.extend(u"[%s] %s" % (name, x) for x in c.get("issues", []))
        elif c["status"] == "pending":
            pending.append(name)
    return {
        "schema": REPORT_SCHEMA,
        "script_version": VERSION,
        "instance_id": instance_id(),
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "ledger": LEDGER or "",
        "readback_used": bool(rb),
        "status": status,
        "checks": checks,
        "blocking_issues": blocking,
        "pending_readback": pending,
    }


# ---------- 回归集 ----------
def run_selftest():
    print(u"=== 升级核对器 回归集（%s）===" % VERSION)

    win_txt = u"## 二·五、六窗开场提示词\n### 窗口 1\n" + u"甲" * 50 + \
              u"\n### 窗口 2\n" + u"乙" * 50 + u"\n### 窗口 3\n" + u"丙" * 50 + \
              u"\n### 窗口 4\n" + u"丁" * 50 + u"\n### 窗口 5\n" + u"戊" * 50 + \
              u"\n### 窗口 6\n" + u"己" * 50
    w = parse_windows(win_txt)
    ok1 = (len(w) == 6 and all(v >= 20 for v in w.values()))
    print(u"案例1 六窗提示词解析：%s（%d 段）" % (u"过" if ok1 else u"不合格", len(w)))

    expected = [u"记录编号", u"科目", u"维度"]
    ok_a = diff_fields(expected, [u"记录编号", u"科目", u"维度", u"多一列"]) == []
    ok_b = diff_fields(expected, [u"记录编号", u"维度"]) == [u"科目"]
    print(u"案例2 字段差异比对：%s（齐=过、缺科目被识别=%s）" %
          (u"过" if (ok_a and ok_b) else u"不合格", u"是" if ok_b else u"否"))

    spec = {u"E": [u"全窗待办", u"待办扫描.py --all"]}
    rb_good = {u"E": {u"query": u"前缀 全窗待办 待办扫描.py --all 后缀"}}
    rb_bad = {u"E": {u"query": u"没有特征句的旧文本"}}
    items_g, _ = cron_from_readback(rb_good, spec)
    items_b, iss_b = cron_from_readback(rb_bad, spec)
    ok3 = items_g[u"E"]["state"] == "pass" and items_b[u"E"]["state"] == "fail" and iss_b
    print(u"案例3 定时特征句核对：%s（含句过、缺句阻断）" % (u"过" if ok3 else u"不合格"))

    c_pass = {k: {"status": "pass"} for k in ("a", "b")}
    c_pend = {"a": {"status": "pass"}, "b": {"status": "pending"}}
    c_fail = {"a": {"status": "pass"}, "b": {"status": "fail", "issues": [u"x"]}}
    ok4 = overall(c_pass) == "ready" and overall(c_pend) == "pending_readback" \
        and overall(c_fail) == "blocked"
    print(u"案例4 总体状态判定：%s" % (u"过" if ok4 else u"不合格"))
    return 0 if (ok1 and ok_a and ok_b and ok3 and ok4) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 升级核对器 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    report = build_report()
    out = OUT_P or (os.path.join(LEDGER, u"_升级交接报告.json") if LEDGER
                    else os.path.join(INST, u"_升级交接报告.json"))
    if os.path.isdir(os.path.dirname(out) or "."):
        with io.open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))

    if AS_JSON:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(u"=== 升级核对 %s · 结论：%s ===" % (VERSION, report["status"]))
        for name, c in report["checks"].items():
            print(u"  %-14s %s%s" %
                  (name, {"pass": u"通过", "fail": u"阻断", "pending": u"待平台回读"}[c["status"]],
                   (u"：" + u"；".join(c["issues"])) if c.get("issues") else u""))
        if report["blocking_issues"]:
            print(u"\n阻断项：")
            for b in report["blocking_issues"]:
                print(u"  - " + b)
        if report["pending_readback"]:
            print(u"\n待平台回读：%s（系统规则窗回读 query/字段后用 --readback 传入）"
                  % u"、".join(report["pending_readback"]))
        print(u"\n报告：%s" % out)
        print(u"")
        print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
        print(u"- 是什么：")
        print(u"- 哪一次升级：")
        print(u"- 够不够转正（同一坑再现 2 次就改规则）：")

    return {"ready": 0, "blocked": 2, "pending_readback": 3}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
