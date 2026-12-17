# -*- coding: utf-8 -*-
"""edu-tutor 实例身份校验（instance identity gate）
VERSION: R5（R2.9.22）
  R5：写入侧槽位复核——--bind-feishu 绑定通过后把「槽位→契约表名」写入身份卡
  feishu.table_names；validate()（--check 与 共享层写入.py 的写入门共用）发现卡里
  任一槽位登记的表名与契约 table_slots 不一致，即判「错槽污染风险」阻断写入（退 5）。
  旧卡没有 table_names 字段时不拦（向后兼容），重跑一次 --bind-feishu 即补齐。
  R4（R2.9.21，2026-12-17）
  R4：两条 P0 修复——① 五表绑齐（bindings_status=complete）不再要求四条定时已登记：
  定时只影响 state.tasks_registered/active，不阻断写入（修「先建表后建定时 → 写入被拒」锁死）；
  ② 跨设备 Base 冲突只认飞书全局登记表的整表、新鲜回读：回读须 full_table=true 且
  read_at 在 120 分钟内，过期/只读本行一律阻断；同 Base 的他人行状态不明也按冲突拦。
  R3：五表契约名 ↔ 身份卡槽位唯一映射（从 assets/五表字段契约.json 的 table_slots 读取），
  --bind-feishu 绑定前必须带 --tables-readback（_飞书建表回读.json），逐槽位核对
  表名、字段齐不齐、槽位对应的表 ID 对不对；槽位张冠李戴一律阻断。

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

R2（R2.9.19）加固四件事：
  ① 身份卡状态拆成四段：tables_bound / tasks_registered / acceptance_passed / active，
     全部由脚本从卡内字段与《_真机验收.json》派生；五表绑完只算 tables_bound，不等于系统完成。
  ② 飞书侧全局唯一登记：--registry-plan 出登记口令，窗口在飞书全局登记表「实例登记」落行后
     回读 _实例登记回读.json，--bind-feishu 必须带 --registry-readback 才放行，不再只信本机索引。
  ③ 真机验收三环节（加载/标记/出结论）都核对验收档 instance_id 与身份卡一致；验收结论回写本卡 state。
  ④ 总报告逐项核对回执/验收档/备份 manifest 的 instance_id，跨实例一律拒绝计入。

诚实的边界（与第 33 条一致）：
  走脚本的写入会被身份门拦住；直接用编辑器改文件，技术上拦不住。
  所以对外定性仍是「协作约定，非技术隔离」；本脚本保证的是——
  按入口走的写入，身份可核对、串数据会被当场点名。

用法：
  python scripts\\实例校验.py --ledger "D:\\学情台账" --check
  python scripts\\实例校验.py --ledger "D:\\学情台账" --check --require-active
  python scripts\\实例校验.py --ledger "D:\\学情台账" --registry-plan --base-id "bascn..."
  python scripts\\实例校验.py --ledger "D:\\学情台账" --bind-feishu --base-id "bascn..."
      --table 学习记录=tblxxx --table 错题=tblyyy ...
      --registry-readback "D:\\学情台账\\_实例登记回读.json"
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

VERSION = "R5"
CARD_NAME = u"_实例身份卡.json"
SCHEMA = "edu-instance-card/v1"
INDEX_NAME = u"_实例登记索引.json"
FIVE_TABLE_SLOTS = (u"学习记录", u"错题", u"周月检", u"校考", u"教材")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(HERE)
CONTRACT_REL = (u"assets", u"五表字段契约.json")
TABLES_READBACK_DEF = u"_飞书建表回读.json"
FIVE_CRON_SLOTS = (u"E", u"A", u"B", u"C", u"D")
REQUIRED_CRON_SLOTS = (u"E", u"A", u"B", u"C")
STATE_KEYS = (u"tables_bound", u"tasks_registered", u"acceptance_passed", u"active")
STATE_CODES = {u"tables_bound": "tables_bound", u"tasks_registered": "tasks_registered",
               u"acceptance_passed": "acceptance_passed", u"active": "active"}
REAL_STATE_NAME = u"_真机验收.json"

REG_SCHEMA = "edu-instance-registry/v1"
REG_PLAN_SCHEMA = "edu-instance-registry-plan/v1"
REG_PLAN_MD = u"_实例登记口令.md"
REG_PLAN_JSON = u"_实例登记计划.json"
REG_READBACK_DEF = u"_实例登记回读.json"
REG_BASE_NAME = u"大脸猫 AI 家教 · 实例登记（全局唯一）"
REG_TABLE_NAME = u"实例登记"
REG_FIELDS = [u"实例ID", u"Base Token", u"状态", u"登记日期", u"备注"]
REG_ACTIVE = (u"在用", u"active", u"已登记")
REG_RELEASED = (u"已释放", u"已迁移", u"released")
REG_MAX_AGE_MIN = 120  # 全局登记回读必须新鲜：超过 2 小时视为可能没看到别的设备刚落的行

RULES = [
    ("I1", "每个实例一个唯一 ID：首次安装生成，格式 EDU-xxxxxxxx，之后不许改"),
    ("I2", "技能目录、台账目录、飞书 Base、五表、五条定时、备份目标，全部登记在身份卡上"),
    ("I3", "写入前核对：卡内路径与当前路径不符，立即停止写入，不许「先写再补卡」"),
    ("I4", "一个飞书 Base 只允许一个实例绑定：本机索引与飞书侧全局登记表双重校验，冲突必须阻断"),
    ("I5", "五表要么全绑定、要么如实标 partial；五表齐只算 tables_bound，不等于系统完成（active）"),
    ("I6", "五条定时里 D 可标「未建（家长选择）」，其余四条缺一条即 tasks_registered=false"),
    ("I7", "实例 ID 被篡改、卡格式损坏：校验返回非 0，安装编排据此停下"),
    ("I8", "飞书全局登记表「实例登记」是跨账号、跨机器的唯一真相：Base Token→实例ID 一行一实例，回读不带回不许绑表"),
    ("I9", "状态四字段 tables_bound / tasks_registered / acceptance_passed / active 只能由脚本派生；手改成 true 但条件不成立即阻断"),
    ("I10", "acceptance_passed 只认《_真机验收.json》verdict=pass 且其 instance_id 与身份卡一致；active=前三项全真"),
    ("I11", "诚实边界：直接编辑文件绕过脚本，身份门不生效——定性仍是协作约定，非技术隔离"),
    ("I12", "五表契约名↔身份卡槽位唯一映射只认 assets/五表字段契约.json 的 table_slots："
            "学习记录=学情档案(表1)、错题=错题轻量登记层(表2)、周月检=错题深度追踪层(表3)、"
            "校考=考卷题库(表4)、教材=教材页码对照表(表5)；别处不许另写一份"),
    ("I13", "--bind-feishu 绑定前必须带 --tables-readback（_飞书建表回读.json）："
            "逐槽位核表名、核字段齐全、核该槽位传的表 ID 与回读里对应表的 ID 一致；"
            "槽位张冠李戴（如把教材表 ID 填到校考槽位）或缺字段一律阻断"),
    ("I14", "R4：bindings_status=complete 只表示五表绑齐；四条主定时未登记只让 tasks_registered=false、"
            "active=false，绝不阻断写入、不判 --check 失败（家长先建表后建定时是正常顺序）"),
    ("I15", "R4：跨设备 Base 冲突只认飞书全局登记表，不认设备本地索引；绑定用的登记回读必须"
            "full_table=true（整表）且 read_at 在 120 分钟内，过期或只读本行一律阻断重读；"
            "同 Base 他人行状态既非在用也未标已释放，同样按冲突拦"),
    ("I16", "R5 写入侧槽位复核：绑定通过时把槽位→契约表名写进身份卡 feishu.table_names；"
            "validate() 发现卡内表名与契约 table_slots 不一致即阻断（--check 退 2、共享层写入退 5），"
            "防错槽写入静默污染业务层；旧卡缺该字段不拦，重跑 --bind-feishu 补齐"),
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
def blank_state():
    return {"tables_bound": False, "tasks_registered": False,
            "acceptance_passed": False, "active": False, "updated_at": u""}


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
        "state": blank_state(),
    }


def ensure_state_shape(card):
    """旧卡没有 state 字段：内存里补齐骨架（不在这里写盘），兼容 R1 建的历史卡。"""
    st = card.get("state")
    if not isinstance(st, dict):
        st = {}
    for k in STATE_KEYS:
        st[k] = bool(st.get(k))
    st.setdefault("updated_at", u"")
    card["state"] = st
    return st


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
    ensure_state_shape(card)
    return card, u""


# ---------------- 状态四字段（全部派生，不许手写） ----------------
def acceptance_state(ledger):
    """读《_真机验收.json》：(verdict, instance_id, state或None)。"""
    p = os.path.join(os.path.abspath(ledger), REAL_STATE_NAME)
    if not os.path.exists(p):
        return u"", u"", None
    try:
        st = json.loads(rd(p))
    except Exception:
        return u"", u"", None
    if not isinstance(st, dict):
        return u"", u"", None
    return (st.get("verdict") or u""), (st.get("instance_id") or u""), st


def compute_state(card, ledger):
    """四段状态唯一派生口：五表齐≠系统完成。"""
    feishu = card.get("feishu") or {}
    tables = feishu.get("tables") or {}
    tables_bound = bool((feishu.get("base_id") or u"").strip()) and \
        all((tables.get(k) or u"").strip() for k in FIVE_TABLE_SLOTS)
    cron = card.get("cron") or {}
    tasks_registered = all((cron.get(k) or u"").strip() for k in REQUIRED_CRON_SLOTS)
    verdict, r_iid, r_state = acceptance_state(ledger)
    acceptance_passed = bool(r_state is not None and verdict == "pass"
                             and r_iid == (card.get("instance_id") or u""))
    active = bool(tables_bound and tasks_registered and acceptance_passed)
    return {
        "tables_bound": bool(tables_bound),
        "tasks_registered": bool(tasks_registered),
        "acceptance_passed": bool(acceptance_passed),
        "active": active,
        "updated_at": now(),
    }


def sync_state(card, ledger):
    """按实际绑定与验收档刷新卡内 state（返回 state，不落盘）。"""
    old = card.get("state") or {}
    st = compute_state(card, ledger)
    # updated_at 只在真变了或从未有过时改，避免每次 --check 都漂时间戳
    changed = any(bool(old.get(k)) != st[k] for k in STATE_KEYS) or not old.get("updated_at")
    if not changed and old.get("updated_at"):
        st["updated_at"] = old.get("updated_at")
    card["state"] = st
    return st


def refresh_state(ledger):
    """读卡→刷新 state→落盘。返回 (card, state, err)。"""
    card, err = load_card(ledger)
    if err:
        return None, None, err
    st = sync_state(card, ledger)
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    return card, st, u""


def state_lines(st):
    """给窗口/家长看的状态行。"""
    yn = lambda b: (u"是" if b else u"否")
    return [
        u"五表已绑定（tables_bound）：%s" % yn(st.get("tables_bound")),
        u"定时已登记（tasks_registered）：%s" % yn(st.get("tasks_registered")),
        u"真机验收通过（acceptance_passed）：%s" % yn(st.get("acceptance_passed")),
        u"系统已激活（active）：%s" % yn(st.get("active")),
    ]


def state_missing(st):
    miss = []
    if not st.get("tables_bound"):
        miss.append(u"五表绑定")
    if not st.get("tasks_registered"):
        miss.append(u"四条主定时登记")
    if not st.get("acceptance_passed"):
        miss.append(u"真机验收 PASS")
    return miss


# ---------------- 本机登记索引（辅助手段，不再是唯一真相） ----------------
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
    """把本实例登记到本机索引。先查冲突再落行：同一 instance_id 只更新不新增；
    同一 base_id 被别的实例占用时返回冲突（包括自己改绑到别人 Base 的情况）。"""
    idx = load_index()
    iid = card.get("instance_id")
    base_id = (card.get("feishu") or {}).get("base_id") or u""
    for row in idx["instances"]:
        if base_id and row.get("base_id") == base_id and row.get("instance_id") != iid:
            return (u"Base 已被实例 %s 占用：一个飞书 Base 不许同时绑两个孩子。"
                    u"若这是同一孩子换机迁移，请在系统窗显式说「确认迁移」再绑定" % row.get("instance_id"))
    for row in idx["instances"]:
        if row.get("instance_id") == iid:
            row["base_id"] = base_id
            row["ledger_dir"] = card.get("ledger_dir")
            row["updated"] = now()
            save_index(idx)
            return u""
    idx["instances"].append({"instance_id": iid, "base_id": base_id,
                             "ledger_dir": card.get("ledger_dir"),
                             "created": now(), "updated": now()})
    save_index(idx)
    return u""


# ---------------- 飞书侧全局唯一登记 ----------------
def _row_val(row, *keys):
    for k in keys:
        if k in row:
            v = row.get(k)
            return (u"" if v is None else str(v)).strip()
    return u""


def _row_base(row):
    return _row_val(row, u"Base Token", u"BaseToken", u"base_id", u"base token")


def _row_iid(row):
    return _row_val(row, u"实例ID", u"实例 ID", u"instance_id")


def _row_active(row):
    return _row_val(row, u"状态", u"status") in REG_ACTIVE


def build_registry_plan(card, base_id):
    return {
        "schema": REG_PLAN_SCHEMA,
        "generated_at": now(),
        "instance_id": card.get("instance_id") or u"",
        "base_id": base_id,
        "registry_base_name": REG_BASE_NAME,
        "registry_table_name": REG_TABLE_NAME,
        "fields": list(REG_FIELDS),
        "readback_file": REG_READBACK_DEF,
        "verify_cmd": (u'python scripts\\实例校验.py --ledger "<台账>" --bind-feishu --base-id %s '
                       u'--table 学习记录=<id> --table 错题=<id> --table 周月检=<id> '
                       u'--table 校考=<id> --table 教材=<id> --registry-readback "<台账>\\%s"'
                       % (base_id, REG_READBACK_DEF)),
    }


def build_registry_plan_text(plan):
    iid, base = plan["instance_id"], plan["base_id"]
    L = [u"# 实例全局登记 · 口令（整段复制到「大脸猫 AI 家教系统」窗执行）", u"",
         u"> 生成：%s ｜ 实例 %s ｜ Base %s" % (plan["generated_at"], iid, base),
         u"> 飞书全局登记表是跨机器、跨账号的唯一真相；本机索引只是辅助，不算数。", u"",
         u"```text",
         u"任务：飞书侧实例全局登记（Base Token ↔ 实例ID 全局唯一）", u"",
         u"1. 用飞书多维表格连接器打开全局登记 Base「%s」；没有就新建一个（所有家庭共用这一个登记 Base）。" % REG_BASE_NAME,
         u"2. 在里面建/复用表「%s」，字段固定五个：%s。" % (REG_TABLE_NAME, u"｜".join(REG_FIELDS)),
         u"3. 回读整张表全部行，先查冲突：",
         u"   - 若已有别的实例（实例ID ≠ %s）状态为「在用」且 Base Token = %s → 立刻停止，回「全局登记冲突」，不许继续。" % (iid, base),
         u"   - 若本实例 %s 已有一行但 Base Token 不是 %s 且状态为「在用」→ 停止，回「需显式迁移」。" % (iid, base),
         u"4. 无冲突则落行：本实例已有行 → 把该行 Base Token 改为 %s、状态 改为「在用」、登记日期 改为今天；" % base,
         u"   没有行 → 追加一行：实例ID=%s ｜ Base Token=%s ｜ 状态=在用 ｜ 登记日期=<今天 YYYY-MM-DD> ｜ 备注=" % (iid, base),
         u"5. 再回读整张登记表全部行，写入台账目录 %s，格式：" % REG_READBACK_DEF,
         u'   {"schema":"%s","registry_base_id":"<登记Base ID>","registry_table_id":"<登记表 ID>","full_table":true,"read_at":"YYYY-MM-DD HH:MM:SS","rows":[{"实例ID":"%s","Base Token":"%s","状态":"在用","登记日期":"YYYY-MM-DD"}]}' % (REG_SCHEMA, iid, base),
         u"   full_table 必须为 true（整张表全部行，不许只读本实例行）；read_at 写回读那一刻；回读后 2 小时内完成绑定，过期重读。",
         u"6. 带着这份回读去绑定五表（不带 --registry-readback 会被阻断）：",
         u"   " + plan["verify_cmd"],
         u"```", u""]
    return u"\n".join(L)


def load_registry_readback(path):
    if not path or not os.path.exists(path):
        return None, u"读不到飞书侧全局登记回读：%s（先跑 --registry-plan 照口令登记并回读）" % (path or u"（未提供）")
    try:
        rb = json.loads(rd(path))
    except Exception as e:
        return None, u"全局登记回读 JSON 损坏：%s" % e
    if not isinstance(rb, dict):
        return None, u"全局登记回读不是 JSON 对象"
    return rb, u""


def _parse_dt(s):
    s = (s or u"").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(s[:19], fmt)
        except Exception:
            continue
    return None


def check_registry(rb, instance_id, base_id, now_dt=None):
    """核对飞书侧全局登记回读：返回问题列表（空=通过）。
    R4（P0 跨设备冲突不是全局检测）：冲突判定只认飞书全局登记表，不认设备本地索引。
    回读必须「整表 + 新鲜」——声明 full_table=true，且 read_at 在 2 小时内；
    过期或不完整说明可能没读到别的设备（Windows/iPad 云 Linux）刚落的行，一律阻断重读。"""
    probs = []
    if not isinstance(rb, dict):
        return [u"全局登记回读不是对象"]
    if rb.get("schema") != REG_SCHEMA:
        probs.append(u"全局登记回读 schema 不是 %s（实得 %r）" % (REG_SCHEMA, rb.get("schema")))
    if not (rb.get("registry_base_id") or u"").strip():
        probs.append(u"全局登记回读缺 registry_base_id（无法证明读的是那张全局登记表）")
    if not (rb.get("registry_table_id") or u"").strip():
        probs.append(u"全局登记回读缺 registry_table_id")
    if rb.get("full_table") is not True:
        probs.append(u"全局登记回读未声明 full_table=true：必须整表回读，不许只读本实例那一行")
    rt = _parse_dt(rb.get("read_at"))
    if rt is None:
        probs.append(u"全局登记回读缺 read_at（无法证明是刚读的，可能是旧回读漏掉别设备刚落的行）")
    else:
        now_dt = now_dt or datetime.datetime.now()
        age = (now_dt - rt).total_seconds() / 60.0
        if age > REG_MAX_AGE_MIN:
            probs.append(u"全局登记回读已过期 %.0f 分钟（上限 %d 分钟）：重新整表回读再绑定，"
                         u"防止没看到另一台设备刚登记的同一个 Base" % (age, REG_MAX_AGE_MIN))
        elif age < -10:
            probs.append(u"全局登记回读 read_at 在未来（%s）：时间不对，重新回读" % rb.get("read_at"))
    rows = rb.get("rows")
    if not isinstance(rows, list):
        probs.append(u"全局登记回读缺 rows 列表")
        return probs
    mine, conflict = [], False
    for row in rows:
        if not isinstance(row, dict):
            probs.append(u"登记表有一行不是对象")
            continue
        rid = _row_iid(row)
        rbase = _row_base(row)
        act = _row_active(row)
        if not rid:
            probs.append(u"登记表有一行缺「实例ID」")
            continue
        if not valid_instance_id(rid):
            probs.append(u"登记表有非法实例ID：%s" % rid)
        if act and rbase and base_id and rbase == base_id and rid != instance_id:
            probs.append(u"飞书全局登记冲突：Base %s 已被实例 %s 占用（一个 Base 只许一个实例）"
                         % (base_id, rid))
            conflict = True
        # 行状态不明确（既非在用也非已释放/已迁移）却占着同一个 Base：同样按冲突处理，宁可拦错
        if (not act) and rbase and base_id and rbase == base_id and rid != instance_id:
            st = _row_val(row, u"状态", u"status")
            if st not in REG_RELEASED:
                probs.append(u"飞书全局登记冲突：Base %s 在登记表里还有实例 %s 的一行（状态「%s」未标已释放）"
                             % (base_id, rid, st or u"空"))
                conflict = True
        if act and rid == instance_id and rbase and base_id and rbase != base_id:
            probs.append(u"飞书全局登记冲突：本实例 %s 已登记在用别的 Base %s，需显式迁移"
                         % (instance_id, rbase))
            conflict = True
        if rid == instance_id:
            mine.append(row)
    if not mine:
        probs.append(u"飞书全局登记表里没有本实例 %s 的登记行（先在飞书侧登记再回读）" % instance_id)
    elif not conflict:
        ok_mine = [m for m in mine if _row_base(m) == base_id and _row_active(m)]
        if not ok_mine:
            probs.append(u"飞书全局登记表里本实例 %s 的行没有指向当前 Base %s 且状态为「在用」"
                         % (instance_id, base_id))
    return probs


def do_registry_plan(ledger):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    base_id = arg("--base-id", u"") or ((card.get("feishu") or {}).get("base_id") or u"")
    if not base_id:
        say(u"缺 --base-id（飞书 Base 建好后先给 ID，才能登记）")
        return 3
    plan = build_registry_plan(card, base_id)
    wr(os.path.join(os.path.abspath(ledger), REG_PLAN_JSON),
       json.dumps(plan, ensure_ascii=False, indent=2))
    md = os.path.join(os.path.abspath(ledger), REG_PLAN_MD)
    wr(md, build_registry_plan_text(plan))
    say(u"全局登记口令：%s" % md)
    say(u"登记 Base：%s ｜ 表：%s ｜ 实例 %s ↔ Base %s"
        % (REG_BASE_NAME, REG_TABLE_NAME, card.get("instance_id"), base_id))
    say(u"下一步：在系统规则窗照口令登记并回读 %s，再 --bind-feishu 带 --registry-readback。" % REG_READBACK_DEF)
    return 0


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

    # R5：写入侧槽位复核——卡里登记的表名必须与契约 table_slots 一致，错槽即阻断写入
    tnames = feishu.get("table_names")
    if isinstance(tnames, dict) and tnames:
        c5, _cerr5 = load_contract(skill_dir or None)
        if c5 is not None:
            sm5, _sp5 = slot_map(c5)
            for k in filled_t:
                got_n = tnames.get(k)
                exp_n = (sm5.get(k) or {}).get("name")
                if exp_n and got_n != exp_n:
                    probs.append(u"槽位 %s 登记表名「%s」与契约「%s」不符（错槽写入会污染业务层）"
                                 % (k, got_n or u"未登记", exp_n))

    cron = card.get("cron") or {}
    # R4 修复（P0 锁死写入）：定时未登记只让 state.tasks_registered=false / active=false，
    # 绝不阻断写入。bindings_status=complete 只表示「五表已绑齐」；家长先建表、
    # 后建定时的正常顺序下，写台账/读台账必须照常放行（旧逻辑在此判 FAIL 退 2/退 5）。
    status = card.get("bindings_status")
    want_complete = bool(feishu.get("base_id")) and len(filled_t) == len(FIVE_TABLE_SLOTS)
    if want_complete and status != "complete":
        probs.append(u"五表已齐但状态仍标 partial：绑定完成后由 --bind-feishu 置 complete")

    # 状态四字段只许派生：自称 true 但实际不成立 = 手改，阻断
    claimed = card.get("state") or {}
    expected = compute_state(card, ledger_dir)
    for k in STATE_KEYS:
        if claimed.get(k) and not expected[k]:
            probs.append(u"身份卡 state.%s 自称 true 但实际不成立：状态由脚本派生，不许手改" % k)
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


# ---------------- 五表契约名↔槽位唯一映射（R3，第 5 条加固） ----------------
def load_contract(skill_dir=None):
    """只读 assets/五表字段契约.json；读不到返回 (None, 说明)。"""
    base = skill_dir or ROOT_DIR
    p = os.path.join(base, *CONTRACT_REL)
    if not os.path.exists(p):
        return None, u"读不到五表字段契约：%s" % p
    try:
        c = json.loads(rd(p))
    except Exception as e:
        return None, u"五表字段契约损坏：%s" % e
    if not isinstance(c.get("tables"), list) or len(c.get("tables")) != 5:
        return None, u"五表字段契约表数量不是 5"
    return c, u""


def slot_map(contract):
    """槽位 → {table_id, name, fields}；契约缺 table_slots 或缺槽位返回 (None, 问题列表)。"""
    tm = contract.get("table_slots") or {}
    slots = tm.get("slots") or []
    by_name = dict((t.get("name"), t) for t in contract.get("tables", []))
    by_id = dict((t.get("id"), t) for t in contract.get("tables", []))
    out, probs = {}, []
    for s in slots:
        sl = s.get("slot")
        tid = s.get("table_id")
        nm = s.get("name")
        if sl != u"" and sl in out:
            probs.append(u"契约 table_slots 槽位重复：%s" % sl)
        if not sl or not nm or tid is None:
            probs.append(u"契约 table_slots 有槽位缺 slot/name/table_id")
            continue
        t = by_id.get(tid)
        if not t or t.get("name") != nm:
            probs.append(u"契约 table_slots 槽位 %s 指向的表 id=%s 与表名「%s」对不上" % (sl, tid, nm))
            continue
        if by_name.get(nm) is not t:
            probs.append(u"契约 table_slots 槽位 %s 的表名「%s」不在 tables 里" % (sl, nm))
            continue
        out[sl] = {"table_id": tid, "name": nm, "fields": list(t.get("fields") or [])}
    for need in FIVE_TABLE_SLOTS:
        if need not in out:
            probs.append(u"契约 table_slots 缺槽位：%s" % need)
    return out, probs


def check_tables_readback(rb, kv, contract, smap):
    """绑定前校验：槽位合法 + 表名对上 + 字段齐全 + 传的表 ID 与回读名字表一致（防张冠李戴）。
    rb 为 _飞书建表回读.json（含 table_ids 与 table_fields）；kv 为 --table 槽位→表ID。"""
    probs = []
    if not isinstance(rb, dict):
        return [u"建表回读不是 JSON 对象"]
    tids = rb.get("table_ids") or {}
    tfields = rb.get("table_fields") or {}
    if not isinstance(tids, dict) or not isinstance(tfields, dict):
        return [u"建表回读缺 table_ids / table_fields（没回读就不算建齐）"]
    if not kv:
        return [u"没给任何 --table 槽位=表ID"]
    for slot, tid in kv.items():
        if slot not in smap:
            probs.append(u"槽位 %s 不在契约唯一映射里（合法：%s）" % (slot, u"、".join(smap.keys())))
            continue
        exp = smap[slot]
        name = exp["name"]
        got = tids.get(name)
        if not got:
            probs.append(u"回读里没有契约表「%s」（槽位 %s 对应表%d）" % (name, slot, exp["table_id"]))
            continue
        if (got or u"").strip() != (tid or u"").strip():
            probs.append(u"槽位张冠李戴：槽位 %s 应绑「%s」，回读里该表 ID 是 %s，传入的是 %s"
                         % (slot, name, got, tid))
        # 同一张表 ID 被塞进多个槽位：必有一处错
        for other, otid in kv.items():
            if other != slot and (otid or "").strip() == (tid or "").strip():
                probs.append(u"同一表 ID %s 同时填进槽位 %s 与 %s" % (tid, slot, other))
        fields = tfields.get(name)
        if not isinstance(fields, list):
            probs.append(u"回读里缺「%s」的字段列表（table_fields）" % name)
        else:
            lost = [f for f in exp["fields"] if f not in fields]
            if lost:
                probs.append(u"「%s」缺 %d 列：%s" % (name, len(lost), u"、".join(lost[:4])))
    return probs


def do_bind_feishu(ledger, skill_dir):
    card, err = load_card(ledger)
    if err:
        say(u"[阻断] " + err)
        return 4
    base_id = arg("--base-id", u"") or u""
    account_ref = arg("--account-ref", u"") or u""
    rb_path = arg("--registry-readback", u"") or u""
    kv = parse_kv(args_repeated("--table"))
    if not base_id:
        say(u"缺 --base-id")
        return 3
    for k in kv:
        if k not in FIVE_TABLE_SLOTS:
            say(u"未知表槽位：%s（合法槽位：%s）" % (k, u"、".join(FIVE_TABLE_SLOTS)))
            return 3

    # ①·五 五表契约映射与绑定前校验（R3）：槽位、表名、字段、表 ID 四处都要对上
    contract, cerr = load_contract(skill_dir)
    if contract is None:
        say(u"[阻断] " + cerr)
        return 4
    smap, sprobs = slot_map(contract)
    if sprobs:
        say(u"[阻断] 五表契约 table_slots 映射不完整，%d 项：" % len(sprobs))
        for p in sprobs:
            say(u"  ✗ " + p)
        return 4
    trb_path = arg("--tables-readback", u"") or u""
    if not trb_path:
        say(u"[阻断] 缺 --tables-readback：绑定前必须拿 %s 核对槽位、表名与字段"
            u"（口令：--tables-readback \"<台账>\\%s\"）；不许只凭槽位名直接绑。"
            % (TABLES_READBACK_DEF, TABLES_READBACK_DEF))
        return 2
    if not os.path.exists(trb_path):
        say(u"[阻断] 读不到建表回读：%s（先飞书建表.py --verify 回读校验通过再绑定）" % trb_path)
        return 2
    try:
        trb = json.loads(rd(trb_path))
    except Exception as e:
        say(u"[阻断] 建表回读损坏：%s" % e)
        return 2
    tprobs = check_tables_readback(trb, kv, contract, smap)
    if tprobs:
        say(u"[阻断] 五表槽位/表名/字段校验未过，%d 项：" % len(tprobs))
        for p in tprobs:
            say(u"  ✗ " + p)
        return 2

    # ① 先过飞书侧全局唯一登记：不带回读、回读不全、有冲突 → 一律阻断，卡不动
    if not rb_path:
        say(u"[阻断] 缺 --registry-readback：先在飞书全局登记表「%s」登记本实例并回读 %s"
            u"（口令：--registry-plan --base-id %s）；不再只靠本机索引放行。"
            % (REG_TABLE_NAME, REG_READBACK_DEF, base_id))
        return 2
    rb, rerr = load_registry_readback(rb_path)
    if rerr:
        say(u"[阻断] " + rerr)
        return 2
    rprobs = check_registry(rb, card.get("instance_id"), base_id)
    if rprobs:
        say(u"[阻断] 飞书侧全局登记核对未过，%d 项：" % len(rprobs))
        for p in rprobs:
            say(u"  ✗ " + p)
        return 2

    # ② 再查本机索引与本卡：先备份旧值，冲突时整块回滚
    feishu = card.setdefault("feishu", {})
    old_feishu = json.loads(json.dumps(feishu))
    old_status = card.get("bindings_status")
    old_state = card.get("state")
    feishu["base_id"] = base_id
    if account_ref:
        feishu["account_ref"] = account_ref
    tables = feishu.setdefault("tables", dict((k, u"") for k in FIVE_TABLE_SLOTS))
    for k, v in kv.items():
        tables[k] = v
    # R5：顺手把「槽位→契约表名」刻进身份卡，写入侧（validate）据此复核错槽
    tn = feishu.setdefault("table_names", {})
    for k in kv:
        if k in smap:
            tn[k] = smap[k]["name"]
    filled = [k for k in FIVE_TABLE_SLOTS if tables.get(k)]
    if len(filled) == len(FIVE_TABLE_SLOTS):
        card["bindings_status"] = "complete"
    conflict = register_in_index(card)
    if conflict:
        card["feishu"] = old_feishu
        card["bindings_status"] = old_status
        card["state"] = old_state
        say(u"[阻断] " + conflict)
        return 2
    st = sync_state(card, ledger)
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    say(u"飞书绑定已登记：base %s ｜ 五表 %d/%d ｜ 绑定状态 %s"
        % (base_id, len(filled), len(FIVE_TABLE_SLOTS), card["bindings_status"]))
    for ln in state_lines(st):
        say(u"  " + ln)
    if not st.get("active"):
        say(u"提醒：五表绑完只是 tables_bound，不等于系统完成；还差：" + u"、".join(state_missing(st)))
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
    st = sync_state(card, ledger)
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
    say(u"定时绑定已登记：" + u" ｜ ".join(u"%s=%s" % (k, cron.get(k) or u"—")
                                          for k in FIVE_CRON_SLOTS))
    for ln in state_lines(st):
        say(u"  " + ln)
    if not st.get("active"):
        say(u"提醒：还差：" + (u"、".join(state_missing(st)) or u"—"))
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
    # 状态每次 --check 都按实际重算并落盘：卡上状态永远跟实际绑定/验收一致
    st = sync_state(card, ledger)
    wr(card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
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
    say(u"")
    for ln in state_lines(st):
        say(u"  " + ln)
    if not st.get("active"):
        say(u"  系统未激活，还差：" + (u"、".join(state_missing(st)) or u"—"))
    if ok:
        say(u"")
        say(u"身份校验通过：本目录的写入属于实例 %s" % card.get("instance_id"))
        if "--require-active" in sys.argv and not st.get("active"):
            say(u"[阻断] --require-active：系统未激活（active=false），还差："
                + u"、".join(state_missing(st)))
            return 2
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
    total = 19
    old_localappdata = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = d
    old_argv = list(sys.argv)
    try:
        led = os.path.join(d, u"学情台账")
        skill = os.path.join(d, u"技能")
        os.makedirs(skill)

        # 案例1 首次建卡：ID 合法、幂等不换 ID、state 四段齐全且全为 false
        c1, created = ensure_card(led, skill)
        iid = c1["instance_id"]
        c1b, created_b = ensure_card(led, skill)
        st1 = c1.get("state") or {}
        ok1 = (created and (not created_b) and valid_instance_id(iid)
               and c1b["instance_id"] == iid and all(st1.get(k) is False for k in STATE_KEYS))
        say(u"案例1 建卡且幂等不换 ID、状态四段全 false：%s（%s）" % (u"过" if ok1 else u"不合格", iid))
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

        # 案例6 同一 Base 被两个实例占用：本机索引必须报冲突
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

        # 案例7 完整绑定（含定时、D 家长选择不建）校验通过；state 派生 tables/tasks 真、验收假、active 假
        c7 = json.loads(json.dumps(c1))
        c7["feishu"]["base_id"] = u"bascn0002"
        for k in FIVE_TABLE_SLOTS:
            c7["feishu"]["tables"][k] = u"tbl" + k
        c7["bindings_status"] = "complete"
        for k in REQUIRED_CRON_SLOTS:
            c7["cron"][k] = u"job" + k
        c7["cron"][u"D"] = u"未建（家长选择）"
        st7 = compute_state(c7, led)
        ok7, probs7 = validate(c7, skill, led)
        ok7 = ok7 and st7["tables_bound"] and st7["tasks_registered"] \
            and (not st7["acceptance_passed"]) and (not st7["active"])
        say(u"案例7 五表＋定时齐但无验收：五表完成≠系统完成（active=false）：%s"
            % (u"过" if ok7 else u"不合格 " + u"；".join(probs7)))
        bad += 0 if ok7 else 1

        # 案例8 伪造 state.active=true：validate 必须阻断（状态只许派生）
        c8 = json.loads(json.dumps(c7))
        c8["state"] = {"tables_bound": True, "tasks_registered": True,
                       "acceptance_passed": True, "active": True, "updated_at": now()}
        ok8, probs8 = validate(c8, skill, led)
        ok8 = (not ok8) and any(u"state.active 自称 true" in x for x in probs8) \
            and any(u"state.acceptance_passed 自称 true" in x for x in probs8)
        say(u"案例8 手改状态自称已激活被阻断：%s" % (u"过" if ok8 else u"不合格"))
        bad += 0 if ok8 else 1

        # 案例9 验收档是别的实例的 PASS：不算本实例验收；换成本实例才 active=true
        wr(os.path.join(os.path.abspath(led), REAL_STATE_NAME),
           json.dumps({"schema": "edu-acceptance/v1", "instance_id": u"EDU-otherabc",
                       "ledger_dir": os.path.abspath(led), "items": {}, "verdict": "pass"},
                      ensure_ascii=False))
        st9a = compute_state(c7, led)
        wr(os.path.join(os.path.abspath(led), REAL_STATE_NAME),
           json.dumps({"schema": "edu-acceptance/v1", "instance_id": iid,
                       "ledger_dir": os.path.abspath(led), "items": {}, "verdict": "pass"},
                      ensure_ascii=False))
        st9b = compute_state(c7, led)
        ok9 = (not st9a["acceptance_passed"]) and (not st9a["active"]) \
            and st9b["acceptance_passed"] and st9b["active"]
        say(u"案例9 验收档跨实例不认、本实例 PASS 才 active：%s" % (u"过" if ok9 else u"不合格"))
        bad += 0 if ok9 else 1

        # 案例10 飞书全局登记回读：同 Base 他人占用 → 冲突；缺本实例行 → 点名
        good_rb = {"schema": REG_SCHEMA, "registry_base_id": "basREG", "registry_table_id": "tblREG",
                   "full_table": True, "read_at": now(),
                   "rows": [{"实例ID": iid, "Base Token": u"bascn0002", "状态": u"在用",
                             "登记日期": "2026-12-17"}]}
        probs10a = check_registry(good_rb, iid, u"bascn0002")
        other_rb = {"schema": REG_SCHEMA, "registry_base_id": "basREG", "registry_table_id": "tblREG",
                    "full_table": True, "read_at": now(),
                    "rows": [{"实例ID": u"EDU-zzzz2222",
                              "Base Token": u"bascn0002", "状态": u"在用", "登记日期": "2026-12-17"}]}
        probs10b = check_registry(other_rb, iid, u"bascn0002")
        ok10 = (not probs10a) and any(u"已被实例" in x for x in probs10b) \
            and any(u"没有本实例" in x for x in probs10b)
        say(u"案例10 全局登记回读：本人登记过、他人占同 Base 冲突：%s"
            % (u"过" if ok10 else u"不合格 " + u"；".join(probs10a + probs10b)))
        bad += 0 if ok10 else 1

        # 案例11 bind-feishu 不带 --registry-readback：一律阻断（建表回读给全，只缺全局登记）
        led3 = os.path.join(d, u"台账三")
        c11, _ = ensure_card(led3, skill)
        iid11 = c11["instance_id"]
        # 临时技能目录放一份真实契约，供 R3 槽位映射校验读取
        _real_c = os.path.join(ROOT_DIR, *CONTRACT_REL)
        _tmp_c = os.path.join(skill, u"assets", u"五表字段契约.json")
        if os.path.exists(_real_c):
            if not os.path.isdir(os.path.dirname(_tmp_c)):
                os.makedirs(os.path.dirname(_tmp_c))
            with io.open(_real_c, "r", encoding="utf-8-sig") as _f:
                wr(_tmp_c, _f.read())
        _c, _ce = load_contract(skill)
        _sm, _sp = slot_map(_c) if _c else (None, [_ce])
        trb_ok = {"table_ids": dict((_sm[k]["name"], u"tbl" + k) for k in FIVE_TABLE_SLOTS),
                  "table_fields": dict((_sm[k]["name"], list(_sm[k]["fields"])) for k in FIVE_TABLE_SLOTS)}
        trbp = os.path.join(led3, TABLES_READBACK_DEF)
        wr(trbp, json.dumps(trb_ok, ensure_ascii=False))
        sys.argv = ["实例校验.py", "--ledger", led3, "--bind-feishu", "--base-id", u"bascn0003",
                    "--tables-readback", trbp]
        for k in FIVE_TABLE_SLOTS:
            sys.argv += ["--table", k + u"=tbl" + k]
        rc11 = do_bind_feishu(led3, skill)
        ok11 = (rc11 == 2) and (json.loads(rd(card_path(led3))).get("feishu", {}).get("base_id") == u"")
        say(u"案例11 不带全局登记回读绑表被阻断且卡未改：%s" % (u"过" if ok11 else u"不合格"))
        bad += 0 if ok11 else 1

        # 案例12 带合规登记回读＋合规建表回读：绑定成功→tables_bound=true；active 仍 false
        rb12 = {"schema": REG_SCHEMA, "registry_base_id": "basREG", "registry_table_id": "tblREG",
                "full_table": True, "read_at": now(),
                "rows": [{"实例ID": iid11, "Base Token": u"bascn0003", "状态": u"在用",
                          "登记日期": "2026-12-17"}]}
        rbp = os.path.join(led3, REG_READBACK_DEF)
        wr(rbp, json.dumps(rb12, ensure_ascii=False))
        sys.argv = ["实例校验.py", "--ledger", led3, "--bind-feishu", "--base-id", u"bascn0003",
                    "--registry-readback", rbp, "--tables-readback", trbp]
        for k in FIVE_TABLE_SLOTS:
            sys.argv += ["--table", k + u"=tbl" + k]
        rc12 = do_bind_feishu(led3, skill)
        card12 = json.loads(rd(card_path(led3)))
        st12 = card12.get("state") or {}
        ok12 = (rc12 == 0 and st12.get("tables_bound") is True
                and st12.get("tasks_registered") is False
                and st12.get("acceptance_passed") is False
                and st12.get("active") is False
                and card12.get("bindings_status") == "complete")
        say(u"案例12 带登记回读与建表回读绑定成功：tables_bound=true、active 仍 false：%s"
            % (u"过" if ok12 else u"不合格"))
        bad += 0 if ok12 else 1

        # 案例13 不带 --tables-readback：绑定前字段槽位校验缺失，一律阻断
        led4 = os.path.join(d, u"台账四")
        ensure_card(led4, skill)
        sys.argv = ["实例校验.py", "--ledger", led4, "--bind-feishu", "--base-id", u"bascn0004",
                    "--registry-readback", rbp]
        for k in FIVE_TABLE_SLOTS:
            sys.argv += ["--table", k + u"=tbl" + k]
        rc13 = do_bind_feishu(led4, skill)
        ok13 = (rc13 == 2) and (json.loads(rd(card_path(led4))).get("feishu", {}).get("base_id") == u"")
        say(u"案例13 不带建表回读绑表被阻断：%s" % (u"过" if ok13 else u"不合格"))
        bad += 0 if ok13 else 1

        # 案例14 槽位张冠李戴（校考塞进教材表 ID）＋字段缺列：必须阻断
        kv14 = dict((k, u"tbl" + k) for k in FIVE_TABLE_SLOTS)
        kv14[u"校考"] = u"tbl教材"
        rb14 = {"table_ids": dict((_sm[k]["name"], u"tbl" + k) for k in FIVE_TABLE_SLOTS),
                "table_fields": dict((_sm[k]["name"], list(_sm[k]["fields"])) for k in FIVE_TABLE_SLOTS)}
        p14a = check_tables_readback(rb14, kv14, _c, _sm)
        rb14b = json.loads(json.dumps(rb14))
        rb14b["table_fields"][_sm[u"错题"]["name"]] = rb14b["table_fields"][_sm[u"错题"]["name"]][:-1]
        p14b = check_tables_readback(rb14b, dict((k, u"tbl" + k) for k in FIVE_TABLE_SLOTS), _c, _sm)
        ok14 = any(u"张冠李戴" in x for x in p14a) and any(u"缺 1 列" in x for x in p14b)
        say(u"案例14 槽位张冠李戴与缺列均被拦截：%s"
            % (u"过" if ok14 else u"不合格 " + u"；".join((p14a + p14b)[:2])))
        bad += 0 if ok14 else 1

        # 案例15（P0 锁死写入回归）：五表齐→bindings_status=complete，但四条定时一条都没建：
        # validate 必须放行（可写），state.tasks_registered=false、active=false，不阻断写入
        c15 = json.loads(json.dumps(c7))
        c15["cron"] = {}
        st15 = compute_state(c15, led)
        ok15, probs15 = validate(c15, skill, led)
        ok15 = ok15 and (not st15["tasks_registered"]) and (not st15["active"]) \
            and c15.get("bindings_status") == "complete"
        say(u"案例15 五表齐但未建定时：写入放行、tasks_registered=false（不锁死）：%s"
            % (u"过" if ok15 else u"不合格 " + u"；".join(probs15)))
        bad += 0 if ok15 else 1

        # 案例16（P0 跨设备全局冲突回归）：过期回读（2 小时前）与未声明 full_table 的回读必须阻断
        stale = json.loads(json.dumps(good_rb))
        stale["read_at"] = "2026-12-17 08:00:00"
        p16a = check_registry(stale, iid, u"bascn0002", now_dt=datetime.datetime(2026, 12, 17, 12, 0, 0))
        partial = json.loads(json.dumps(good_rb))
        partial.pop("full_table", None)
        p16b = check_registry(partial, iid, u"bascn0002")
        ok16 = any(u"过期" in x for x in p16a) and any(u"full_table" in x for x in p16b)
        say(u"案例16 过期回读与只读本行回读被阻断（跨设备冲突须整表新鲜回读）：%s"
            % (u"过" if ok16 else u"不合格 " + u"；".join((p16a + p16b)[:2])))
        bad += 0 if ok16 else 1

        # 案例17：登记表里同 Base 的别实例行状态不明确（既非在用也未标已释放）→ 按冲突拦
        weird = json.loads(json.dumps(good_rb))
        weird["rows"].append({"实例ID": u"EDU-abcabc12", "Base Token": u"bascn0002",
                              "状态": u"", "登记日期": "2026-12-16"})
        p17 = check_registry(weird, iid, u"bascn0002")
        ok17 = any(u"未标已释放" in x for x in p17)
        say(u"案例17 状态不明的同 Base 他人行按冲突拦截：%s"
            % (u"过" if ok17 else u"不合格 " + u"；".join(p17[:2])))
        bad += 0 if ok17 else 1

        # 案例18（R5 写入侧槽位复核）：卡内登记表名与契约不符（错槽）→ validate 阻断
        c18 = json.loads(json.dumps(c7))
        c18["feishu"]["table_names"] = {u"学习记录": u"学情档案", u"错题": u"错题轻量登记层",
                                        u"周月检": u"错题深度追踪层", u"校考": u"考卷题库",
                                        u"教材": u"教材页码对照表"}
        c18["feishu"]["table_names"][u"校考"] = u"错题轻量登记层"
        ok18, probs18 = validate(c18, u"", led)
        ok18 = (not ok18) and any(u"不符（错槽写入会污染业务层）" in x for x in probs18)
        say(u"案例18 写入侧槽位表名不符被阻断：%s"
            % (u"过" if ok18 else u"不合格 " + u"；".join(probs18[:2])))
        bad += 0 if ok18 else 1

        # 案例19：表名与契约一致放行；旧卡无 table_names 字段也不拦（向后兼容）
        c19 = json.loads(json.dumps(c18))
        c19["feishu"]["table_names"][u"校考"] = u"考卷题库"
        ok19a, p19a = validate(c19, u"", led)
        c19old = json.loads(json.dumps(c7))
        c19old["feishu"].pop("table_names", None)
        ok19b, p19b = validate(c19old, u"", led)
        ok19 = ok19a and ok19b
        say(u"案例19 表名一致放行、旧卡兼容：%s"
            % (u"过" if ok19 else u"不合格 " + u"；".join((p19a + p19b)[:2])))
        bad += 0 if ok19 else 1
    finally:
        sys.argv = old_argv
        shutil.rmtree(d, ignore_errors=True)
        if old_localappdata is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_localappdata

    say(u"-" * 48)
    say(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0
                      else u"有 %d 项不通过" % bad))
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

    if "--registry-plan" in sys.argv:
        return do_registry_plan(ledger)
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