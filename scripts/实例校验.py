# -*- coding: utf-8 -*-
"""edu-tutor 实例身份校验（instance identity gate）
VERSION: R1（R2.9.0，2026-12-15）

它解决什么：
  第 52 条定了「唯一调度机」，但机器上还没有任何东西能证明「这一组五表、这五条定时、
  这一个台账目录，属于同一个孩子的同一个实例」。于是：
    · 两个孩子的实例可能指向同一个飞书 Base，错题互相串；
    · 台账被复制到别的目录后继续写，谁都以为自己在写正本；
    · 家长换了账号、换了机器，没有一张「绑定回执」能核对五表到底归谁。

  本脚本把「身份」变成一张机器可读的卡（_实例身份卡.json），并在写入前核对：
    · 实例 ID 首次安装生成，全局唯一，之后不许改；
    · 技能目录、台账目录、飞书 Base、五表、五条定时、备份目标，全部登记在卡上；
    · 路径不符、ID 被改、同一 Base 被两个实例占用，一律阻断写入。

诚实的边界（与第 33 条一致）：
  走脚本的写入会被身份门拦住；直接用编辑器改文件，技术上拦不住。
  所以对外定性仍是「协作约定，非技术隔离」；本脚本保证的是——
  按入口走的写入，身份可核对、串数据会被当场点名。

用法：
  python scripts\\实例校验.py --ledger "D:\\学情台账" --check
  python scripts\\实例校验.py --ledger "D:\\学情台账" --bind-feishu --base-id "bascn..."
      --table 学习记录=tblxxx --table 错题=tblyyy ...
  python scripts\\实例校验.py --ledger "D:\\学情台账" --bind-cron --cron E=jobxxx ...
  python scripts\\实例校验.py --ledger "D:\\学情台账" --bind-backup --to "E:\\家教备份"
  python scripts\\实例校验.py --rules
  python scripts\\实例校验.py --selftest

退出码：0 通过／2 身份不符或绑定冲突（阻断）／3 参数错／4 卡读不到或格式坏
"""
import io, os, sys, json, secrets, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"
CARD_NAME = u"_实例身份卡.json"
SCHEMA = "edu-instance-card/v1"
INDEX_NAME = u"_实例登记索引.json"
FIVE_TABLE_SLOTS = (u"学习记录", u"错题", u"周月检", u"校考", u"教材")
FIVE_CRON_SLOTS = (u"E", u"A", u"B", u"C", u"D")

RULES = [
    ("I1", "每个实例一个唯一 ID：首次安装生成，格式 EDU-xxxxxxxx，之后不许改"),
    ("I2", "技能目录、台账目录、飞书 Base、五表、五条定时、备份目标，全部登记在身份卡上"),
    ("I3", "写入前核对：卡内路径与当前路径不符，立即停止写入，不许「先写再补卡」"),
    ("I4", "一个飞书 Base 只允许一个实例绑定：第二个实例来绑同一 Base 必须阻断，除非家长显式确认迁移"),
    ("I5", "五表要么全绑定、要么如实标 partial；不允许只绑两三张就自称装完"),
    ("I6", "五条定时里 D 可标「未建（家长选择）」，其余四条缺一条即未装完"),
    ("I7", "实例 ID 被篡改、卡格式损坏：校验返回非 0，安装编排据此停下"),
    ("I8", "本机登记索引记录所有实例与 Base 的对应；跨账号、跨机器的绑定以家长书面回执为准"),
    ("I9", "诚实边界：直接编辑文件绕过脚本，身份门不生效——定性仍是协作约定，非技术隔离"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default


def args_repeated(name):
    out = []
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            out.append(sys.argv[i + 1])
    return out


def say(msg=u""):
    print(msg)
    sys.stdout.flush()


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def rd(p):
    with io.open(p, "r", encoding="utf-8-sig") as f:
        return f.read()


def wr(p, text):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ---------------- 实例 ID ----------------
def new_instance_id():
    # 8 位 base32（小写字母+数字，避开易混的 0/o、1/l），碰撞空间 32^8 ≈ 1.1 万亿
    alphabet = "abcdefghijkmnpqrstuvwxyz23456789"
    tail = "".join(secrets.choice(alphabet) for _ in range(8))
    return u"EDU-" + tail


def valid_instance_id(x):
    if not isinstance(x, str) or not x.startswith("EDU-"):
        return False
    tail = x[4:]
    if len(tail) != 8:
        return False
    alphabet = set("abcdefghijkmnpqrstuvwxyz23456789")
    return all(c in alphabet for c in tail)


# ---------------- 身份卡 ----------------
def card_path(ledger):
    return os.path.join(os.path.abspath(ledger), CARD_NAME)


def blank_card(skill_dir, ledger_dir):
    return {
        "schema": SCHEMA,
        "instance_id": new_instance_id(),
        "created_at": now(),
        "created_by_version": VERSION,
        "skill_dir": os.path.abspath(skill_dir),
        "ledger_dir": os.path.abspath(ledger_dir),
        "student_ref": {"name_alias": u"", "grade": u"", "school_ref": u""},
        "feishu": {"account_ref": u"", "base_id": u"",
                   "tables": dict((k, u"") for k in FIVE_TABLE_SLOTS)},
        "cron": dict((k, u"") for k in FIVE_CRON_SLOTS),
        "backup": {"target": u"", "last_manifest": u""},
        "bindings_status": "partial",
    }


def ensure_card(ledger, skill_dir):
    """S3 调用：卡不存在才建；已存在原样保留（幂等，绝不换 ID）。"""
    p = card_path(ledger)
    if os.path.exists(p):
        try:
            return json.loads(rd(p)), False
        except Exception:
            return None, True   # 卡坏了：交给 --check 报，不在这里静默重建
    card = blank_card(skill_dir, ledger)
    wr(p, json.dumps(card, ensure_ascii=False, indent=2))
    return card, True


def load_card(ledger):
    p = card_path(ledger)
    if not os.path.exists(p):
        return None, u"身份卡不存在：%s" % p
    try:
        card = json.loads(rd(p))
    except Exception as e:
        return None, u"身份卡格式损坏（%s）：不许手工补 JSON，重跑安装编排 --force-step S3" % e
    if not isinstance(card, dict):
        return None, u"身份卡内容不是对象"
    return card, u""


# ---------------- 本机登记索引 ----------------
def index_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, u"edu-tutor")
    return os.path.join(d, INDEX_NAME)


def load_index():
    p = index_path()
    if not os.path.exists(p):
        return {"schema": SCHEMA, "instances": []}
    try:
        idx = json.loads(rd(p))
        if isinstance(idx, dict) and isinstance(idx.get("instances"), list):
            return idx
    except Exception:
        pass
    return {"schema": SCHEMA, "instances": []}


def save_index(idx):
    wr(index_path(), json.dumps(idx, ensure_ascii=False, indent=2))


def register_in_index(card):
    """把本实例登记到本机索引。同一 instance_id 只更新不新增；
    同一 base_id 被别的实例占用时返回冲突。"""
    idx = load_index()
    iid = card.get("instance_id")
    base_id = (card.get("feishu") or {}).get("base_id") or u""
    for row in idx["instances"]:
        if row.get("instance_id") == iid:
            row["base_id"] = base_id
            row["ledger_dir"] = card.get("ledger_dir")
            row["updated"] = now()
            save_index(idx)
            return u""
    for row in idx["instances"]:
        if base_id and row.get("base_id") == base_id and row.get("instance_id") != iid:
            return (u"Base 已被实例 %s 占用：一个飞书 Base 不许同时绑两个孩子。"
                    u"若这是同一孩子换机迁移，请在系统窗显式说「确认迁移」再绑定" % row.get("instance_id"))
    idx["instances"].append({"instance_id": iid, "base_id": base_id,
                             "ledger_dir": card.get("ledger_dir"),
                             "created": now(), "updated": now()})
    save_index(idx)
    return u""


# ---------------- 校验 ----------------
def validate(card, skill_dir, ledger_dir):
    """返回 (ok, problems[])。这是写入前的唯一判据。"""
    probs = []
    if card.get("schema") != SCHEMA:
        probs.append(u"schema 不是 %s（实得 %s）" % (SCHEMA, card.get("schema")))
    iid = card.get("instance_id")
    if not valid_instance_id(iid):
        probs.append(u"实例 ID 不合法或被改过：%s" % iid)
    if os.path.abspath(card.get("ledger_dir") or u"") != os.path.abspath(ledger_dir):
        probs.append(u"台账路径不符：卡内 %s ｜ 当前 %s"
                     % (card.get("ledger_dir"), os.path.abspath(ledger_dir)))
    if skill_dir and os.path.abspath(card.get("skill_dir") or u"") != os.path.abspath(skill_dir):
        probs.append(u"技能目录路径不符：卡内 %s ｜ 当前 %s"
                     % (card.get("skill_dir"), os.path.abspath(skill_dir)))

    feishu = card.get("feishu") or {}
    tables = feishu.get("tables") or {}
    filled_t = [k for k in FIVE_TABLE_SLOTS if tables.get(k)]
    if feishu.get("base_id") and len(filled_t) not in (0, len(FIVE_TABLE_SLOTS)):
        probs.append(u"五表只绑了 %d/%d（%s）：要么补齐，要么先别自称装完"
                     % (len(filled_t), len(FIVE_TABLE_SLOTS), u"、".join(filled_t)))

    cron = card.get("cron") or {}
    # 定时只在「绑定收尾（complete）」时才要求齐：partial 是安装早期，定时本来就还没建，
    # 拿新卡就要求四条定时齐，等于让新装机器第一步就 FAIL。
    if card.get("bindings_status") == "complete":
        for k in FIVE_CRON_SLOTS:
            v = cron.get(k) or u""
            if k == u"D":
                continue   # D 可空（家长选择不建）
            if not v:
                probs.append(u"定时 %s 未登记：四条主定时缺一条即未装完" % k)

    status = card.get("bindings_status")
    want_complete = bool(feishu.get("base_id")) and len(filled_t) == len(FIVE_TABLE_SLOTS)
    if want_complete and status != "complete":
        probs.append(u"五表已齐但状态仍标 partial：绑定完成后由 --bind-feishu 置 complete")
    return (len(probs) == 0), probs


# ---------------- 绑定动作 ----------------
def parse_kv(items):
    out = {}
    for it in items:
        if u"=" not in it:
            continue
        k, v = it.split(u"=", 1)
        out[k.strip()] = v.strip()
    return out


def do_bind_feishu(ledger, skill_dir):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    base_id = arg("--base-id", u"") or u""
    account_ref = arg("--account-ref", u"") or u""
    kv = parse_kv(args_repeated("--table"))
    if not base_id:
        say(u"缺 --base-id")
        return 3
    # 先查冲突，再落卡
    feishu = card.setdefault("feishu", {})
    old_base = feishu.get("base_id") or u""
    feishu["base_id"] = base_id
    if account_ref:
        feishu["account_ref"] = account_ref
    tables = feishu.setdefault("tables", dict((k, u"") for k in FIVE_TABLE_SLOTS))
    for k, v in kv.items():
        if k not in FIVE_TABLE_SLOTS:
            say(u"未知表槽位：%s（合法槽位：%s）" % (k, u"、".join(FIVE_TABLE_SLOTS)))
            return 3
        tables[k] = v
    filled = [k for k in FIVE_TABLE_SLOTS if tables.get(k)]
    if len(filled) == len(FIVE_TABLE_SLOTS):
        card["bindings_status"] = "complete"
    conflict = register_in_index(card)
    if conflict:
        # 回滚本次 base_id 改动，保持卡原样
        feishu["base_id"] = old_base
        say(u"[阻断] " + conflict)
        return 2
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    say(u"飞书绑定已登记：base %s ｜ 五表 %d/%d ｜ 状态 %s"
        % (base_id, len(filled), len(FIVE_TABLE_SLOTS), card["bindings_status"]))
    return 0


def do_bind_cron(ledger):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    kv = parse_kv(args_repeated("--cron"))
    cron = card.setdefault("cron", {})
    for k, v in kv.items():
        if k not in FIVE_CRON_SLOTS:
            say(u"未知定时槽位：%s（合法：%s）" % (k, u"、".join(FIVE_CRON_SLOTS)))
            return 3
        cron[k] = v if v else u"未建（家长选择）"
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    say(u"定时绑定已登记：" + u" ｜ ".join(u"%s=%s" % (k, cron.get(k) or u"—")
                                          for k in FIVE_CRON_SLOTS))
    return 0


def do_bind_backup(ledger):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    target = arg("--to", u"") or u""
    manifest = arg("--manifest", u"") or u""
    if not target:
        say(u"缺 --to")
        return 3
    card.setdefault("backup", {})["target"] = target
    if manifest:
        card["backup"]["last_manifest"] = manifest
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    say(u"备份目标已登记：%s" % target)
    return 0


def do_check(ledger, skill_dir):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    ok, probs = validate(card, skill_dir, ledger)
    say(u"实例：%s" % card.get("instance_id"))
    say(u"台账：%s" % card.get("ledger_dir"))
    feishu = card.get("feishu") or {}
    say(u"飞书 Base：%s（五表 %d/%d）"
        % (feishu.get("base_id") or u"未绑",
           len([k for k in FIVE_TABLE_SLOTS if (feishu.get("tables") or {}).get(k)]),
           len(FIVE_TABLE_SLOTS)))
    cron = card.get("cron") or {}
    say(u"定时：" + u" ｜ ".join(u"%s:%s" % (k, (cron.get(k) or u"—")[:14])
                                for k in FIVE_CRON_SLOTS))
    if ok:
        say(u"")
        say(u"身份校验通过：本目录的写入属于实例 %s" % card.get("instance_id"))
        return 0
    say(u"")
    say(u"[阻断] 身份不符，%d 项：" % len(probs))
    for p in probs:
        say(u"  ✗ " + p)
    return 2


# ---------------- 回归集 ----------------
def run_selftest():
    say(u"=== 实例校验 回归集（%s）===" % VERSION)
    import tempfile, shutil
    d = tempfile.mkdtemp(prefix="edu_inst_")
    bad = 0
    # 把本机登记索引也关进临时目录：自测不许污染真实 LOCALAPPDATA
    old_localappdata = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = d
    try:
        led = os.path.join(d, u"学情台账")
        skill = os.path.join(d, u"技能")
        os.makedirs(skill)

        # 案例1 首次建卡：ID 合法、幂等不换 ID
        c1, created = ensure_card(led, skill)
        iid = c1["instance_id"]
        c1b, created_b = ensure_card(led, skill)
        ok1 = created and (not created_b) and valid_instance_id(iid) and c1b["instance_id"] == iid
        say(u"案例1 建卡且幂等不换 ID：%s（%s）" % (u"过" if ok1 else u"不合格", iid))
        bad += 0 if ok1 else 1

        # 案例2 新卡（未绑定）路径一致时校验应过
        ok2, probs2 = validate(c1, skill, led)
        say(u"案例2 新卡路径一致校验通过：%s" % (u"过" if ok2 else u"不合格 " + u"；".join(probs2)))
        bad += 0 if ok2 else 1

        # 案例3 换个目录冒充正本：必须阻断
        fake_ledger = os.path.join(d, u"别的目录")
        os.makedirs(fake_ledger)
        ok3, probs3 = validate(c1, skill, fake_ledger)
        ok3 = (not ok3) and any(u"台账路径不符" in x for x in probs3)
        say(u"案例3 目录冒充正本被阻断：%s" % (u"过" if ok3 else u"不合格"))
        bad += 0 if ok3 else 1

        # 案例4 篡改实例 ID：必须阻断（1 不在合法字母表，EDU-11111111 必非法）
        c_tampered = dict(c1)
        c_tampered["instance_id"] = u"EDU-11111111"
        ok4, probs4 = validate(c_tampered, skill, led)
        ok4 = (not ok4) and any(u"实例 ID 不合法" in x for x in probs4)
        say(u"案例4 篡改 ID 被阻断：%s" % (u"过" if ok4 else u"不合格"))
        bad += 0 if ok4 else 1

        # 案例5 五表只绑两张：必须阻断
        c5 = json.loads(json.dumps(c1))
        c5["feishu"]["base_id"] = u"bascn0001"
        c5["feishu"]["tables"][u"学习记录"] = u"tbl1"
        c5["feishu"]["tables"][u"错题"] = u"tbl2"
        ok5, probs5 = validate(c5, skill, led)
        ok5 = (not ok5) and any(u"五表只绑了" in x for x in probs5)
        say(u"案例5 五表绑一半被阻断：%s" % (u"过" if ok5 else u"不合格"))
        bad += 0 if ok5 else 1

        # 案例6 同一 Base 被两个实例占用：登记索引必须报冲突
        # 先让第一个实例合法占用 bascn0001 并登记，再让 c6 来抢同一个 Base
        c_occ = json.loads(json.dumps(c1))
        c_occ["feishu"]["base_id"] = u"bascn0001"
        for k in FIVE_TABLE_SLOTS:
            c_occ["feishu"]["tables"][k] = u"tbl" + k
        c_occ["bindings_status"] = "complete"
        conflict_first = register_in_index(c_occ)
        led2 = os.path.join(d, u"台账二")
        c6, _ = ensure_card(led2, skill)
        c6["feishu"]["base_id"] = u"bascn0001"
        for k in FIVE_TABLE_SLOTS:
            c6["feishu"]["tables"][k] = u"tbl" + k
        conflict = register_in_index(c6)
        ok6 = (not conflict_first) and bool(conflict) and u"已被实例" in conflict
        say(u"案例6 同 Base 跨实例冲突被点名：%s" % (u"过" if ok6 else u"不合格"))
        bad += 0 if ok6 else 1

        # 案例7 完整绑定后状态 complete、校验通过
        c7 = json.loads(json.dumps(c1))
        c7["feishu"]["base_id"] = u"bascn0002"
        for k in FIVE_TABLE_SLOTS:
            c7["feishu"]["tables"][k] = u"tbl" + k
        c7["bindings_status"] = "complete"
        for k in (u"E", u"A", u"B", u"C"):
            c7["cron"][k] = u"job" + k
        c7["cron"][u"D"] = u"未建（家长选择）"
        ok7, probs7 = validate(c7, skill, led)
        say(u"案例7 完整绑定（D 家长选择不建）校验通过：%s"
            % (u"过" if ok7 else u"不合格 " + u"；".join(probs7)))
        bad += 0 if ok7 else 1

        # 案例8 坏卡不许静默重建
        wr(card_path(led), u"{这不是 json")
        c8, broken = load_card(led)
        ok8 = (c8 is None) and u"格式损坏" in broken
        say(u"案例8 坏卡报损坏而非静默重建：%s" % (u"过" if ok8 else u"不合格"))
        bad += 0 if ok8 else 1
    finally:
        shutil.rmtree(d, ignore_errors=True)
        if old_localappdata is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_localappdata

    say(u"-" * 48)
    say(u"结论：%s" % (u"全部通过（8/8）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        say(u"=== 实例身份校验 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            say(u"%s  %s" % (k, v))
        say(u"")
        say(u"一句话：身份卡是机器核对的，不是给家长看的保证书；绕过脚本直接写，门不生效。")
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    ledger = arg("--ledger", u"")
    if not ledger:
        say(u"缺 --ledger <台账目录>")
        return 3
    here = os.path.dirname(os.path.abspath(__file__))
    skill_dir = os.path.dirname(here)

    if "--bind-feishu" in sys.argv:
        return do_bind_feishu(ledger, skill_dir)
    if "--bind-cron" in sys.argv:
        return do_bind_cron(ledger)
    if "--bind-backup" in sys.argv:
        return do_bind_backup(ledger)
    if "--init" in sys.argv:
        card, created = ensure_card(ledger, skill_dir)
        if card is None:
            say(u"[阻断] 身份卡已损坏，不许静默重建")
            return 4
        say(u"身份卡已%s：%s" % (u"建立" if created else u"存在（不换 ID）",
                              card.get("instance_id")))
        return 0
    return do_check(ledger, skill_dir)


if __name__ == "__main__":
    sys.exit(main())