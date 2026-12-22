# -*- coding: utf-8 -*-
"""edu-tutor 一页式总报告（把各环节机器态收成一页，家长只看要做什么）
VERSION: R4（R2.9.31，2026-12-22；区分「初始骨架就绪」与「长期运行状态」，不再把装好说成系统可长期使用）

它解决什么：
  R2.9.15 飞书建表、R2.9.16 教材识别、R2.9.17 自动验收各自落一份回执，加上真机验收、
  备份、身份卡，包外散落六七个机器态文件，家长（和交付的人）没法一眼判断「装到哪了、
  还差什么」。本脚本只读这些回执，聚合成一页：
    1) 一句话总状态：全部完成 / 有没通过 / 还有没开始；
    2) 各环节进度：大白话标签，不甩路径、不出现文件名与技术编号；
    3) 家长待办最多三条，按「先救不通过、再补没开始」排序，照着做即可。

R2（R2.9.19）加固：
  ① 逐项核对「飞书建表 / 教材识别 / 自动验收」三份回执、真机验收档、最新备份 manifest 里的
     instance_id 是否等于本机身份卡实例 ID；缺实例标识或属于别的实例 → 该项判「未通过」并
     注明「非本实例，已拒绝计入」，不许跨实例拼成一份好看的报告。
  ② 新增「系统激活」环节：五张表已绑 + 四条主定时已登记 + 真机验收 PASS 三者全真才通过；
     五表完成不等于系统完成，缺哪样待办就点名哪样。

能力边界（诚实）：
  只读聚合，不建定时、不写飞书、不改任何回执、不替任何环节判过；缺文件就标「未开始」，
  绝不硬造成功。各环节的真假仍以对应回执与真机验收为准。

用法：
  python scripts\\总报告.py --ledger "<学情台账路径>"
  python scripts\\总报告.py --ledger "<路径>" --json   # 同时落机器态 JSON
  python scripts\\总报告.py --rules
  python scripts\\总报告.py --selftest
"""
import io, os, sys, json, datetime, glob

try:
    import 备份 as _backup_mod
except Exception:
    _backup_mod = None

try:
    import 六维统计 as _six_mod
except Exception:
    _six_mod = None

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R4"
REPORT_MD = u"_总报告.md"
REPORT_JSON = u"_总报告.json"
CARD_NAME = u"_实例身份卡.json"
TABLES_RECEIPT = u"_飞书建表回执.json"
TEXTBOOK_RECEIPT = u"_教材识别回执.json"
ACCEPT_RECEIPT = u"_自动验收回执.json"
REAL_NAME = u"_真机验收.json"
MANIFEST_GLOB = u"_备份manifest.json"
SIX_JSON = u"六维长期统计.json"
FIVE_TABLE_SLOTS = (u"学习记录", u"错题", u"周月检", u"校考", u"教材")
REQUIRED_CRON_SLOTS = (u"E", u"A", u"B", u"C")

# 环节顺序即交付顺序；key 同时用于 JSON，label 给家长看
MODULES = [
    ("identity", u"实例身份登记"),
    ("tables", u"飞书五张表"),
    ("textbook", u"教材照片建档"),
    ("accept", u"定时自动验收"),
    ("real", u"真机验收"),
    ("backup", u"备份与恢复演练"),
    ("active", u"系统激活（五表＋定时＋验收）"),
]

# 每个环节给家长的动作句（不出现路径、文件名、编号）
TODO_SENTENCE = {
    "identity": u"先在系统规则窗跑安装编排，生成这台机器的实例身份卡",
    "tables": u"到系统规则窗，按点名缺的表或字段补齐，再验一次",
    "textbook": u"按点名的科目重拍教材照片（封面、版权页、目录、当前单元页），再识别",
    "accept": u"重新建一条一次性定时，到点等它自动回执，不要手动补发",
    "real": u"照真机验收单把没做的项逐项做完并贴证据",
    "backup": u"建一份异盘加密备份，并按备份协议完成一次恢复演练",
    "active": u"到系统规则窗把还差的那几样补齐（五张表、四条主定时、真机验收），让系统状态变成已激活",
}

RULES = [
    ("G01", "总报告只读各环节回执做聚合，不替任何环节判过、不修改任何回执"),
    ("G02", "缺文件一律标「未开始」，不报错、不硬造成功；回执 status=fail 标「未通过」"),
    ("G03", "真机验收按 items 实际通过数计 x/10，全过且 verdict=pass 才算完成，部分完成算未通过"),
    ("G04", "家长待办最多三条：先列未通过项、再列未开始项，按环节顺序取，不甩路径"),
    ("G05", "报告不出现绝对路径、回执文件名与技术字段；机器态另落 _总报告.json"),
    ("G06", "总状态三档：全部完成可使用 / 有未通过先救 / 仅未开始按序往下做"),
    ("G07", "逐项核对实例 ID：三份回执、真机验收档、最新备份 manifest 的 instance_id 必须等于本机身份卡实例 ID；缺标识或属于别的实例一律判未通过并注明「非本实例，已拒绝计入」，拒绝跨实例拼单"),
    ("G08", "五表完成≠系统完成：新增「系统激活」环节，五张表已绑＋四条主定时已登记＋真机验收 PASS 三者全真才通过，未通过须点名还差哪样"),
    ("G09", "备份按真实性分级：同盘只显示「防误删备份」，不写成灾难恢复；须异盘＋removable/offsite＋加密＋该包演练可恢复才算备份环节通过"),
    ("G10", "总状态 ready 改为 skeleton_ready（初始骨架就绪），绝不等于生产可用或长期运行验收"),
    ("G11", "另列「长期运行状态」四项：六维长期统计、最近自动备份运行（含加密/介质/灾难恢复目标）、数据到期扫描、恢复演练；没记录照实写未见"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        elif a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


LEDGER = arg("--ledger", "") or arg("--led", "")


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


def load_json(name):
    txt = rd(os.path.join(LEDGER, name)) if LEDGER else ""
    if not txt:
        return {}
    try:
        d = json.loads(txt)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def latest_backup_manifest():
    """找最新一份备份 manifest 并解析。返回 (found, manifest_or_None, broken)。"""
    best = None
    if LEDGER and os.path.isdir(LEDGER):
        for dp, dns, fns in os.walk(LEDGER):
            dns[:] = [d for d in dns if d not in ("__pycache__", ".git")]
            for fn in fns:
                if fn == MANIFEST_GLOB:
                    p = os.path.join(dp, fn)
                    if best is None or os.path.getmtime(p) > os.path.getmtime(best):
                        best = p
    if best is None:
        return False, None, False
    try:
        m = json.loads(rd(best))
        if not isinstance(m, dict):
            return True, None, True
        return True, m, False
    except Exception:
        return True, None, True


# ---------- 各环节状态采集（pass / fail / missing） ----------
def receipt_status(name, cid):
    """读建表/教材/自动验收三类回执：先核实例 ID，再按 status。"""
    r = load_json(name)
    if not r:
        return "missing", u""
    rid = r.get("instance_id") or u""
    if not rid:
        return "fail", u"非本实例回执（缺实例标识），已拒绝计入"
    if not cid or rid != cid:
        return "fail", u"非本实例回执（属于 %s），已拒绝计入" % rid
    return ("pass" if r.get("status") == "pass" else "fail"), r.get("verified_at", u"")


def real_status(cid):
    real = load_json(REAL_NAME)
    items = real.get("items") or {}
    if not isinstance(items, dict) or not items:
        return "missing", u""
    rid = real.get("instance_id") or u""
    if not rid:
        return "fail", u"非本实例验收档（缺实例标识），已拒绝计入"
    if not cid or rid != cid:
        return "fail", u"非本实例验收档（属于 %s），已拒绝计入" % rid
    n_pass = sum(1 for x in items.values() if isinstance(x, dict) and x.get("status") == "pass")
    n_total = len(items)
    if n_pass == n_total and real.get("verdict") == "pass":
        return "pass", u"%d/%d" % (n_pass, n_total)
    return "fail", u"%d/%d" % (n_pass, n_total)


def backup_status(cid):
    found, m, broken = latest_backup_manifest()
    if not found:
        return "missing", u""
    if broken or m is None:
        return "fail", u"备份清单损坏，已拒绝计入"
    mid = m.get("instance_id") or u""
    if not mid:
        return "fail", u"非本实例备份（缺实例标识），已拒绝计入"
    if not cid or mid != cid:
        return "fail", u"非本实例备份（属于 %s），已拒绝计入" % mid
    if _backup_mod is None:
        return "fail", u"备份分级脚本缺失，无法核对真实性"
    cls = _backup_mod.classify_manifest(m, LEDGER)
    detail = cls.get("level") or u"备份状态未知"
    if cls.get("same_disk") is True:
        detail = detail.replace(u"｜已完成恢复演练", u"｜已演练（仅同盘）")
    return ("pass" if cls.get("complete") else "fail"), detail


def derive_active(card, states):
    """三项派生：五表已绑、四条主定时已登记、真机验收 PASS（实例已核）。"""
    feishu = card.get("feishu") or {}
    tables = feishu.get("tables") or {}
    tb = bool((feishu.get("base_id") or u"").strip()) and \
        all((tables.get(k) or u"").strip() for k in FIVE_TABLE_SLOTS)
    cron = card.get("cron") or {}
    tr = all((cron.get(k) or u"").strip() for k in REQUIRED_CRON_SLOTS)
    ap = states["real"][0] == "pass"
    return bool(tb), bool(tr), bool(ap)


def active_status(card, states, cid):
    if not cid:
        return "missing", u""
    tb, tr, ap = derive_active(card, states)
    miss = []
    if not tb:
        miss.append(u"五张表")
    if not tr:
        miss.append(u"四条主定时")
    if not ap:
        miss.append(u"真机验收")
    if not miss:
        return "pass", u""
    detail = u"还差：" + u"、".join(miss)
    if (card.get("state") or {}).get("active"):
        detail += u"（身份卡状态与回执不符，已按实际计）"
    return "fail", detail


def six_focus():
    """从六维长期统计.json 取自动生成的薄弱维度/失分贡献率/下周训练重点。"""
    d = load_json(SIX_JSON)
    focus = d.get("focus") or []
    if not focus and d.get("rows") and _six_mod is not None:
        try:
            focus = _six_mod.build_focus(d.get("rows") or [])
        except Exception:
            focus = []
    return focus if isinstance(focus, list) else []


def collect_states():
    states = {}
    card = load_json(CARD_NAME)
    cid = card.get("instance_id") or u""
    states["identity"] = ("pass" if cid else "missing", u"")
    states["tables"] = receipt_status(TABLES_RECEIPT, cid)
    states["textbook"] = receipt_status(TEXTBOOK_RECEIPT, cid)
    states["accept"] = receipt_status(ACCEPT_RECEIPT, cid)
    states["real"] = real_status(cid)
    states["backup"] = backup_status(cid)
    states["active"] = active_status(card, states, cid)
    return states


def overall(states):
    statuses = [states[k][0] for k, _ in MODULES]
    if all(s == "pass" for s in statuses):
        return "skeleton_ready"
    if any(s == "fail" for s in statuses):
        return "blocked"
    return "not_started"


def build_todos(states):
    """先 fail 后 missing，按环节顺序，最多三条。"""
    out = []
    for want in ("fail", "missing"):
        for key, _ in MODULES:
            if states[key][0] == want and key not in ("identity",):
                out.append(TODO_SENTENCE[key])
                if len(out) == 3:
                    return out
    if not out and states["identity"][0] != "pass":
        out.append(TODO_SENTENCE["identity"])
    return out[:3]


HEADLINE = {
    "skeleton_ready": u"初始骨架已就绪（只代表装好；不代表长期运行验收，长期运行情况见下一节）。",
    "blocked": u"有环节没通过，先照下面待办处理完再交付。",
    "not_started": u"还有环节没开始，按各环节顺序往下做。",
}
LABEL = {"pass": u"已完成", "fail": u"未通过", "missing": u"未开始"}


def _read_json(path):
    try:
        if os.path.isfile(path):
            with io.open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def long_run_status():
    """长期运行四项：只读事实，没记录不硬造成功。"""
    out = {}
    led = LEDGER or u""

    six = _read_json(os.path.join(led, SIX_JSON)) if led else {}
    nrows = len(six.get("rows") or []) if isinstance(six, dict) else 0
    nfocus = len(six.get("focus") or []) if isinstance(six, dict) else 0
    out["six"] = {
        "label": u"六维长期统计",
        "status": "recorded" if (nrows or nfocus) else "none",
        "detail": (u"已生成（累计 %d 条记录，训练重点 %d 项）" % (nrows, nfocus))
                  if (nrows or nfocus) else u"暂无记录（完成校考或月检后生成）",
    }

    bs = _read_json(os.path.join(led, u"_备份", u"_自动备份状态.json")) if led else {}
    if isinstance(bs, dict) and bs.get("last_run_time"):
        last = u"%s" % bs.get("last_run_time")
        dt = None
        try:
            dt = datetime.datetime.strptime(last[:10], "%Y-%m-%d").date()
        except Exception:
            dt = None
        fresh = bool(dt and (datetime.date.today() - dt).days <= 8)
        ok = bool(bs.get("ok"))
        enc = bool(bs.get("encrypted") or bs.get("encrypted_media"))
        media = bs.get("media") or u"—"
        disaster = bs.get("disaster_ready")
        if bs.get("same_disk") is True:
            disaster = False
        out["weekly_backup"] = {
            "label": u"每周自动备份",
            "status": "recorded" if (fresh and ok) else "attention",
            "detail": u"最近自动备份 %s（%s；加密：%s；介质：%s；灾难恢复目标：%s）" % (
                last[:16], u"成功" if ok else u"失败",
                u"是" if enc else u"否", media,
                u"是" if disaster is True else (u"否" if disaster is False else u"未确认")),
        }
    else:
        out["weekly_backup"] = {
            "label": u"每周自动备份",
            "status": "none",
            "detail": u"未见自动备份运行记录（需正式用户建 W 并跑过每周回读校验）",
        }

    scans = []
    if led and os.path.isdir(led):
        for pat in (u"_数据到期清单-*.md", u"_清理回执-*.md"):
            scans.extend(glob.glob(os.path.join(led, pat)))
    if scans:
        latest = max(scans, key=lambda x: os.path.getmtime(x))
        try:
            ds = datetime.date.fromtimestamp(os.path.getmtime(latest)).strftime("%Y-%m-%d")
        except Exception:
            ds = u"日期未知"
        out["retention_scan"] = {
            "label": u"数据到期扫描",
            "status": "recorded",
            "detail": u"最近扫描 %s（只出清单与回执，默认不自动删）" % ds,
        }
    else:
        out["retention_scan"] = {
            "label": u"数据到期扫描",
            "status": "none",
            "detail": u"未见到期扫描或清理回执记录",
        }

    drill_lines = []
    dp = os.path.join(led, u"_恢复演练.md") if led else u""
    if dp and os.path.isfile(dp):
        try:
            with io.open(dp, "r", encoding="utf-8-sig") as f:
                drill_lines = [x.strip() for x in f.read().splitlines() if x.strip()]
        except Exception:
            drill_lines = []
    good = [x for x in drill_lines if u"恢复演练" in x and u"结论=可恢复" in x]
    if good:
        last_d = good[-1].split(u"｜")[0].strip()[:10] or u"日期未知"
        out["drill"] = {
            "label": u"恢复演练",
            "status": "recorded",
            "detail": u"最近一次恢复演练 %s（结论=可恢复）" % last_d,
        }
    elif drill_lines:
        out["drill"] = {
            "label": u"恢复演练",
            "status": "attention",
            "detail": u"有演练记录，但最近记录未见「结论=可恢复」",
        }
    else:
        out["drill"] = {
            "label": u"恢复演练",
            "status": "none",
            "detail": u"未见恢复演练记录（正式上线前必须至少完成一次）",
        }
    return out


def build_report(states, now=None, card=None):
    now = now or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    ov = overall(states)
    if card is None:
        card = load_json(CARD_NAME) if LEDGER else {}
    instance = card.get("instance_id", u"")

    L = [u"# 大脸猫·总报告", u"", u"更新时间：%s" % now, u""]
    if instance:
        L.append(u"本机实例：%s" % instance)
        L.append(u"")
    L.append(u"## 一句话状态")
    L.append(HEADLINE[ov])
    L.append(u"")
    L.append(u"## 各环节进度（初始骨架）")
    for key, label in MODULES:
        st, detail = states[key]
        line = u"- %s：%s" % (label, LABEL[st])
        if detail:
            line += u"（%s）" % detail
        L.append(line)
    L.append(u"")
    live = long_run_status()
    L.append(u"## 长期运行状态（不等于装好）")
    for key in ("six", "weekly_backup", "retention_scan", "drill"):
        item = live[key]
        L.append(u"- %s：%s" % (item["label"], item["detail"]))
    L.append(u"")
    focus = six_focus()
    L.append(u"## 六维长期统计与下周训练重点")
    if focus:
        for f in focus[:5]:
            L.append(u"- %s：薄弱「%s」（得分率 %s，失分贡献率 %s）；下周训练重点：%s" % (
                f.get(u"科目") or u"—", f.get(u"薄弱维度") or u"—",
                f.get(u"薄弱维度得分率") or u"—", f.get(u"薄弱维度失分贡献率") or u"—",
                f.get(u"下周训练重点") or u"—"))
    else:
        L.append(u"- 暂无六维长期统计（完整校考卷或月检后自动生成，不硬编）。")
    L.append(u"")
    L.append(u"## 需要您做的（最多三条）")
    todos = build_todos(states)
    if todos:
        for i, t in enumerate(todos, 1):
            L.append(u"%d. %s" % (i, t))
    else:
        L.append(u"暂无，照常使用即可。")
    L.append(u"")
    L.append(u"> 本页只讲进度和您要做的事；各环节细节看对应回执，需要时再查。")
    return "\n".join(L), ov, todos


# ---------- 回归集 ----------
def run_selftest():
    print(u"=== 总报告 回归集（%s）===" % VERSION)
    import tempfile, shutil
    global LEDGER
    old_ledger = LEDGER
    d = tempfile.mkdtemp(prefix="edu_rep_")
    bad = 0
    total = 12
    IID = u"EDU-abcd2222"
    OTHER = u"EDU-other222"

    def put(name, obj):
        wr(os.path.join(d, name), json.dumps(obj, ensure_ascii=False, indent=2))

    def card_full(active_flag=True):
        return {"schema": "edu-instance-card/v1", "instance_id": IID,
                "ledger_dir": d,
                "feishu": {"base_id": "basDEMO",
                           "tables": dict((k, "tbl" + k) for k in FIVE_TABLE_SLOTS)},
                "cron": {"E": "jE", "A": "jA", "B": "jB", "C": "jC", "D": u"未建（家长选择）"},
                "bindings_status": "complete",
                "state": {"tables_bound": True, "tasks_registered": True,
                          "acceptance_passed": active_flag, "active": active_flag}}

    def receipt(status="pass", iid=IID):
        return {"schema": "x-receipt", "instance_id": iid, "status": status,
                "verified_at": "2026-12-17 09:00:00"}

    def real_state(iid=IID, verdict="pass", status="pass"):
        return {"schema": "edu-acceptance/v1", "instance_id": iid, "verdict": verdict,
                "items": dict(("E%02d" % i, {"status": status, "evidence": "e", "note": "",
                                              "updated": ""}) for i in range(1, 11))}

    def manifest(iid=IID, same_disk=False, media=u"removable", encrypted=True,
                 disaster_ready=True, archive_name=u"学情台账-测试.zip", drill=True):
        p = os.path.join(d, u"_备份")
        if not os.path.isdir(p):
            os.makedirs(p)
        wr(os.path.join(p, MANIFEST_GLOB),
           json.dumps({"manifest_version": "edu-backup-manifest/v1", "instance_id": iid,
                       "source_ledger": d, "target_dir": u"E:\\备份" if not same_disk else d,
                       "archive_name": archive_name, "media": media,
                       "same_disk": same_disk, "encrypted": bool(encrypted),
                       "encrypted_media": False, "disaster_ready": bool(disaster_ready),
                       "files": []}, ensure_ascii=False))
        dp = os.path.join(d, u"_恢复演练.md")
        if drill:
            wr(dp, u"2026-12-17｜恢复演练｜来源=%s｜清单=有｜比对 0 件｜一致 0｜不一致 0｜结论=可恢复\n"
               % archive_name)
        elif os.path.exists(dp):
            os.remove(dp)

    def clean():
        for fn in (TABLES_RECEIPT, TEXTBOOK_RECEIPT, ACCEPT_RECEIPT, REAL_NAME, CARD_NAME, SIX_JSON):
            fp = os.path.join(d, fn)
            if os.path.exists(fp):
                os.remove(fp)
        mp = os.path.join(d, u"_备份", MANIFEST_GLOB)
        if os.path.exists(mp):
            os.remove(mp)
        bp = os.path.join(d, u"_备份", u"_自动备份状态.json")
        if os.path.exists(bp):
            os.remove(bp)
        for sp in glob.glob(os.path.join(d, u"_数据到期清单-*.md")) + glob.glob(os.path.join(d, u"_清理回执-*.md")):
            os.remove(sp)
        dp = os.path.join(d, u"_恢复演练.md")
        if os.path.exists(dp):
            os.remove(dp)

    def full_setup():
        clean()
        put(CARD_NAME, card_full())
        put(TABLES_RECEIPT, receipt())
        put(TEXTBOOK_RECEIPT, receipt())
        put(ACCEPT_RECEIPT, receipt())
        put(REAL_NAME, real_state())
        manifest()

    LEDGER = d
    try:
        # 案例1 全过且实例一致 → ready、无待办
        full_setup()
        st = collect_states()
        ok1 = (overall(st) == "skeleton_ready" and build_todos(st) == []
               and all(st[k][0] == "pass" for k, _ in MODULES))
        print(u"案例1 七环节全过且实例一致判可使用且无待办：%s" % (u"过" if ok1 else u"不合格"))

        # 案例2 建表回执属于别的实例 → 该项未通过、写明拒绝计入、待办排第一
        full_setup()
        put(TABLES_RECEIPT, receipt(iid=OTHER))
        st2 = collect_states()
        todos2 = build_todos(st2)
        ok2 = (st2["tables"][0] == "fail" and u"非本实例回执" in st2["tables"][1]
               and u"已拒绝计入" in st2["tables"][1]
               and overall(st2) == "blocked" and todos2[0] == TODO_SENTENCE["tables"])
        print(u"案例2 建表回执跨实例被拒并排待办首位：%s" % (u"过" if ok2 else u"不合格"))

        # 案例3 真机验收档属于别的实例 → 验收未通过、系统激活也未通过且点名还差真机验收
        full_setup()
        put(REAL_NAME, real_state(iid=OTHER))
        st3 = collect_states()
        ok3 = (st3["real"][0] == "fail" and u"非本实例验收档" in st3["real"][1]
               and st3["active"][0] == "fail" and u"真机验收" in st3["active"][1]
               and TODO_SENTENCE["real"] in build_todos(st3))
        print(u"案例3 验收档跨实例被拒且激活点名还差真机验收：%s" % (u"过" if ok3 else u"不合格"))

        # 案例4 备份 manifest 属于别的实例 → 备份未通过、拒绝计入
        full_setup()
        manifest(iid=OTHER)
        st4 = collect_states()
        ok4 = (st4["backup"][0] == "fail" and u"非本实例备份" in st4["backup"][1]
               and u"已拒绝计入" in st4["backup"][1])
        print(u"案例4 备份 manifest 跨实例被拒：%s" % (u"过" if ok4 else u"不合格"))

        # 案例5 五表＋定时齐、无真机验收 → 系统激活未通过，总状态 blocked（五表完成≠完成）
        full_setup()
        os.remove(os.path.join(d, REAL_NAME))
        put(CARD_NAME, card_full(active_flag=False))
        st5 = collect_states()
        ok5 = (st5["tables"][0] == "pass" and st5["active"][0] == "fail"
               and u"还差" in st5["active"][1] and u"真机验收" in st5["active"][1]
               and overall(st5) == "blocked" and TODO_SENTENCE["active"] in build_todos(st5))
        print(u"案例5 五表完成不等于系统完成（active 未通过）：%s" % (u"过" if ok5 else u"不合格"))

        # 案例6 全缺 → 未开始，不报错不硬造
        clean()
        st6 = collect_states()
        md6, ov6, _ = build_report(st6, now=u"2026-12-17 09:00", card={})
        ok6 = (ov6 == "not_started" and u"未开始" in md6 and u"未通过" not in md6)
        print(u"案例6 全缺标未开始、不报错不硬造：%s" % (u"过" if ok6 else u"不合格"))

        # 案例7 报告不甩路径与文件名（含被拒的跨实例回执也要靠文字说清）
        full_setup()
        put(TEXTBOOK_RECEIPT, receipt(iid=OTHER))
        st7 = collect_states()
        md7, ov7, _ = build_report(st7, now=u"2026-12-17 09:00")
        ok7 = (u"C:\\" not in md7 and u".json" not in md7 and u"/home" not in md7
               and u"教材照片建档：未通过（非本实例回执" in md7 and u"本机实例：%s" % IID in md7)
        print(u"案例7 报告不甩路径与文件名且写清本机实例：%s" % (u"过" if ok7 else u"不合格"))

        # 案例8 同盘备份：只能显示防误删备份，不能判过/写成灾难恢复
        full_setup()
        manifest(same_disk=True, media=u"internal", encrypted=False,
                 disaster_ready=False, drill=False)
        st8 = collect_states()
        ok8 = (st8["backup"][0] == "fail" and u"防误删备份" in st8["backup"][1]
               and u"灾难恢复" not in st8["backup"][1]
               and TODO_SENTENCE["backup"] in build_todos(st8))
        print(u"案例8 同盘只标防误删备份且不判过：%s" % (u"过" if ok8 else u"不合格"))

        # 案例9 异盘加密但没做恢复演练：不能判过
        full_setup()
        manifest(drill=False)
        st9 = collect_states()
        ok9 = (st9["backup"][0] == "fail" and u"未完成恢复演练" in st9["backup"][1])
        print(u"案例9 异盘加密未演练不判过：%s" % (u"过" if ok9 else u"不合格"))

        # 案例10 异盘加密且该包演练可恢复：备份环节通过并写明等级
        full_setup()
        st10 = collect_states()
        ok10 = (st10["backup"][0] == "pass" and u"加密异盘备份" in st10["backup"][1]
                and u"已完成恢复演练" in st10["backup"][1])
        print(u"案例10 四档分级与演练闭环判过：%s" % (u"过" if ok10 else u"不合格"))

        # 案例11 六维长期统计接入总报告：自动列薄弱维度、失分贡献率、下周训练重点
        full_setup()
        wr(os.path.join(d, SIX_JSON), json.dumps({
            "schema": "edu-six-dim-long-stats/v1", "focus": [{
                "科目": u"数学", "时间窗": u"累计", "薄弱维度": u"应用能力",
                "薄弱维度得分率": u"60.0%", "薄弱维度失分贡献率": u"44.4%",
                "最大失分维度": u"应用能力", "最大失分贡献率": u"44.4%",
                "置信度": u"中",
                "下周训练重点": u"数学先补「应用能力」（得分率 60.0%，失分贡献率 44.4%）：每天 1 组同类题"}],
            "rows": []}, ensure_ascii=False))
        st11 = collect_states()
        md11, _ov11, _t11 = build_report(st11, now=u"2026-12-17 09:00")
        ok11 = (u"六维长期统计与下周训练重点" in md11 and u"应用能力" in md11
                and u"44.4%" in md11 and u"每天 1 组同类题" in md11)
        print(u"案例11 六维统计接入总报告并出训练重点：%s" % (u"过" if ok11 else u"不合格"))

        # 案例12 长期运行状态分区：骨架就绪不等于系统可长期使用，四项事实照实展示
        full_setup()
        now_s = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        wr(os.path.join(d, u"_备份", u"_自动备份状态.json"), json.dumps({
            "last_run_time": now_s, "ok": True, "encrypted": True,
            "media": u"removable", "same_disk": False, "disaster_ready": True},
            ensure_ascii=False))
        wr(os.path.join(d, u"_数据到期清单-20261222-090000.md"), u"# 清单\n")
        st12 = collect_states()
        md12, ov12, _t12 = build_report(st12, now=u"2026-12-22 09:00")
        ok12 = (ov12 == "skeleton_ready"
                and u"初始骨架已就绪" in md12
                and u"长期运行状态（不等于装好）" in md12
                and u"六维长期统计：" in md12 and u"最近自动备份" in md12
                and u"数据到期扫描：" in md12 and u"恢复演练：最近一次恢复演练" in md12
                and u"全部环节已完成，系统可以正常使用" not in md12)
        print(u"案例12 骨架就绪与长期运行状态分开、四项事实可查：%s" % (u"过" if ok12 else u"不合格"))
    finally:
        LEDGER = old_ledger
        shutil.rmtree(d, ignore_errors=True)

    bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6, ok7, ok8, ok9, ok10, ok11, ok12))
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0
                      else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 总报告 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if not LEDGER:
        print(u"需要 --ledger 指向学情台账目录（路径由安装流程给出）。")
        return 4

    card = load_json(CARD_NAME)
    states = collect_states()
    md, ov, todos = build_report(states, card=card)
    md_path = os.path.join(LEDGER, REPORT_MD)
    wr(md_path, md)
    print(u"总报告：%s" % md_path)
    print(u"总状态：%s" % HEADLINE[ov])
    if "--json" in sys.argv:
        payload = {
            "schema": "edu-overall-report/v2",
            "version": VERSION,
            "instance_id": card.get("instance_id", u""),
            "overall": ov,
            "modules": {k: {"status": states[k][0], "detail": states[k][1]}
                        for k, _ in MODULES},
            "state": {"tables_bound": derive_active(card, states)[0],
                      "tasks_registered": derive_active(card, states)[1],
                      "acceptance_passed": derive_active(card, states)[2],
                      "active": derive_active(card, states)[0]
                      and derive_active(card, states)[1] and derive_active(card, states)[2]},
            "todos": todos,
            "six_focus": six_focus(),
            "long_run": long_run_status(),
            "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        jp = os.path.join(LEDGER, REPORT_JSON)
        wr(jp, json.dumps(payload, ensure_ascii=False, indent=2))
        print(u"机器态：%s" % jp)
    print(u"")
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return 0


if __name__ == "__main__":
    sys.exit(main())