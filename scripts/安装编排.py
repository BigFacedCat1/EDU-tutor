# -*- coding: utf-8 -*-
"""edu-tutor 安装编排（installer / orchestrator）
VERSION: R12（R2.9.39：S7 待建提示的窗口名改用系统规则窗官方全名「大脸猫学习工具」，不再把口令词当窗名）；
R11（R2.9.37：S7 待建提示只给每周自动备份固定口令，后台细节不上用户看板）；
R10（R2.9.33：包外新增 学生配置.json 与 知识图谱.csv 并随安装一次建齐）；
R9（R2.9.30，2026-12-21；第 40 条：包外新增 _复测排期表.md 并随安装一次建齐）；
R7（R2.9.20，2026-12-17；第 7 条加固：Linux 子步骤统一透传 --inst，主流程与 --check-deploy 同一守卫）；
R6（R2.9.2，2026-12-15；外部评审 P1-4：Linux 独立部署、显式参数、--check-deploy）
用途：把「装一个能用的家教系统」变成一条命令、一条流水线。七步固定顺序：
  S1 环境检测 → S2 监护人授权门 → S3 一次建齐包外文件 → S4 数据目录与加密体检
  → S5 装后自检 → S6 出 T1–T5 真机验收待办单 → S7 每周自动备份任务计划与回读核验
铁律（P0）：
  1. 任一步失败，**立刻终止并返回非 0**，绝不打印「安装完成」。
     尤其 S4 体检出现「阻断」：退出码 2，安装到此为止。
  2. 包外文件**一次建齐**，不留给家长「用着用着才发现少一张纸」。
  3. 进度写盘（安装进度.json），中断后重跑从断点继续；--reset 重来。
  4. 没有监护人授权，一步都不做（退出码 3）。
不做什么：不下载、不联网、不删任何文件、不改 SKILL/规则；不代替 T1–T5 真机验收。
用法：
  python scripts\\安装编排.py                                  全流程（断点续装）
  python scripts\\安装编排.py --ledger "D:\\学情台账"           指定台账目录
  python scripts\\安装编排.py --init-ledger --ledger "D:\\学情台账"  只建包外文件
  python scripts\\安装编排.py --guardian-confirm "我是家长，同意安装"
  python scripts\\安装编排.py --status / --reset / --dry-run
  python scripts\\安装编排.py --rules / --selftest
退出码：0 全部完成｜2 有阻断或失败（安装未完成）｜3 未过授权门｜4 参数错
"""
import io, os, sys, json, shutil, subprocess, datetime, re

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R12"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LAST_OUT = [u""]   # 上一次子脚本的完整 stdout，供「退码之外的文本复核」使用

def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default

def flag(name):
    return name in sys.argv

# ---------- 包外文件清单（一次建齐；顺序即建立顺序）----------
# 只放「台账与索引」，教材 PDF 与照片不进这里（第 20 条）。
# 任何一件缺失都会让某一条规则空转：少了变更日志，跨窗交接就断；少了错题库表头，
# 第一道错题就会被写进新建的空文件、列名从此对不上。
PACK_DIRS = [
    u"S卷-学期",
    u"S卷-学期/周核对单",
    u"S卷-学期/月检报告",
    u"S卷-学期/校考档案",
    u"D卷-假期",
    u"D卷-假期/周核对单-假期",
    u"D卷-假期/月检报告-假期",
    u"教材",
    u"导出",
    u"_自检",
    u"_备份",
]

CSV_S_HEAD = u"科目,维度,来源,具体出处,教材定位,错因类别,错因摘要,掌握状态,数据可信度,录入时间,数据质量(Q1–Q4)"
CSV_D_HEAD = u"日期,科目,册次,单元,课,题号,来源,错因,掌握状态,已试干预,复查日期,已抽检,最近结果"

# (相对路径, 模板名, 缺模板时写入的首行内容)
PACK_FILES = [
    (u"_共享层变更日志.md", None, u"建日志｜安装｜S1–S7 就位"),
    (u"_写入锁.md", u"_写入锁.md", None),
    (u"_个人信息核对戳.md", u"_个人信息核对戳.md", None),
    (u"_数据授权与留痕.md", u"_数据授权与留痕.md", None),
    (u"_跨窗转交单.md", u"_跨窗转交单.md", None),
    (u"_复测排期表.md", u"_复测排期表.md", None),
    (u"家长规则补充.md", u"家长规则补充.md", None),
    (u"课时进度.md", u"课时进度.md", None),
    (u"星期课表.md", u"星期课表.md", None),
    (u"教材/教材页码对照表.md", u"教材页码对照表.md", None),
    (u"S卷-学期/学习记录卡-S.md", None, u"# 学习记录卡（学期册）\n"),
    (u"S卷-学期/错题库-S.csv", None, CSV_S_HEAD),
    (u"D卷-假期/错题库-D.csv", None, CSV_D_HEAD),
    (u"学生配置.json", u"学生配置.json", None),
    (u"知识图谱.csv", u"知识图谱.csv", None),
]

PACK_NAMES = [_p.replace(u"\\", u"/").split(u"/")[-1] for _p, _t, _c in PACK_FILES]

# 身份卡是包外最后一件，但生成方式特殊：由 实例校验.py 生成唯一实例 ID 与路径绑定，
# 不是复制模板，所以不放进 PACK_FILES，单独在 s3_pack 里调。
CARD_FILE = u"_实例身份卡.json"

def w(p, text):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

def rd(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()

# ---------- 目录定位（全部自动推导，不写死任何一台机器）----------
def inst_candidates():
    """客户端可能装技能的几个位置。写在这里一次，路径判断与显示都引用它。
    注意必须带 AppData\\Local：漏了这一段会拼出一个不存在的路径，
    于是「台账在技能目录里」这个判断永远为假——该拦的拦不住。"""
    up = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    out = []
    for base in ("DoubaoWork", "Doubao"):
        for mid in (".doubaowork", ".doubao"):
            out.append(os.path.join(up, "AppData", "Local", base, "User Data", "Default", mid,
                                    "agent_mode", "workspace", ".user_skills", "edu-tutor"))
    out.append(os.path.join(up, "DoubaoWork", "skills", "edu-tutor"))
    out.append(os.path.join(up, "AppData", "Local", "DoubaoWork", "skills", "edu-tutor"))
    return out

def inside_skill_dir(p):
    """台账是否落在技能目录里。先按当前技能目录 INST 直接判，再按候选路径与
    路径特征兜底——自动推导认不出这台机器时，仍不许把台账建在技能目录里。"""
    # 最本质判据：当前技能目录就是 INST，台账落在它下面即违规，
    # 不管 INST 是正式安装目录还是开发仓库、路径里有没有固定特征段。
    try:
        ip = os.path.abspath(INST).lower().rstrip("\\/")
        pp = os.path.abspath(p).lower().rstrip("\\/")
        if pp == ip or pp.startswith(ip + os.sep):
            return INST
    except Exception:
        pass
    low = os.path.abspath(p).lower()
    for c in inst_candidates():
        if os.path.abspath(c).lower() in low:
            return c
    for seg in (os.sep + u".user_skills", os.sep + u"user_skills",
                os.sep + u"agent_mode" + os.sep + u"workspace",
                os.sep + u"skills" + os.sep + u"edu-tutor"):
        if seg.lower() in low:
            return seg
    return u""

def skill_version():
    vp = os.path.join(HERE, u"版本.py")
    if not os.path.exists(vp):
        return u"unknown"
    try:
        out = subprocess.run([sys.executable, vp, "--get", "skill"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=60)
        return (out.stdout or u"").strip().splitlines()[-1].strip() or u"unknown"
    except Exception:
        return u"unknown"

IS_WINDOWS = (os.name == "nt")
def is_unix():
    """Linux/类 Unix（或用 EDU_FORCE_UNIX=1 在开发机上模拟 Linux 守卫做回归）。"""
    return (os.name != "nt") or bool(os.environ.get("EDU_FORCE_UNIX"))
# Linux 下需要显式 --inst 透传的子脚本（R2.9.20 第 7 条加固）
INST_PASS_STEPS = (u"安装自检.py", u"数据目录检查.py", u"真机验收.py")
LE_LEDGER = arg("--ledger", u"")
# 技能目录默认按脚本位置推导（ROOT），两个平台都对；显式 --inst 才覆盖。
# 不再默认 auto_inst()：那套候选路径全是 Windows 形态（USERPROFILE/AppData/...），
# Linux 上 USERPROFILE 不存在，会拼出一个根本不存在的假路径，P1-4 要堵的就是这个。
INST = arg("--inst", ROOT)

def state_path():
    base = LE_LEDGER or os.path.join(os.environ.get("LOCALAPPDATA") or ROOT, u"edu-tutor")
    if LE_LEDGER and not os.path.isdir(LE_LEDGER):
        # 家长指定的台账目录还不存在：这里只算路径，不建目录。
        # 理由：S1 环境检测 / S2 授权门没过时，一个文件都不许落在用户机器上；
        # 目录由 save_state 在真正写入那一刻才建。
        return os.path.join(LE_LEDGER, u"_安装进度.json")
    if not os.path.isdir(base):
        try:
            os.makedirs(base)
        except Exception:
            base = ROOT
    return os.path.join(base, u"_安装进度.json")

def load_state():
    p = state_path()
    if os.path.exists(p):
        try:
            return json.loads(rd(p))
        except Exception:
            pass
    return {"version": skill_version(), "steps": {}, "guardian": u"", "started": u""}

def save_state(st):
    st["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    p = state_path()
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        try:
            os.makedirs(d)
        except Exception:
            pass
    w(p, json.dumps(st, ensure_ascii=False, indent=2))

# ---------- 输出 ----------
def say(msg):
    print(msg)

def step_args(script_name, args):
    """Linux 下子步骤必须显式带 --inst：由编排统一透传，不靠子脚本自己猜路径。"""
    out = list(args)
    if is_unix() and script_name in INST_PASS_STEPS and "--inst" not in out:
        out = ["--inst", INST] + out
    return out

def run_step(script_name, args, label):
    """跑同目录下的子脚本，返回 (ok, detail)。子脚本退出码非 0 一律判失败。"""
    sp = os.path.join(HERE, script_name)
    if not os.path.exists(sp):
        return False, u"缺 scripts/%s" % script_name
    cmd = [sys.executable, sp] + step_args(script_name, args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=1800)
    except Exception as e:
        return False, u"跑不起来：%s" % e
    tail = [x for x in (r.stdout or u"").strip().splitlines() if x.strip()][-6:]
    for ln in tail:
        say(u"    │ " + ln)
    LAST_OUT[0] = r.stdout or u""
    if r.returncode == 0:
        return True, u"%s 通过" % label
    if r.returncode == 2:
        return False, u"%s 返回 2（阻断/不合格）" % label
    return False, u"%s 返回 %d" % (label, r.returncode)

# ---------- S1 环境检测 ----------
def s1_env():
    ok, d = run_step(u"环境检测.py", [], u"环境检测")
    if not ok and u"缺 scripts/环境检测.py" in d:
        return True, u"无环境检测脚本（轻量版场景），跳过"
    # 双通道复核：退出码之外，再按文本判一次硬阻断项。
    # 理由：R2.8.1 之前 ⑤ 技能目录位置 FAIL 仍返回 0，编排只看退码会放行。
    # 现在脚本已改硬阻断，这里再挡一道，防「退码对了、判据又被人改回去」。
    txt = LAST_OUT[0] or u""
    for ln in txt.splitlines():
        s = ln.strip()
        # 只认「行首是 ①–⑤ 且同一行出现 FAIL」的检测行，避免误伤正文里的字样
        if s[:1] in (u"①", u"②", u"③", u"④", u"⑤") and u"FAIL" in s:
            return False, (u"环境检测「%s」判 FAIL（硬阻断）：解压位置或环境不对，"
                           u"装完豆包也读不到 SKILL.md；改好再重跑本命令" % s.split(u"FAIL")[0].strip())
    return ok, d

# ---------- S2 监护人授权门 ----------
GUARDIAN_WORDS = (u"我是家长", u"家长同意", u"监护人同意")

def s2_guardian(st):
    if st.get("guardian"):
        return True, u"已完成（%s）" % st["guardian"][:12]
    g = arg("--guardian-confirm", u"")
    if g is True:  # 只写了开关、没给话术
        g = u""
    if not g:
        say(u"")
        say(u"  ── 监护人授权门 ──")
        say(u"  安装会在这台电脑上建立学习台账，里面是孩子的成绩、错题与作息。")
        say(u"  请家长本人输入一句确认（或退出）：")
        try:
            g = raw_input(u"  请输入「我是家长，同意安装」：") if sys.version_info[0] == 2 else input(u"  请输入「我是家长，同意安装」：")
        except Exception:
            g = u""
    g = (g or u"").strip()
    if not g or not any(k in g for k in GUARDIAN_WORDS):
        return False, u"没有拿到监护人确认：安装一步都没做"
    st["guardian"] = u"%s｜%s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), g[:20])
    save_state(st)
    # 授权留痕：写进共享层变更日志，不新增文件（避免台账里多出一张没人认的纸）
    if LE_LEDGER and os.path.isdir(LE_LEDGER):
        lp = os.path.join(LE_LEDGER, u"_共享层变更日志.md")
        try:
            line = u"%s｜安装｜授权｜监护人同意安装｜%s\n" % (
                datetime.date.today().strftime("%Y-%m-%d"), VERSION)
            with io.open(lp, "a", encoding="utf-8", newline="\n") as f:
                f.write(line)
        except Exception:
            pass
    return True, u"已确认：%s" % g[:20]

# ---------- S3 一次建齐包外文件 ----------
# 同目录导入实例校验模块（中文名模块用 importlib 更稳，避免不同环境 import 中文的差异）
import importlib
try:
    _inst_mod = importlib.import_module(u"实例校验")
except Exception:
    _inst_mod = None

def ensure_instance_card(ledger, skill_dir):
    """生成身份卡。卡坏了返回失败，绝不静默重建（实例 ID 一旦生成不许换）。"""
    if _inst_mod is None:
        return False, u"缺 scripts/实例校验.py：无法生成实例身份卡"
    try:
        card, _created = _inst_mod.ensure_card(ledger, skill_dir)
        if card is None:
            return False, u"实例身份卡已损坏：先修卡再继续，不许静默重建"
        return True, card.get("instance_id")
    except Exception as e:
        return False, u"生成身份卡失败：%s" % e

def s3_pack():
    if not LE_LEDGER:
        return False, u"没给台账目录：先定一个包外目录（不许放在技能文件夹里），再跑 --init-ledger"
    led = os.path.abspath(LE_LEDGER)
    # 硬边界：台账不能落在技能目录里，否则覆盖升级连数据一起冲掉
    _bad = inside_skill_dir(led)
    if _bad:
        return False, u"台账目录落在技能目录里（%s）：先换到技能文件夹外面，否则下次升级会把数据冲掉" % _bad
    made, kept = [], []
    for d in PACK_DIRS:
        p = os.path.join(led, d.replace(u"/", os.sep))
        if not os.path.isdir(p):
            os.makedirs(p)
            made.append(d)
    for rel, tpl, head in PACK_FILES:
        p = os.path.join(led, rel.replace(u"/", os.sep))
        if os.path.exists(p):
            kept.append(rel)
            continue
        src = os.path.join(ROOT, "assets", u"台账模板", tpl) if tpl else None
        if src and os.path.exists(src):
            shutil.copy2(src, p)
            made.append(rel)
        else:
            body = (head or u"") + u"\n"
            w(p, body)
            made.append(rel)
    # 身份卡：存在则原样保留（绝不换 ID），不存在才由实例校验脚本生成
    card_p = os.path.join(led, CARD_FILE)
    if os.path.exists(card_p):
        kept.append(CARD_FILE)
    else:
        # skill_dir 用 ROOT（当前正在运行的技能目录，按脚本位置推导），不用 INST：
        # INST 是「已安装目录」概念，开发仓库里跑编排时它与实际技能目录不是一回事，
        # 记进去会让身份卡把技能目录写错，--check 反而判自己不符。
        ok_card, card_msg = ensure_instance_card(led, ROOT)
        if not ok_card:
            return False, card_msg
        made.append(CARD_FILE)
    say(u"    新建 %d 件、已存在保留 %d 件（幂等：不覆盖已有内容）" % (len(made), len(kept)))
    miss = [rel for rel, _t, _c in PACK_FILES
            if not os.path.exists(os.path.join(led, rel.replace(u"/", os.sep)))]
    if not os.path.exists(card_p):
        miss.append(CARD_FILE)
    if miss:
        return False, u"建完还缺：%s" % u"、".join(miss[:4])
    return True, u"包外文件齐（%d 件＋%d 个目录，含实例身份卡）" % (len(PACK_FILES) + 1, len(PACK_DIRS))

# ---------- S4 数据目录与加密体检（阻塞项）----------
def s4_check():
    if not LE_LEDGER:
        return False, u"没有台账目录，无法做数据体检：先建台账（S3）再跑"
    ok, d = run_step(u"数据目录检查.py",
                     ["--ledger", os.path.abspath(LE_LEDGER), "--report"], u"数据体检")
    return ok, d

# ---------- S5 装后自检 ----------
def s5_selfcheck():
    args = ["--report"]
    if LE_LEDGER:
        args += ["--ledger", os.path.abspath(LE_LEDGER)]
    ok, d = run_step(u"安装自检.py", args, u"安装自检")
    return ok, d

# ---------- S6 真机验收单（P0-3，必须真机由人做）----------
def s6_acceptance():
    if not LE_LEDGER:
        return True, u"无台账，跳过验收单"
    ap = os.path.join(HERE, u"真机验收.py")
    if not os.path.exists(ap):
        return False, u"缺 scripts/真机验收.py：S6 无法生成验收单"
    cmd6 = [sys.executable, ap, "--ledger", os.path.abspath(LE_LEDGER), "--init"]
    if is_unix():
        cmd6 += ["--inst", INST]
    r = subprocess.run(cmd6,
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return False, (u"验收单生成失败："
                       + (r.stdout or r.stderr or u"").strip()[:80])
    return True, u"已生成十项真机验收单（_真机验收单.md，绑定实例）"

# ---------- S7 每周自动备份任务计划与回读门（第 64 条，R8）----------
WEEKLY_PLAN_JSON = u"_每周自动备份任务.json"
WEEKLY_PLAN_MD = u"_每周自动备份任务口令.md"
WEEKLY_STAMP = u"_定时任务戳.md"
WEEKLY_FIXED_CMD = u"用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账"


def s7_weekly():
    """生成每周自动备份任务计划；未回读核验通过前不算完成，安装停在本步等系统规则窗建 W。"""
    if not LE_LEDGER:
        return False, u"没有台账目录，无法生成每周自动备份任务计划"
    led = os.path.abspath(LE_LEDGER)
    bp = os.path.join(HERE, u"备份.py")
    if not os.path.exists(bp):
        return False, u"缺 scripts/备份.py：S7 无法生成每周自动备份任务计划"
    plan_p = os.path.join(led, WEEKLY_PLAN_JSON)
    if not os.path.exists(plan_p):
        r = subprocess.run([sys.executable, bp, "--weekly-plan", "--ledger", led],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        for ln in (r.stdout or u"").strip().splitlines()[-4:]:
            say(u"    │ " + ln)
        if r.returncode != 0:
            return False, u"每周自动备份任务计划生成失败：%s" % (r.stdout or r.stderr or u"").strip()[:100]
    else:
        say(u"    │ 任务计划已存在，保留不动（避免覆盖已回读的 verified 状态）")
    try:
        plan = json.loads(rd(plan_p))
    except Exception as e:
        return False, u"任务计划读不了：%s" % e
    if plan.get("verified") is True:
        return True, u"每周自动备份任务已建并回读核验（%s）" % (plan.get("cron_job_id") or u"ID 未记")
    return False, (u"每周自动备份待建：请让家长在「大脸猫学习工具」窗口（系统规则窗）发固定口令「%s」（只认这一句，别改字）；"
                   u"系统规则窗后台建 W 并回读，核验通过后重跑安装编排完成 S7" % WEEKLY_FIXED_CMD)


# ---------- 主流程 ----------
STEP_ORDER = [
    ("S1", u"环境检测", s1_env),
    ("S2", u"监护人授权门", None),   # 特殊：要读 state
    ("S3", u"一次建齐包外文件", s3_pack),
    ("S4", u"数据目录与加密体检（阻塞）", s4_check),
    ("S5", u"装后自检", s5_selfcheck),
    ("S6", u"T1–T5 验收待办单", s6_acceptance),
    ("S7", u"每周自动备份任务计划与回读", s7_weekly),
]

def explicit(name):
    return name in sys.argv

def deploy_guard():
    """Linux 部署守卫的唯一判据：--inst 与 --ledger 都必须显式出现。"""
    p = []
    if is_unix():
        if not explicit("--inst"):
            p.append(u"Linux 必须显式传 --inst（脚本位置推导仅作兜底，不作正式部署依据）")
        if not explicit("--ledger"):
            p.append(u"Linux 必须显式传 --ledger，禁止靠环境变量猜台账路径")
    return p

def check_deploy():
    """最小部署核对（P1-4）。Windows 与 Linux 各自必须显式确认的参数，一次列清。
    Linux 没显式 --ledger 直接判失败：禁止靠 Windows 环境变量猜路径。"""
    problems = []
    say(u"=== 最小部署核对（平台：%s）===" % (u"Windows" if IS_WINDOWS else u"Linux/类Unix"))
    say(u"  Python：%s" % sys.version.split()[0])
    inst_ok = os.path.isdir(INST)
    say(u"  技能目录 --inst：%s（%s）" % (INST, u"存在" if inst_ok else u"不存在"))
    if not inst_ok:
        problems.append(u"技能目录不存在")
    if LE_LEDGER:
        say(u"  台账目录 --ledger：%s" % os.path.abspath(LE_LEDGER))
        if inside_skill_dir(LE_LEDGER):
            problems.append(u"台账落在技能目录内")
    else:
        say(u"  台账目录 --ledger：（未指定）")
    # 平台守卫：Linux 必须显式传两个参数，不许猜（deploy_guard 与 main 共用同一判据）
    if is_unix():
        for x in deploy_guard():
            if x not in problems:
                problems.append(x)
    if problems:
        say(u"")
        say(u"[部署核对未过] %d 项：" % len(problems))
        for x in problems:
            say(u"  ✗ " + x)
        return 2
    say(u"")
    say(u"部署核对通过：路径全部显式可核，可继续安装编排。")
    return 0

def do_rules():
    print(u"=== 安装编排 %s · 规则清单 ===" % VERSION)
    for i, t in enumerate([
        u"R01 任一步失败即终止并返回非 0；绝不打印「安装完成」。",
        u"R02 数据体检出现「阻断」→ 退出码 2，安装到此为止（不许改报告凑通过）。",
        u"R03 包外文件一次建齐；已存在的一律保留，不覆盖、不删。",
        u"R04 台账目录在技能目录内 → 直接判失败（覆盖升级会连数据一起冲掉）。",
        u"R05 没有监护人确认，一步都不做（退出码 3）。",
        u"R06 进度写盘到台账目录 _安装进度.json；重跑从断点继续，--reset 重来。",
        u"R07 进度与日志都不写进技能目录（技能目录会被覆盖升级清空）。",
        u"R08 不联网、不下载、不删文件；只建、只查、只报告。",
        u"R09 真机验收必须真机由人做：S6 调 真机验收.py 生成十项验收单，没证据不能判过，不冒充验收。",
        u"R10 所有路径自动推导（按脚本位置与客户端四代目录），不写死任何一台机器。",
        u"R11 实例身份卡随包外文件一次建齐：实例 ID 唯一且不许改，路径不符即阻断写入。",
        u"R12 技能目录默认按脚本位置推导（ROOT），不依赖 USERPROFILE；Linux 必须显式 --inst/--ledger，"
        u"禁止静默猜 Windows 路径，--check-deploy 出最小部署核对。",
        u"R14 每周自动备份固定口令（R2.9.37）：S7 待建时只提示家长在「大脸猫学习工具」窗口（系统规则窗）发固定口令「%s」，只认这一句；口令单、回读文件、verify 命令不显示在用户看板；" % WEEKLY_FIXED_CMD,
        u"R13 第 64 条每周学情自动备份是安装/升级的一部分（S7）：生成 _每周自动备份任务.json 与口令单；"
        u"未回读核验通过（--weekly-verify 退出 0）前 S7 判未完成，安装不许打印装完。",
    ], 1):
        print(u"  " + t)
    return 0

def do_selftest():
    print(u"=== 安装编排 %s · 自测 ===" % VERSION)
    import tempfile
    bad = 0
    tmp = tempfile.mkdtemp(prefix="edu-tutor-orch-")
    global LE_LEDGER
    old = LE_LEDGER
    try:
        LE_LEDGER = tmp
        ok, d = s3_pack()
        print(u"  [1] 建齐：%s  %s" % (u"PASS" if ok else u"FAIL", d))
        bad += 0 if ok else 1
        got = sum(1 for rel, _t, _c in PACK_FILES
                  if os.path.exists(os.path.join(tmp, rel.replace(u"/", os.sep))))
        ok2 = (got == len(PACK_FILES))
        print(u"  [2] 清点：%s  应 %d 实 %d" % (u"PASS" if ok2 else u"FAIL", len(PACK_FILES), got))
        bad += 0 if ok2 else 1
        # 幂等：再建一次不覆盖已有内容
        p0 = os.path.join(tmp, u"_共享层变更日志.md")
        w(p0, u"手工内容不许被覆盖")
        ok3, _ = s3_pack()
        ok3 = ok3 and (u"手工内容不许被覆盖" in rd(p0))
        print(u"  [3] 幂等：%s  %s" % (u"PASS" if ok3 else u"FAIL",
                                       u"重跑不覆盖已有内容" if ok3 else u"已有内容被覆盖了"))
        bad += 0 if ok3 else 1
        # 台账落在技能目录内必须被拦
        LE_LEDGER = os.path.join(INST, u"__should_fail__")
        ok4, d4 = s3_pack()
        print(u"  [4] 阻断：%s  %s" % (u"PASS" if not ok4 else u"FAIL", d4[:40]))
        bad += 0 if not ok4 else 1
        # 身份卡：建齐且二次运行不换 ID
        LE_LEDGER = tmp
        ok5a, d5 = ensure_instance_card(tmp, INST)
        cp = os.path.join(tmp, CARD_FILE)
        iid_first = json.loads(rd(cp)).get("instance_id")
        ok5b, _ = s3_pack()
        iid_second = json.loads(rd(cp)).get("instance_id")
        ok5 = ok5a and ok5b and (iid_first == iid_second)
        print(u"  [5] 身份卡：%s  %s（重跑不换 ID）" % (u"PASS" if ok5 else u"FAIL", iid_first))
        bad += 0 if ok5 else 1
        # [6][7] Linux 守卫模拟：缺 --inst 必拦；子步骤自动透传 --inst
        old_argv = list(sys.argv)
        old_fu = os.environ.get("EDU_FORCE_UNIX")
        try:
            os.environ["EDU_FORCE_UNIX"] = "1"
            sys.argv = ["安装编排.py", "--ledger", tmp]
            g6 = deploy_guard()
            ok6 = any(u"--inst" in x for x in g6)
            print(u"  [6] Linux 缺 --inst 被拦：%s  %s" % (u"PASS" if ok6 else u"FAIL", u"；".join(g6)[:50]))
            bad += 0 if ok6 else 1
            sys.argv = ["安装编排.py", "--ledger", tmp, "--inst", INST]
            g6b = deploy_guard()
            a7 = step_args(u"安装自检.py", ["--report"])
            ok7 = (not g6b) and a7[:2] == ["--inst", INST] and "--report" in a7
            print(u"  [7] 显式齐全放行且子步骤带 --inst：%s  %s" % (u"PASS" if ok7 else u"FAIL", u" ".join(a7)[:50]))
            bad += 0 if ok7 else 1
        finally:
            sys.argv = old_argv
            if old_fu is None:
                os.environ.pop("EDU_FORCE_UNIX", None)
            else:
                os.environ["EDU_FORCE_UNIX"] = old_fu
        # [8][9] S7：未建未核验判未完成；回读核验通过后 S7 才通过
        LE_LEDGER = tmp
        ok8, d8 = s7_weekly()
        plan_p = os.path.join(tmp, WEEKLY_PLAN_JSON)
        plan_d = json.loads(rd(plan_p)) if os.path.exists(plan_p) else {}
        ok8 = (not ok8) and bool(plan_d) and (plan_d.get("verified") is False)
        print(u"  [8] S7 计划已生成但待建任务判未完成：%s" % (u"PASS" if ok8 else u"FAIL"))
        bad += 0 if ok8 else 1
        ok9 = False
        if plan_d:
            bk = importlib.import_module(u"备份")
            # P0-3 起 weekly-verify 还要核真实运行状态与备份文件；夹具补齐，避免停滞在旧假数据
            bkdir = os.path.join(tmp, u"_备份")
            if not os.path.isdir(bkdir):
                os.makedirs(bkdir)
            zip_p = os.path.join(bkdir, u"学情台账-test.zip")
            with open(zip_p, "wb") as zf:
                zf.write(b"PKTEST")
            st_p = os.path.join(bkdir, u"_自动备份状态.json")
            w(st_p, json.dumps({
                "last_run_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "ok": True, "encrypted": True, "media": "removable",
                "same_disk": False, "disaster_ready": True,
                "zip": zip_p, "target": u"E:\\备份"}, ensure_ascii=False))
            job = dict(plan_d)
            job["cron_job_id"] = "w-orch-test"
            for k in ("schema", "created_at", "schedule_spoken", "runtime_note",
                      "ledger", "skill_root", "command", "must_contain",
                      "verified", "verified_at"):
                job.pop(k, None)
            rb = os.path.join(tmp, u"_每周自动备份回读.json")
            w(rb, json.dumps({"cron_job_id": "w-orch-test", "job": job}, ensure_ascii=False))
            if bk.do_weekly_verify(tmp, rb) == 0:
                ok9, _d9 = s7_weekly()
        print(u"  [9] S7 回读核验通过后放行：%s" % (u"PASS" if ok9 else u"FAIL"))
        bad += 0 if ok9 else 1
    finally:
        LE_LEDGER = old
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2

def main():
    if flag("--rules"):
        return do_rules()
    if flag("--selftest"):
        return do_selftest()
    if flag("--check-deploy"):
        return check_deploy()

    # 平台守卫（P1-4）：Linux 上 --inst 与 --ledger 都必须显式，禁止靠环境变量猜路径。
    if is_unix():
        _gp = deploy_guard()
        if _gp:
            say(u"✗ Linux/类Unix 部署必须显式传 --ledger 和 --inst，不做静默路径猜测。")
            for _x in _gp:
                say(u"  - " + _x)
            say(u"  先跑 --check-deploy 看参数，再按显式路径执行。")
            return 3

    # 位置硬检查放在最前面：连进度文件都不许先建。
    # 台账落在技能目录里，下次覆盖升级会连错题和成绩一起冲掉——这件事不看进度、不可跳过，
    # 也不能「先把目录和进度文件建出来再拦」，那样等于先弄脏再报警。
    if LE_LEDGER:
        _bad0 = inside_skill_dir(LE_LEDGER)
        if _bad0:
            say(u"")
            say(u"✗ 台账目录落在技能目录里（%s）" % _bad0)
            say(u"  这条不看进度、不可跳过：换到一个技能文件夹之外的位置再跑。")
            say(u"  本次没有创建任何文件。")
            return 2

    st = load_state()
    cur = skill_version()
    if st.get("version") and st["version"] != cur:
        say(u"  检测到版本从 %s 变为 %s：进度作废，从头开始" % (st.get("version"), cur))
        st = {"version": cur, "steps": {}, "guardian": u"", "started": u""}
    if flag("--reset"):
        st = {"version": cur, "steps": {}, "guardian": u"", "started": u""}
        save_state(st)
        say(u"  已清空安装进度")
    if not st.get("started"):
        st["started"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # 只记在内存里，不落盘：S1 环境、S2 授权没过之前，用户机器上不许出现任何文件。
        # 落盘推迟到第一步真正通过之后（见下面的循环）。

    if flag("--status"):
        say(u"=== 安装进度（%s）===" % st.get("version"))
        say(u"  台账：%s" % (LE_LEDGER or u"（未指定）"))
        say(u"  技能：%s" % INST)
        say(u"  授权：%s" % (st.get("guardian") or u"未确认"))
        for sid, name, _f in STEP_ORDER:
            s = st["steps"].get(sid, {})
            say(u"  %s %-22s %s  %s" % (sid, name, s.get("status", u"未开始"),
                                        s.get("detail", u"")[:40]))
        return 0

    say(u"=== edu-tutor 安装编排 %s（版本 %s）===" % (VERSION, cur))
    say(u"  仓库：%s" % ROOT)
    say(u"  技能：%s" % INST)
    say(u"  台账：%s" % (LE_LEDGER or u"（未指定，S3/S4 会要求）"))
    say(u"  进度：%s" % state_path())

    only_init = flag("--init-ledger")
    dry = flag("--dry-run")

    # 只想补齐包外文件时，只跑 S3 就结束（升级老机器最常用）
    if only_init:
        say(u"")
        say(u"[S3] 一次建齐包外文件（仅此一步）")
        if dry:
            say(u"    [预演] 只报不改")
            return 0
        ok, d = s3_pack()
        st["steps"]["S3"] = {"status": "done" if ok else "failed", "detail": d,
                             "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        save_state(st)
        say((u"    ✓ " if ok else u"    ✗ ") + d)
        if not ok:
            return 2
        say(u"")
        say(u"[S7] 每周自动备份任务计划与回读（第 64 条）")
        ok7, d7 = s7_weekly()
        st["steps"]["S7"] = {"status": "done" if ok7 else "failed", "detail": d7,
                             "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        save_state(st)
        say((u"    ✓ " if ok7 else u"    ✗ ") + d7)
        return 0 if ok7 else 2

    for sid, name, fn in STEP_ORDER:
        prev = st["steps"].get(sid, {})
        say(u"")
        say(u"[%s] %s" % (sid, name))
        if prev.get("status") == "done" and not flag("--force-step") and sid != "S6":
            say(u"    已完成（%s），跳过；要重跑加 --force-step" % prev.get("detail", u"")[:30])
            continue
        if dry:
            say(u"    [预演] 只报不改")
            continue
        if sid == "S2":
            ok, d = s2_guardian(st)
        else:
            ok, d = fn()
        st["steps"][sid] = {"status": "done" if ok else "failed", "detail": d,
                            "ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        # 落盘门槛：S1 环境、S2 授权没过之前，连进度文件都不建。
        # S1 成功也不落盘（重跑只花几秒，换来「没授权就一个文件都不出现」）；
        # 授权门通过后才开始记，从 S3 起才有断点续装。
        persist = (sid not in ("S1", "S2")) or (sid == "S2" and ok)
        if persist:
            save_state(st)
        if not ok:
            say(u"    ✗ %s" % d)
            say(u"")
            say(u"=" * 56)
            say(u"安装未完成：卡在 %s（%s）。按上面的提示改完，重跑同一条命令即可从断点继续。" % (sid, name))
            say(u"**不要**说「装好了」——这一步没通过，就没有装好。")
            say(u"=" * 56)
            if sid == "S2":
                return 3
            return 2
        say(u"    ✓ %s" % d)

    say(u"")
    say(u"=" * 56)
    say(u"文件层已就绪：环境、授权、包外文件、数据体检、自检、每周自动备份任务都过了。")
    say(u"但**还不算装完**：T1–T5 要真机由人做，只回「过」不算，要贴证据。")
    say(u"待办单：%s" % (os.path.join(os.path.abspath(LE_LEDGER), u"_验收待办-T1至T5.md")
                        if LE_LEDGER else u"（无台账）"))
    say(u"=" * 56)
    return 0

if __name__ == "__main__":
    sys.exit(main())