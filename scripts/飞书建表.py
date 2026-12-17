# -*- coding: utf-8 -*-
"""edu-tutor 飞书五表一次建齐（建表口令生成 + 字段回读校验）
VERSION: R2（R2.9.19，2026-12-17）

它解决什么：
  五张飞书表过去靠家长/助手对着话术第五节逐张逐列建，一次只敢确认一张表，
  容易漏列、漏第 5 张、建成旧 15 列；家长要反复点授权、来回确认。
  本脚本把「建表」收成两件机器能做的事：
    1) --plan：从 assets/五表字段契约.json 生成《_飞书建表口令.md》+ 计划 JSON，
       是一整段可一次交给系统规则窗的指令：**家长只过一次授权**，AI 一口气建齐
       五张表与全部字段，建完立刻回读字段名写入回读 JSON。
    2) --verify：拿回读 JSON 对契约逐表逐列比对（列名逐字、缺列阻断、允许多出），
       出《_飞书建表回执.md/.json》；退出码 0 全过 / 2 有缺 / 4 文件读不到或损坏。

能力边界（诚实）：
  本脚本只用标准库、不联网、不直连飞书；建表动作由系统规则窗的 AI 在一次授权后完成，
  脚本负责「把口令给全、把回读验死」。回读 JSON 的真假仍靠现场复核，不防伪造。

用法：
  python scripts\\飞书建表.py --plan --ledger "<学情台账路径>"
  python scripts\\飞书建表.py --verify "<_飞书建表回读.json>" --ledger "<台账>"
  python scripts\\飞书建表.py --verify "<回读.json>" --json
  python scripts\\飞书建表.py --rules
  python scripts\\飞书建表.py --selftest

退出码：0 通过｜2 有缺列或表不齐｜4 契约/回读文件读不到或参数错
"""
import io, os, sys, json, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
PLAN_SCHEMA = "edu-table-build-plan/v1"
RECEIPT_SCHEMA = "edu-table-build-receipt/v1"
CARD_NAME = u"_实例身份卡.json"
CONTRACT_REL = ("assets", u"五表字段契约.json")
PLAN_MD = u"_飞书建表口令.md"
PLAN_JSON = u"_飞书建表计划.json"
RECEIPT_MD = u"_飞书建表回执.md"
RECEIPT_JSON = u"_飞书建表回执.json"

RULES = [
    ("T01", "字段以 assets/五表字段契约.json 为唯一标准，表序固定：学情档案／错题轻量／错题深度／考卷题库／教材页码"),
    ("T02", "--plan 只生成口令与计划，不联网不建表；建表动作由系统规则窗在一次授权后完成"),
    ("T03", "口令要求一次授权建齐五张表与全部字段，第 5 张教材页码对照表首建必建，不许只建三四张"),
    ("T04", "建完必须回读每张表的字段名列表写回读 JSON，再跑 --verify；没回读不许说建齐"),
    ("T05", "校验按列名逐字比对：缺列阻断并点名；实际多出字段只提示不阻断（只增不改）"),
    ("T06", "表键认表名、「表N」或契约 id；五张表缺任意一张即失败"),
    ("T07", "退出码唯一：0 全过／2 有缺或表不齐／4 契约或回读文件读不到或损坏"),
    ("T08", "回执落包外台账 _飞书建表回执.json/.md，可被后续核对读取；不写进技能目录"),
    ("T09", "回执必须带 instance_id（取自身份卡）；没有实例标识的回执总报告不认，拒绝跨实例拼单"),
    ("T10", "建完绑定前先在飞书全局登记表「实例登记」登记本实例 Base，并回读 _实例登记回读.json 供 实例校验.py --bind-feishu 核对"),
]

# 字段类型建议（仅作建表口令里的提示；契约字段名是唯一硬标准）
FIELD_KIND = {
    u"维度": u"单选：基础识记／术语辨析／概念理解／应用能力／答题规范／应试策略／长期追踪题",
    u"错因类别": u"单选：审题／计算／词汇概念／注意力／情绪／前置知识缺失",
    u"掌握状态": u"单选：短期通过／当堂通过／24 小时独立通过／7 天变式通过／15–30 天综合复测",
    u"数据状态(Q档)": u"单选：Q1／Q2／Q3／Q4",
    u"数据可信度(考试性质)": u"单选：真／预测／小测验",
    u"数据可信度": u"单选：真／预测／小测验",
    u"数据质量(Q1–Q4)": u"单选：Q1／Q2／Q3／Q4",
    u"数据质量(Q档)": u"单选：Q1／Q2／Q3／Q4",
    u"册次": u"单选：上册／下册／全一册",
    u"四张照齐": u"单选：是／否",
    u"是否已拍正文页": u"单选：是／否",
    u"考试类型": u"单选：校考月考／校考期中／小测验／期末",
    u"科目": u"文本或单选（七科）",
}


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
READBACK_P = arg("--verify", "") or arg("--readback", "")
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


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def read_instance_id(ledger):
    """取本台账身份卡的实例 ID（只读；没有卡返回空串）。"""
    p = os.path.join(os.path.abspath(ledger or "."), CARD_NAME)
    txt = rd(p)
    if not txt:
        return u""
    try:
        return json.loads(txt).get("instance_id", u"") or u""
    except Exception:
        return u""


def load_contract():
    p = os.path.join(ROOT, *CONTRACT_REL)
    txt = rd(p)
    if not txt:
        return None, u"读不到字段契约：%s" % p
    try:
        c = json.loads(txt)
    except Exception as e:
        return None, u"字段契约 JSON 损坏：%s" % e
    tables = c.get("tables") or []
    if len(tables) != 5:
        return None, u"契约表数量不是 5（实际 %d）" % len(tables)
    for t in tables:
        if not t.get("name") or not t.get("fields"):
            return None, u"契约里有表缺名称或字段：%s" % t.get("name", u"?")
    return c, u""


def table_fields_map(contract):
    return [(t["id"], t["name"], list(t["fields"])) for t in contract["tables"]]


def build_plan(contract):
    """生成一次性建表计划（机器可读）。"""
    items = []
    for tid, name, fields in table_fields_map(contract):
        items.append({
            "id": tid,
            "name": name,
            "field_count": len(fields),
            "fields": fields,
            "field_hints": {f: FIELD_KIND[f] for f in fields if f in FIELD_KIND},
        })
    return {
        "schema": PLAN_SCHEMA,
        "skill_version": contract.get("skill_version", ""),
        "instance_id": read_instance_id(LEDGER),
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "rule": "一次授权建齐五张表与全部字段；第 5 张教材页码对照表首建必建；建完回读字段名再校验",
        "tables": items,
        "verify_cmd": u'python scripts\\飞书建表.py --verify "<回读.json>" --ledger "<台账路径>"',
    }


def build_plan_text(contract, plan):
    L = []
    L.append(u"# 飞书五表一次建齐 · 建表口令（整段复制或直接对系统规则窗说）")
    L.append(u"")
    L.append(u"> 生成：%s ｜ 契约：assets/五表字段契约.json（%s）" %
             (plan["generated_at"], plan["schema"]))
    L.append(u"> 用法：在「大脸猫 AI 家教系统」窗，家长做一次飞书授权；窗口按下面整段执行。")
    L.append(u"")
    L.append(u"```text")
    L.append(u"任务：飞书五表一次建齐（只过一次授权，建完自校验）")
    L.append(u"")
    L.append(u"1. 只授权一次：用飞书多维表格连接器建一个 Base（_实例身份卡.json 已登记 base_id 则复用同一个，不新建）。")
    L.append(u"2. 同一个 Base 里按下面顺序、一次建齐 5 张表，表名逐字照抄，一张都不许少（第 5 张教材页码对照表首建必建）：")
    for it in plan["tables"]:
        L.append(u"   表 %d · %s（%d 列）" % (it["id"], it["name"], it["field_count"]))
        line = u"      " + u"｜".join(it["fields"])
        L.append(line)
        if it["field_hints"]:
            hints = u"；".join(u"%s＝%s" % (k, v) for k, v in it["field_hints"].items())
            L.append(u"      字段类型提示：" + hints)
    L.append(u"3. 字段名以 assets/五表字段契约.json 为唯一标准：一字不改、不加空格、不换括号全半角；缺一列不算建齐。")
    L.append(u"4. 建完立刻回读：对每张表读回实际字段名列表，写入台账目录 _飞书建表回读.json，格式：")
    L.append(u'   {"base_id":"<Base ID>","table_ids":{"学情档案":"<id>", … 五张齐},"table_fields":{"学情档案":["字段1", …], … 五张齐}}')
    L.append(u"5. 跑校验（0 才算建齐）：")
    L.append(u'   python scripts\\飞书建表.py --verify "<台账路径>\\_飞书建表回读.json" --ledger "<台账路径>"')
    L.append(u"   退出码 2 就把缺的列按清单补齐、再回读再校验，直到 0。")
    L.append(u"6. 校验 0 后在 _共享层变更日志.md 记一行：建表｜日期｜五表建齐｜回读校验通过；")
    L.append(u"   再在飞书全局登记表「实例登记」登记本实例与 Base ID（实例校验.py --registry-plan --base-id <Base ID> 出口令），")
    L.append(u"   回读 _实例登记回读.json 后，再把 base_id/table_ids 登记进 _实例身份卡.json（实例校验.py --bind-feishu 带 --registry-readback）。")
    L.append(u"")
    L.append(u"硬规矩：不许只建三四张就回「建好了」；不许用本地空模板冒充飞书表；不许把字段名写成年头不同的旧名。")
    L.append(u"```")
    L.append(u"")
    return u"\n".join(L)


def normalize_table_key(key, contract):
    if not isinstance(key, str):
        return ""
    k = key.strip()
    for t in contract["tables"]:
        if k == t["name"] or k == u"表%d" % t["id"] or k == str(t["id"]):
            return t["name"]
    return ""


def verify_readback(rb, contract, instance_id=u""):
    """回读 JSON 对契约：缺表/缺列阻断，多出字段只提示。返回 receipt dict（带实例 ID）。"""
    issues = []
    if not isinstance(rb, dict):
        return {"schema": RECEIPT_SCHEMA, "instance_id": instance_id, "status": "fail",
                "issues": [u"回读不是 JSON 对象"], "tables": {}}
    tf = rb.get("table_fields")
    if not isinstance(tf, dict) or not tf:
        return {"schema": RECEIPT_SCHEMA, "instance_id": instance_id, "status": "fail",
                "issues": [u"回读里没有 table_fields（没回读就不算建齐）"], "tables": {}}
    mapped = {}
    for k, v in tf.items():
        n = normalize_table_key(k, contract)
        if not n:
            continue
        if isinstance(v, dict):
            v = v.get("fields") or []
        if not isinstance(v, list):
            v = []
        mapped[n] = [str(x).strip() for x in v]

    tables = {}
    for tid, name, expected in table_fields_map(contract):
        actual = mapped.get(name)
        if actual is None:
            issues.append(u"回读里缺表：%s（表%d）" % (name, tid))
            tables[name] = {"status": "fail", "expected_count": len(expected),
                            "actual_count": 0, "missing": list(expected), "extra": []}
            continue
        aset = set(actual)
        missing = [f for f in expected if f.strip() not in aset]
        extra = [f for f in actual if f not in set(expected)]
        tables[name] = {
            "status": "pass" if not missing else "fail",
            "expected_count": len(expected),
            "actual_count": len(actual),
            "missing": missing,
            "extra": extra,
        }
        if missing:
            issues.append(u"%s 缺字段：%s" % (name, u"、".join(missing)))
    tid_map = rb.get("table_ids") if isinstance(rb.get("table_ids"), dict) else {}
    ids_ok = {}
    for tid, name, _ in table_fields_map(contract):
        val = tid_map.get(name) or tid_map.get(u"表%d" % tid) or tid_map.get(str(tid)) or ""
        ids_ok[name] = bool(str(val).strip())
    if tid_map and not all(ids_ok.values()):
        lacks = [n for n, ok in ids_ok.items() if not ok]
        issues.append(u"table_ids 缺：%s" % u"、".join(lacks))

    return {
        "schema": RECEIPT_SCHEMA,
        "skill_version": contract.get("skill_version", ""),
        "instance_id": instance_id,
        "verified_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "base_id": rb.get("base_id") or "",
        "table_ids": tid_map,
        "status": "pass" if not issues else "fail",
        "issues": issues,
        "tables": tables,
    }


def receipt_md(receipt):
    L = [u"# 飞书五表建表回执", u"",
         u"- 校验时间：%s" % receipt.get("verified_at", ""),
         u"- 实例：%s" % (receipt.get("instance_id") or u"（未取到身份卡实例 ID）"),
         u"- Base：%s" % (receipt.get("base_id") or u"（回读未给）"),
         u"- 结论：%s" % (u"五表建齐，字段与契约一致" if receipt.get("status") == "pass"
                        else u"未建齐（见下）"),
         u"", u"| 表 | 状态 | 契约列数 | 实际列数 | 缺列 | 多出 |", u"|---|---|---|---|---|---|"]
    for name, t in receipt.get("tables", {}).items():
        L.append(u"| %s | %s | %d | %d | %s | %s |" % (
            name, u"通过" if t.get("status") == "pass" else u"不合格",
            t.get("expected_count", 0), t.get("actual_count", 0),
            u"、".join(t.get("missing") or []) or u"—",
            u"、".join(t.get("extra") or []) or u"—"))
    if receipt.get("issues"):
        L += [u"", u"## 待补", u""]
        for x in receipt["issues"]:
            L.append(u"- " + x)
        L += [u"", u"照清单补齐后重新回读 `_飞书建表回读.json`，再跑一次 `飞书建表.py --verify`，退出码 0 才算建齐。"]
    L.append(u"")
    return u"\n".join(L)


def run_plan():
    contract, err = load_contract()
    if err:
        print(u"✗ " + err)
        return 4
    if not LEDGER or not os.path.isdir(LEDGER):
        print(u"✗ --plan 需要 --ledger 指向已存在的学情台账目录")
        return 4
    plan = build_plan(contract)
    pj = os.path.join(LEDGER, PLAN_JSON)
    pm = os.path.join(LEDGER, PLAN_MD)
    wr(pj, json.dumps(plan, ensure_ascii=False, indent=2))
    wr(pm, build_plan_text(contract, plan))
    print(u"✓ 建表口令：%s" % pm)
    print(u"✓ 建表计划：%s（五表 %d 列）" % (pj, sum(t["field_count"] for t in plan["tables"])))
    print(u"下一步：在系统规则窗照《_飞书建表口令.md》执行（家长只过一次授权），建完回读再 --verify。")
    return 0


def run_verify():
    contract, err = load_contract()
    if err:
        print(u"✗ " + err)
        return 4
    if not READBACK_P:
        print(u"✗ 需要 --verify 指向 _飞书建表回读.json")
        return 4
    txt = rd(READBACK_P)
    if not txt:
        print(u"✗ 读不到回读文件：%s" % READBACK_P)
        return 4
    try:
        rb = json.loads(txt)
    except Exception as e:
        print(u"✗ 回读 JSON 损坏：%s" % e)
        return 4
    out_dir = LEDGER if (LEDGER and os.path.isdir(LEDGER)) else os.path.dirname(os.path.abspath(READBACK_P))
    receipt = verify_readback(rb, contract, read_instance_id(out_dir))
    wr(os.path.join(out_dir, RECEIPT_JSON), json.dumps(receipt, ensure_ascii=False, indent=2))
    wr(os.path.join(out_dir, RECEIPT_MD), receipt_md(receipt))
    if AS_JSON:
        print(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    else:
        print(u"=== 飞书五表建表校验 ===")
        for name, t in receipt["tables"].items():
            print(u"  %-10s %-4s 契约 %d 列 / 实际 %d 列%s" % (
                name, u"通过" if t["status"] == "pass" else u"不合格",
                t["expected_count"], t["actual_count"],
                (u"｜缺：" + u"、".join(t["missing"])) if t["missing"] else u""))
        if receipt["issues"]:
            print(u"结论：未建齐（%d 处）" % len(receipt["issues"]))
            for x in receipt["issues"]:
                print(u"  - " + x)
        else:
            print(u"结论：五表建齐，字段与契约一致。")
        print(u"回执：%s" % os.path.join(out_dir, RECEIPT_MD))
    return 0 if receipt["status"] == "pass" else 2


def run_selftest():
    print(u"=== 飞书建表 回归集（%s）===" % VERSION)
    bad = 0
    contract, err = load_contract()
    ok1 = (not err) and len(contract["tables"]) == 5 and \
        [len(t["fields"]) for t in contract["tables"]] == [7, 17, 11, 15, 13]
    print(u"案例1 契约五表与列数（7/17/11/15/13）：%s" % (u"过" if ok1 else u"不合格"))
    bad += 0 if ok1 else 1
    if err:
        return 1

    full = {"base_id": "bas_demo",
            "table_ids": {t["name"]: "tbl_%d" % t["id"] for t in contract["tables"]},
            "table_fields": {t["name"]: list(t["fields"]) for t in contract["tables"]}}
    r2 = verify_readback(full, contract)
    ok2 = (r2["status"] == "pass" and not r2["issues"])
    print(u"案例2 全字段回读判过：%s" % (u"过" if ok2 else u"不合格"))
    bad += 0 if ok2 else 1

    part = json.loads(json.dumps(full))
    part["table_fields"][u"错题轻量登记层"] = [f for f in part["table_fields"][u"错题轻量登记层"]
                                       if f != u"最后动作日期"]
    del part["table_fields"][u"教材页码对照表"]
    r3 = verify_readback(part, contract)
    ok3 = (r3["status"] == "fail"
           and r3["tables"][u"错题轻量登记层"]["missing"] == [u"最后动作日期"]
           and r3["tables"][u"教材页码对照表"]["status"] == "fail")
    print(u"案例3 缺一列＋缺第5张表判不合格并点名：%s" % (u"过" if ok3 else u"不合格"))
    bad += 0 if ok3 else 1

    alt = {"table_fields": {u"表1": list(contract["tables"][0]["fields"]),
                            u"表2": list(contract["tables"][1]["fields"]) + [u"备注（多出）"],
                            u"表3": list(contract["tables"][2]["fields"]),
                            u"表4": list(contract["tables"][3]["fields"]),
                            u"表5": list(contract["tables"][4]["fields"])}}
    r4 = verify_readback(alt, contract)
    ok4 = (r4["status"] == "pass"
           and r4["tables"][u"错题轻量登记层"]["extra"] == [u"备注（多出）"])
    print(u"案例4 表N 表键可识别、多出字段只提示不阻断：%s" % (u"过" if ok4 else u"不合格"))
    bad += 0 if ok4 else 1

    plan = build_plan(contract)
    txt = build_plan_text(contract, plan)
    ok5 = (u"表 5 · 教材页码对照表" in txt and u"只授权一次" in txt
           and u"只建三四张" in txt and u"--verify" in txt)
    print(u"案例5 建表口令含五表、一次授权、回读校验：%s" % (u"过" if ok5 else u"不合格"))
    bad += 0 if ok5 else 1

    r6 = verify_readback(full, contract, u"EDU-test2222")
    ok6 = (r6.get("instance_id") == u"EDU-test2222" and u"EDU-test2222" in receipt_md(r6))
    print(u"案例6 回执带实例 ID 且回执单可见：%s" % (u"过" if ok6 else u"不合格"))
    bad += 0 if ok6 else 1

    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 飞书建表 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--plan" in sys.argv:
        rc = run_plan()
    elif READBACK_P:
        rc = run_verify()
    else:
        print(u"用法：--plan --ledger <台账> ｜ --verify <回读.json> [--ledger <台账>] ｜ --rules ｜ --selftest")
        return 4
    if rc in (0, 2):
        print(u"")
        print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
        print(u"- 是什么：")
        print(u"- 哪一次升级：")
        print(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return rc


if __name__ == "__main__":
    sys.exit(main())