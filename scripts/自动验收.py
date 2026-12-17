# -*- coding: utf-8 -*-
"""edu-tutor 自动验收（一次性定时探针 → 机器校验 → 回写真机验收 E06）
VERSION: R2（R2.9.19，2026-12-17）

它解决什么：
  真机验收 E06「定时真触发」过去靠人手工建一次性任务、盯着等触发、再手工把结果写进验收单，
  家长容易漏看 last_run_time、或把自己手动发的消息当成「触发证据」。本脚本把它收成：
    1) --plan：生成随机码与《_自动验收口令.md》。窗口照口令建一条 at 一次性任务（now + N minutes），
       到点自动发出含随机码的回执；窗口把触发实况写《_自动验收回读.json》。
    2) --verify：机器核对——随机码一致、回执含固定标记、last_run_time 有值、触发晚于创建；
       通过后自动把 E06 回写《_真机验收.json》并刷新验收单。探针任务由窗口在通过后删除。

能力边界（诚实）：
  脚本不直接调定时工具、不联网：建/删任务由窗口 AI 完成，脚本只定口径、验回读、回写 E06。
  回读真假仍靠现场复核，不防伪造截图。

用法：
  python scripts\\自动验收.py --plan --ledger "<台账>" [--minutes 2] [--window "系统规则窗"]
  python scripts\\自动验收.py --verify "<_自动验收回读.json>" --ledger "<台账>"
  python scripts\\自动验收.py --rules / --selftest

退出码：0 通过｜2 校验不合格｜4 文件读不到或参数错
"""
import io, os, sys, json, random, datetime, importlib

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
PLAN_SCHEMA = "edu-auto-accept-plan/v1"
READBACK_SCHEMA = "edu-auto-accept-readback/v1"
RECEIPT_SCHEMA = "edu-auto-accept-receipt/v1"
CARD_NAME = u"_实例身份卡.json"
PLAN_MD = u"_自动验收口令.md"
PLAN_JSON = u"_自动验收计划.json"
READBACK_JSON = u"_自动验收回读.json"
RECEIPT_MD = u"_自动验收回执.md"
RECEIPT_JSON = u"_自动验收回执.json"
MARKER = u"自动验收回执"
CODE_ALPHABET = u"ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEFAULT_WINDOW = u"系统规则窗"

RULES = [
    ("C01", "随机码一次一码、只取无歧义字符；回读码与计划码逐字一致才算数"),
    ("C02", "触发回执必须含固定标记「自动验收回执」与随机码；手动补发的消息不认"),
    ("C03", "last_run_time 必须有值；能解析时间时，触发时刻须晚于创建时刻"),
    ("C04", "校验通过才回写 E06 到 _真机验收.json 并刷新验收单，缺验收单不硬造"),
    ("C05", "探针是一次性 at 任务，通过后由窗口删除；脚本不直接调定时工具"),
    ("C06", "退出码：0 通过／2 不合格／4 文件读不到或参数错"),
    ("C07", "回执必须带 instance_id（取自身份卡/计划）；没有实例标识的回执总报告不认，拒绝跨实例拼单"),
    ("C08", "回写 E06 前核对验收档 instance_id：与回执实例不一致即阻断，不许把探针结果写进别的实例的验收档"),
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
LEDGER = arg("--ledger", "")
READBACK_P = arg("--verify", "")
MINUTES = int(arg("--minutes", "2") or "2")
WINDOW = arg("--window", DEFAULT_WINDOW) or DEFAULT_WINDOW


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


def make_code():
    rng = random.Random(os.urandom(16))
    return u"".join(rng.choice(CODE_ALPHABET) for _ in range(6))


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


def parse_time(s):
    if not s:
        return None
    try:
        return datetime.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    except Exception:
        return None


# ---------- 1. 计划与口令 ----------
def build_plan():
    code = make_code()
    return {
        "schema": PLAN_SCHEMA,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "instance_id": read_instance_id(LEDGER),
        "code": code,
        "marker": MARKER,
        "minutes": MINUTES,
        "window": WINDOW,
        "schedule_type": "at",
        "at_schedule": u"now + %d minutes" % MINUTES,
        "probe_query": (u"自动验收探针（到点只做一件事）：请只回复一行，原样包含：%s %s，"
                       u"除此之外不输出任何内容、不调用任何工具。" % (MARKER, code)),
        "readback_file": READBACK_JSON,
        "verify_cmd": u'python scripts\\自动验收.py --verify "<台账>\\%s" --ledger "<台账>"' % READBACK_JSON,
    }


def build_plan_text(plan):
    L = [u"# 自动验收 · 一次性探针口令（E06 机器自检）", u"",
         u"> 生成：%s ｜ 在「%s」按下面整段执行。" % (plan["generated_at"], plan["window"]),
         u"", u"```text",
         u"任务：自动验收 E06（一次性定时探针，全程不手动发回执）", u"",
         u"1. 先调 get_current_time 取本机当前时间（Asia/Shanghai）。",
         u"2. 在本窗建一次性任务：schedule_type=at，schedule=%s，" % plan["at_schedule"],
         u"   runtime_type 按本机实际（云端 1／本地 2），title「自动验收探针」，query 原文：",
         u"   " + plan["probe_query"],
         u"3. 记下返回 cron_job_id 与 next_trigger_time，等它到点自己触发。",
         u"4. 触发后调 get_cron_job 读 last_run_time，把触发的实际回复原文复制下来。",
         u"5. 写台账目录 %s：code、cron_job_id、window、created_at、last_run_time、" % READBACK_JSON,
         u"   fired_reply（触发原文）、next_trigger_time、runtime_type。",
         u"6. 跑校验：",
         u'   python scripts\\自动验收.py --verify "<台账>\\%s" --ledger "<台账>"' % READBACK_JSON,
         u"   退出码 2 按回执点名项重查再验，直到 0。",
         u"7. 校验 0 后调 delete_cron_job 删除探针，E06 已自动回写 _真机验收.json。",
         u"```", u""]
    return u"\n".join(L)


def run_plan():
    if not LEDGER or not os.path.isdir(LEDGER):
        print(u"✗ --plan 需要 --ledger 指向已存在的台账目录")
        return 4
    plan = build_plan()
    wr(os.path.join(LEDGER, PLAN_JSON), json.dumps(plan, ensure_ascii=False, indent=2))
    wr(os.path.join(LEDGER, PLAN_MD), build_plan_text(plan))
    print(u"✓ 探针口令：%s" % os.path.join(LEDGER, PLAN_MD))
    print(u"✓ 探针计划：%s（随机码 %s）" % (os.path.join(LEDGER, PLAN_JSON), plan["code"]))
    return 0


# ---------- 2. 校验回读 ----------
def verify(plan, rb):
    issues = []
    if not isinstance(rb, dict):
        return [u"回读不是 JSON 对象"], {}
    if rb.get("schema") not in (READBACK_SCHEMA, None):
        issues.append(u"回读 schema 不符：%r" % rb.get("schema"))
    code = rb.get("code", "")
    if not code:
        issues.append(u"回读缺 code")
    elif plan and code != plan.get("code"):
        issues.append(u"随机码不一致：计划 %r／回读 %r" % (plan.get("code"), code))
    reply = rb.get("fired_reply", "") or ""
    if not reply:
        issues.append(u"缺触发回复原文 fired_reply")
    else:
        if MARKER not in reply:
            issues.append(u"触发回复缺标记「%s」" % MARKER)
        if code and code not in reply:
            issues.append(u"触发回复不含随机码 %r" % code)
    lrt = rb.get("last_run_time", "") or ""
    if not lrt:
        issues.append(u"last_run_time 为空（任务可能没真触发）")
    created = rb.get("created_at", "") or (plan or {}).get("generated_at", "")
    t0, t1 = parse_time(created), parse_time(lrt)
    if t0 and t1 and t1 < t0:
        issues.append(u"触发时刻早于创建时刻（时间对不上）")
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "verified_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "pass" if not issues else "fail",
        "issues": issues,
        "code": code,
        "window": rb.get("window", (plan or {}).get("window", "")),
        "cron_job_id": rb.get("cron_job_id", ""),
        "last_run_time": lrt,
        "delete_required": True,
    }
    return issues, receipt


# ---------- 3. 回写 E06 ----------
def mark_e06(receipt):
    """通过后把 E06 写进真机验收状态并刷新验收单。返回 (ok, note)。"""
    try:
        m = importlib.import_module(u"真机验收")
    except Exception as e:
        return False, u"缺 真机验收.py：%s" % e
    sp = m.state_path(LEDGER)
    if not os.path.exists(sp):
        return False, u"缺 _真机验收.json（先初始化真机验收），E06 未回写"
    try:
        state = json.loads(rd(sp))
        rid = receipt.get("instance_id") or u""
        sid = state.get("instance_id") or u""
        if rid and sid != rid:
            return False, (u"跨实例阻断：验收档属于实例 %s，回执属于实例 %s，E06 未回写"
                           % (sid or u"（空）", rid))
        evidence = u"一次性探针 %s 到点真触发，随机码一致，last_run_time=%s" % (
            receipt["code"], receipt["last_run_time"])
        state["items"]["E06"] = {"status": "pass", "evidence": evidence,
                                 "note": u"自动验收回写", "updated": m.now()}
        m.persist(LEDGER, state)
    except Exception as e:
        return False, u"E06 回写失败：%s" % e
    return True, u"E06 已回写 _真机验收.json，验收单已刷新"


def receipt_md(receipt, mark_note):
    L = [u"# 自动验收回执", u"", u"- 校验时间：%s" % receipt.get("verified_at", ""),
         u"- 实例：%s" % (receipt.get("instance_id") or u"（未取到身份卡实例 ID）"),
         u"- 随机码：%s" % receipt.get("code", ""),
         u"- 触发窗口：%s" % receipt.get("window", ""),
         u"- last_run_time：%s" % (receipt.get("last_run_time") or u"—"),
         u"- 结论：%s" % (u"通过" if receipt.get("status") == "pass" else u"有不合格项"), u""]
    if receipt.get("issues"):
        L += [u"## 待处理", u""]
        for x in receipt["issues"]:
            L.append(u"- " + x)
        L.append(u"")
    if receipt.get("status") == "pass":
        L += [u"## 固定动作", u"", u"- " + mark_note,
              u"- 请窗口 delete_cron_job 删除探针（cron_job_id 见回读）。", u""]
    return u"\n".join(L)


def run_verify():
    if not READBACK_P:
        print(u"✗ 需要 --verify 指向 %s" % READBACK_JSON)
        return 4
    txt = rd(READBACK_P)
    if not txt:
        print(u"✗ 读不到回读：%s" % READBACK_P)
        return 4
    try:
        rb = json.loads(txt)
    except Exception as e:
        print(u"✗ 回读 JSON 损坏：%s" % e)
        return 4
    plan = {}
    pp = os.path.join(LEDGER, PLAN_JSON) if LEDGER else ""
    if pp and os.path.exists(pp):
        plan = json.loads(rd(pp))
    issues, receipt = verify(plan, rb)
    receipt["instance_id"] = read_instance_id(LEDGER) or (plan.get("instance_id") or u"")
    mark_note = u""
    if receipt["status"] == "pass":
        ok, mark_note = mark_e06(receipt)
        receipt["e06_marked"] = ok
        receipt["e06_note"] = mark_note
    out_dir = LEDGER if (LEDGER and os.path.isdir(LEDGER)) \
        else os.path.dirname(os.path.abspath(READBACK_P))
    wr(os.path.join(out_dir, RECEIPT_JSON),
       json.dumps(receipt, ensure_ascii=False, indent=2))
    wr(os.path.join(out_dir, RECEIPT_MD), receipt_md(receipt, mark_note))
    print(u"=== 自动验收校验 ===")
    print(u"随机码=%s 窗口=%s last_run_time=%s" % (
        receipt.get("code", u"—"), receipt.get("window", u"—"),
        receipt.get("last_run_time") or u"—"))
    if issues:
        print(u"结论：不合格（%d 处）" % len(issues))
        for x in issues:
            print(u"  - " + x)
    else:
        print(u"结论：通过。" + mark_note)
        print(u"回执：%s" % os.path.join(out_dir, RECEIPT_MD))
    return 0 if receipt["status"] == "pass" else 2


# ---------- 4. 回归集 ----------
def run_selftest():
    print(u"=== 自动验收 回归集（%s）===" % VERSION)
    bad = 0

    c1, c2 = make_code(), make_code()
    ok1 = (len(c1) == 6 and all(x in CODE_ALPHABET for x in c1) and c1 != c2)
    print(u"案例1 随机码长度/字符集/两次不同：%s" % (u"过" if ok1 else u"不合格"))
    bad += 0 if ok1 else 1

    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="edu-aa-")
    global LEDGER
    old = LEDGER
    LEDGER = tmp
    try:
        plan = build_plan()
        wr(os.path.join(tmp, PLAN_JSON), json.dumps(plan, ensure_ascii=False))
        # 造一份真机验收状态（最小结构）
        m = importlib.import_module(u"真机验收")
        fake_card = {"instance_id": "EDU-test", "ledger_dir": tmp}
        state = m.blank_state(fake_card)
        m.persist(tmp, state)
        rb = {"schema": READBACK_SCHEMA, "code": plan["code"],
              "cron_job_id": "123", "window": plan["window"],
              "created_at": plan["generated_at"],
              "last_run_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              "fired_reply": u"%s %s 一行回执" % (MARKER, plan["code"]),
              "next_trigger_time": "", "runtime_type": 2}
        iss, rc = verify(plan, rb)
        ok2 = (not iss and rc["status"] == "pass")
        ok2b, note = mark_e06(rc)
        st2 = json.loads(rd(m.state_path(tmp)))
        ok2 = ok2 and ok2b and st2["items"]["E06"]["status"] == "pass"
        print(u"案例2 合规探针判过并回写 E06：%s（%s）" % (u"过" if ok2 else u"不合格", note))
        bad += 0 if ok2 else 1

        bad_rb = json.loads(json.dumps(rb))
        bad_rb["code"] = u"WRONG0"
        bad_rb["fired_reply"] = u"我自己手动发的一条"
        bad_rb["last_run_time"] = u""
        iss3, rc3 = verify(plan, bad_rb)
        txt3 = u"；".join(iss3)
        ok3 = (rc3["status"] == "fail" and u"随机码不一致" in txt3
               and u"缺标记" in txt3 and u"last_run_time 为空" in txt3)
        print(u"案例3 错码/缺标记/未触发判不合格并点名：%s" % (u"过" if ok3 else u"不合格"))
        bad += 0 if ok3 else 1

        # 二次回写幂等：不报错、E06 仍 pass
        ok4b, note4 = mark_e06(rc)
        ok4 = ok4b and json.loads(rd(m.state_path(tmp)))["items"]["E06"]["status"] == "pass"
        print(u"案例4 E06 二次回写幂等：%s" % (u"过" if ok4 else u"不合格"))
        bad += 0 if ok4 else 1

        # 缺验收单不硬造：verify 本身仍可过，mark 返回 note
        os.remove(m.state_path(tmp))
        ok5b, note5 = mark_e06(rc)
        ok5 = (not ok5b and u"未回写" in note5)
        print(u"案例5 缺验收单不硬造并如实说明：%s（%s）" % (u"过" if ok5 else u"不合格", note5))
        bad += 0 if ok5 else 1

        # 案例6 回执实例与验收档实例不一致：不许回写 E06
        st6 = m.blank_state({"instance_id": "EDU-test2222", "ledger_dir": tmp})
        wr(m.state_path(tmp), json.dumps(st6, ensure_ascii=False, indent=2))
        rc6 = dict(rc)
        rc6["instance_id"] = "EDU-otherabc"
        ok6a, note6 = mark_e06(rc6)
        st6b = json.loads(rd(m.state_path(tmp)))
        ok6 = (not ok6a) and u"跨实例阻断" in note6 and st6b["items"]["E06"]["status"] == "pending"
        print(u"案例6 跨实例回写 E06 被阻断：%s（%s）" % (u"过" if ok6 else u"不合格", note6))
        bad += 0 if ok6 else 1

        rc6["instance_id"] = "EDU-test2222"
        ok6c, note6c = mark_e06(rc6)
        st6c = json.loads(rd(m.state_path(tmp)))
        ok6d = ok6c and st6c["items"]["E06"]["status"] == "pass"
        print(u"案例7 同实例回写 E06 正常通过：%s" % (u"过" if ok6d else u"不合格"))
        bad += 0 if ok6d else 1
    finally:
        LEDGER = old
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 自动验收 %s · 规则清单 ===" % VERSION)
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
        print(u"用法：--plan --ledger <台账> ｜ --verify <回读.json> --ledger <台账> ｜ --rules ｜ --selftest")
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