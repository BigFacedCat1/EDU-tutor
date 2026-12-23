# -*- coding: utf-8 -*-
"""edu-tutor 覆盖升级器（老用户一键升级）
VERSION: R24（R2.9.39，2026-12-23；每周自动备份提醒改用系统规则窗官方全名「大脸猫学习工具」，不再把口令词「大脸猫·系统」当窗名）

R2 的变化（针对「老用户都是从仓库直接覆盖升级」）：
  1) 不带参数也能跑：自动从官方仓库拉最新版 → 自动找到已装目录 → 自动找到学情台账。
  2) 拉仓库双通道：有 git 就 clone（能拿到 commit 号）；没 git 就下载 zip 解压。都失败重试 3 次。
  3) 已装目录本身是 git 仓库时直接警告：别 git pull、别 git clean（后者会删掉本地学情）。

用途：把「覆盖更新老用户」能自动的活全做完，只剩 3 件必须是人在平台上点的。
      它默认不删任何东西；所有写入前先快照；重复跑结果一致（幂等）。

用法：
  # 最简单：一条命令，什么都不填（推荐给老用户）
  python scripts\\覆盖升级.py

  # 先预演，什么都不改
  python scripts\\覆盖升级.py --dry-run

  # 用自己下的 zip / 指定的目录当新包
  python scripts\\覆盖升级.py --src "解压目录\\edu-tutor"

  # 指到别的仓库（本地目录或 URL）
  python scripts\\覆盖升级.py --repo "D:\\EDU-tutor"

  # 出事了回滚（只回滚本地学情，规则文件不回滚）
  python scripts\\覆盖升级.py --rollback "快照目录" --inst "已安装目录"

  # 看全部规则
  python scripts\\覆盖升级.py --rules

做完它做不了的（脚本会打印成待办）：
  A. 六窗各发一句口令（窗口自己读提示词）—— 会话必须人在豆包里新建并发言，脚本碰不到
  B. 定时只在体检判 query 旧了才重建，且时间沿用家长设定（R2.6.36 起时间家长定，脚本不回退成固定时间）

它不查什么：飞书表内的行、定时是否真触发、窗口是否真去办。
"""
import io, os, sys, shutil, datetime, hashlib, re, subprocess, time, json, zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R24"
DEFAULT_REPO = "https://github.com/BigFacedCat1/EDU-tutor"
RULES = [
    ("R25", "改编号前先备份：第 4.7 步会就地改写台账里的 *.csv（编号列），动手前把它们<b>递归</b>复制到快照目录 _升级前csv/（按台账下的相对路径保留子目录，如 S卷-学期/错题库-S.csv），改坏了能原样拿回；快照原本只备份文本，不含 csv"),
("R00", "跨代升级（R2.5 那种没有 scripts/ 的旧结构）：点开头的文件（.gitignore 等）不算孤儿；本地学情-S卷.md 不在时按「台账有无学习记录」区分——有记录才算丢件、给警告，没记录按首次装记待补，不误报升级失败"),
("R01", "默认不删任何文件；覆盖只写不删，删除只发生在快照清理（需 --clean 显式要求）"),
    ("R02", "动手前先快照：本地学情-S卷.md 存在则必备份，包外台账文本全备份；本地学情不在只警告并继续（新装情形）"),
    ("R03", "覆盖排除清单：references/本地学情-S卷.md、.git、__pycache__、*.pyc、教材 PDF 与照片目录"),
    ("R04", "目标目录不存在＝首次安装，转安装流程，不当升级处理"),
    ("R05", "包外五张纸缺就照模板建、有就不动：_跨窗转交单.md、_写入锁.md、_个人信息核对戳.md、_数据授权与留痕.md，外加减 _共享层变更日志.md（写首行）；R2.9.30 起再加 _复测排期表.md（缺就照 assets/台账模板/_复测排期表.md 建，有就不动）"),
    ("R06", "历史进度线索缺状态位的，只在「确无对应进度落表」时才补 状态=待落表，绝不改原行内容"),
    ("R07", "错题补填类欠账无法判断，只列清单，不改台账"),
    ("R08", "覆盖后必跑安装自检；自检不合格则升级判为未完成，回执写「未完成」；找到台账时必须把 --ledger 传给自检，否则 ⑩ 包外四件与 ⑬ 真台账册次在用户机上永远 SKIP"),
    ("R09", "降级（新包版本低于已装版本）默认拒绝，需 --force-downgrade"),
    ("R10", "每次运行落一份《升级交接单》，六句完整开窗口令与五条 query 的关键词写进去，供人直接复制"),
    ("R11", "同一命令重复执行结果一致：已升级过再跑，只报「无文件变化」并复跑自检"),
    ("R12", "脚本不碰飞书表、不建定时、不代替人开会话——这三件属于平台边界，写进待办而不是假装做完"),
    ("R13", "不给 --inst 就自动定位已装目录：先看脚本自己是不是就在技能包里，再扫 Doubao／DoubaoWork 两代默认路径；只认唯一命中，多个命中就列出来让人选，绝不猜"),
    ("R14", "不给 --ledger 就自动找台账，三路递进：① 已装目录向上五级、每级连兄弟目录一起看 ② 家目录三层内找「学情台账」③ 当前目录向上三级；只认「学情台账」目录或含 _共享层变更日志.md 的目录；唯一命中才用，多个就列出来让人指定，绝不猜、不自己造"),
    ("R15", "不给 --src 就自动从仓库取最新版：默认官方仓库，有 git 用 clone（顺带取 commit 短号写进交接单），没 git 或 clone 失败就用 zip 下载解压；每条通道最多重试 3 次"),
    ("R16", "已装目录本身是 git 仓库时，明确警告：直接 git pull 会绕过快照与学情保护，git clean 会把未跟踪的 本地学情-S卷.md 删掉，一律用本脚本"),
    ("R17", "R2.5 及更早只有规则、没有载体：升级时必补 _写入锁.md／_个人信息核对戳.md／_数据授权与留痕.md 三张纸，否则第 31／33／34 条空转；缺模板只警告不造假"),
    ("R18", "课时进度表属数据活不属文件活：升级默认只读旧来源出候选、不写学情台账（R2.9.24，规则 R35）；只有显式 --fill-progress 才照模板建表并回填七科册次/版次/印次（规则 R19 给来源）"),
    ("R19", "册次自动回填四个来源按优先级取：① 包外《教材页码对照表》版本登记表 ② 教材库 PDF 文件名（第 20 条命名）③ 错题库 CSV 的教材定位 ④ 旧日志的教材行；先到先得，只补空列"),
    ("R20", "自动回填写入只在 --fill-progress 时发生，一律标 来源=升级自动读取·〈来源〉｜状态=待核：读到的进表不算已确认，三种时点仍由窗口 3 核一次；已有非空值一律不覆盖（幂等）"),
    ("R21", "脚本不做 OCR：机器上只有版权页照片、没有文字的科目，不猜不填，列进交接单「读不到的 N 科」并给两条补法（窗口读照片报一句／家长说一句）"),
    ("R22", "改规则暗号三段式：本地学情层「改规则暗号」节缺三段式说明的，升级时只追加三条说明，答案行一字不动、绝不写入包内"),
    ("R23", "错题编号一题一号：第 4.7 步调 编号迁移.py 把老号迁成「前缀-月日-流水」（HL／RJ／ZY／XK），已有合规号不动、幂等，写 _编号迁移表.md 留痕；脚本缺失或失败只记 TODO，不中断升级"),
    ("R24", "错题库 csv 一律不进覆盖清单：包内永不带 csv，用户台账 csv 由第 4.7 步原地改写，绝不覆盖"),
    ("R26", "家长规则补充层只读不动：包外 学情台账/家长规则补充.md 存在时只读（报条数与基准版本，写进交接单「一·五」段），绝不删、绝不改、绝不合并进包内文件；与本次 CHANGED_RULES 重合的条号点名提示「已挂起、默认按新版跑」"),
    ("R27", "改动条号清单 CHANGED_RULES 由发版人手工维护：每次发版把本次改过的 SKILL 条号写进去，升级器靠它判断与补充层是否冲突；漏写只会少提示，不会误删文件"),
    ("R28", "覆盖完自动跑一次定时体检：调 scripts/定时体检.py 读新包 assets/定时任务特征句.md 与包外 学情台账/_定时任务戳.md，判五条定时是新的还是老的，把要重建的条数与逐条缺句写进交接单「二·五」段；脚本改不了定时（定时绑在客户端调度上），只判、只出单，不许假装已重建"),
    ("R29", "官方品牌图（assets/brand 横幅与核心形象）虽在图片跳过扩展名内，但属包内文件，必须随版本覆盖；其他图片继续保护。修复旧版升级后横幅不更新、需手动补图的缺口"),
    ("R30", "双模式输出：家长端默认只打印三板块回执，过程细节只进 LOG 与交接单；开发机加 --dev 打印全部过程用于核对落地，信息不丢、只是分场合显示"),
    ("R31", "R2.6.36 定时家长化：升级不自动建固定定时、不把时间改回写死值；定时只在体检判 query 旧时重建，重建只换 query 文本、schedule 沿用家长按第 46 条设定的时间；新装机器由家长装完发「设定推送时间」自行建五条"),
    ("R32", "覆盖完自动跑版本归档边界校验：调 scripts/版本归档.py --check --json，确认热区只留当前版本、历史在冷区 archive 且默认不主动读取；不合规写进警告与交接单，不让历史膨胀混进升级后的运行时"),
    ("R33", "升级前必打回滚包：把已装技能目录整体压成 回滚包-<旧版本>-<时间>.zip（不含台账与教材 PDF），路径写进交接单；出事用 --rollback-pkg 一键退回整包。只回滚规则文件，不动台账与本地学情"),
    ("R34", "覆盖完自动跑唯一版本源校验（scripts/版本.py --json）：版本不一致或倒退即写警告，不许把新包装成旧版、也不许把版本号改小让检查通过"),
    ("R35", "升级默认不写学情台账（R2.9.24）：第 4.5 步只读旧来源列候选清单（科目/拟填列/值/来源）并明示「若确认将写哪几行」，不建表不写盘；只有显式 --fill-progress 才照模板建表并只补空列，标 来源=升级自动读取·〈来源〉｜状态=待核；--dry-run 任何时候都不写"),
    ("R36", "错题库导出与学段/年级/学期自动归类（R2.9.29，第 65 条）：17 列不动，学段/年级/学期只由「教材定位」「教材锚点」最前前缀带出；初中七上至九下、高中高一上至高三下、小学「小学五年级上」/锚点「小学五上」；前 24 字只出现当前册别一个上/下；日期 YYYY-MM-DD、编号不动；原 CSV 不覆盖，另出规范化 CSV 与隔行变色展示版 xlsx"),
    ("R38", u"开窗口令逐字一致（R2.9.36）：交接单六句必须带「用 edu-tutor，」前缀、品牌为「大脸猫·XX」；禁止使用 R2.9.26 前的旧品牌前缀、裸口令、简写或加「这种」。给家长的升级说明必须逐字照抄交接单第三节六句，不许模型自行改写"),
    ("R39", u"每周自动备份固定提醒（R2.9.37）：给家长的安装/升级报告只写固定提醒与固定口令「用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账」，只认这一句；口令单、回读文件、校验命令等后台步骤一律不显示在用户看板"),
    ("R40", u"老用户升级不新建窗口（R2.9.38）：新用户首次安装才新建六个会话窗口；老用户升级保留原六窗，逐个贴本窗完整开窗口令即重读当前版本提示词，不许要求新建窗口或整段重贴提示词"),
    ("R41", u"备份提醒窗口名规范（R2.9.39）：每周自动备份固定提醒里的窗口名一律写官方全名「大脸猫学习工具」（系统规则窗），禁止把触发词「大脸猫·系统」当成窗名；触发口令本身不变，仍是「用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账」"),
    ("R37", "错题复测分流与积压治理（R2.9.30，第 40 条改写）：A/B/C 分流标签只追加进关联深度追踪、17 列不动；每日复测 2/3/4 条封顶 4 条；复测日期与排期分开、未排入标排期=待排、严禁整批顺延；普通周五周检全量＋积压模式清场，周末清场 18:30–19:00、月检周末不加；C 类上限 20%、积压模式关闭 C 类入口；新增包外 _复测排期表.md 与 S7 积压治理行"),
]

# 第 64 条每周自动备份：给用户看的固定口令与固定提醒（R2.9.37，只认这一条）
WEEKLY_FIXED_CMD = u"用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账"
WEEKLY_USER_LINE = u"按新版第 64 条建每周自动备份：请在「大脸猫学习工具」窗口（系统规则窗）发这一句（只认这一句，别改字）："

# ---------- 参数 ----------
def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default

SRC = arg("--src", "")
REPO = arg("--repo", "")
INST = arg("--inst", "")
LEDGER = arg("--ledger", "")
ROLLBACK = arg("--rollback", "")
ROLLBACK_PKG = arg("--rollback-pkg", "")
DRY = "--dry-run" in sys.argv
FORCE_DOWN = "--force-downgrade" in sys.argv
RULES_MODE = "--rules" in sys.argv
NO_FETCH = "--no-fetch" in sys.argv
# R2.6.32：开发机核对落地用 --dev，打印全部过程；家长端默认只打印三板块回执，
# 过程细节仍完整写进 LOG 与交接单，不丢信息。
DEV = "--dev" in sys.argv
# R2.9.24（R35）：升级默认不写学情台账。第 4.5 步课时进度回填默认只打印候选；
# 要真写必须显式加 --fill-progress（或家长逐条确认后由窗口 3 回填）。
FILL_PROGRESS = "--fill-progress" in sys.argv
# R2.9.8：升级前同步门禁。agent 回读飞书后可把回读 json 经 --readback 透传，
# 门禁据此直接核对；--strict-preup 要求缺回读（pending）也阻断，默认不阻断
# （本地快照+回滚包兜底，飞书补推列入交接单）。
PREUP_READBACK = arg("--readback", "")
STRICT_PREUP = "--strict-preup" in sys.argv

PROTECT = [os.path.join("references", u"本地学情-S卷.md")]
SKIP_DIRS = {".git", "__pycache__", u"教材", "node_modules", ".idea", ".vscode"}
SKIP_EXT = {".pyc", ".pdf", ".zip", ".jpg", ".jpeg", ".png", ".heic", ".csv"}
# R2.6.30：官方品牌图虽是图片扩展名，但是包内文件、必须随版本更新；
# 其余图片（教材照片、台账截图等）继续保护、不覆盖。
OFFICIAL_MEDIA = set(os.path.normcase(p) for p in (
    os.path.join("assets", "brand", u"大脸猫-欢迎横幅.jpg"),
    os.path.join("assets", "brand", u"大脸猫-核心形象-方形.png"),
))

LOG = []          # 过程日志
CHANGED = {"add": [], "mod": [], "same": 0, "skip": []}
WARN = []
TODO_HUMAN = []   # 只剩人做的事
TODO = []         # 待补的数据口子（不影响文件层完成，不算警告）

def say(s="", loud=False):
    LOG.append(s)
    # 开发模式全打印；家长端只打印三板块(loud)与致命停机提示；其余只进 LOG/交接单
    if DEV or loud or s.startswith("[停]"):
        print(s)

def rd(p):
    if not os.path.exists(p):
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

def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()

def ver_of(root):
    t = rd(os.path.join(root, "SKILL.md"))
    m = re.search(r"技能版本\**：\s*(R[\d.]+)", t)
    if not m:
        m = re.search(r"(R2\.\d+(?:\.\d+)?)", t)
    return m.group(1) if m else ""

def snap_time():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")

def git_commit(root):
    if not os.path.isdir(os.path.join(root, ".git")):
        return ""
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True)
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except Exception:
        return ""

# ---------- 规则清单 ----------
if RULES_MODE:
    print("=== 覆盖升级器 %s · 全部规则 ===" % VERSION)
    for no, r in RULES:
        print("%s  %s" % (no, r))
    print("\n默认行为：不带参数＝自动找包／找目录／找台账，然后真跑，家长端只打印三板块回执；升级默认不写学情台账，课时进度册次只出候选，确认写入加 --fill-progress；加 --dev 开发模式，打印全部过程用于核对落地；加 --dry-run 只预演；--rollback <快照> 回滚本地学情；--rollback-pkg <回滚包.zip> 整包退回升级前的技能目录。")
    sys.exit(0)

# ---------- 回滚 ----------
if ROLLBACK:
    src = os.path.join(ROLLBACK, u"本地学情-S卷.md")
    if not os.path.exists(src):
        print("回滚失败：快照里没有 本地学情-S卷.md —— %s" % ROLLBACK)
        sys.exit(1)
    if not INST:
        print("回滚需要同时给 --inst（已安装目录）")
        sys.exit(1)
    dst = os.path.join(INST, "references", u"本地学情-S卷.md")
    shutil.copy2(src, dst)
    print("已回滚本地学情 → %s" % dst)
    print("注意：只回滚了本地学情；规则文件未回滚（规则文件错了用 --rollback-pkg 退回整包）")
    sys.exit(0)

# ---------- 整包回滚（R16：回滚包）----------
if ROLLBACK_PKG:
    if not INST:
        print("整包回滚需要同时给 --inst（已安装目录）")
        sys.exit(1)
    if not os.path.exists(ROLLBACK_PKG):
        print("回滚失败：找不到回滚包 —— %s" % ROLLBACK_PKG)
        sys.exit(1)
    if DRY:
        say("=== 预演：会把回滚包解开覆盖到 %s ===" % INST)
        say("回滚包：%s" % ROLLBACK_PKG)
        sys.exit(0)
    _n = 0
    try:
        with zipfile.ZipFile(ROLLBACK_PKG, "r") as _z:
            for _m in _z.namelist():
                if _m.endswith("/"):
                    continue
                _rel = _m
                # 兼容包内多一层 edu-tutor/ 前缀
                if _rel.startswith("edu-tutor/"):
                    _rel = _rel[len("edu-tutor/"):]
                _dst = os.path.join(INST, *_rel.split("/"))
                _d = os.path.dirname(_dst)
                if _d and not os.path.isdir(_d):
                    os.makedirs(_d)
                with _z.open(_m) as _s, open(_dst, "wb") as _o:
                    _o.write(_s.read())
                _n += 1
    except Exception as _e:
        print("整包回滚失败：%s" % str(_e)[:120])
        sys.exit(1)
    print("已整包回滚：%d 个文件 → %s" % (_n, INST))
    print("回滚只还原技能规则文件；台账、本地学情不动（它们本就在包外或单独快照里）。")
    print("回滚后建议再跑一次：python scripts\\安装自检.py，确认回到旧版且项项合格。")
    sys.exit(0)

# ========== 第 0 步：取源包（R15） ==========
say("=== edu-tutor 覆盖升级器 %s（%s）===" % (VERSION, "预演，不写盘" if DRY else "真跑"))
say("")

SRC_NOTE = u"手填 --src"
SRC_TAG = ""

def try_git_clone(repo, dest):
    for i in range(1, 4):
        if os.path.isdir(dest):
            shutil.rmtree(dest, ignore_errors=True)
        try:
            r = subprocess.run(["git", "clone", "--depth", "1", repo, dest],
                               capture_output=True, text=True, timeout=180)
        except Exception as e:
            print(u"  git clone 异常（第 %d/3 次）：%s" % (i, e))
            time.sleep(5)
            continue
        if r.returncode == 0:
            return True, ""
        msg = (r.stderr or r.stdout or "").strip().split("\n")[-1]
        print(u"  git clone 失败（第 %d/3 次）：%s" % (i, msg))
        time.sleep(5)
    return False, u"git clone 三次都失败"

def try_zip(repo, dest):
    import urllib.request, zipfile
    m = re.search(r"github\.com[/:]([^/]+)/([^/\.]+)", repo)
    if not m:
        return False, u"不是 GitHub 地址，取不到 zip 通道"
    url = "https://codeload.github.com/%s/%s/zip/refs/heads/main" % (m.group(1), m.group(2))
    zp = dest + ".zip"
    for i in range(1, 4):
        try:
            print(u"  下载 %s（第 %d/3 次）…" % (url, i))
            urllib.request.urlretrieve(url, zp)
            break
        except Exception as e:
            print(u"  下载失败（第 %d/3 次）：%s" % (i, e))
            time.sleep(5)
    else:
        return False, u"zip 下载三次都失败"
    try:
        with zipfile.ZipFile(zp) as z:
            z.extractall(dest + "_x")
        names = [n for n in os.listdir(dest + "_x") if os.path.isdir(os.path.join(dest + "_x", n))]
        inner = os.path.join(dest + "_x", names[0]) if names else dest + "_x"
        shutil.move(inner, dest)
        return True, ""
    except Exception as e:
        return False, u"zip 解压失败：" + str(e)

fetched_root = ""
if SRC and os.path.isdir(SRC):
    say("源包   : %s（手填）" % SRC)
elif SRC and not os.path.isdir(SRC):
    say("[停] --src 指向的目录不存在：%s" % SRC)
    sys.exit(2)
elif NO_FETCH:
    say("[停] 既没给 --src 又加了 --no-fetch，没有新包可覆盖。")
    sys.exit(2)
else:
    repo = REPO or DEFAULT_REPO
    say("源包   : 未指定 → 从仓库取最新版")
    say("仓库   : %s" % repo)
    if os.path.isdir(repo):
        SRC = repo
        SRC_NOTE = u"本地仓库"
        SRC_TAG = git_commit(repo)
        say("        用本地仓库：%s%s" % (repo, (u"（commit %s）" % SRC_TAG) if SRC_TAG else u""))
    else:
        tmp = os.path.join(os.environ.get("TEMP", "."), u"edu-tutor-src-%s" % snap_time())
        ok, err = (False, u"仓库地址不是本地目录")
        if shutil.which("git"):
            ok, err = try_git_clone(repo, tmp)
            if ok:
                SRC_NOTE = u"git clone"
        else:
            say("        本机没装 git → 改走 zip 下载（不用装 git 也能升级）")
        if not ok:
            ok2, err2 = try_zip(repo, tmp)
            if ok2:
                ok, err, SRC_NOTE = True, "", u"zip 下载"
            else:
                err = err + u"；" + err2
        if not ok:
            say("[停] 取不到新包：%s" % err)
            say("     国内访问 GitHub 常被重置，请连上网络后重跑；或手动下载 zip 解压，用 --src 指过去。")
            sys.exit(2)
        SRC = tmp
        SRC_TAG = git_commit(tmp)
        fetched_root = tmp
        say("        已取到：%s%s" % (tmp, (u"（commit %s）" % SRC_TAG) if SRC_TAG else u""))

if not os.path.exists(os.path.join(SRC, "SKILL.md")):
    say("[停] 源包里没有 SKILL.md，不像技能包：%s" % SRC)
    sys.exit(2)
V_NEW = ver_of(SRC)
say("        新版版本号：%s" % (V_NEW or u"未读到"))
say("")

# ========== 第 0.5 步：定已装目录（R13） ==========
def find_inst(srcdir):
    """返回 (path, note, candidates)。只认唯一命中。"""
    cands = []
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(here, "SKILL.md")) and \
       os.path.normcase(here) != os.path.normcase(os.path.abspath(srcdir)):
        cands.append((here, u"脚本自己就在这个技能包里"))
    la = os.environ.get("LOCALAPPDATA", "")
    up = os.environ.get("USERPROFILE", "")
    tails = [
        r"DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.user_skills\edu-tutor",
        r"DoubaoWork\User Data\Default\.doubao\agent_mode\workspace\.user_skills\edu-tutor",
        r"Doubao\User Data\Default\.doubaowork\agent_mode\workspace\.user_skills\edu-tutor",
        r"Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills\edu-tutor",
    ]
    for t in tails:
        p = os.path.join(la, t)
        if os.path.exists(os.path.join(p, "SKILL.md")):
            cands.append((p, u"默认安装路径"))
    for p in (os.path.join(up, "DoubaoWork", "skills", "edu-tutor"),
              os.path.join(up, "Doubao", "skills", "edu-tutor")):
        if os.path.exists(os.path.join(p, "SKILL.md")):
            cands.append((p, u"用户目录 skills"))
    # 去重
    seen, uniq = set(), []
    for p, n in cands:
        k = os.path.normcase(os.path.abspath(p))
        if k in seen:
            continue
        seen.add(k)
        uniq.append((p, n))
    # 多个命中也不停：按 SKILL.md 最近修改时间挑最新的，并说清理由与备选
    def mt(p):
        try:
            return os.path.getmtime(os.path.join(p, "SKILL.md"))
        except Exception:
            return 0
    uniq.sort(key=lambda x: mt(x[0]), reverse=True)
    if len(uniq) == 1:
        return uniq[0][0], uniq[0][1], uniq
    return uniq[0][0], u"最近改过的那个（另有 %d 处也像已装目录）" % (len(uniq) - 1), uniq

if INST and os.path.isdir(INST):
    say("已装目录 : %s（手填）" % INST)
elif INST:
    say("[停] --inst 指向的目录不存在：%s" % INST)
    sys.exit(3)
else:
    found, note, cands = find_inst(SRC)
    if found:
        INST = found
        say("已装目录 : %s（自动：%s）" % (INST, note))
        if len(cands) > 1:
            for p, n in cands[1:]:
                say("           备选（没选它）：%s" % p)
            say("           选错了就加 --inst 指定另一个，重跑一遍即可。")
    else:
        say("[转] 没找到已装目录 → 这可能是首次安装，不是升级。")
        say("     请照《安装流程》第四节走；本脚本只做升级。")
        sys.exit(3)

V_OLD = ver_of(INST)
say("已装版本 : %s" % (V_OLD or "未读到"))

def vkey(v):
    try:
        return tuple(int(x) for x in v.replace("R", "").split("."))
    except Exception:
        return ()

if vkey(V_NEW) and vkey(V_OLD) and vkey(V_NEW) < vkey(V_OLD) and not FORCE_DOWN:
    say("[停] 这是降级（%s → %s）。确认要降级请加 --force-downgrade" % (V_OLD, V_NEW))
    sys.exit(4)
if V_NEW == V_OLD:
    say("[注] 版本号相同，可能是重跑同一次升级——照常继续，结果会是「无文件变化」。")
say("")

# ========== 第 0.6 步：定台账（R14） ==========
LED_NOTE = ""
if not LEDGER:
    hits = []

    def _probe_here(r):
        q = os.path.join(r, u"学情台账")
        if os.path.isdir(q):
            hits.append(q)
            return True
        if os.path.exists(os.path.join(r, u"_共享层变更日志.md")):
            hits.append(r)
            return True
        return False

    # ① 已装目录向上五级，每级连兄弟目录一起看（台账常和技能目录不在一棵树上）
    p = os.path.abspath(INST).rstrip("\\/")
    seen = set()
    for _ in range(5):
        p = os.path.dirname(p) or p
        if not p or p in seen:
            break
        seen.add(p)
        if _probe_here(p):
            break
        try:
            for sd in sorted(os.listdir(p))[:200]:
                sp = os.path.join(p, sd)
                if os.path.isdir(sp) and _probe_here(sp):
                    break
        except Exception:
            pass

    # ② 家目录三层内找「学情台账」（云主机／换设备常见）
    if not hits:
        skip_dir = {"AppData", "node_modules", ".git", ".cache", "Library", "$Recycle.Bin",
                    u"教材", "venv", ".venv", "__pycache__"}
        stack = [(os.path.expanduser("~"), 0)]
        while stack:
            cur, d = stack.pop()
            if d > 3:
                continue
            try:
                subs = os.listdir(cur)
            except Exception:
                continue
            for sd in subs:
                sp = os.path.join(cur, sd)
                if not os.path.isdir(sp):
                    continue
                if sd == u"学情台账":
                    hits.append(sp)
                elif not sd.startswith(".") and sd not in skip_dir:
                    stack.append((sp, d + 1))

    # ③ 当前目录向上三级
    if not hits:
        p = os.path.abspath(os.getcwd()).rstrip("\\/")
        for _ in range(3):
            p = os.path.dirname(p) or p
            if not p:
                break
            if _probe_here(p):
                break

    hits = list(dict.fromkeys(hits))
    if len(hits) == 1:
        LEDGER = hits[0]
        LED_NOTE = u"自动"
    elif len(hits) > 1:
        say("[问] 找到 %d 个 学情台账，请用 --ledger 指定其中一个：" % len(hits))
        for h in hits[:6]:
            say("   · " + h)
say("")

# ========== 第 1 步：预检 ==========
say("—— 第 1 步：预检 ——")
LQ = os.path.join(INST, "references", u"本地学情-S卷.md")
has_lq = os.path.exists(LQ)


def _ledger_has_history():
    """台账里已有错题记录＝这台机是用过的老用户，不是首次装。"""
    if not (LEDGER and os.path.isdir(LEDGER)):
        return False
    for dp, dns, fns in os.walk(LEDGER):
        dns[:] = [d for d in dns if not d.startswith("_升级快照") and d != u"教材"]
        for fn in fns:
            if not fn.lower().endswith(".csv"):
                continue
            try:
                t = open(os.path.join(dp, fn), "r", encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            if len([x for x in t.splitlines() if x.strip()]) >= 2:
                return True
    return False


HIST = _ledger_has_history()
if has_lq:
    say("本地学情层 : 在（覆盖时必须保护）")
elif HIST:
    say("本地学情层 : 不在，但台账里已有学习记录 → 这份文件是丢了")
    WARN.append(u"本地学情-S卷.md 不存在，可台账里已有学习记录：这份文件被删过或从没填过。不拦升级，但升级完先补回它，否则窗口不知道孩子是谁。")
else:
    say("本地学情层 : 不在（台账里还没有学习记录，按首次装处理，属正常）")
    TODO.append(u"首次装：请家长给一次孩子信息（名字／年级／教材版本／作息），窗口写进 本地学情-S卷.md，之后再升级就不会丢")

# R16：已装目录若是 git 仓库，直说别 pull / 别 clean
if os.path.isdir(os.path.join(INST, ".git")):
    say("")
    say("[警告] 已装目录本身是 git 仓库：")
    say("        别直接 git pull —— 会绕过快照、包外补件、欠账补标和自检；")
    say("        更别 git clean -fdx —— 本地学情是未跟踪文件，会被删掉。")
    say("        就用本脚本，它拉的是同一个仓库的新版，还顺手把该做的都做了。")
    WARN.append(u"已装目录是 git 仓库：本次已用脚本升级，请勿再手动 git pull / git clean")

if LEDGER and os.path.isdir(LEDGER):
    say("包外台账   : 在 %s%s" % (LEDGER, ("（%s找到）" % LED_NOTE) if LED_NOTE else ""))
elif LEDGER:
    say("包外台账   : 给的路径不存在 %s" % LEDGER)
    WARN.append(u"包外台账路径不存在，转交单与欠账检查会跳过")
else:
    say("包外台账   : 没找到（跳过转交单与欠账检查；建议加 --ledger 或手动放好 学情台账 目录）")

sc = os.path.join(SRC, "scripts", u"安装自检.py")
say("自检脚本   : %s" % ("在" if os.path.exists(sc) else "缺（新包不完整）"))
if not os.path.exists(sc):
    sys.exit(5)
if SRC_TAG:
    say("来源       : %s · commit %s" % (SRC_NOTE, SRC_TAG))
else:
    say("来源       : %s" % SRC_NOTE)
say("")

# ---------- 1.5 升级前同步与备份门禁（R2.9.8，第 57 条） ----------
say("—— 第 1.5 步：升级前同步与备份门禁 ——")
# R2.9.11：门禁优先用源包（新版）脚本。升级器本身就是新版，门禁作为其子步骤
# 必须按最新判据判断「能否安全升级到新版」；若优先取已装旧版，一旦门禁规则在新版
# 被修正（如 R2.9.10 考卷口径），跨越升级会被旧逻辑误报 blocked。
# 同号冲突红线在新版中保留；源包缺该脚本时再回退已装版，兼容旧包。
PREUP = os.path.join(SRC, "scripts", u"升级前同步.py")
if not os.path.exists(PREUP):
    PREUP = os.path.join(INST, "scripts", u"升级前同步.py")
if os.path.exists(PREUP) and LEDGER and os.path.isdir(LEDGER):
    _cmd = [sys.executable, PREUP, "--ledger", LEDGER, "--json"]
    if PREUP_READBACK:
        _cmd += ["--readback", PREUP_READBACK]
    _rep = None
    try:
        _r = subprocess.run(_cmd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=120)
        for _ln in (_r.stdout or "").split("\n"):
            if _ln.strip().startswith("{"):
                _rep = json.loads(_ln.strip())
    except Exception as _e:
        WARN.append(u"升级前门禁没跑成（%s）：本地快照仍保护，飞书对齐请人工核对" % _e)
    if _rep:
        _st = _rep.get("status")
        _bk = _rep.get("backup", {})
        say("门禁结论   : %s｜备份：%s" % (
            _st, u"已备份" if _bk.get(u"已备份") else u"无（快照兜底）"))
        # 红线：同号冲突必阻断，禁止自动覆盖
        _hard = [x for x in _rep.get("blocking_issues", []) if u"冲突" in x]
        if _hard:
            say("[阻断] 发现同号冲突，先交窗 6 裁决、禁止自动覆盖：")
            for _x in _hard:
                say("   - " + _x)
            sys.exit(2)
        if _st == "pending" and STRICT_PREUP:
            say("[阻断] strict 模式要求先回读飞书：agent 回读生成 json 后用 --readback 传入")
            sys.exit(3)
        for _x in _rep.get("blocking_issues", []):
            TODO.append(u"[升级前门禁] " + _x)
        if _st == "pending":
            TODO.append(u"[升级前门禁] 飞书未回读：升级后让 agent 回读并补推缺行，再核对一致")
elif not (LEDGER and os.path.isdir(LEDGER)):
    say("门禁       : 无包外台账，跳过（首次装）")
else:
    say("门禁       : 升级前同步.py 缺，跳过（本地快照仍生效）")
say("")

# ---------- 2. 快照 ----------
say("—— 第 2 步：快照（先保命，再动手）——")
snap_root = os.path.join(os.path.dirname(INST.rstrip("\\/")), u"_升级快照-" + snap_time())
snapped = 0
if not DRY:
    os.makedirs(snap_root, exist_ok=True)
    if has_lq:
        shutil.copy2(LQ, os.path.join(snap_root, u"本地学情-S卷.md"))
        snapped += 1
    if LEDGER and os.path.isdir(LEDGER):
        led_snap = os.path.join(snap_root, u"学情台账")
        for dp, dns, fns in os.walk(LEDGER):
            dns[:] = [d for d in dns if d not in SKIP_DIRS]
            rel = os.path.relpath(dp, LEDGER)
            tgt = os.path.join(led_snap, rel) if rel != "." else led_snap
            if not os.path.isdir(tgt):
                os.makedirs(tgt, exist_ok=True)
            for fn in fns:
                if os.path.splitext(fn)[1].lower() in SKIP_EXT:
                    continue
                shutil.copy2(os.path.join(dp, fn), os.path.join(tgt, fn))
                snapped += 1
    say("快照位置 : %s" % snap_root)
    say("已备份   : %d 个文件（本地学情 + 台账文本；教材 PDF/照片不备份，因为升级不碰它们）" % snapped)
else:
    say("快照位置 : %s（预演，不建）" % snap_root)

# ---------- 2.5 回滚包（R16：把升级前的技能目录整体打包，出事一键退回） ----------
rollback_zip = u""
PRE_INST_VER = u""
try:
    _skp = os.path.join(INST, "SKILL.md")
    if os.path.isfile(_skp):
        with io.open(_skp, "r", encoding="utf-8") as _f:
            _head = _f.read()[:3000]
        _m = re.search(r"技能版本\**：\s*(R[0-9][0-9.]*)", _head)
        PRE_INST_VER = _m.group(1) if _m else u""
except Exception:
    PRE_INST_VER = u""
if os.path.isdir(INST):
    rollback_zip = os.path.join(os.path.dirname(INST.rstrip("\\/")),
                                u"回滚包-%s-%s.zip" % (PRE_INST_VER or u"旧版", snap_time()))
    if DRY:
        say("回滚包   : %s（预演，不建）" % rollback_zip)
    else:
        _cnt = 0
        try:
            with zipfile.ZipFile(rollback_zip, "w", zipfile.ZIP_DEFLATED) as _z:
                for dp, dns, fns in os.walk(INST):
                    dns[:] = [d for d in dns if d not in SKIP_DIRS and not d.startswith("_升级快照")]
                    for fn in fns:
                        _full = os.path.join(dp, fn)
                        if os.path.splitext(fn)[1].lower() in SKIP_EXT:
                            continue
                        _rel = os.path.relpath(_full, INST).replace("\\", "/")
                        _z.write(_full, u"edu-tutor/" + _rel)
                        _cnt += 1
            say("回滚包   : %s（%d 个文件）" % (rollback_zip, _cnt))
            say("            出事回退：python scripts\\覆盖升级.py --rollback-pkg \"%s\" --inst \"%s\""
                % (rollback_zip, INST))
        except Exception as _e:
            say("回滚包   : 没打成（%s），升级照常继续，但这次没有整包回退能力" % str(_e)[:60])
            WARN.append(u"回滚包未生成：%s" % str(_e)[:60])
else:
    say("回滚包   : 跳过（还没有已装目录，属新装）")
say("")

# ---------- 3. 覆盖 ----------
say("—— 第 3 步：覆盖（只写不删；保护本地学情）——")
protect_abs = set(os.path.normcase(os.path.join(INST, p)) for p in PROTECT)
protect_rel = set(os.path.normcase(p) for p in PROTECT)

for dp, dns, fns in os.walk(SRC):
    dns[:] = [d for d in dns if d not in SKIP_DIRS]
    rel_dir = os.path.relpath(dp, SRC)
    for fn in fns:
        rel = fn if rel_dir == "." else os.path.join(rel_dir, fn)
        if os.path.splitext(fn)[1].lower() in SKIP_EXT and os.path.normcase(rel) not in OFFICIAL_MEDIA:
            continue
        s = os.path.join(dp, fn)
        t = os.path.join(INST, rel)
        if os.path.normcase(t) in protect_abs:
            CHANGED["skip"].append(rel)
            continue
        if not os.path.exists(t):
            CHANGED["add"].append(rel)
            if not DRY:
                d = os.path.dirname(t)
                if d and not os.path.isdir(d):
                    os.makedirs(d)
                shutil.copy2(s, t)
        elif md5(s) != md5(t):
            CHANGED["mod"].append(rel)
            if not DRY:
                shutil.copy2(s, t)
        else:
            CHANGED["same"] += 1

say("新增 %d 个 / 更新 %d 个 / 未变 %d 个 / 受保护跳过 %d 个"
    % (len(CHANGED["add"]), len(CHANGED["mod"]), CHANGED["same"], len(CHANGED["skip"])))
if CHANGED["skip"]:
    say("受保护（没动）: " + "、".join(CHANGED["skip"]))
if CHANGED["add"]:
    say("新增: " + "、".join(CHANGED["add"][:12]) + ("…" if len(CHANGED["add"]) > 12 else ""))
if CHANGED["mod"]:
    say("更新: " + "、".join(CHANGED["mod"][:12]) + ("…" if len(CHANGED["mod"]) > 12 else ""))
say("")

# ---------- 3.5 孤儿文件 ----------
# 旧版独有、新版已删的文件会留下来。规则文件读到旧的＝口径错乱，必须报出来。
say("—— 第 3.5 步：孤儿文件（新版已无、旧版还留着）——")
src_rel = set()
for dp, dns, fns in os.walk(SRC):
    dns[:] = [d for d in dns if d not in SKIP_DIRS]
    for fn in fns:
        rel_s = os.path.relpath(os.path.join(dp, fn), SRC)
        if os.path.splitext(fn)[1].lower() in SKIP_EXT and os.path.normcase(rel_s) not in OFFICIAL_MEDIA:
            continue
        src_rel.add(os.path.normcase(rel_s))
orphans = []
for dp, dns, fns in os.walk(INST):
    dns[:] = [d for d in dns if d not in SKIP_DIRS]
    for fn in fns:
        rel_i = os.path.relpath(os.path.join(dp, fn), INST)
        if os.path.splitext(fn)[1].lower() in SKIP_EXT and os.path.normcase(rel_i) not in OFFICIAL_MEDIA:
            continue
        if fn.startswith("."):
            continue          # .gitignore／.gitattributes 这类，旧版有、包里不带，不算孤儿
        rel = rel_i
        if os.path.normcase(rel) in protect_rel:
            continue
        if os.path.normcase(rel) not in src_rel:
            orphans.append(rel)
CLEAN = "--clean" in sys.argv
if orphans:
    say("发现 %d 个孤儿文件（新版包里没有它们）：" % len(orphans))
    for o in orphans[:15]:
        say("  · " + o + ("   ← 旧规则文件，留着会让 AI 读到旧口径" if o.lower().endswith(".md") and u"规则" in o else ""))
    if len(orphans) > 15:
        say("  …共 %d 个" % len(orphans))
    if CLEAN:
        for o in orphans:
            try:
                os.remove(os.path.join(INST, o))
            except Exception as e:
                WARN.append(u"删不掉 " + o + u"：" + str(e))
        say("已删除（--clean 显式要求；快照里有备份）")
    else:
        say("未删。确认要清就加 --clean 重跑；或自己手动删。")
        WARN.append(u"有 %d 个孤儿文件未清，旧规则文件残留会让窗口读到旧口径" % len(orphans))
else:
    say("无孤儿文件（旧目录没有新版之外的多余文件）")
say("")

# ---------- 4. 包外件补齐（五张纸） ----------
say("—— 第 4 步：包外五张纸（缺就建，有就不动）——")
if LEDGER and os.path.isdir(LEDGER):
    TPL_DIR = os.path.join(SRC, "assets", u"台账模板")
    # 模板必须从「新包」取：老用户机上的旧目录里没有这些模板
    sheets = [
        (u"_跨窗转交单.md", u"转交单", u"跨窗交代的事从此不会显示 0 件"),
        (u"_复测排期表.md", u"复测排期表", u"第 40 条分流与积压治理有排期载体（不改题目复测日期）"),
        (u"_写入锁.md", u"写入锁", u"第 33 条写入协议从此有载体（各窗拿锁才写）"),
        (u"_个人信息核对戳.md", u"核对戳", u"第 31 条装后回装从此能记「已核对（日期）」，不再误报「待核」"),
        (u"_数据授权与留痕.md", u"授权留痕", u"第 34 条数据生命周期从此有授权与删除痕迹可查"),
    ]
    for fn, label, why in sheets:
        dstp = os.path.join(LEDGER, fn)
        tpl = os.path.join(TPL_DIR, fn)
        if os.path.exists(dstp):
            say("%-8s : 已在，未改动" % label)
        elif os.path.exists(tpl):
            if not DRY:
                shutil.copy2(tpl, dstp)
            say("%-8s : 缺 → 照模板新建（%s）" % (label, why))
        else:
            WARN.append(u"%s 模板不在包里，没建" % label)
            say("%-8s : 模板缺，未建" % label)

    lp = os.path.join(LEDGER, u"_共享层变更日志.md")
    if os.path.exists(lp):
        say("变更日志 : 已在，未改动")
    else:
        if not DRY:
            wr(lp, u"建日志｜升级 %s｜S1–S7 就位\n" % V_NEW)
        say("变更日志 : 缺 → 新建并写首行")
    say("")
    say("缺口说明：R2.5 及更早只有规则、没有这三张纸。升级不补载体，")
    say("          第 31／33／34 条就是空转——规则写着要拿锁、要记核对戳、要留授权痕，")
    say("          可机器上没有那个文件。所以这里一律按模板补，已有的不动。")
else:
    say("跳过（没找到台账目录）")
say("")

# ---------- 4.5 课时进度：七科册次/版次/印次只出候选，--fill-progress 才写 ----------
say("—— 第 4.5 步：课时进度七科，册次/版次/印次只出候选（默认不写台账，确认加 --fill-progress）——")
SUBJ = [(u"语文", [u"语文"]), (u"数学", [u"数学"]), (u"英语", [u"英语"]),
        (u"历史", [u"历史"]), (u"道法", [u"道法", u"道德与法治", u"政治"]),
        (u"地理", [u"地理"]), (u"生物", [u"生物"])]


def norm_subj(s):
    for canon, alts in SUBJ:
        for a in alts:
            if a in s:
                return canon
    return ""


found = {}


def take(subj, ce="", ver="", bc="", yc="", src=""):
    if not subj:
        return
    d = found.setdefault(subj, {})
    for k, v in (("册次", ce), ("版本", ver), ("版次", bc), ("印次", yc), ("来源", src)):
        if v and not d.get(k):
            d[k] = v


up_roots = []
if LEDGER and os.path.isdir(LEDGER):
    up_roots.append(LEDGER)
p = os.path.abspath(INST).rstrip("\\/")
for _ in range(3):
    p = os.path.dirname(p)
    if not p:
        break
    up_roots.append(p)
# 只做"精确候选探测"，不向上扫整棵树（上三级里可能有 Temp 这类巨型目录）
up_roots = []
if LEDGER and os.path.isdir(LEDGER):
    up_roots.append(os.path.abspath(LEDGER))
p = os.path.abspath(INST).rstrip("\\/")
for _ in range(3):
    p = os.path.dirname(p)
    if not p:
        break
    up_roots.append(p)
ROOTS = []
for a in up_roots:
    if a and a not in ROOTS:
        ROOTS.append(a)
# 台账目录即使被外层包含也单列，保证按 --ledger 精确读
LEDX = os.path.abspath(LEDGER) if (LEDGER and os.path.isdir(LEDGER)) else ""


def probe_ct(root):
    cand = [os.path.join(root, u"教材页码对照表.md"),
            os.path.join(root, u"教材", u"教材页码对照表.md"),
            os.path.join(root, u"学情台账", u"教材页码对照表.md"),
            os.path.join(root, u"学情台账", u"教材", u"教材页码对照表.md")]
    for par in (os.path.join(root, u"教材"), os.path.join(root, u"学情台账", u"教材"), root):
        if os.path.isdir(par):
            try:
                subs = os.listdir(par)
            except Exception:
                subs = []
            for s in subs:
                d = os.path.join(par, s)
                if os.path.isdir(d):
                    cand.append(os.path.join(d, u"教材页码对照表.md"))
    out = []
    for c in cand:
        if os.path.exists(c):
            out.append(os.path.abspath(c))
    return out


# 来源 1（最权威）：包外《教材页码对照表》的「版本登记」表
CT = []
for r in ROOTS:
    for c in probe_ct(r):
        if c not in CT:
            CT.append(c)
ct_rows = 0
for f in CT:
    for ln in rd(f).split("\n"):
        if not ln.strip().startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cells) < 3:
            continue
        sj = norm_subj(cells[0])
        if not sj or cells[0] == u"科目":
            continue
        ver = cells[1] if len(cells) > 1 else u""
        ce = cells[2] if len(cells) > 2 else u""
        bc = cells[3] if len(cells) > 3 else u""
        yc = cells[4] if len(cells) > 4 else u""
        if not (ce or ver):
            continue
        take(sj, ce=ce, ver=ver, bc=bc, yc=yc, src=u"对照表")
        ct_rows += 1
if ct_rows:
    say("对照表     : 读到 %d 行（%d 个文件）" % (ct_rows, len(CT)))
elif CT:
    say("对照表     : 找到文件但没解析到行")
else:
    say("对照表     : 没有")

# 来源 2：教材库 PDF 文件名  教材/〈科目〉/〈册次〉-〈版本〉-〈版次印次〉.pdf（第 20 条命名）
pdf_n = 0
PDFS = set()
for r in ROOTS:
    d = os.path.join(r, u"教材")
    if not os.path.isdir(d):
        continue
    for dp, dns, fns in os.walk(d):
        if dp[len(d):].count(os.sep) > 2:
            dns[:] = []
            continue
        for fn in fns:
            if not fn.lower().endswith(".pdf"):
                continue
            fp = os.path.abspath(os.path.join(dp, fn))
            if fp in PDFS:
                continue
            PDFS.add(fp)
            base = os.path.splitext(fn)[0]
            sj = norm_subj(base) or norm_subj(os.path.basename(dp))
            if not sj:
                continue
            seg = [x.strip() for x in re.split(u"[-_—－]", base) if x.strip()]
            ce = next((x for x in seg if re.search(u"(上|下)册|七上|七下|八上|八下|九上|九下|必修|第.册", x)), u"")
            ver = next((x for x in seg if u"版" in x and u"第" not in x
                        and re.search(u"人教|部编|北师大|外研|湘教|鲁教|冀教|沪教|浙教|苏教|统编|沪科", x)), u"")
            bc = next((x for x in seg if u"第" in x and u"版" in x), u"")
            if ce or ver:
                take(sj, ce=ce, ver=ver, bc=bc, src=u"教材PDF文件名")
                pdf_n += 1
say("教材PDF    : %s" % (u"读到 %d 个文件名" % pdf_n if pdf_n else u"没有"))

# 来源 3：错题库 CSV 的「教材定位」字段
csv_n = 0
for r in ([LEDX] if LEDX else []):
    for dp, dns, fns in os.walk(r):
        for fn in fns:
            if not fn.lower().endswith(".csv") or u"错题" not in fn:
                continue
            for ln in rd(os.path.join(dp, fn)).split("\n"):
                sj = norm_subj(ln)
                if not sj:
                    continue
                m = re.search(u"(七上|七下|八上|八下|九上|九下|[上下]册)", ln)
                v = re.search(u"(人教|部编|北师大|外研|湘教|鲁教|冀教|沪教|浙教|苏教|统编)[^,，|\\s]{0,4}版?", ln)
                b = re.search(r"(\d{4}年\d{1,2}月第\d+版|第\d+版)", ln)
                y = re.search(r"(\d{4}年\d{1,2}月第\d+次印|\d+次印)", ln)
                if m or v:
                    take(sj, ce=(m.group(1) if m else u""), ver=(v.group(0) if v else u""),
                         bc=(b.group(1) if b else u""), yc=(y.group(1) if y else u""), src=u"错题库定位")
                    csv_n += 1
say("错题库     : %s" % (u"读到 %d 处教材定位" % csv_n if csv_n else u"没有"))

# 来源 4：旧变更日志/学习记录卡里「教材：科目 册次 版本 版次/印次」
log_n = 0
if LEDGER and os.path.isdir(LEDGER):
    for dp, dns, fns in os.walk(LEDGER):
        for fn in fns:
            if not (fn.lower().endswith(".md") or fn.lower().endswith(".txt")):
                continue
            for ln in rd(os.path.join(dp, fn)).split("\n"):
                if u"教材" not in ln:
                    continue
                sj = norm_subj(ln)
                if not sj:
                    continue
                m = re.search(u"(七上|七下|八上|八下|九上|九下|[上下]册)", ln)
                v = re.search(u"(人教|部编|北师大|外研|湘教|鲁教|冀教|沪教|浙教|苏教|统编)[^,，|\\s]{0,4}版?", ln)
                b = re.search(r"(\d{4}年\d{1,2}月第\d+版|第\d+版)", ln)
                y = re.search(r"(\d{4}年\d{1,2}月第\d+次印|\d+次印)", ln)
                if m and (v or b):
                    take(sj, ce=m.group(1), ver=(v.group(0) if v else u""),
                         bc=(b.group(1) if b else u""), yc=(y.group(1) if y else u""), src=u"旧日志")
                    log_n += 1
say("旧日志     : %s" % (u"读到 %d 条教材行" % log_n if log_n else u"没有"))

# 写入课时进度表：默认只出候选、不写学情台账（R2.9.24，R35）；显式 --fill-progress 才写
PG = os.path.join(LEDGER, u"课时进度.md") if (LEDGER and os.path.isdir(LEDGER)) else ""
filled, still_missing, cand_rows = [], [], []
pg_wrote = False
if PG:
    tpl_pg = os.path.join(SRC, "assets", u"台账模板", u"课时进度.md")
    pg_exists = os.path.exists(PG)
    want_write = FILL_PROGRESS and not DRY
    base_text = ""
    if pg_exists:
        base_text = rd(PG)
    elif os.path.exists(tpl_pg):
        base_text = rd(tpl_pg)
    if not pg_exists:
        if want_write and os.path.exists(tpl_pg):
            shutil.copy2(tpl_pg, PG)
            base_text = rd(PG)
            say(u"课时进度   : 缺 → 照模板新建（第 36 条七科表）")
        elif FILL_PROGRESS and DRY and os.path.exists(tpl_pg):
            say(u"课时进度   : 缺 → 预演：真跑且带 --fill-progress 才会照模板新建")
        elif os.path.exists(tpl_pg):
            say(u"课时进度   : 缺 → 未新建（升级默认不写学情台账；确认后加 --fill-progress）")
        else:
            say(u"课时进度   : 缺 → 模板缺，未建")
    if base_text:
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        out, hit, exist = [], [], []
        for ln in base_text.split("\n"):
            if ln.strip().startswith("|"):
                cells = ln.split("|")
                if len(cells) >= 9:
                    sj = norm_subj(cells[1])
                    d = found.get(sj) if sj else None
                    if d and (d.get("册次") or d.get("版本")):
                        chg = False
                        planned = []
                        if not cells[2].strip() and d.get("册次"):
                            planned.append((u"册次", d["册次"]))
                            cells[2] = u" %s " % d["册次"]
                            chg = True
                        if len(cells) > 3 and not cells[3].strip() and d.get("版本"):
                            planned.append((u"版本", d["版本"]))
                            cells[3] = u" %s " % d["版本"]
                            chg = True
                        if chg:
                            src_txt = u"升级自动读取·" + d.get("来源", u"")
                            extra = []
                            if d.get("版次"):
                                extra.append(u"版次" + d["版次"])
                            if d.get("印次"):
                                extra.append(u"印次" + d["印次"])
                            if extra:
                                src_txt += u"（" + u"｜".join(extra) + u"）"
                            if len(cells) > 7:
                                cells[7] = u" %s " % src_txt
                            if len(cells) > 8:
                                cells[8] = u" %s " % today
                            if len(cells) > 9:
                                cells[9] = u" 待核 "
                            hit.append(sj)
                            cand_rows.append((sj, planned, src_txt))
                            ln = u"|".join(cells)
                        elif cells[2].strip() or (len(cells) > 3 and cells[3].strip()):
                            exist.append(sj)
            out.append(ln)
        if cand_rows:
            say(u"候选清单   : 若确认将写 %d 科（默认不落盘）" % len(cand_rows))
            for sj, planned, src_txt in cand_rows:
                say(u"             - %s：%s｜来源=%s｜状态=待核"
                    % (sj, u"、".join(u"%s=%s" % (k, v) for k, v in planned), src_txt))
        if hit and want_write:
            wr(PG, "\n".join(out))
            pg_wrote = True
        # 统计仍未读到册次的科目（直接看单元格空不空，不靠 hit）
        body_lines = out
        for canon, alts in SUBJ:
            row = next((l for l in body_lines if l.strip().startswith("|") and norm_subj(l.split("|")[1]) == canon), "")
            cells = row.split("|") if row else []
            if not row:
                still_missing.append(canon)
            elif len(cells) > 2 and not cells[2].strip():
                still_missing.append(canon)
        filled = hit
        if hit:
            if pg_wrote:
                say(u"课时进度   : 本次新填 %d 科（%s）[--fill-progress 已写盘]"
                    % (len(hit), u"、".join(hit)))
            elif DRY and FILL_PROGRESS:
                say(u"课时进度   : 预演——带 --fill-progress 真跑时会写 %d 科（%s），本次未写盘"
                    % (len(hit), u"、".join(hit)))
            any_pg = os.path.exists(PG)
            if not pg_wrote and not (DRY and FILL_PROGRESS):
                if not any_pg:
                    say(u"课时进度   : 有 %d 科可填；表未新建、未写盘（升级默认不写学情台账）" % len(hit))
                else:
                    say(u"课时进度   : 有 %d 科可填，但升级默认不写学情台账（未写盘）" % len(hit))
                say(u"             确认写入：加 --fill-progress 重跑，或家长逐条确认后开窗口 3 回填")
        elif exist:
            say(u"课时进度   : 七科里 %d 科已有册次，本次没动（幂等）" % len(exist))
        else:
            say(u"课时进度   : 没读到可填的值")
        if still_missing:
            say(u"             还差 %d 科：%s" % (len(still_missing), u"、".join(still_missing)))
            say(u"             补法：窗口 3 读教材版权页照片报一句，或家长说一句「〈科目〉〈册次〉〈版本〉」，不用七科从头录")
            TODO.append(u"课时进度缺 %d 科册次：%s（原机只有照片，脚本不做 OCR；开窗口 3 读一次即可）"
                        % (len(still_missing), u"、".join(still_missing)))
        else:
            say(u"             七科册次全部到位，一科都不用重录")
    else:
        say(u"课时进度   : 没有现成表也没有模板，跳过")
else:
    say(u"课时进度   : 跳过（没找到台账目录）")
say("")

# ---------- 4.6 本地学情层的「改规则暗号」节：补三段式说明（只追加不动答案） ----------
say("—— 第 4.6 步：改规则暗号改成三段式（AI 出上句、家长出下句）——")
LS = os.path.join(INST, u"references", u"本地学情-S卷.md")
PAIR_NEW = [
    u"- 三段式（R2.6.13，配对动作照此走）：我先说「修改规则」→ 系统只回三个字「大脸猫」，不加问号、不加提示、不加解释 → 我只发下句 → 对上系统只回一句「配对通过。你要改什么规则？」，对不上只回「暗号不对，规则不动」",
    u"- 禁止：我自己把题面和下句连成一串发出去（连写、加连接号、加空格都算）＝无效，系统不放行、也不提示我分两步；系统没出上句时我先说下句，同样无效",
    u"- 系统永不先说出下句、永不把两半一次说完；我问「直接告诉我答案」也不给",
]
if os.path.exists(LS):
    t_ls = rd(LS)
    if u"改规则暗号" not in t_ls:
        say("本地学情   : 没有「改规则暗号」节，跳过（该机改规则一直不受理，属正常）")
    elif u"配对通过。你要改什么规则？" in t_ls:
        say("本地学情   : 已是三段式，没动（幂等）")
    else:
        lines = t_ls.split("\n")
        # 找到「改规则暗号」标题所在节的结尾（下一个 ## 或文件末）
        st = -1
        for i, l in enumerate(lines):
            if l.startswith("#") and u"改规则暗号" in l:
                st = i
                break
        en = len(lines)
        for j in range(st + 1, len(lines)):
            if lines[j].startswith("## "):
                en = j
                break
        ins_at = en
        while ins_at > st + 1 and not lines[ins_at - 1].strip():
            ins_at -= 1
        new_lines = lines[:ins_at] + PAIR_NEW + lines[ins_at:]
        if DRY:
            say("本地学情   : 预演——会往「改规则暗号」节追加 %d 行三段式说明" % len(PAIR_NEW))
        else:
            wr(LS, "\n".join(new_lines))
            say("本地学情   : 已给「改规则暗号」节追加 %d 行三段式说明（答案那行没动）" % len(PAIR_NEW))
else:
    say("本地学情   : 本机没有 本地学情-S卷.md，跳过")
say("")

# ---------- 4.7 错题编号：一题一号、四前缀隔离（调 编号迁移.py） ----------
say("—— 第 4.7 步：错题编号迁成四前缀（HL／RJ／ZY／XK，一题一号）——")
MIG = os.path.join(INST, "scripts", u"编号迁移.py")
if not os.path.exists(MIG) and SRC:
    _m = os.path.join(SRC, "scripts", u"编号迁移.py")
    if os.path.exists(_m):
        MIG = _m
if not LEDGER or not os.path.isdir(LEDGER):
    say("错题编号   : 没定位到学情台账，跳过（新装情形）")
elif not os.path.exists(MIG):
    WARN.append(u"编号迁移.py 不在（包不完整）：老错题编号没迁，四个窗仍会各起各的号")
    say("错题编号   : 脚本缺失 —— %s" % MIG)
else:
    # csv 会被就地改编号，改前必须先落一份（快照只备份文本）
    try:
        _csvs = []
        for _dp, _dn, _fn in os.walk(LEDGER):
            _dn[:] = [d for d in _dn if not d.startswith("_升级快照") and d != u"教材"]
            for _f in _fn:
                if _f.lower().endswith(".csv"):
                    _csvs.append(os.path.relpath(os.path.join(_dp, _f), LEDGER))
        _csvs.sort()
        if _csvs and snap_root:
            _bk = os.path.join(snap_root, u"_升级前csv")
            for _rel in _csvs:
                _dst = os.path.join(_bk, _rel)
                os.makedirs(os.path.dirname(_dst) or _bk, exist_ok=True)
                shutil.copy2(os.path.join(LEDGER, _rel), _dst)
            say("错题编号   : 改号前先备份 %d 个 csv → %s" % (len(_csvs), _bk))
            for _rel in _csvs[:6]:
                say("             · " + _rel)
    except Exception as e:
        say("错题编号   : csv 备份失败（%s），仍继续" % e)
    mig_cmd = [sys.executable, MIG, "--ledger", LEDGER] + ([] if DRY else ["--apply"])
    try:
        mig = subprocess.run(mig_cmd, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=180)
        for ln in ((mig.stdout or "") + (mig.stderr or "")).splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("==="):
                say("错题编号   : " + ln)
        if mig.returncode != 0:
            TODO.append(u"错题编号迁移没成功（返回 %d）：可单独跑 python scripts\\编号迁移.py --ledger \"%s\" --apply"
                        % (mig.returncode, LEDGER))
    except Exception as e:
        TODO.append(u"错题编号迁移没跑成（%s）：可单独跑 python scripts\\编号迁移.py --ledger \"%s\" --apply"
                    % (e, LEDGER))
say("")

# ---------- 5. 历史欠账 ----------
say("—— 第 5 步：历史欠账（只标不猜，绝不改原行）——")
legacy_fix, legacy_hold = [], []
if LEDGER and os.path.isdir(LEDGER):
    lp = os.path.join(LEDGER, u"_共享层变更日志.md")
    txt = rd(lp)
    lines = txt.split("\n")
    landed = set(re.findall(r"#L(\d{4})-(\d+)", "\n".join([l for l in lines if u"进度落表" in l])))
    landed_ids = set("L%s-%s" % (a, b) for a, b in landed)
    new_lines = []
    for l in lines:
        m = re.search(r"#L(\d{4})-(\d+)", l)
        if m and u"进度线索" in l and (u"状态=" not in l):
            cid = "L%s-%s" % (m.group(1), m.group(2))
            if cid not in landed_ids:
                l2 = l.rstrip() + u"｜状态=待落表｜补标=升级" + VERSION
                legacy_fix.append(cid)
                new_lines.append(l2)
                continue
        new_lines.append(l)
    # 只抓「明确写了缺/待填」的错题行；正常入库行不报，免得交接单全是噪音
    hold = []
    for l in lines:
        if u"错题" not in l:
            continue
        if u"补填=待窗3" in l or u"补填完成" in l:
            continue
        if (u"待填" in l) or (u"留空" in l) or (u"错因为空" in l) or (u"错因＝空" in l):
            hold.append(l)
    legacy_hold = hold[:10]
    if legacy_fix:
        if not DRY:
            wr(lp, "\n".join(new_lines))
        say("进度线索 : %d 条缺状态位且确无落表 → 已补 状态=待落表（原行其余不动）" % len(legacy_fix))
        say("           编号: " + "、".join(legacy_fix[:10]) + ("…" if len(legacy_fix) > 10 else ""))
    else:
        say("进度线索 : 无缺状态位的行（或已全部落表）")
    if legacy_hold:
        say("错题补填 : 有 %d 行疑似缺「补填=待窗3」，无法判断真缺假缺 → 只列清单交窗口 3" % len(legacy_hold))
else:
    say("跳过（没找到台账目录）")
say("")

# ---------- 6. 自检 ----------
say("—— 第 6 步：装完自检 ——")
rc = 0
SC_PASS = ""
SC_TOTAL = 18
if not DRY:
    try:
        # R2.9.12：自检的 --root 必须指向已安装目录 INST，不是临时源包 SRC。
        # 覆盖完成后 INST 已是新版，自检要验证的是「安装结果」；若 --root 指 SRC，
        # 实例校验按 __file__ 推导出临时克隆目录，与身份卡里的真实安装路径不符，㊺被误报 FAIL。
        # 自检脚本 sc 仍取自 SRC，确保运行的是新版检查逻辑；检查对象一律是 INST。
        _sc_cmd = [sys.executable, sc, "--root", INST, "--inst", INST]
        if LEDGER and os.path.isdir(LEDGER):
            _sc_cmd += ["--ledger", LEDGER]
        r = subprocess.run(_sc_cmd,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (r.stdout or "") + (r.stderr or "")
        print(out.rstrip())
        LOG.append(out.rstrip())
        tail = [l for l in out.split("\n") if l.startswith(u"结论") or l.startswith(u"  - ")]
        for l in tail:
            if l.startswith(u"结论"):
                m = re.search(r"过\s*(\d+)\s*项", l)
                if m:
                    SC_PASS = m.group(1)
                if u"不合格 0" in l:
                    say("[自检] 通过")
                else:
                    say("[自检] 未通过 → 本次升级判为未完成")
                    WARN.append(u"自检不合格：" + l.strip())
            else:
                WARN.append(u"自检待修：" + l.strip())
        total = len([l for l in out.split("\n") if re.match(r"^[①-⑳]", l.strip())])
        if total:
            SC_TOTAL = total
    except Exception as e:
        say("[自检] 调用失败：%s" % e)
        WARN.append(u"自检没跑起来")
else:
    say("（预演，不跑自检）")
say("")

# ---------- 6.5 家长规则补充层（R26：只读不动） ----------
# 每次发版改这一行：本次升级改动过的条号。补条号用字符串，比较用去空格后相等。
CHANGED_RULES = ["4", "40", "41", "46"]  # R2.9.30：错题复测分流与积压治理（第 40 条改写，第 4/41/46 条同步）

def read_rule_supplement(ledger):
    """只读家长规则补充层。返回 (路径, 基准版本, 有效行列表)。不写、不删、不合并。"""
    if not ledger:
        return (None, None, [])
    p = os.path.join(ledger, u"家长规则补充.md")
    if not os.path.isfile(p):
        return (None, None, [])
    base = None
    rows = []
    try:
        for line in rd(p).split("\n"):
            s = line.strip()
            m = re.match(u"^基准版本\\s*=\\s*(\\S+)", s)
            if m:
                base = m.group(1).strip(u"`*_ ")
                continue
            if not s or s.startswith(u"#") or s.startswith(u">") or s.startswith(u"|"):
                continue
            parts = [x.strip() for x in s.split(u"｜")]
            if len(parts) >= 2 and re.match(r"^\d+$", parts[0]) and parts[1] in (u"改", u"加", u"废"):
                rows.append(parts)
    except Exception:
        return (p, base, [])
    return (p, base, rows)

SUP_P, SUP_BASE, SUP_ROWS = read_rule_supplement(LEDGER)
SUP_HIT = []
if SUP_ROWS:
    for r in SUP_ROWS:
        no = str(int(r[0]))
        if no in CHANGED_RULES and r[1] != u"废":
            SUP_HIT.append(no)
    SUP_HIT = sorted(set(SUP_HIT), key=lambda x: int(x))
    say("[规则补充] 读到 %d 条（基准版本 %s），只读不动" % (len(SUP_ROWS), SUP_BASE or u"未写"))
    if SUP_HIT:
        say("[规则补充] 与本次改动重合的条号：%s → 默认按新版跑，那条标挂起" % u"、".join(u"第 %s 条" % x for x in SUP_HIT))

# ---------- 6.6 定时体检（R28：判五条定时新旧，只判不改） ----------
say("—— 第 6.6 步：定时任务体检（判五条是新的还是老的）——")
TCHECK = {}
try:
    _tp = os.path.join(SRC, "scripts", u"定时体检.py")
    if os.path.isfile(_tp):
        _r = subprocess.run([sys.executable, _tp, "--ledger", LEDGER or "", "--json"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        for _l in (_r.stdout or "").split("\n"):
            if _l.strip().startswith("{"):
                TCHECK = json.loads(_l.strip())
except Exception:
    TCHECK = {}
if TCHECK:
    say("[定时体检] 对照特征句 %s：要重建 %d 条（%s）" %
        (TCHECK.get("spec_version") or u"?", len(TCHECK.get("rebuild") or []),
         u"、".join(TCHECK.get("rebuild") or []) or u"无"))
    if not TCHECK.get("has_stamp"):
        say("[定时体检] 本机没有 _定时任务戳.md，五条按「未登记＝旧」处理")
else:
    say("[定时体检] 没跑成（不影响覆盖），交接单会写「未体检，请手动核对」")

# ---------- 6.7 冷热边界校验（版本归档：热区只留当前版本，历史进冷区） ----------
say("—— 第 6.7 步：冷热边界校验（版本归档机制）——")
ACHECK = {}
try:
    _ap = os.path.join(SRC, "scripts", u"版本归档.py")
    if os.path.isfile(_ap):
        _r = subprocess.run([sys.executable, _ap, "--check", "--json"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        for _l in (_r.stdout or "").split("\n"):
            if _l.strip().startswith("{"):
                ACHECK = json.loads(_l.strip())
except Exception:
    ACHECK = {}
if ACHECK:
    if ACHECK.get("compliant"):
        say("[版本归档] 冷热边界合规：热区只留当前版本，历史在冷区 archive，默认不主动读取")
    else:
        say("[版本归档] 边界不合规：%s" % u"；".join(ACHECK.get("issues") or []))
        WARN.append(u"版本归档冷热边界不合规：" + u"；".join(ACHECK.get("issues") or []))
else:
    say("[版本归档] 没跑成（不影响覆盖），交接单会写「未校验」")

# ---------- 6.8 唯一版本源校验（第 48 条：防版本倒退） ----------
say("—— 第 6.8 步：唯一版本源校验 ——")
VCHECK = {}
try:
    _vp = os.path.join(SRC, "scripts", u"版本.py")
    if os.path.isfile(_vp):
        _r = subprocess.run([sys.executable, _vp, "--json"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        for _l in (_r.stdout or "").split("\n"):
            if _l.strip().startswith("{"):
                VCHECK = json.loads(_l.strip())
except Exception:
    VCHECK = {}
if VCHECK:
    _cur = VCHECK.get("skill_version") or u"?"
    _hmax = VCHECK.get("history_max") or u""
    if not VCHECK.get("ok"):
        # 版本源自身的 issues 已含「低于历史最高」的倒退判定，这里不重复判
        say("[版本源] 不一致：%s" % u"；".join((VCHECK.get("issues") or [])[:3]))
        WARN.append(u"版本源不一致：" + u"；".join((VCHECK.get("issues") or [])[:4]))
    else:
        say("[版本源] 一致：当前 %s（历史最高 %s）" % (_cur, _hmax or u"—"))
else:
    say("[版本源] 没跑成（不影响覆盖），交接单会写「未校验」")

# ---------- 6.9 每周自动备份任务计划（R2.9.28 第 64 条：老用户升级也补做） ----------
say("—— 第 6.9 步：每周自动备份任务计划（第 64 条）——")
WCHECK = {}
if LEDGER and os.path.isdir(LEDGER) and not DRY:
    try:
        _bp = os.path.join(SRC, "scripts", u"备份.py")
        if os.path.isfile(_bp):
            _r = subprocess.run([sys.executable, _bp, "--weekly-plan", "--ledger", LEDGER],
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
            _pp = os.path.join(LEDGER, u"_每周自动备份任务.json")
            if _r.returncode == 0 and os.path.isfile(_pp):
                WCHECK = json.loads(rd(_pp))
                say("[每周备份] 已生成任务计划：%s｜时点：%s｜待窗口 6 建 W 并回读" %
                    (WCHECK.get("title") or u"大脸猫学习工具（每周自动备份）",
                     WCHECK.get("schedule_spoken") or u"每周日 22:30"))
            else:
                say("[每周备份] 计划生成失败（不影响覆盖）：%s" %
                    (u"" .join((_r.stdout or _r.stderr or u"").strip().splitlines()[:2])[:120]))
                WARN.append(u"每周自动备份任务计划生成失败")
        else:
            say("[每周备份] 缺 scripts/备份.py，跳过（不影响覆盖）")
    except Exception as e:
        say("[每周备份] 没跑成（不影响覆盖）：%s" % e)
        WARN.append(u"每周自动备份任务计划未生成")
else:
    say("（预演或无台账，不生成每周自动备份任务计划）")

# ---------- 7. 交接单 ----------
say("—— 第 7 步：生成升级交接单 ——")
todo = []
todo.append(u"老用户升级不新建窗口：在原六个旧会话窗口逐个贴本窗完整开窗口令（交接单第三节六句逐字；必须带「用 edu-tutor，」前缀；不许改字）；发完自动重读提示词，不用贴长文")
todo.append(u"定时只在体检判 query 旧时重建，时间沿用家长设定（脚本碰不到定时；体检判要重建 %d 条：%s）" %
            (len(TCHECK.get("rebuild") or []), u"、".join(TCHECK.get("rebuild") or []) or u"无"))
todo.append(u"窗口 1 出五行装载回执（学生／教材／学情／题库／缺项）")
todo.append(u"每周自动备份 W（第 64 条）：%s `%s`" % (WEEKLY_USER_LINE, WEEKLY_FIXED_CMD))

handoff_p = os.path.join(LEDGER if (LEDGER and os.path.isdir(LEDGER)) else os.path.dirname(INST),
                         u"_升级交接-%s.md" % snap_time())
body = []
body.append(u"# 升级交接单 %s→%s（脚本 %s）" % (V_OLD or "?", V_NEW or "?", VERSION))
body.append(u"")
body.append(u"生成时间：%s　预演：%s" % (datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), u"是" if DRY else u"否"))
body.append(u"来源：%s%s" % (SRC_NOTE, (u" · commit `%s`" % SRC_TAG) if SRC_TAG else u""))
body.append(u"已装目录：%s" % INST)
body.append(u"快照位置：%s" % snap_root)
if rollback_zip and os.path.exists(rollback_zip):
    body.append(u"回滚包：%s" % rollback_zip)
    body.append(u"回退命令：python scripts\\覆盖升级.py --rollback-pkg \"%s\" --inst \"%s\""
                % (rollback_zip, INST))
else:
    body.append(u"回滚包：本次未生成（新装或不适用）；本地学情快照仍可用 --rollback 单独还原")
body.append(u"")
body.append(u"## 一、这次动了什么")
body.append(u"")
body.append(u"- 新增 %d 个文件：%s" % (len(CHANGED["add"]), u"、".join(CHANGED["add"]) or u"无"))
body.append(u"- 更新 %d 个文件：%s" % (len(CHANGED["mod"]), u"、".join(CHANGED["mod"]) or u"无"))
body.append(u"- 未变 %d 个；受保护没动：%s" % (CHANGED["same"], u"、".join(CHANGED["skip"]) or u"无"))
body.append(u"- 数据没动：本地学情、包外台账、教材 PDF 与照片、飞书 5 张表")
body.append(u"")
body.append(u"## 一·五、家长规则补充层（不在覆盖范围，原样保留）")
body.append(u"")
if SUP_ROWS:
    body.append(u"- 文件：`%s`　共 **%d 条**，基准版本 `%s`" % (SUP_P, len(SUP_ROWS), SUP_BASE or u"未写"))
    body.append(u"- 本次升级改动条号：%s" % (u"、".join(u"第 %s 条" % x for x in CHANGED_RULES) or u"无"))
    if SUP_HIT:
        body.append(u"- **重合 %d 条：%s**。这几条默认按包内新版跑，你那份已标「挂起」（原文没删）。要沿用你的，开系统规则窗回一句「沿用」；要跟新版，回「跟新版」。" %
                    (len(SUP_HIT), u"、".join(u"第 %s 条" % x for x in SUP_HIT)))
        body.append(u"- 不回答就一直按新版跑——这是安全默认值：家长不懂时后果只落在「个性化暂时失效、可恢复」，不会让系统朝错的方向跑。")
    else:
        body.append(u"- 没有条号与本次改动重合，补充层照常生效。")
    body.append(u"- 改前备份由系统规则窗负责：每次落笔前整份复制到 `学情台账/_备份规则补充-YYYYMMDD/`，可一键退回上一版。")
else:
    body.append(u"- 本机没有 `学情台账/家长规则补充.md`（不是错误，是还没人改过规则）。")
    body.append(u"- 以后家长要改规则，**只写这个文件**：`学情台账/家长规则补充.md`，一行一条 `条号｜动作（改／加／废）｜新内容｜日期`。")
    body.append(u"- **不要改 `SKILL.md`、`references/V2.1.3-完整规则.md`、`assets/` 下任何文件**——那些在覆盖范围内，写进去下次升级必被冲掉。")
    body.append(u"- 空模板在包内 `assets/台账模板/家长规则补充.md`，照格式填到包外那份即可。")
body.append(u"")
body.append(u"## 二、你还剩三件事（平台边界，脚本做不了）")
body.append(u"")
body.append(u"1. 老用户升级不用新建窗口：直接在原来六个旧会话窗口逐个贴下面第三节本窗完整开窗口令（逐字照抄；发完自动重读提示词，不用贴长文）；新用户首次安装才新建六窗")
body.append(u"2. 定时只在体检判 query 旧时重建——**具体重建哪几条看下面「二·五」体检单**，时间沿用家长设定，别只看时间点对不对")
body.append(u"3. 回窗口 1 要五行回执")
body.append(u"")
if PG and pg_wrote and not still_missing:
    body.append(u"**课时进度：已按 --fill-progress 写入，不用重录。**七科册次／版次／印次从原机读回并写进 `课时进度.md`，来源列标「升级自动读取·〈来源〉」，状态列标「待核」。窗口 3 在换单元、换册次、月检前顺手核一次即可。")
elif PG and pg_wrote:
    body.append(u"**另有 1 件数据活%s**：已按 `--fill-progress` 写入 `课时进度.md`，册次／版次／印次从原机读回 **%d 科**%s。**还差 %d 科：%s**——脚本不读照片，请窗口 3 看教材版权页报一句，或家长说一句「〈科目〉〈册次〉〈版本〉」，不用七科从头录。"
                % (u"（已自动做完 %d／7）" % len(filled) if filled else u"（这台机上只有照片，脚本读不出字）",
                   len(filled), (u"（" + u"、".join(filled) + u"）") if filled else u"",
                   len(still_missing), u"、".join(still_missing) or u"—"))
    body.append(u"")
    body.append(u"　　（一句话就完事：开晚间日检发 `用 edu-tutor，大脸猫·晚间日检｜读教材版权页照片，回填课时进度七科册次`，它读图回填，不用你打字）")
elif PG and cand_rows:
    body.append(u"**课时进度：本次只出候选，没写学情台账**（R2.9.24 起升级默认不写台账）。从原机读到 **%d 科**可填：%s。若确认写入，加 `--fill-progress` 重跑一次，或让窗口 3 按候选逐条回填%s"
                % (len(cand_rows), u"、".join(x[0] for x in cand_rows),
                   (u"；另还差 %d 科：%s，请窗口 3 读教材版权页或家长报一句。" % (len(still_missing), u"、".join(still_missing))) if still_missing else u"；七科候选已齐。"))
elif PG:
    if not os.path.exists(PG):
        body.append(u"**课时进度**：本次未新建 `课时进度.md`（升级默认不写学情台账），也没有可自动读回的册次；缺 %d 科：%s。确认后加 `--fill-progress` 重跑，或开窗口 3 读教材版权页回填。"
                    % (len(still_missing), u"、".join(still_missing) or u"—"))
    else:
        body.append(u"**另有 1 件数据活**：`课时进度.md` 现有内容未改（没有可自动读回的候选或升级默认不写台账）；**还差 %d 科：%s**——请窗口 3 看教材版权页报一句，或家长说一句「〈科目〉〈册次〉〈版本〉」。"
                    % (len(still_missing), u"、".join(still_missing) or u"—"))
        body.append(u"")
        body.append(u"　　（一句话就完事：开晚间日检发 `用 edu-tutor，大脸猫·晚间日检｜读教材版权页照片，回填课时进度七科册次`，它读图回填，不用你打字）")
body.append(u"")
body.append(u"## 二·五、定时任务体检单（判五条 query 是新的还是老的）")
body.append(u"")
body.append(u"判据：只认 `assets/定时任务特征句.md` 里的特征句，**不认时间点**——五条时点全对，也可能是老文本。R2.6.36 起时间家长定，建议 cron 只作参考，更不能拿 cron 对不对当判据。")
body.append(u"")
if TCHECK:
    _rb = TCHECK.get("rebuild") or []
    body.append(u"- 清单版本 `%s`；本机 **要重建 %d 条**（%s）" %
                (TCHECK.get("spec_version") or u"?", len(_rb), u"、".join(_rb) or u"无"))
    if not TCHECK.get("has_stamp"):
        body.append(u"- 本机没有 `学情台账/_定时任务戳.md`：五条按「未登记＝旧」处理。不是判它坏，是还没人回读过 query 原文。")
    for _it in (TCHECK.get("items") or []):
        if _it.get("state") == "new":
            continue
        _nm = {"E": u"今日学习", "A": u"课堂答疑", "B": u"晚间日检",
               "C": u"周·月检", "D": u"睡前阅读"}.get(_it.get("no"), u"")
        _why = _it.get("why") if _it.get("state") == "old" else u"戳里没这条"
        body.append(u"　- %s %s：%s" % (_it.get("no"), _nm, _why))
    if _rb:
        body.append(u"- 怎么改：逐条读 query 原文 → 缺句的用 update 把 query 换成 `assets/启动口令与定时任务话术.md` 第四节对应那条全文（**时间沿用家长设定，修 query 时不动**）→ 改完回读原文 → 回写 `学情台账/_定时任务戳.md`")
        body.append(u"- 一句话口令：开系统规则窗发「按交接单二·五，重建体检单里列出的那几条定时，改完回读原文并回写戳」")
    else:
        body.append(u"- 五条全是新版，不用重建。")
else:
    body.append(u"- 没跑成（`scripts/定时体检.py` 缺失或异常），**未体检**。")
    body.append(u"- 手动核对：逐条看 query 原文里有没有 `全窗待办`、`补填=待窗3`、`--win 3`、`复测排期=待窗3`；缺就按话术第四节重建。")
body.append(u"")
body.append(u"> **R2.6.36 起推送时间可自定义（旧机升级看这里）**：本机已有的五条定时仍按原时间继续运行，升级不会改动、也不会重复建。要按孩子实际作息调整，就到对应窗口发「设定推送时间」，只改 schedule、query 不动；不调整就什么都不用做。若是新装机，五条必须由家长发「设定推送时间」建齐，没建齐算没装成。")
body.append(u"")
body.append(u"## 三、六句开窗口令（唯一合法写法；逐字复制，六句都要发）")
body.append(u"")
body.append(u"> 以下六句是系统唯一开窗口令：`用 edu-tutor，`前缀不可省，品牌只写「大脸猫」。转发给家长时必须逐字照抄；禁止改写、简称、只写裸口令或加「这种」。老用户升级不新建窗口：在原来六个旧会话窗口逐个贴本窗开窗口令即可。")
body.append(u"")
for cmd, win in [(u"用 edu-tutor，大脸猫·今日学习", u"窗口 1 · 今日学习"),
                 (u"用 edu-tutor，大脸猫·课堂答疑", u"窗口 2 · 课堂答疑"),
                 (u"用 edu-tutor，大脸猫·晚间日检", u"窗口 3 · 晚间日检"),
                 (u"用 edu-tutor，大脸猫·周月检", u"窗口 4 · 大脸猫·周·月检"),
                 (u"用 edu-tutor，大脸猫·校考分析", u"窗口 5 · 校考分析"),
                 (u"用 edu-tutor，大脸猫·系统", u"窗口 6 · 规则窗")]:
    body.append(u"- `%s` → %s" % (cmd, win))
body.append(u"")
body.append(u"每次只回三行：`窗名`（简称） / `已开启｜一句话功能` / `共享层：…`。吐全文或列条款＝没装好。")
body.append(u"")
body.append(u"## 四、五条定时要点（文本取自 assets/启动口令与定时任务话术.md 的 E/A/B/C/D 段；时点为建议，家长可改）")
body.append(u"")
body.append(u"| 条 | 建议时点 | 重建时必须带的新动作 |")
body.append(u"|---|---|---|")
body.append(u"| E 今日学习 | 工作日 17:00 | 跑 `待办扫描.py --all`，末句带「全窗待办 N 件」 |")
body.append(u"| A 课堂答疑 | 工作日 18:30 | 错因填不出写 `补填=待窗3`；越界带动作写「已挂转交单 #N」 |")
body.append(u"| B 晚间日检 | 周一到周四 18:45 | 开工跑 `待办扫描.py --win 3`；进度线索按状态全查，不读末 5 行 |")
body.append(u"| C 周月检 | 周五 19:00 | 检前跑 `--all`；给窗口 3 的复测写 `复测排期=待窗3` |")
body.append(u"| D 睡前阅读 | 每天 21:40 | 无写入，末行「共享层：无写入（睡前阅读）」 |")
body.append(u"")
body.append(u"重建只换 query 文本，schedule 沿用家长按第 46 条设定的时间；新装机器由家长发「设定推送时间」建五条。")
body.append(u"")
body.append(u"### W 每周自动备份固定提醒（第 64 条）")
body.append(u"")
body.append(WEEKLY_USER_LINE)
body.append(u"")
body.append(u"`%s`" % WEEKLY_FIXED_CMD)
body.append(u"")
body.append(u"## 五、自检与欠账")
body.append(u"")
sc_line = (u"通过 " + (SC_PASS or u"") + u" 项" if not any(u"自检" in w for w in WARN) else u"**未通过，先修再看**")
body.append(u"- 自检：%s" % sc_line)
body.append(u"- 历史进度线索补标：%s" % (u"、".join(legacy_fix) or u"无"))
body.append(u"- 待窗口 3 核的错题补填：%d 行（见日志原文，脚本不猜）" % len(legacy_hold))
body.append(u"- 版本归档冷热边界：%s" % (
    u"合规（热区只留当前版本，历史在冷区 archive，默认不主动读取）" if ACHECK.get("compliant")
    else (u"不合规：" + u"；".join(ACHECK.get("issues") or []) if ACHECK else u"未校验")))
body.append(u"- 唯一版本源：%s" % (
    (u"一致，当前 %s" % (VCHECK.get("skill_version") or u"?")) if VCHECK.get("ok")
    else (u"不一致：" + u"；".join((VCHECK.get("issues") or [])[:3]) if VCHECK else u"未校验")))
sec = 6
if WARN:
    body.append(u"")
    body.append(u"## 六、警告")
    body.append(u"")
    for w in WARN:
        body.append(u"- " + w)
    sec = 7
cn = [u"零", u"一", u"二", u"三", u"四", u"五", u"六", u"七", u"八", u"九", u"十"]
body.append(u"")
body.append(u"## %s、五行装载回执（照填，缺一项问一项，已有的不问不重填）" % cn[sec])
body.append(u"")
body.append(u"- 学生：")
body.append(u"- 教材：")
body.append(u"- 学情：")
body.append(u"- 题库：")
body.append(u"- 缺项：")
body.append(u"")
body.append(u"## %s、本次沉淀（脚本自己要记的三行）" % cn[sec + 1])
body.append(u"")
body.append(u"- 是什么：")
body.append(u"- 哪一次升级：")
body.append(u"- 够不够转正（同一坑再现 2 次就改规则）：")
body.append(u"")
if not DRY:
    wr(handoff_p, "\n".join(body))
    say("交接单 : %s" % handoff_p)
    say("         六句开窗口令、五条定时要点、五行回执模板都在里面，可直接复制")
else:
    say("交接单 : 预演不写盘（真跑会落在 %s）" % handoff_p)
say("")

# ---------- 8. 收尾（家长版精简回执：只给三板块，细节在交接单文件里） ----------
# 功能摘要脚本不写死（会过期）：由调用方按 assets/升级回执模板.md 结合 SKILL 版本行补全。
if not CHANGED["add"] and not CHANGED["mod"]:
    say(u"**已是最新版本：%s**" % (V_NEW or u"当前版本"), loud=True)
else:
    say(u"**升级完成：%s → %s**" % ((V_OLD or u"旧版"), (V_NEW or u"新版")), loud=True)
    say(u"", loud=True)
    say(u"**升级内容**", loud=True)
    say(u"- 核心：〈按升级回执模板，结合 SKILL 版本行用大白话填写〉", loud=True)
    say(u"- 次要：〈其余改动合并一条；没有写「无」〉", loud=True)
    say(u"", loud=True)
    say(u"**需要您配合的**", loud=True)
    human = []
    if WARN:
        human.append(u"有 %d 处需要留意（详细记录已存档，需要时我再说明）" % len(WARN))
    # 新装机器才有的三件事；老用户升级通常无需重做
    if not os.path.exists(os.path.join(INST, u"references", u"本地学情-S卷.md")):
        human.append(u"首次使用：新建六个会话窗口，按交接单第三节六句逐字发完整开窗口令（含「用 edu-tutor，」前缀，不许改字），装完再发「设定推送时间」建五条定时")
    else:
        human.append(u"老用户升级不用新建窗口：直接在原来六个旧会话窗口逐个贴对应本窗完整开窗口令（交接单第三节六句，逐字发；发完自动重读规则）")
    for t in TODO:
        human.append(t)
    if not (WCHECK.get("verified") is True):
        human.append(u"%s\n  `%s`" % (WEEKLY_USER_LINE, WEEKLY_FIXED_CMD))
    if human:
        for h in human:
            say(u"- " + h, loud=True)
    else:
        say(u"- 暂无，照常使用即可", loud=True)
say(u"", loud=True)
say(u"（完整技术记录已存档，需要查看路径或回滚方式时告诉我）", loud=True)
if DRY:
    say(u"（这是预演。去掉 --dry-run 再跑一次就真改。）", loud=True)
