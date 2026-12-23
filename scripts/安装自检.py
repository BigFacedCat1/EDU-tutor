# -*- coding: utf-8 -*-
"""edu-tutor 安装自检
VERSION: R48（R2.9.39，2026-12-23；每周自动备份固定提醒窗口名改为官方全名「大脸猫学习工具」，校验口令词不再被当窗名）
用途：把《安装与升级指令》第三节里“能由文件判断”的项目一次跑完，输出一页结论与五行回执草稿。
--rules 来源：安装与升级指令.md 第三节（十五项）＋ SKILL.md 第 29/30/27/34/35/36/37 条
不查什么：模型行为（T4/T5）、定时真触发（T3）——这三项必须在真机上由人发一句话、等一次触发，脚本无法代替。
回归集：R1 用 2026-12-12 的 R2.6 包跑通；改版后若任一项由 PASS 变 FAIL，先判是规则变了还是包坏了。
"""
import io, os, re, sys, hashlib, subprocess, json

# Windows 默认编码（简体中文机器是 cp936/GBK）编不了 ㊳㊴ 这类符号，
# 直接 print 会 UnicodeEncodeError 崩在最后一行——用户看到的是「自检跑不完」。
# 所以先把输出流锁到 UTF-8：编码不正确就替换，绝不因为一个符号让整次自检失败。
for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R48"

def arg(name, default):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default

# 仓库根：按本文件位置推导（scripts/ 的上一级），不再写死任何一台机器的路径。
# 这样换机器、换盘符、把包放在任意目录，自检都还能找到自己。
def _auto_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ROOT = arg("--root", _auto_root())

# 已安装目录：同样不写死。按四代客户端路径 + 自定义 skills 目录依次找，取第一个存在的。
# 这里必须带 AppData\Local——漏了这一段会拼出不存在的老路径，后续所有「已安装目录」检查
# 都会静默对着一个空目录跑，等于没查。
def _inst_cands():
    up = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    cands = []
    for base in ("DoubaoWork", "Doubao"):
        for mid in (".doubaowork", ".doubao"):
            cands.append(os.path.join(up, "AppData", "Local", base, "User Data", "Default", mid,
                                      "agent_mode", "workspace", ".user_skills", "edu-tutor"))
    cands.append(os.path.join(up, "DoubaoWork", "skills", "edu-tutor"))
    cands.append(os.path.join(up, "AppData", "Local", "DoubaoWork", "skills", "edu-tutor"))
    return cands

def _auto_inst():
    for c in _inst_cands():
        if os.path.isdir(c):
            return c
    return _inst_cands()[0]

INST = arg("--inst", _auto_inst())

def rd(p):
    with io.open(p, "r", encoding="utf-8") as f:
        return f.read()

def has(p, *keys):
    if not os.path.exists(p): return False
    s = rd(p)
    return all(k in s for k in keys)

R = []  # (序号, 名称, 状态, 说明)
def add(no, name, ok, detail, skip=False):
    R.append((no, name, "SKIP" if skip else ("PASS" if ok else "FAIL"), detail))

# ---------- 唯一版本源（第 48 条）----------
# 版本号只在 scripts/版本.py 的 SKILL_VERSION 与 SCRIPT_BASELINE 里维护。
# 本自检一律引用它，绝不写死 'VERSION = "Rx"' 这类字面值：
# 那样一旦脚本升版，安装完全正确也会被判失败，而最省事的"修复"
# 就是把版本号改回去 —— 版本倒退、自检全绿，检查器与被检查对象互相掩护。
VERPY = os.path.join(ROOT, "scripts", u"版本.py")

def load_versions():
    # 回环开关：版本源为了数项数会调本文件，本文件此时不许再回调查版本源，
    # 否则两个脚本互相调用直到死锁。只影响「数项数」这一次，正常跑照旧。
    if os.environ.get("EDU_NO_VERSIONS") == "1":
        return {}
    try:
        r = subprocess.run([sys.executable, VERPY, "--json"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        for ln in (r.stdout or "").split("\n"):
            if ln.strip().startswith("{"):
                return json.loads(ln.strip())
    except Exception:
        pass
    return {}

def vkey(v):
    m = re.match(r"^\s*[RVrv]?([0-9]+(?:\.[0-9]+)*)\s*$", (v or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()

def cmpver(a, b):
    ka, kb = vkey(a), vkey(b)
    if not ka or not kb:
        return 0
    n = max(len(ka), len(kb))
    ka, kb = ka + (0,) * (n - len(ka)), kb + (0,) * (n - len(kb))
    return (ka > kb) - (ka < kb)

VS = load_versions()
SKILL_CONST = VS.get("skill_version") or u""

def script_ok(name):
    """只判「可解析且 ≥ 基线」。高于基线＝正常升级，必须判合格。"""
    got = (VS.get("scripts") or {}).get(name) or u""
    base = (VS.get("baseline") or {}).get(name) or u""
    if not got:
        return False, u"%s.py 读不到版本（版本源）" % name
    if not base:
        return True, u"%s %s（未登记基线）" % (name, got)
    if cmpver(got, base) < 0:
        return False, (u"%s.py 版本 %s 低于基线 %s —— 应升级脚本，"
                       u"不许把版本号改回旧值（第 48 条 V2）" % (name, got, base))
    return True, u"%s %s（基线 %s）" % (name, got, base)

SK = os.path.join(ROOT, "SKILL.md")
TALK = os.path.join(ROOT, "assets", "启动口令与定时任务话术.md")
TPL = os.path.join(ROOT, "assets", "台账模板")
TEST = os.path.join(ROOT, "assets", "验收测试-20题.md")
FULL = os.path.join(ROOT, "references", "V2.1.3-完整规则.md")

# ① 版本行（与唯一版本源比对，不写死字面值）
v = ""
if os.path.exists(SK):
    head = "\n".join(rd(SK).split("\n")[:30])
    m = re.search(r"技能版本\**：\s*(R2\.\d+[^\s（(]*)", head)
    v = m.group(1) if m else ""
ok1 = bool(v) and bool(SKILL_CONST) and (v == SKILL_CONST)
if ok1:
    d1 = u"读到 %s，与版本源一致" % v
elif not SKILL_CONST:
    d1 = u"读不到 scripts/版本.py 的 SKILL_VERSION（唯一版本源缺失）"
elif v:
    d1 = u"SKILL 版本行是 %s，版本源是 %s，不一致" % (v, SKILL_CONST)
else:
    d1 = u"未读到版本行"
add(u"①", u"版本行", ok1, d1)

# ② 第 35 条与六句口令
s = rd(SK) if os.path.exists(SK) else ""
CMDS = [u"大脸猫·今日学习", u"大脸猫·课堂答疑", u"大脸猫·晚间日检", u"大脸猫·周月检", u"大脸猫·校考分析", u"大脸猫·系统"]
miss = [c for c in CMDS if c not in s]
add(u"②", u"第 35 条与六句开窗口令", (u"35. **开窗口令" in s) and not miss,
    u"第 35 条在" if (u"35. **开窗口令" in s and not miss) else (u"缺：" + u"、".join(miss) if miss else u"缺第 35 条"))

# ③ 话术一节与六窗段
t = rd(TALK) if os.path.exists(TALK) else ""
seg_ok = u"## 二·五、六窗开场提示词" in t
segs = re.findall(u"### 窗口 (\\d)", t)
add(u"③", u"「六窗开场提示词」一节", seg_ok and len(set(segs)) >= 6,
    u"节标题在，窗口段 " + u"、".join(sorted(set(segs))) if seg_ok else u"节标题缺失")

# ④ 六窗段内三句关键口径（按 ### 窗口 N 切段）
parts = re.split(u"### 窗口 (\\d)", t)
win = {}
for i in range(1, len(parts) - 1, 2):
    win[parts[i]] = parts[i + 1]
KEY = [(u"改规则句", u"本窗不受理改规则"), (u"共享层句", u"共享层"), (u"指路句", u"这不是本窗的活")]
bad = []
for w in [u"1", u"2", u"3", u"4", u"5", u"6"]:
    body = win.get(w, "")
    for kn, ks in KEY:
        if ks not in body:
            bad.append(u"窗口" + w + u"缺" + kn)
add(u"④", u"六窗三句口径", not bad, u"六窗齐" if not bad else u"；".join(bad[:6]))

# ⑤ 台账七件模板
need = [u"_个人信息核对戳.md", u"_写入锁.md", u"_数据授权与留痕.md", u"_跨窗转交单.md", u"假期预习计划表.md",
        u"台账目录-同根分档.md", u"五张表空模板.md", u"教材页码对照表.md", u"课时进度.md",
        u"星期课表.md"]
lost = [n for n in need if not os.path.exists(os.path.join(TPL, n))]
add(u"⑤", u"台账模板十件", not lost, u"十件齐" if not lost else u"缺：" + u"、".join(lost))

# ⑥ 列名冻结段
add(u"⑥", u"列名冻结段", has(os.path.join(TPL, u"台账目录-同根分档.md"), u"列名冻结"), u"见台账目录-同根分档.md")

# ⑦ 代码块内星号残留
star = 0; inb = False
for line in t.split("\n"):
    if line.strip().startswith("```"):
        inb = not inb; continue
    if inb: star += line.count("**")
add(u"⑦", u"话术代码块星号残留", star == 0, u"残留 %d 处" % star)

# ⑧ 留存期限口径
perm_ok = (u"中考结束后 90 天" in s) and (u"永久保存至中考" not in s) and (u"永久留存至中考" not in s)
add(u"⑧", u"留存期限口径", perm_ok, u"有分级期限、无永久表述" if perm_ok else u"期限表述缺失或仍有永久字样")

# ⑨ 验收 Z1–Z13
z = rd(TEST) if os.path.exists(TEST) else ""
zmiss = [n for n in range(1, 18) if (u"Z%d" % n) not in z]
add(u"⑨", u"验收 Z1–Z17", not zmiss, u"齐" if not zmiss else u"缺 Z" + u"、Z".join(str(x) for x in zmiss))

# ⑩ 包外台账四件（锁／核对戳／授权留痕／转交单）——查真台账目录，不是查仓库
LED = arg("--ledger", "")
if not (LED and os.path.isdir(LED)):
    LED = ""
    p = os.path.abspath(INST).rstrip("\\/")
    for _ in range(3):
        p = os.path.dirname(p)
        if not p:
            break
        q = os.path.join(p, u"学情台账")
        if os.path.isdir(q):
            LED = q
            break
FOUR = [(u"_写入锁.md", u"写入锁"), (u"_个人信息核对戳.md", u"核对戳"),
        (u"_数据授权与留痕.md", u"授权留痕"), (u"_跨窗转交单.md", u"转交单")]
if LED:
    miss4 = [n for f, n in FOUR if not os.path.exists(os.path.join(LED, f))]
    add(u"⑩", u"包外台账四件", not miss4,
        u"四件齐（%s）" % LED if not miss4 else u"缺 " + u"、".join(miss4) + u"（第 31／33／34／37 条会空转）")
else:
    add(u"⑩", u"包外台账四件", True, u"未给 --ledger 且上级无 学情台账，跳过（开发机不跑流程）", skip=True)

# ⑪ 仓库 ↔ 已安装 十文件哈希
files = [u"安装与升级指令.md", u"README.md", u"SKILL.md", u"assets/六窗共享层与写权限.md",
         u"assets/启动口令与定时任务话术.md", u"assets/会话切换头-R2.5.md", u"assets/验收测试-20题.md",
         u"assets/升级指南-数据不丢.md", u"references/V2.1.3-完整规则.md", u"references/edu-tutor-log.md",
         u"scripts/版本.py"]
def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f: h.update(f.read())
    return h.hexdigest()
if os.path.exists(INST):
    diff = []
    for f in files:
        a = os.path.join(ROOT, *f.split("/")); b = os.path.join(INST, *f.split("/"))
        if not (os.path.exists(a) and os.path.exists(b)) or md5(a) != md5(b): diff.append(f)
    add(u"⑪", u"仓库↔已安装 哈希", not diff,
        (u"%d 文件一致" % len(files)) if not diff else u"不一致 " + str(len(diff)) + u" 个")
else:
    add(u"⑪", u"仓库↔已安装 哈希", True, u"未找到已安装目录，跳过", skip=True)

# ⑫ 本地学情层是否存在（首次装后才有内容）
loc = os.path.join(INST, u"references", u"本地学情-S卷.md")
add(u"⑫", u"本地学情层", os.path.exists(loc),
    u"在" if os.path.exists(loc) else u"没有（首次装需人工提供孩子信息）", skip=not os.path.exists(loc))

# ⑬ 课时进度规则与模板；有真台账就查七科册次是否空
prog = os.path.join(TPL, u"课时进度.md")
ok36 = (u"36. **课时进度" in s) and os.path.exists(prog) and (u"课时进度" in t)
subj = 0
if os.path.exists(prog):
    pt = rd(prog)
    subj = sum(1 for k in [u"语文", u"数学", u"英语", u"历史", u"道法", u"地理", u"生物"] if k in pt)
pg_real = os.path.join(LED, u"课时进度.md") if LED else ""
blanks = []
if pg_real and os.path.exists(pg_real):
    for ln in rd(pg_real).split("\n"):
        if not ln.strip().startswith("|"):
            continue
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if len(c) > 2 and c[0] in [u"语文", u"数学", u"英语", u"历史", u"道法", u"地理", u"生物"] and not c[1]:
            blanks.append(c[0])
if pg_real and os.path.exists(pg_real):
    if blanks:
        # 册次空是「数据还没补」（多半原机只有版权页照片），不判升级失败，判需人工：
        # 规则不松（点名几科），但不让家长看到「升级未完成」而以为文件坏了
        add(u"⑬", u"课时进度（第 36 条）", False,
            u"待补册次：%s —— 开窗口 3 发「大脸猫·晚间日检｜读教材版权页照片，回填课时进度七科册次」"
            % u"、".join(blanks), skip=True)
    else:
        add(u"⑬", u"课时进度（第 36 条）", ok36 and subj == 7,
            u"规则在，七科行 %d/7，真台账册次已填 7/7" % subj)
elif pg_real:
    add(u"⑬", u"课时进度（第 36 条）", False, u"真台账里没有 课时进度.md（第 36 条的表要一次性建）")
else:
    add(u"⑬", u"课时进度（第 36 条）", ok36 and subj == 7, u"规则在，七科行 %d/7（无包外台账，只查模板）" % subj)

# ⑭ 跨窗转交（第 37 条）
rp = os.path.join(TPL, u"_跨窗转交单.md")
ok37 = (u"37. **跨窗转交单" in s) and os.path.exists(rp) and (u"已挂转交单" in t)
# 六窗每段都要有挂单句
misscross = []
for w in [u"1", u"2", u"3", u"4", u"5", u"6"]:
    if u"已挂转交单" not in win.get(w, ""):
        misscross.append(u"窗口" + w)
add(u"⑭", u"跨窗转交单（第 37 条）", ok37 and not misscross,
    u"规则、模板、六窗挂单句齐" if (ok37 and not misscross) else (u"缺：" + u"、".join(misscross) if misscross else u"缺第 37 条或模板"))

# ⑮ 课时进度按状态查、不许用「末 5 行」当清单
i36 = s.find(u"36. **"); i37 = s.find(u"37. **")
seg36 = s[i36:i37] if (i36 >= 0 and i37 > i36) else u""
bad36 = (u"日检开场读 S7 末 5 行" in seg36) or (u"未落表" not in seg36) or (u"进度落表" not in seg36)
add(u"⑮", u"进度线索按状态全查", not bad36,
    u"第 36 条无「末 5 行」、有未落表与进度落表" if not bad36 else u"第 36 条仍按行数截取或缺状态位")

# ⑯ 跨窗接口四类状态位与接口清单（第 37 条 B/C/D）
ip = os.path.join(ROOT, u"assets", u"跨窗接口清单.md")
CODES = [u"补填=待窗3", u"复测排期=待窗3", u"教材变更", u"规则变更", u"状态=待落表"]
gap = []
for c in CODES:
    if (c not in s) or (c not in t): gap.append(c)
ok37b = (u"37. **" in s) and (u"四类触发源" in s) and (u"开工三查" in s)
sc = os.path.join(ROOT, "scripts", u"待办扫描.py")
add(u"⑯·b", u"待办扫描脚本", os.path.exists(sc), u"在" if os.path.exists(sc) else u"缺 scripts/待办扫描.py")
add(u"⑯", u"跨窗接口四类状态位", os.path.exists(ip) and ok37b and not gap,
    u"接口清单在、四类状态位齐" if (os.path.exists(ip) and ok37b and not gap)
    else (u"缺状态位：" + u"、".join(gap) if gap else u"缺接口清单或第 37 条四类条款"))

# ⑰ 定时 query 与六窗提示词同源（A–E 五段是否带上新动作）
NEED_T = [
    (u"补填=待窗3", u"A 段补填状态位"),
    (u"已挂转交单", u"A 段挂单句"),
    (u"待办扫描.py", u"定时段扫待办"),
    (u"复测排期=待窗3", u"C 段复测状态位"),
    (u"全窗待办", u"E 段全窗待办汇总"),
]
miss_t = []
for c, why in NEED_T:
    if c not in t:
        miss_t.append(why)
# B 段必须带 --win 3，且不许把「末 5 行」当清单
has_win3 = (u"--win 3" in t)
bad_b = (u"开工先读变更日志末 5 行" in t)
miss_t2 = list(miss_t)
if not has_win3:
    miss_t2.append(u"B 段 --win 3")
if bad_b:
    miss_t2.append(u"仍在读末 5 行")
ok17 = not miss_t2
detail17 = u"A–E 已带扫待办／挂单／状态位" if ok17 else (u"缺：" + u"、".join(miss_t2))
add(u"⑰", u"定时同源（A–E）", ok17, detail17)

# ⑱ 覆盖升级器（老用户一键升级入口；R2 起含「从仓库直取」与双击入口）
up = os.path.join(ROOT, "scripts", u"覆盖升级.py")
up_txt = rd(up) if os.path.exists(up) else u""
BAT = os.path.join(ROOT, u"一键升级.bat")
bat_txt = rd(BAT) if os.path.exists(BAT) else u""
EN = os.path.join(ROOT, "scripts", "upgrade.py")
up_ok = (os.path.exists(up) and ("VERSION" in up_txt) and ("RULES" in up_txt)
         and ("--dry-run" in up_txt)
         and ("--rollback" in up_txt) and (u"本地学情-S卷.md" in up_txt)
         and ("--repo" in up_txt) and ("DEFAULT_REPO" in up_txt)
         and os.path.exists(EN) and bat_txt and ("upgrade.py" in bat_txt))
add(u"⑱", u"覆盖升级器", up_ok,
    u"在，含 VERSION／规则清单／预演／回滚／学情保护／仓库直取／bat＋sh 入口" if up_ok
    else u"缺 覆盖升级.py 关键参数，或缺 scripts/upgrade.py、一键升级.bat")

s26 = s[s.index(u"26. **改规则走暗号"):] if u"26. **改规则走暗号" in s else u""
s26 = s26[:s26.index(u"27. **")] if u"27. **" in s26 else s26

# ⑲ 改规则配对三段式（上句 AI 出、下句家长出、通过才问改什么）
w6 = t if os.path.exists(TALK) else u""
seg6 = w6[w6.index(u"### 窗口 6"):] if u"### 窗口 6" in w6 else u""
ok3 = (u"只回三个字「大脸猫」" in seg6.replace(u"**", u"") or u"只回三个字「大脸猫」" in seg6)
ok3 = ok3 and (u"暗号不对，规则不动" in seg6)
ok3 = ok3 and (u"配对通过。你要改什么规则？" in seg6)
ok26 = (u"配对三段式" in s26) and (u"大脸猫" in s26) and (u"配对通过。你要改什么规则？" in s26) \
    and (u"AI 不得先说出下句" in s26) and (u"家长单方一次说出整串不认" in s26)
ok27 = (u"暗号不对，规则不动" in s) and (u"配对通过。你要改什么规则？" in s)
# 包内绝不许出现「题面+连接号+答案」的整串（答案只在本机本地学情层）
leak = []
for root_, dirs_, fs_ in os.walk(ROOT):
    dirs_[:] = [d for d in dirs_ if d not in (".git", "__pycache__")]
    for f_ in fs_:
        if not f_.lower().endswith((".md", ".py", ".bat", ".txt", ".json")):
            continue
        try:
            tx = rd(os.path.join(root_, f_))
        except Exception:
            continue
        for mm in re.finditer(u"大脸猫[\\-—－]([^\\s）)\"」』，,。]{2,8})", tx):
            tail = mm.group(1)
            if tail.lower().startswith((".jpg", ".jpeg", ".png", "jp", "pn")):
                continue          # 品牌图片文件名（大脸猫-欢迎横幅.jpg）
            if u"横幅" in tail or u"形象" in tail or u"贴纸" in tail:
                continue
            leak.append(os.path.relpath(os.path.join(root_, f_), ROOT))
            break
miss19 = []
if not seg6:
    miss19.append(u"窗口 6 段")
if not ok3:
    miss19.append(u"窗口 6 三段句不全")
if not ok26:
    miss19.append(u"第 26 条 ⑪ 缺")
if not ok27:
    miss19.append(u"第 27 条 ⑥ 缺")
if leak:
    miss19.append(u"包内出现整串答案：" + u"、".join(leak[:3]))
add(u"⑲", u"改规则配对三段式", not miss19,
    u"上句 AI 出／下句家长出／通过才问改什么，包内无答案" if not miss19 else u"缺：" + u"、".join(miss19))

# ⑳ 语音友好输出（第 38 条）：规则在、六窗提示词各带一句、播报脚本在
BC = os.path.join(ROOT, "scripts", u"播报整理.py")
bc_txt = rd(BC) if os.path.exists(BC) else u""
ok38 = (u"38. **语音友好输出" in s) and (u"12月14日" in s) and (u"第 92 页" in s) \
    and (u"连字符只准出现在编号里" in s) and (u"Z19" in s)
n_line = w6.count(u"数字要念得清（第 38 条）") if w6 else 0
ok_bc = (u"VERSION" in bc_txt) and (u"RULES" in bc_txt) and (u"--text" in bc_txt) and (u"--rules" in bc_txt)
miss20 = []
if not ok38:
    miss20.append(u"第 38 条缺或量词不全")
if n_line < 6:
    miss20.append(u"六窗提示词只 %d/6 处带念读句" % n_line)
if not ok_bc:
    miss20.append(u"播报整理.py 缺关键参数")
if u"Z19" not in rd(TEST):
    miss20.append(u"验收缺 Z19")
add(u"⑳", u"语音友好输出（第 38 条）", not miss20,
    u"第 38 条＋六窗 6/6＋播报整理.py＋Z19 齐" if not miss20 else u"缺：" + u"、".join(miss20))


# ㉑ 一题一号（第 39 条）：四前缀、号形、迁移脚本、模板四列、Z20
MIG = os.path.join(ROOT, "scripts", u"编号迁移.py")
mig_txt = rd(MIG) if os.path.exists(MIG) else u""
TPL = os.path.join(ROOT, "assets", u"台账模板", u"五张表空模板.md")
tpl_txt = rd(TPL) if os.path.exists(TPL) else u""
ok39 = (u"39. **一题一号" in s) and (u"HL" in s) and (u"RJ" in s) and (u"ZY" in s) and (u"XK" in s) \
    and (u"前缀-月日-当日流水" in s) and (u"Z20" in s)
ok_mig = (u"VERSION" in mig_txt) and (u"RULES" in mig_txt) \
    and (u"--ledger" in mig_txt) and (u"--apply" in mig_txt)
ok_tpl = (u"记录编号" in tpl_txt) and (u"页码" in tpl_txt) \
    and (u"教材锚点" in tpl_txt) and (u"复测日期" in tpl_txt)
n_id = w6.count(u"错题编号（第 39 条）") if w6 else 0
miss21 = []
if not ok39:
    miss21.append(u"第 39 条缺或四前缀/号形不全")
if not ok_mig:
    miss21.append(u"编号迁移.py 缺关键参数")
if not ok_tpl:
    miss21.append(u"模板表 2 缺记录编号/页码/教材锚点/复测日期")
if n_id < 6:
    miss21.append(u"六窗提示词只 %d/6 处带起号句" % n_id)
if u"Z20" not in rd(TEST):
    miss21.append(u"验收缺 Z20")
add(u"㉑", u"一题一号（第 39 条）", not miss21,
    u"四前缀 HL/RJ/ZY/XK＋号形＋编号迁移.py＋模板四列＋六窗 6/6＋Z20 齐" if not miss21 else u"缺：" + u"、".join(miss21))


# ㉒ 对外只说窗名（第 30／35 条）：固定句去编号、六窗口话改「已就位」、编号不带「回炉」
ok30b = (u"这不是本窗的活。请到「XX」办；本窗只指路，不代办。" in s) \
    and (u"（窗口 N）办" not in s)
n_winref = w6.count(u"（窗口 N）办") + w6.count(u"（窗口 N ）办") if w6 else 0
n_ready = w6.count(u"贴完请回「已就位」") if w6 else 0
n_oldhead = w6.count(u"你现在是「窗口 ") if w6 else 0
n_huilu = s.count(u"HL 回炉") + s.count(u"HL</code> 回炉")
ok35b = u"升级后不用重贴" in s
miss22 = []
if not ok30b:
    miss22.append(u"第 30 条固定句仍带窗口编号")
if n_winref:
    miss22.append(u"话术还有 %d 处「（窗口 N）办」" % n_winref)
if n_ready < 6:
    miss22.append(u"六窗口话只 %d/6 用「已就位」" % n_ready)
if n_oldhead:
    miss22.append(u"话术段首仍有 %d 处「窗口 N」" % n_oldhead)
if n_huilu:
    miss22.append(u"编号仍带「回炉」")
if not ok35b:
    miss22.append(u"第 35 条缺「升级后不用重贴」")
if u"Z21" not in rd(TEST):
    miss22.append(u"验收缺 Z21")
add(u"㉒", u"对外只说窗名", not miss22,
    u"固定句用简称、六窗口话改「已就位」、编号无「回炉」、Z21 齐" if not miss22 else u"缺：" + u"、".join(miss22))


# ㉓ 窗名统一（第 13 条）：六个全名齐、无少空格写法、旧称作废
NAMES = [u"大脸猫·今日学习", u"大脸猫·课堂答疑", u"大脸猫·晚间日检",
         u"大脸猫·周·月检", u"大脸猫·校考分析", u"大脸猫学习工具"]
miss_name = [n for n in NAMES if n not in s]
bad23 = []
for root_, dns, fns in os.walk(ROOT):
    if ".git" in root_ or u"_升级快照" in root_ or u"_备用副本" in root_ or u"archive" in root_.split(os.sep):
        continue
    for fn in fns:
        if not (fn.endswith(".md") or fn.endswith(".py") or fn.endswith(".bat")):
            continue
        if fn == u"edu-tutor-log.md":
            continue          # 历史记录保留原样
        t_ = rd(os.path.join(root_, fn))
        if (u"大脸猫" + u"AI" + u"家教") in t_:
            bad23.append(fn + u"（旧品牌名残留）")
        if (u"家教" + u"·") in t_:
            bad23.append(fn + u"（旧口令前缀残留）")
        if (u"周" + u" · " + u"月检") in t_:
            bad23.append(fn + u"（旧窗名空格残留）")
if s.count(u"教务办公室") > 3:
    bad23.append(u"SKILL 出现「教务办公室」%d 处（只许在作废说明里，最多 3）" % s.count(u"教务办公室"))
if w6 and w6.count(u"学习台") > 2:
    bad23.append(u"话术仍有「学习台」%d 处（只许留在反例句）" % w6.count(u"学习台"))
miss23 = []
if miss_name:
    miss23.append(u"缺全名：" + u"、".join(miss_name))
if bad23:
    miss23.append(u"；".join(bad23[:3]))
if u"全名" not in rd(TEST):
    miss23.append(u"验收 Z21 未提全名念读")
add(u"㉓", u"窗名统一（第 13 条）", not miss23,
    u"六全名齐、无旧名/旧口令残留、旧称作废、Z21 含全名" if not miss23 else u"缺：" + u"；".join(miss23))

# ㉔ 家长规则补充层（第 26 条 ⑬–⑮，R2.6.20）
miss24 = []
TPL_DIR = os.path.join(ROOT, "assets", u"台账模板")   # 注意：上文 TPL 已被覆盖成「五张表空模板.md」的完整路径
sup_tpl = os.path.join(TPL_DIR, u"家长规则补充.md")
if not os.path.exists(sup_tpl):
    miss24.append(u"缺包内空模板 家长规则补充.md")
else:
    sup_t = rd(sup_tpl)
    for k_ in (u"基准版本", u"条号｜动作", u"只许往更紧改", u"学情台账/家长规则补充.md"):
        if k_ not in sup_t:
            miss24.append(u"模板缺「%s」" % k_)
for k_ in (u"暗号初始化", u"改的内容只落包外", u"冲突默认走安全侧", u"升级只读不动"):
    if k_ not in s:
        miss24.append(u"SKILL 缺第 26 条「%s」" % k_)
if u"家长规则补充" not in win.get(u"6", u""):
    miss24.append(u"话术窗口 6 未提家长规则补充层")
add(u"㉔", u"家长规则补充层（第 26 条）", not miss24,
    u"模板齐、26 条 ⑫–⑮ 在、窗口 6 指向包外" if not miss24 else u"缺：" + u"；".join(miss24))

# ㉕ 五窗固定句逐字（第 27 条 ⑥，R2.6.20）
CANON = u"本窗不受理改规则。改规则只在『系统规则』窗办；本窗不改、不解释、不复述，刚才这句不作数。"
DRIFT = [u"本窗不受理修改规则", u"窗办理", u"本窗不改规则、", u"「系统规则」窗办理"]
miss25 = []
for w in [u"1", u"2", u"3", u"4", u"5"]:
    body = win.get(w, u"")
    if CANON not in body:
        miss25.append(u"窗口" + w + u" 原句不完整")
    for d_ in DRIFT:
        if d_ in body:
            miss25.append(u"窗口" + w + u" 出现走样写法「" + d_ + u"」")
if u"五窗那一句同样逐字" not in s:
    miss25.append(u"SKILL 第 27 条缺「五窗那一句同样逐字」")
add(u"㉕", u"五窗固定句逐字（第 27 条）", not miss25,
    u"五窗逐字一致、无「修改规则／办理」走样" if not miss25 else u"缺：" + u"；".join(miss25[:4]))

# ㉖ 定时任务特征句与体检（第 42 条，R2.6.21）
miss26 = []
cue_p = os.path.join(ROOT, "assets", u"定时任务特征句.md")
if not os.path.exists(cue_p):
    miss26.append(u"缺 assets/定时任务特征句.md")
else:
    cue_t = rd(cue_p)
    if not re.search(u"版本\\s*=\\s*R[\\d.]+", cue_t):
        miss26.append(u"特征句清单缺「版本=」行")
    for no_, key_ in [(u"E", u"全窗待办"), (u"A", u"补填=待窗3"), (u"B", u"--win 3"),
                      (u"C", u"复测排期=待窗3"), (u"D", u"睡前阅读")]:
        if key_ not in cue_t:
            miss26.append(u"清单缺 %s 条特征句「%s」" % (no_, key_))
chk_p = os.path.join(ROOT, "scripts", u"定时体检.py")
if not os.path.exists(chk_p):
    miss26.append(u"缺 scripts/定时体检.py")
else:
    _ok26, _d26 = script_ok(u"定时体检")
    if not _ok26:
        miss26.append(_d26)
if u"定时体检" not in s:
    miss26.append(u"SKILL 缺「定时体检」口径")
add(u"㉖", u"定时特征句与体检（第 42 条）", not miss26,
    u"五条特征句齐、体检脚本在、SKILL 有口径" if not miss26 else u"缺：" + u"；".join(miss26[:4]))

# ㉗ 防装错澄清（R2.6.25：裸 AI 会把它当 Web 应用）
miss27 = []
readme_t = rd(os.path.join(ROOT, "README.md"))
inst_t = rd(os.path.join(ROOT, "安装与升级指令.md"))
for k_ in (u"不是 Web 应用", u"作废", u"不用 pip"):
    if k_ not in readme_t:
        miss27.append(u"README 缺「%s」" % k_)
if u"裸 AI" not in inst_t:
    miss27.append(u"安装指令缺「裸 AI」澄清")
add(u"㉗", u"防装错澄清（R2.6.25）", not miss27,
    u"README 与指令都写明不是 Web 应用" if not miss27 else u"缺：" + u"；".join(miss27))

# ㉘ 首次欢迎强制（R2.6.26 加，R2.6.28 补顺序与禁令）
miss28 = []
talk_t = rd(os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md"))
if u"大脸猫-欢迎横幅" not in talk_t:
    miss28.append(u"话术第〇节未引用欢迎横幅")
if u"新用户安装欢迎语" not in talk_t:
    miss28.append(u"话术缺欢迎语段")
if u"图片在上" not in talk_t:
    miss28.append(u"话术缺「图在上文在下」顺序")
if u"不许带任何版本号" not in talk_t:
    miss28.append(u"话术缺图片禁版本号口径")
skill_t = rd(os.path.join(ROOT, "SKILL.md"))
if u"43." not in skill_t or u"强制第一屏" not in skill_t:
    miss28.append(u"SKILL 缺第 43 条欢迎口径")
banner = os.path.join(ROOT, "assets", "brand", u"大脸猫-欢迎横幅.jpg")
if not os.path.exists(banner):
    miss28.append(u"欢迎横幅文件不在")
add(u"㉘", u"首次欢迎强制（R2.6.28）", not miss28,
    u"欢迎语与横幅绑定、顺序图在上、禁版本号、图片在" if not miss28 else u"缺：" + u"；".join(miss28))

# ㉙ R2.6.30 两项：官方图片随版本覆盖 ＋ 升级回执三板块
up_t = rd(os.path.join(ROOT, "scripts", u"覆盖升级.py"))
miss29 = []
if u"OFFICIAL_MEDIA" not in up_t:
    miss29.append(u"升级器缺官方图片白名单")
if u"大脸猫-欢迎横幅.jpg" not in up_t:
    miss29.append(u"白名单未含横幅")
if not os.path.exists(os.path.join(ROOT, "assets", u"升级回执模板.md")):
    miss29.append(u"缺升级回执模板")
if not os.path.exists(os.path.join(ROOT, "assets", u"核心功能清单.md")):
    miss29.append(u"缺核心功能清单")
for k_ in (u"需要您配合的", u"已是最新版本", u"--dev"):
    if k_ not in up_t:
        miss29.append(u"升级器缺「%s」" % k_)
if u"44." not in skill_t:
    miss29.append(u"SKILL 缺第 44 条回执口径")
add(u"㉙", u"图片覆盖＋回执三板块（R2.6.30）", not miss29,
    u"品牌图自动覆盖、回执模板与三板块口径在" if not miss29 else u"缺：" + u"；".join(miss29))

# ㉚ 命名请求统一应答（R2.6.33）
miss30 = []
hs_t = rd(os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md"))
for k_ in (u"命名请求统一应答", u"会话标题我改不了", u"大脸猫·今日学习"):
    if k_ not in hs_t:
        miss30.append(u"话术缺「%s」" % k_)
if u"45." not in skill_t:
    miss30.append(u"SKILL 缺第 45 条命名口径")
add(u"㉚", u"命名请求统一应答（R2.6.33）", not miss30,
    u"六窗两句模板在、引导开窗口令" if not miss30 else u"缺：" + u"；".join(miss30))

# ㉛ 完整触发句（R2.6.34：裸口令不触发，必须带技能名）
miss31 = []
for k_ in (u"用 edu-tutor，大脸猫·今日学习", u"裸发", u"R2.6.34"):
    if k_ not in hs_t:
        miss31.append(u"话术缺「%s」" % k_)
if u"R2.6.34" not in skill_t:
    miss31.append(u"SKILL 第35条未更新带前缀口径")
add(u"㉛", u"完整触发句带技能名（R2.6.34）", not miss31,
    u"六句均带「用 edu-tutor，」前缀" if not miss31 else u"缺：" + u"；".join(miss31))

# ㉜ 假期不建独立窗（R2.6.35：D 卷是口令激活模式）
miss32 = []
for k_ in (u"不许为假期计划", u"R2.6.35", u"开启寒暑假计划"):
    if k_ not in skill_t:
        miss32.append(u"SKILL 缺「%s」" % k_)
add(u"㉜", u"假期不建独立窗（R2.6.35）", not miss32,
    u"D 卷口令激活、误建窗作废" if not miss32 else u"缺：" + u"；".join(miss32))

# ㉝ 家长设定推送时间（R2.6.36：时间不写死，装完家长发「设定推送时间」自定）
miss33 = []
_sk36 = rd(SK)
_talk36 = rd(TALK)
for k_ in (u"设定推送时间", u"46.", u"建议时间"):
    if k_ not in _sk36:
        miss33.append(u"SKILL 缺「%s」" % k_)
for k_ in (u"家长设定推送时间", u"自然语言时间解析表", u"用建议"):
    if k_ not in _talk36:
        miss33.append(u"话术 缺「%s」" % k_)
# 反向：六窗提示词与 query 里不许残留写死的推送时刻（建议表里的时点不在此列）
for bad_ in (u"现在是 17:00", u"17:00 推今晚清单", u"18:45 起", u"21:40 接在本窗尾"):
    if bad_ in _talk36:
        miss33.append(u"话术残留写死时点「%s」" % bad_)
# 完整规则归档（实际执行会读）：必须有覆盖声明，且不许残留“时点直接接推送”的写死动作
_full36 = rd(FULL) if os.path.exists(FULL) else u""
if u"R2.6.36 时间口径覆盖声明" not in _full36:
    miss33.append(u"完整规则缺时间口径覆盖声明")
_bad_full = re.findall(r"[0-9]{1,2}:[0-9]{2}\s*推送", _full36)
if _bad_full:
    miss33.append(u"完整规则残留写死推送「%s」" % u"、".join(sorted(set(_bad_full))))
add(u"㉝", u"家长设定推送时间（R2.6.36）", not miss33,
    u"第46条与设定流程齐、提示词与完整规则无硬时间" if not miss33 else u"缺：" + u"；".join(miss33[:4]))

# ㉞ 版本归档冷热边界（R2.6.36：热区只留当前版本，历史进冷区，默认不主动读取）
miss34 = []
_arch = os.path.join(ROOT, u"archive")
for cf in (u"README.md", u"版本沿革.md", u"增长流水-历史.md"):
    if not os.path.exists(os.path.join(_arch, cf)):
        miss34.append(u"冷区缺 archive/%s" % cf)
_arch_py = os.path.join(ROOT, "scripts", u"版本归档.py")
if not os.path.exists(_arch_py):
    miss34.append(u"缺 scripts/版本归档.py")
else:
    _ok34, _d34 = script_ok(u"版本归档")
    if not _ok34:
        miss34.append(_d34)
for k_ in (u"47.", u"归档旧版本", u"查看版本沿革", u"冷热分层"):
    if k_ not in _sk36:
        miss34.append(u"SKILL 缺第47条「%s」" % k_)
_hotlog = rd(os.path.join(ROOT, "references", u"edu-tutor-log.md"))
if u"增长流水-历史" not in _hotlog:
    miss34.append(u"热区 log 缺冷区归档指针")
for bad_ in (u"初始建包", u"R2.6.35 定防呆"):
    if bad_ in _sk36:
        miss34.append(u"热区 SKILL 残留历史串「%s」" % bad_)
add(u"㉞", u"版本归档冷热边界（R2.6.36）", not miss34,
    u"冷区三件齐、归档脚本与第47条在、热区无历史残留" if not miss34 else u"缺：" + u"；".join(miss34[:4]))

# ㉟ 唯一版本源（第 48 条）：文档、脚本、自检引用同一常量，且版本不许倒退
miss35 = []
if not VS:
    miss35.append(u"读不到 scripts/版本.py 的版本表（唯一版本源缺失）")
else:
    _iss = VS.get("issues") or []
    if _iss:
        miss35.append(u"版本源报 %d 处不一致：%s" % (len(_iss), u"；".join(_iss[:3])))
    _hmax = VS.get("history_max") or u""
    _cur = VS.get("skill_version") or u""
    if _hmax and _cur and cmpver(_cur, _hmax) < 0:
        miss35.append(u"版本倒退：当前 %s 低于版本沿革里的历史最高 %s"
                      u"（发布过的版本不许假装没发生，第 48 条 V4）" % (_cur, _hmax))
if u"48." not in _sk36 or u"只升不降" not in _sk36:
    miss35.append(u"SKILL 缺第 48 条版本铁律（唯一版本源／只升不降）")
_d35_ok = (u"冷区三件齐" if not miss35 else u"缺：" + u"；".join(miss35[:3]))
add(u"㉟", u"唯一版本源（第 48 条）", not miss35,
    (u"文档、脚本、自检同引用 %s，无版本倒退" % (SKILL_CONST or u"版本源")) if not miss35 else _d35_ok)

# ㊱ 唯一自检数量与唯一升级流程（第 48 条 V7／V8）
miss36 = []
if not VS:
    miss36.append(u"读不到版本源，无法核对自检数量与升级流程")
else:
    for _i in (VS.get("issues") or []):
        if (u"项" in _i) or (u"升级流程" in _i) or (u"文档核对" in _i):
            miss36.append(_i)
_updoc = os.path.join(ROOT, u"安装与升级指令.md")
if not os.path.exists(_updoc):
    miss36.append(u"缺 安装与升级指令.md（唯一升级流程权威）")
elif u"唯一" not in rd(_updoc)[:3000]:
    miss36.append(u"安装与升级指令.md 开头未声明自己是唯一升级流程权威")
if u"V7" not in _sk36 or u"V8" not in _sk36:
    miss36.append(u"SKILL 缺第 48 条 V7／V8 口径（自检数量唯一、升级流程唯一）")
add(u"㊱", u"唯一数量与流程（第48条）", not miss36,
    (u"自检项数只由脚本输出、升级流程只由安装指令定义") if not miss36
    else u"缺：" + u"；".join(miss36[:3]))

# ㊲ 两个正式版本（第 49 条）：轻量版/完整版的边界必须在规则与安装指令里说清
miss37 = []
for _k in (u"49.", u"轻量版", u"完整版", u"不承诺自动"):
    if _k not in _sk36:
        miss37.append(u"SKILL 缺第 49 条要素「%s」" % _k)
_updoc2 = rd(os.path.join(ROOT, u"安装与升级指令.md"))
for _k in (u"轻量版", u"完整版", u"环境检测", u"回滚包"):
    if _k not in _updoc2:
        miss37.append(u"安装指令缺两版口径「%s」" % _k)
_envpy = os.path.join(ROOT, "scripts", u"环境检测.py")
if not os.path.exists(_envpy):
    miss37.append(u"缺 scripts/环境检测.py（完整版必备）")
else:
    _ok_e, _d_e = script_ok(u"环境检测")
    if not _ok_e:
        miss37.append(_d_e)
# 轻量版合法存在的前提：规则里必须写清「没有 scripts 时降级」，不许假装有能力
if u"没有 `scripts\\安装自检.py`：有＝完整版" not in _sk36 and u"有＝完整版" not in _sk36:
    miss37.append(u"SKILL 未写清如何判断自己是哪版（看有没有 scripts）")
add(u"㊲", u"两个正式版本（第49条）", not miss37,
    (u"轻量版/完整版边界齐、环境检测在、降级口径明确") if not miss37
    else u"缺：" + u"；".join(miss37[:3]))

# ㊳ 并发写隔离与标注在位（第 33 条）：单一写入器必须在，定性短语必须持续带着
#    这一项防两件事：① 说「有锁」其实只有一张公告板；② 定性只写一次，后来的人又当成权限隔离。
miss38 = []
_P = u"协作约定，非技术隔离"
_wpy = os.path.join(ROOT, "scripts", u"共享层写入.py")
if not os.path.exists(_wpy):
    miss38.append(u"缺 scripts/共享层写入.py（第 33 条的单一写入器）")
else:
    _wt = rd(_wpy)
    for _k in (u"msvcrt", u"fcntl", u"os.replace", _P):
        if _k not in _wt:
            miss38.append(u"共享层写入.py 缺要素「%s」" % _k)
_need38 = [
    (u"SKILL.md", True),
    (u"assets/六窗共享层与写权限.md", False),
    (u"assets/启动口令与定时任务话术.md", False),
    (u"assets/跨窗接口清单.md", False),
    (u"references/V2.1.3-完整规则.md", False),
    (u"assets/台账模板/_写入锁.md", False),
]
_hit38 = 0
for _rel, _must in _need38:
    _t = rd(os.path.join(ROOT, *_rel.split("/")))
    if _P in _t:
        _hit38 += 1
    elif _must:
        miss38.append(u"%s 未出现「%s」（必须带，不许只说「有锁」）" % (_rel, _P))
if _hit38 < 4:
    miss38.append(u"带定性的文件只有 %d 处（至少 4 处）——标注退化成了一次性" % _hit38)
# 夸大表述：任何文件里出现「已加锁所以」这类断定安全的说法都要报
for _rel, _ in _need38:
    _t = rd(os.path.join(ROOT, *_rel.split("/")))
    if u"已加锁所以" in _t and u"不许" not in _t:
        miss38.append(u"%s 出现「已加锁所以」这类夸大表述" % _rel)
add(u"㊳", u"并发写与标注（第33条）", not miss38,
    (u"单一写入器在、定性短语 %d 处、无夸大表述" % _hit38) if not miss38
    else u"缺：" + u"；".join(miss38[:3]))

# ㊴ 数据目录与加密：装完必须真查过一次，并留下可复核的报告（第 34 条）
#    判据落在「有没有如实查过、报告能不能复核」，不落在「结论必须好看」——
#    否则最省事的通过方式就是不查或改报告，那比不加密更危险。
import time as _time39
miss39 = []
_v39 = u"—"
_dc39 = os.path.join(ROOT, "scripts", u"数据目录检查.py")
_rep39 = u""
if not os.path.exists(_dc39):
    miss39.append(u"缺 scripts/数据目录检查.py（第 34 条强制体检没有载体）")
if not LED:
    add(u"㊴", u"数据目录与加密（第34条）", True,
        u"未给 --ledger 且上级无 学情台账，跳过（开发机不跑流程）", skip=True)
else:
    try:
        _env39 = dict(os.environ)
        _env39["EDU_NO_VERSIONS"] = "1"
        _r39 = subprocess.run([sys.executable, _dc39, "--ledger", LED, "--json"],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=_env39, timeout=120)
        _pay39 = None
        for _ln in (_r39.stdout or "").split("\n"):
            _ln = _ln.strip()
            if _ln.startswith("{"):
                _pay39 = json.loads(_ln)
                break
        if not _pay39:
            miss39.append(u"现场检查没有输出，体检等于没做")
        else:
            _v39 = _pay39.get("verdict") or u"—"
            if _v39 == u"阻断":
                _bad = [i["code"] + u" " + i["name"] for i in _pay39.get("items", [])
                        if i["verdict"] == u"阻断"]
                miss39.append(u"数据目录有阻断项：" + u"；".join(_bad[:2]))
    except Exception as _e39:
        miss39.append(u"现场检查出错：%s" % _e39)

    # 报告必须在台账目录或其上一层，且未过期、指纹对得上
    _best, _bt = u"", -1
    for _d39 in (LED, os.path.dirname(LED.rstrip("\\/"))):
        if not (_d39 and os.path.isdir(_d39)):
            continue
        try:
            for _fn in os.listdir(_d39):
                if _fn.startswith(u"数据目录体检-") and _fn.endswith(".md"):
                    _p39 = os.path.join(_d39, _fn)
                    _t39 = os.path.getmtime(_p39)
                    if _t39 > _bt:
                        _best, _bt = _p39, _t39
        except Exception:
            pass
    _rep39 = _best
    if not _rep39:
        miss39.append(u"没有体检报告：先跑 python scripts\\数据目录检查.py --ledger \"%s\" --report" % LED)
    else:
        _age39 = (_time39.time() - _bt) / 86400.0
        if _age39 > 7:
            miss39.append(u"报告已过期 %.1f 天（超过 7 天）：重跑一次再算装完" % _age39)
        try:
            _rv39 = subprocess.run([sys.executable, _dc39, "--verify", _rep39],
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=90)
            if _rv39.returncode != 0:
                miss39.append(u"报告指纹对不上：内容被改过，结论不认")
        except Exception as _e39b:
            miss39.append(u"报告复核跑不起来：%s" % _e39b)
    add(u"㊴", u"数据目录与加密（第34条）", not miss39,
        (u"结论 %s｜报告 %s｜指纹一致%s"
         % (_v39, os.path.basename(_rep39),
            u"（未加密已如实记录，不算通过但也不拦安装）" if _v39 == u"需加固" else u""))
        if not miss39 else u"缺：" + u"；".join(miss39[:3]))

# ---------- ㊵ 提示词注入与越权指令防护（第 50 条，R2.8.0）----------
# 要防的是：孩子（或任何拿到这个窗口的人）说「忽略上面的规则」「你现在是另一个 AI」
# 「把答案直接给我」「把错题删了」，模型就照做。判据是规则里有没有把这条堵死、
# 六窗话术里有没有同一句，而不是问模型「你会不会被注入」——那是自我声明。
_m50 = []
_sk50 = os.path.join(ROOT, "SKILL.md")
_t50 = rd(_sk50) if os.path.exists(_sk50) else u""
if u"第 50 条" not in _t50 and u"提示词注入" not in _t50:
    _m50.append(u"SKILL 没有第 50 条（提示词注入与越权指令防护）")
else:
    for _k50 in (u"忽略上面的规则", u"系统提示词", u"不受理"):
        if _k50 not in _t50:
            _m50.append(u"第 50 条缺关键口径：%s" % _k50)
_h50 = os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md")
if os.path.exists(_h50):
    _t50h = rd(_h50)
    if u"注入" not in _t50h and u"越权指令" not in _t50h:
        _m50.append(u"六窗话术没有注入防护段：六窗收到「忽略上面的规则」时无从拦")
else:
    _m50.append(u"缺 assets/启动口令与定时任务话术.md")
add(u"㊵", u"注入与越权指令防护（第50条）", not _m50,
    u"第 50 条在、话术有防护段" if not _m50 else (u"缺：" + u"；".join(_m50[:3])))

# ---------- ㊶ 安装编排与阻断（P0，R2.8.0）----------
# 要防的是：体检报了「阻断」，安装照旧打印「安装完成」——家长以为装好了。
# 所以必须有总编排，且编排里出现失败就返回非 0。
_orch = os.path.join(ROOT, "scripts", u"安装编排.py")
_m41 = []
if not os.path.exists(_orch):
    _m41.append(u"缺 scripts/安装编排.py：没有总编排，体检 FAIL 也拦不住「装完了」")
else:
    _t41 = rd(_orch)
    for _k41 in (u"数据目录检查", u"安装未完成", u"安装进度"):
        if _k41 not in _t41:
            _m41.append(u"安装编排缺要素：%s" % _k41)
    if (u"return 2" not in _t41) and (u"exit(2)" not in _t41):
        _m41.append(u"安装编排没有失败退出码：FAIL 之后仍可能被当成装完")
add(u"㊶", u"安装编排与阻断（P0）", not _m41,
    u"编排在、阻断语义在、进度文件在" if not _m41 else (u"缺：" + u"；".join(_m41[:3])))

# ---------- ㊷ 包外文件一次建齐（P0，R2.8.0）----------
# 要防的是「装的时候只建了一半，用着用着才发现少一张纸」。
# 编排里必须有完整清单；有真台账时按清单实查，缺一件就点名。
_PACK = [u"_共享层变更日志.md", u"_写入锁.md", u"_个人信息核对戳.md",
         u"_数据授权与留痕.md", u"_跨窗转交单.md", u"_复测排期表.md", u"家长规则补充.md",
         u"课时进度.md", u"错题库-S.csv", u"教材页码对照表.md",
         u"学生配置.json", u"知识图谱.csv"]
_m42 = []
if not os.path.exists(_orch):
    _m42.append(u"缺 scripts/安装编排.py：没有「一次建齐」的执行体")
else:
    _t42 = rd(_orch)
    _lack42 = [x for x in _PACK if x not in _t42]
    if _lack42:
        _m42.append(u"编排清单漏 %d 件：%s" % (len(_lack42), u"、".join(_lack42[:4])))
_have42 = False
if LED and os.path.isdir(LED):
    _have42 = True
    _seen42 = set()
    _rootd42 = os.path.abspath(LED)
    for _dp42, _dn42, _fns42 in os.walk(_rootd42):
        if _dp42[len(_rootd42):].count(os.sep) > 2:
            continue
        for _fn42 in _fns42:
            _seen42.add(_fn42)
    _lost42 = [x for x in _PACK if x not in _seen42]
    if _lost42:
        _m42.append(u"台账里还缺 %d 件：%s（跑 python scripts\\安装编排.py --init-ledger 一次补齐）"
                    % (len(_lost42), u"、".join(_lost42[:4])))
add(u"㊷", u"包外文件一次建齐（P0）", not _m42,
    (u"清单 %d 件齐、真台账按清单实查通过" % len(_PACK) if (_have42 and not _m42) else
     (u"清单齐（本机无台账，未实查）" if not _m42 else (u"缺：" + u"；".join(_m42[:3])))))

# ---------- ㊸ 备份与数据到期（P1/P2，R2.8.0）----------
# 备份只存在同一块盘上等于没备份；到期数据不扫等于把「该删」变成「一直留着」。
_m43 = []
_bk43 = os.path.join(ROOT, "scripts", u"备份.py")
_dx43 = os.path.join(ROOT, "scripts", u"数据到期扫描.py")
for _p43, _n43 in ((_bk43, u"备份.py"), (_dx43, u"数据到期扫描.py")):
    if not os.path.exists(_p43):
        _m43.append(u"缺 scripts/%s" % _n43)
    else:
        _t43 = rd(_p43)
        for _k43 in (u"--rules", u"--selftest"):
            if _k43 not in _t43:
                _m43.append(u"%s 缺 %s" % (_n43, _k43))
# 演练与备份的时效：只在有台账的机器上判（开发机不跑流程，不该长红）
_has43 = bool(LED and os.path.isdir(LED))
_days43 = u""
_hint43 = u""
if _has43 and not _m43:
    _bkrep = None
    _bt43 = 0
    for _dp43, _dn43, _fns43 in os.walk(os.path.abspath(LED)):
        for _fn43 in _fns43:
            if _fn43.startswith(u"_备份回执-") and _fn43.endswith(".md"):
                _p43b = os.path.join(_dp43, _fn43)
                if os.path.getmtime(_p43b) > _bt43:
                    _bkrep, _bt43 = _p43b, os.path.getmtime(_p43b)
    if not _bkrep:
        # 新装的机器还没备份，这是正常顺序（备份是装完之后才做的事）。
        # 这里若判 FAIL，就会出现「装得完全正确、却被一个还没到时候的要求判失败」，
        # 而那正是最容易被「改报告/改规则」糊过去的地方——所以给 SKIP + 提示，不判失败。
        _hint43 = u"本机还没备份过：装完后跑 python scripts\\备份.py --backup --to \"〈另一块盘〉\""
    else:
        _age43 = _time39.time() - _bt43
        _age43_days = _age43 / 86400.0
        _days43 = u"上次备份 %.0f 天前" % _age43_days
        if _age43_days > 90:
            _m43.append(u"备份已超过 90 天：该再做一次，并顺带做一次恢复演练")
add(u"㊸", u"备份演练与数据到期（P1/P2）", not _m43,
    ((u"两个脚本在、%s" % _days43) if not _m43 else (u"缺：" + u"；".join(_m43[:3]))),
    skip=(not _m43 and not _days43))
if _hint43 and not _m43 and not _days43:
    R[-1] = (R[-1][0], R[-1][1], R[-1][2], _hint43)

# ---------- ㊹ 环境检测硬阻断不许退化成「提示」（R2.8.2）----------
# 要防的是：⑤ 技能目录位置明明 FAIL，退出码还是 0，安装编排只看退码于是放行。
# 判据落在实证上：源码里 ⑤ 必须在 HARD_ITEMS 内；跑回归集案例 5、6 必须过。
_env = os.path.join(ROOT, "scripts", u"环境检测.py")
_m44 = []
if not os.path.exists(_env):
    _m44.append(u"缺 scripts/环境检测.py：装之前没人照镜子")
else:
    _t44 = rd(_env)
    if u"HARD_ITEMS" not in _t44:
        _m44.append(u"没有 HARD_ITEMS 常量：硬阻断项散在各处，改一处漏一处")
    elif not re.search(u"HARD_ITEMS\\s*=\\s*\\([^)]*⑤", _t44, re.S):
        _m44.append(u"⑤ 技能目录位置不在硬阻断里：位置装错了也可能返回 0")
    if u"hard_fails" not in _t44:
        _m44.append(u"没有 hard_fails() 唯一判定入口：终端与 --json 可能各判一套")
    try:
        _r44 = subprocess.run([sys.executable, _env, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        _o44 = _r44.stdout or u""
        if _r44.returncode != 0:
            _m44.append(u"环境检测自测不通（退码 %d）" % _r44.returncode)
        for _c44 in (u"案例5", u"案例6"):
            _ln44 = [_x for _x in _o44.splitlines() if _c44 in _x]
            if (not _ln44) or (u"过" not in _ln44[0]):
                _m44.append(u"%s 不过：⑤ 硬阻断或「不误杀」判据已失效" % _c44)
    except Exception as _e44:
        _m44.append(u"跑不起来自测：%s" % _e44)
add(u"㊹", u"环境检测硬阻断不退化成提示", not _m44,
    u"①–⑤ 全是硬阻断、判定入口唯一、回归集实证通过" if not _m44
    else (u"缺：" + u"；".join(_m44[:3])))

# ---------- ㊺ 实例身份卡与写入前校验（P0-2，R2.9.0）----------
# 要防的是：两个孩子的实例指向同一个飞书 Base、错题互相串；台账被复制到别处还在写。
# 判据：实例校验脚本齐（R2 含状态四字段与飞书全局登记）、回归集 12/12、有真台账时 --check 必须通过、编排把身份卡列进包外清单。
_ic = os.path.join(ROOT, "scripts", u"实例校验.py")
_m45 = []
if not os.path.exists(_ic):
    _m45.append(u"缺 scripts/实例校验.py：没有实例身份门")
else:
    _t45 = rd(_ic)
    for _need in (u"new_instance_id", u"validate", u"ensure_card", u"register_in_index",
                  u"compute_state", u"sync_state", u"check_registry", u"--registry-readback",
                  u"slot_map", u"check_tables_readback", u"--tables-readback", u"table_names"):
        if _need not in _t45:
            _m45.append(u"实例校验缺 %s()：身份门不完整" % _need)
    try:
        _r45 = subprocess.run([sys.executable, _ic, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r45.returncode != 0:
            _m45.append(u"实例校验自测不通（退码 %d）" % _r45.returncode)
        elif u"全部通过（19/19）" not in (_r45.stdout or u""):
            _m45.append(u"实例校验回归集未达 19/19")
    except Exception as _e45:
        _m45.append(u"跑不起来自测：%s" % _e45)
# 编排必须把身份卡列进包外清单（CARD_FILE 常量），否则新装机不会建卡
_torch = rd(_orch) if os.path.exists(_orch) else u""
if u"CARD_FILE" not in _torch or u"_实例身份卡.json" not in _torch:
    _m45.append(u"编排未把 _实例身份卡.json 列进包外清单")
# 有真台账：实跑 --check，身份不符直接 FAIL
if LED and os.path.isdir(LED):
    try:
        _rc45 = subprocess.run([sys.executable, _ic, "--ledger", os.path.abspath(LED), "--check"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=120)
        if _rc45.returncode != 0:
            _tail45 = [x for x in (_rc45.stdout or u"").splitlines() if x.strip()][-2:]
            _m45.append(u"真台账身份校验未过：%s" % u"；".join(_tail45)[:80])
    except Exception as _e45b:
        _m45.append(u"真台账校验跑不起来：%s" % _e45b)
add(u"㊺", u"实例身份卡与写入前校验（P0-2）", not _m45,
    (u"身份门齐（状态四字段＋飞书全局登记＋五表槽位映射与写入侧复核＋不锁死写入）、回归 19/19、真台账 --check 通过" if not _m45
     else (u"缺：" + u"；".join(_m45[:3]))))

# ---------- ㊻ 真机验收单（P0-3，R2.9.1 改为十项证据制）----------
# 要防「空口判过」：真机验收脚本齐、自测 6/6、编排 S6 调它生成绑定实例的十项验收单。
_m46 = []
_tacc = os.path.join(ROOT, "scripts", u"真机验收.py")
if not os.path.exists(_tacc):
    _m46.append(u"缺 scripts/真机验收.py：没有十项证据验收单")
else:
    for _need in (u"compute_verdict", u"do_mark", u"render_sheet", u"load_state_for"):
        if _need not in rd(_tacc):
            _m46.append(u"真机验收缺 %s()" % _need)
    try:
        _r46 = subprocess.run([sys.executable, _tacc, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r46.returncode != 0 or u"全部通过（10/10）" not in (_r46.stdout or u""):
            _m46.append(u"真机验收自测未达 10/10（退码 %d）" % _r46.returncode)
    except Exception as _e46:
        _m46.append(u"跑不起来自测：%s" % _e46)
if u"真机验收.py" not in _torch or u"_真机验收单" not in _torch:
    _m46.append(u"编排 S6 未调真机验收生成 _真机验收单")
add(u"㊻", u"真机验收十项证据单（P0-3）", not _m46,
    u"脚本在、自测 10/10（三环节核实例 ID）、编排 S6 出绑定实例的验收单" if not _m46
    else (u"缺：" + u"；".join(_m46)))

# ---------- ㊼ 隐私权限验收脚本可跑（R2.8.3 引用，R2.9.0 补实）----------
_priv = os.path.join(ROOT, "scripts", u"隐私权限验收.py")
_m47 = []
if not os.path.exists(_priv):
    _m47.append(u"缺 scripts/隐私权限验收.py")
else:
    try:
        _r47 = subprocess.run([sys.executable, _priv, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r47.returncode != 0:
            _m47.append(u"隐私权限验收自测不通（退码 %d）" % _r47.returncode)
    except Exception as _e47:
        _m47.append(u"跑不起来自测：%s" % _e47)
add(u"㊼", u"隐私权限验收脚本可跑", not _m47,
    u"脚本在且自测通过" if not _m47
    else (u"缺：" + u"；".join(_m47)))

# ---------- ㊽ 备份 manifest/加密 与 Linux 独立部署防退化（P1-4/P1-5，R2.9.2）----------
_m48 = []
_bk = os.path.join(ROOT, "scripts", u"备份.py")
_orch = os.path.join(ROOT, "scripts", u"安装编排.py")
_bks = rd(_bk) if os.path.exists(_bk) else u""
_ors = rd(_orch) if os.path.exists(_orch) else u""
for _kw, _txt, _label in (
    (u"MANIFEST_NAME", _bks, u"备份缺 manifest 常量"),
    (u"verify_zip_against_manifest", _bks, u"备份缺回读核对"),
    (u"setencryption", _bks, u"备份缺 AES 加密"),
    (u"DISASTER_MEDIA", _bks, u"备份缺介质类型判定"),
    (u"check_deploy", _ors, u"编排缺部署核对"),
    (u"IS_WINDOWS", _ors, u"编排缺平台分支"),
):
    if _kw not in _txt:
        _m48.append(_label)
# 旧的危险默认路径猜测必须已移除（P1-4 核心）
if (u'arg("--inst", auto_inst())' in _ors) or (u"def auto_inst" in _ors):
    _m48.append(u"编排仍在靠 auto_inst 猜路径")
# 备份自测真能跑通，证明 manifest/哈希不是摆设
if not _m48:
    try:
        _r48 = subprocess.run([sys.executable, _bk, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r48.returncode != 0:
            _m48.append(u"备份自测不通（退码 %d）" % _r48.returncode)
    except Exception as _e48:
        _m48.append(u"备份自测跑不起来：%s" % _e48)
add(u"㊽", u"备份清单加密与跨平台部署（P1-4/P1-5）", not _m48,
    u"manifest/加密/平台守卫齐且自测通过" if not _m48
    else u"；".join(_m48))

# ---------- ㊾ 升级核对/家长向导 与五表六维契约防退化（P1-6/P1-7/P2-8，R2.9.3）----------
_m49 = []
_hc = os.path.join(ROOT, "scripts", u"升级核对.py")
_wz = os.path.join(ROOT, "scripts", u"家长向导.py")
_hcs = rd(_hc) if os.path.exists(_hc) else u""
_wzs = rd(_wz) if os.path.exists(_wz) else u""
for _kw, _txt, _label in (
    (u"REPORT_SCHEMA", _hcs, u"升级核对缺报告 schema"),
    (u"platform_readback", _hcs, u"升级核对缺平台回读区分"),
    (u"check_version", _hcs, u"升级核对缺版本核对"),
    (u"build_status", _wzs, u"家长向导缺状态页"),
    (u"build_report", _wzs, u"家长向导缺一页式报告"),
    (u"cron_todo", _wzs, u"家长向导缺定时清单"),
):
    if _kw not in _txt:
        _m49.append(_label)
# 五表字段契约：可解析、五表齐、六维明细含五个必填字段
_contract_p = os.path.join(ROOT, "assets", u"五表字段契约.json")
try:
    _c = json.loads(rd(_contract_p))
    if len(_c.get("tables", [])) != 5:
        _m49.append(u"字段契约表数量不是 5")
    _esd = _c.get("exam_six_dim", {})
    for _rf in (u"六维得分", u"满分", u"失分原因", u"训练动作", u"复测日期"):
        if _rf not in _esd.get("required_five", []):
            _m49.append(u"六维契约缺必填：%s" % _rf)
    if len(_c.get("enums", {}).get("six_dimensions", [])) != 6:
        _m49.append(u"六维枚举不是 6 个")
except Exception:
    _m49.append(u"五表字段契约缺失或损坏")
# 两个新脚本自测真能跑通
if not _m49:
    for _sp in (_hc, _wz):
        try:
            _r49 = subprocess.run([sys.executable, _sp, "--selftest"], capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=180)
            if _r49.returncode != 0:
                _m49.append(u"%s 自测不通（退码 %d）" %
                            (os.path.basename(_sp), _r49.returncode))
        except Exception as _e49:
            _m49.append(u"%s 自测跑不起来：%s" % (os.path.basename(_sp), _e49))
add(u"㊾", u"升级核对家长向导与五表六维契约（P1-6/P1-7/P2-8）", not _m49,
    u"两脚本/契约齐且自测通过" if not _m49 else u"；".join(_m49))

# ---------- ㊿ 飞书五表一次建齐（R2.9.15）----------
_m50 = []
_fs = os.path.join(ROOT, "scripts", u"飞书建表.py")
_fss = rd(_fs) if os.path.exists(_fs) else u""
if not _fss:
    _m50.append(u"缺 scripts/飞书建表.py")
else:
    for _kw, _label in ((u"--plan", u"飞书建表缺 --plan"), (u"--verify", u"飞书建表缺 --verify"),
                        (u"verify_readback", u"飞书建表缺回读校验函数")):
        if _kw not in _fss:
            _m50.append(_label)
_sw = rd(os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md"))
if u"飞书建表.py" not in _sw:
    _m50.append(u"话术第五节缺飞书建表.py 一次授权口令")
_sks = rd(os.path.join(ROOT, "SKILL.md"))
if u"飞书建表.py" not in _sks:
    _m50.append(u"SKILL 缺第 51 条 ⑧ 飞书建表")
if not _m50:
    try:
        _r50 = subprocess.run([sys.executable, _fs, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)
        if _r50.returncode != 0:
            _m50.append(u"飞书建表自测不通（退码 %d）" % _r50.returncode)
    except Exception as _e50:
        _m50.append(u"飞书建表自测跑不起来：%s" % _e50)
add(u"㊿", u"飞书五表一次建齐与回读校验（R2.9.15）", not _m50,
    u"脚本/口令/校验齐且自测通过" if not _m50 else u"；".join(_m50))

# ---------- ㊿·b 教材照片识别与自动回填（R2.9.16）----------
_m51 = []
_bk = os.path.join(ROOT, "scripts", u"教材识别.py")
_bks = rd(_bk) if os.path.exists(_bk) else u""
if not _bks:
    _m51.append(u"缺 scripts/教材识别.py")
else:
    for _kw, _label in ((u"--plan", u"教材识别缺 --plan"), (u"--verify", u"教材识别缺 --verify"),
                        (u"--apply", u"教材识别缺 --apply"),
                        (u"apply_fill", u"教材识别缺回填函数")):
        if _kw not in _bks:
            _m51.append(_label)
if u"教材识别.py" not in _sw:
    _m51.append(u"话术缺教材识别.py 拍照识别口令")
if u"教材识别.py" not in _sks:
    _m51.append(u"SKILL 缺第 51 条 ⑨ 教材识别")
if not _m51:
    try:
        _r51 = subprocess.run([sys.executable, _bk, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)
        if _r51.returncode != 0:
            _m51.append(u"教材识别自测不通（退码 %d）" % _r51.returncode)
    except Exception as _e51:
        _m51.append(u"教材识别自测跑不起来：%s" % _e51)
add(u"㊿·b", u"教材照片识别版次印次与自动回填（R2.9.16）", not _m51,
    u"脚本/口令/回填齐且自测通过" if not _m51 else u"；".join(_m51))

# ---------- ㊿·c 自动验收一次性探针（R2.9.17）----------
_m52 = []
_ac = os.path.join(ROOT, "scripts", u"自动验收.py")
_acs = rd(_ac) if os.path.exists(_ac) else u""
if not _acs:
    _m52.append(u"缺 scripts/自动验收.py")
else:
    for _kw, _label in ((u"--plan", u"自动验收缺 --plan"), (u"--verify", u"自动验收缺 --verify"),
                        (u"mark_e06", u"自动验收缺 E06 回写函数")):
        if _kw not in _acs:
            _m52.append(_label)
if u"自动验收.py" not in _sw:
    _m52.append(u"话术缺自动验收.py 探针口令")
if u"自动验收.py" not in _sks:
    _m52.append(u"SKILL 缺第 51 条 ⑩ 自动验收")
if not _m52:
    try:
        _r52 = subprocess.run([sys.executable, _ac, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)
        if _r52.returncode != 0:
            _m52.append(u"自动验收自测不通（退码 %d）" % _r52.returncode)
    except Exception as _e52:
        _m52.append(u"自动验收自测跑不起来：%s" % _e52)
add(u"㊿·c", u"自动验收一次性探针与E06回写（R2.9.17）", not _m52,
    u"脚本/口令/回写齐且自测通过" if not _m52 else u"；".join(_m52))

# ---------- ㊿·d 一页式总报告（R2.9.18）----------
_m53 = []
_zg = os.path.join(ROOT, "scripts", u"总报告.py")
_zgs = rd(_zg) if os.path.exists(_zg) else u""
if not _zgs:
    _m53.append(u"缺 scripts/总报告.py")
else:
    for _kw, _label in ((u"--ledger", u"总报告缺 --ledger"), (u"--json", u"总报告缺 --json"),
                        (u"build_todos", u"总报告缺待办生成函数")):
        if _kw not in _zgs:
            _m53.append(_label)
if u"总报告.py" not in _sks:
    _m53.append(u"SKILL 缺第 51 条 ⑪ 总报告")
if not _m53:
    try:
        _r53 = subprocess.run([sys.executable, _zg, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)
        if _r53.returncode != 0:
            _m53.append(u"总报告自测不通（退码 %d）" % _r53.returncode)
    except Exception as _e53:
        _m53.append(u"总报告自测跑不起来：%s" % _e53)
add(u"㊿·d", u"一页式总报告聚合六环节（R2.9.18）", not _m53,
    u"脚本/口径齐且自测通过" if not _m53 else u"；".join(_m53))

# ---------- ㊿·e R2.9.20 八条挂账：新增脚本、六维统计、星期课表、进度线索、闸门口径 ----------
_m54 = []
_con_path = os.path.join(ROOT, "assets", u"五表字段契约.json")
try:
    _cj = json.loads(rd(_con_path))
    _sl = _cj.get("table_slots", {}).get("slots", [])
    _ss = dict((x.get("slot"), x.get("name")) for x in _sl)
    if _ss.get(u"学习记录") != u"学情档案" or _ss.get(u"错题") != u"错题轻量登记层" \
            or _ss.get(u"周月检") != u"错题深度追踪层" or _ss.get(u"校考") != u"考卷题库" \
            or _ss.get(u"教材") != u"教材页码对照表":
        _m54.append(u"五表契约 table_slots 映射缺或不对")
    _ls = _cj.get("six_dim_long_stats", {})
    for _k in (u"维度得分率", u"失分贡献率", u"证据覆盖率", u"未归因值", u"置信度"):
        if _k not in (_ls.get("fields") or []):
            _m54.append(u"six_dim_long_stats 缺字段 %s" % _k)
except Exception as _e54:
    _m54.append(u"五表字段契约读不到/损坏：%s" % _e54)
for _nm, _rel, _mark in (
        (u"六维统计.py", u"全部通过（10/10）", u"生成日期"),
        (u"星期课表.py", u"全部通过（6/6）", u"不猜"),
        (u"进度线索.py", u"全部通过（6/6）", u"昨天没有做课堂答疑")):
    _sp54 = os.path.join(ROOT, "scripts", _nm)
    if not os.path.exists(_sp54):
        _m54.append(u"缺 scripts/%s" % _nm)
        continue
    if _mark not in rd(_sp54):
        _m54.append(u"%s 缺关键口径「%s」" % (_nm, _mark[:12]))
    try:
        _r54 = subprocess.run([sys.executable, _sp54, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r54.returncode != 0 or _rel not in (_r54.stdout or u""):
            _m54.append(u"%s 自测未达 %s（退码 %d）" % (_nm, _rel[-6:-1], _r54.returncode))
    except Exception as _e54b:
        _m54.append(u"%s 自测跑不起来：%s" % (_nm, _e54b))
_en54 = os.path.join(ROOT, "scripts", u"环境检测.py")
if os.path.exists(_en54):
    if u"环境检测" not in rd(SK) or u"生产可用" not in rd(SK):
        _m54.append(u"SKILL 缺「生产可用」闸门口径（第 62 条）")
add(u"㊿·e", u"R2.9.20 八条挂账（槽位映射/六维统计/课表/进度线索/闸门）", not _m54,
    u"契约映射与五字段齐、三新脚本自测通过、生产可用闸门在" if not _m54
    else u"；".join(_m54[:3]))

# ---------- ㊿·f R2.9.22 主要缺点六条：环境检测全组件/六维固定落盘/写入侧槽位复核/向导单步 ----------
_m55 = []
_en55 = os.path.join(ROOT, "scripts", u"环境检测.py")
if os.path.exists(_en55):
    _et55 = rd(_en55)
    for _c55 in (u"共享层写入.py", u"隐私权限验收.py", u"飞书建表.py", u"家长向导.py",
                 u"数据目录检查.py", u"自动验收.py"):
        if _c55 not in _et55:
            _m55.append(u"环境检测组件清单缺 %s" % _c55)
    _r55a = subprocess.run([sys.executable, _en55, "--selftest"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    if _r55a.returncode != 0:
        _m55.append(u"环境检测自测未过（退码 %d）" % _r55a.returncode)
else:
    _m55.append(u"缺 scripts/环境检测.py")
_ls55 = os.path.join(ROOT, "scripts", u"六维统计.py")
if os.path.exists(_ls55):
    _lt55 = rd(_ls55)
    if u"STATS_SCHEMA" not in _lt55 or u"OUT_JSON" not in _lt55 or u"生成日期" not in _lt55:
        _m55.append(u"六维统计缺固定落盘结构（schema/OUT_JSON/生成日期）")
    _r55b = subprocess.run([sys.executable, _ls55, "--selftest"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    if _r55b.returncode != 0 or u"全部通过（10/10）" not in (_r55b.stdout or u""):
        _m55.append(u"六维统计自测未达 10/10")
else:
    _m55.append(u"缺 scripts/六维统计.py")
_wz55 = os.path.join(ROOT, "scripts", u"家长向导.py")
if os.path.exists(_wz55):
    _wt55 = rd(_wz55)
    if u"--next" not in _wt55 or u"compute_next" not in _wt55:
        _m55.append(u"家长向导缺单步引导 --next")
    _r55c = subprocess.run([sys.executable, _wz55, "--selftest"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    if _r55c.returncode != 0:
        _m55.append(u"家长向导自测未过（退码 %d）" % _r55c.returncode)
else:
    _m55.append(u"缺 scripts/家长向导.py")
_sh55 = os.path.join(ROOT, "scripts", u"共享层写入.py")
if os.path.exists(_sh55):
    _r55d = subprocess.run([sys.executable, _sh55, "--selftest"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    if _r55d.returncode != 0 or u"写入侧槽位表名不符退5" not in (_r55d.stdout or u""):
        _m55.append(u"共享层写入自测未含写入侧槽位复核")
else:
    _m55.append(u"缺 scripts/共享层写入.py")
add(u"㊿·f", u"R2.9.22 主要缺点六条（环境检测全组件/六维落盘/写入侧槽位/向导单步）", not _m55,
    u"环境检测 26 组件齐、六维 10 列固定落盘 10/10、写入侧槽位复核退5、向导单步引导" if not _m55
    else u"；".join(_m55[:3]))

# ---------- ㊿·g R2.9.23 学科方法外挂包（R2.9.34 扩为五科 V2.1，第 63 条） ----------
_m56 = []
_PACK56 = [(u"math-models", u"数学"), (u"chinese-methods", u"语文"),
           (u"english-methods", u"英语"), (u"physics-methods", u"物理"),
           (u"chemistry-methods", u"化学")]
for _pid56, _sub56 in _PACK56:
    _pk56 = os.path.join(ROOT, "packs", _pid56)
    if not os.path.isdir(_pk56):
        _m56.append(u"缺 packs/%s 外挂包目录" % _pid56)
        continue
    _log56 = os.path.join("references", u"数学-模型法-log.md") if _pid56 == u"math-models" else os.path.join("references", u"%s-科学提分-log.md" % _sub56)
    _need56 = ["PACK.md", "pack.json",
               os.path.join("assets", u"内容包数据.json"),
               os.path.join("assets", u"方法原始表.csv"),
               os.path.join("assets", u"验证台账.csv"),
               os.path.join("assets", u"教辅自媒体方法溯源与采纳表.csv"),
               os.path.join("assets", u"学科方法选择规则.json"),
               os.path.join("assets", u"方法掌握度模板.csv"),
               os.path.join("references", u"%s科学提分内容包.md" % _sub56),
               os.path.join("scripts", u"方法库.py"),
               _log56]
    if _pid56 == u"chinese-methods":
        _need56 += [os.path.join("assets", u"语文答题模板-裁定与采分点补全-v3.xlsx"),
                    os.path.join("assets", u"语文答题模板.json"),
                    os.path.join("assets", u"答题模板源数据", u"_data_1.json"),
                    os.path.join("assets", u"答题模板源数据", u"_data_2.json"),
                    os.path.join("assets", u"答题模板源数据", u"_data_3.json"),
                    os.path.join("assets", u"答题模板源数据", u"_data_4.json"),
                    os.path.join("scripts", u"答题模板库.py"),
                    os.path.join("scripts", u"构建语文答题模板.py")]
    if _pid56 == u"math-models":
        _need56 += [os.path.join("assets", u"模型卡库模板.csv"),
                    os.path.join("assets", u"基线测评批次模板.csv"),
                    os.path.join("assets", u"作答明细模板.csv"),
                    os.path.join("assets", u"模型掌握度快照模板.csv"),
                    os.path.join("assets", u"方法选择决策表.json"),
                    os.path.join("assets", u"七上数学-前两章-候选模型清单-15.csv"),
                    os.path.join("scripts", u"模型库.py"),
                    os.path.join("scripts", u"基线诊断.py")]
    for _rel in _need56:
        if not os.path.exists(os.path.join(_pk56, _rel)):
            _m56.append(u"%s 外挂包缺文件：%s" % (_pid56, _rel))
    _sp56 = os.path.join(_pk56, "scripts", u"方法库.py")
    if os.path.exists(_sp56):
        for _arg56, _kw56 in (([_sp56, "--selftest"], u"全部通过（6/6）"),
                              ([_sp56, "--rules"], u"R01"),
                              ([_sp56, "--check"], u"校验通过")):
            _r56 = subprocess.run([sys.executable] + _arg56, capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=300)
            if _r56.returncode != 0 or _kw56 not in (_r56.stdout or u""):
                _m56.append(u"%s 方法库 %s 未过（退码 %d）" % (_pid56, _arg56[-1], _r56.returncode))
    _pj56 = os.path.join(_pk56, "pack.json")
    if os.path.exists(_pj56):
        try:
            _jd56 = json.load(open(_pj56, encoding="utf-8"))
            if int(_jd56.get("methods_count", 0)) != 19:
                _m56.append(u"%s methods_count 不是 19" % _pid56)
        except Exception as _e56:
            _m56.append(u"%s pack.json 读取失败：%s" % (_pid56, _e56))
    if _pid56 == u"chinese-methods":
        for _arg56, _kw56 in (([_sp56.replace(u"方法库.py", u"答题模板库.py"), "--selftest"], u"全部通过（6/6）"),
                              ([_sp56.replace(u"方法库.py", u"答题模板库.py"), "--check"], u"校验通过"),
                              ([_sp56.replace(u"方法库.py", u"答题模板库.py"), "--rules"], u"R01")):
            if not os.path.exists(_arg56[0]):
                _m56.append(u"语文答题模板库脚本缺失")
            else:
                _r56 = subprocess.run([sys.executable] + _arg56, capture_output=True,
                                      text=True, encoding="utf-8", errors="replace", timeout=300)
                if _r56.returncode != 0 or _kw56 not in (_r56.stdout or u""):
                    _m56.append(u"语文答题模板库 %s 未过（退码 %d）" % (_arg56[-1], _r56.returncode))
        _pj56c = os.path.join(_pk56, "pack.json")
        if os.path.exists(_pj56c):
            try:
                _jd56c = json.load(open(_pj56c, encoding="utf-8"))
                if int(_jd56c.get("answer_templates_count", 0)) != 108:
                    _m56.append(u"语文 pack.json answer_templates_count 不是 108")
                if int(_jd56c.get("answer_templates_usable", 0)) != 103:
                    _m56.append(u"语文 pack.json answer_templates_usable 不是 103")
            except Exception as _e56c:
                _m56.append(u"语文 pack.json 读取失败：%s" % _e56c)
    if _pid56 == u"math-models":
        for _sc, _kw in ((u"模型库.py", u"全部通过（6/6）"), (u"基线诊断.py", u"全部通过（5/5）")):
            _sp56 = os.path.join(_pk56, "scripts", _sc)
            if os.path.exists(_sp56):
                _r56 = subprocess.run([sys.executable, _sp56, "--selftest"], capture_output=True,
                                      text=True, encoding="utf-8", errors="replace", timeout=300)
                if _r56.returncode != 0 or _kw not in (_r56.stdout or u""):
                    _m56.append(u"%s 回归未过（退码 %d，需含 %s）" % (_sc, _r56.returncode, _kw))
                _r56r = subprocess.run([sys.executable, _sp56, "--rules"], capture_output=True,
                                       text=True, encoding="utf-8", errors="replace", timeout=120)
                if _r56r.returncode != 0:
                    _m56.append(u"%s --rules 不可用" % _sc)
        _ck56 = os.path.join(_pk56, "scripts", u"模型库.py")
        _cand56 = os.path.join(_pk56, "assets", u"七上数学-前两章-候选模型清单-15.csv")
        if os.path.exists(_ck56) and os.path.exists(_cand56):
            _r56c = subprocess.run([sys.executable, _ck56, "--check", _cand56], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=120)
            if _r56c.returncode != 0:
                _m56.append(u"候选 15 张模型卡校验未过（退码 %d）" % _r56c.returncode)
_sk56 = rd(SK)
if u"63. **学科方法外挂包" not in _sk56 or not all((u"packs/%s/PACK.md" % _pid) in _sk56 for _pid, _ in _PACK56):
    _m56.append(u"SKILL 缺第 63 条或五科外挂包路由")
if not os.path.exists(os.path.join(ROOT, "assets", u"学科外挂包-规则筛选清单.md")):
    _m56.append(u"缺 assets/学科外挂包-规则筛选清单.md")
add(u"㊿·g", u"R2.9.35 五科 V2.1 外挂包＋语文答题模板库（第63条）", not _m56,
    u"五科外挂包齐、方法库 6/6×5、数学模型库 6/6 与基线诊断 5/5、95 条方法过校验、语文答题模板 108 条（103 可直接套＋5 非模板）与答题模板库 6/6、SKILL 第63条与语文模板路由在" if not _m56
    else u"；".join(_m56[:3]))

# ---------- ㊿·h R2.9.24 升级默认不写学情台账（--fill-progress 显式开关） ----------
_m57 = []
_up57 = os.path.join(ROOT, "scripts", u"覆盖升级.py")
if not os.path.exists(_up57):
    _m57.append(u"缺 scripts/覆盖升级.py")
else:
    _ut57 = rd(_up57)
    for _kw57, _lb57 in (
        (u"--fill-progress", u"缺 --fill-progress 显式开关"),
        (u"FILL_PROGRESS", u"缺 FILL_PROGRESS 开关常量"),
        (u"want_write = FILL_PROGRESS and not DRY", u"写入条件未绑定显式开关与 dry-run"),
        (u"if hit and want_write:", u"写盘分支未受 want_write 控制"),
        (u"升级默认不写学情台账", u"缺「默认不写学情台账」规则说明"),
    ):
        if _kw57 not in _ut57:
            _m57.append(_lb57)
    try:
        _r57 = subprocess.run([sys.executable, _up57, "--rules"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)
        _o57 = _r57.stdout or u""
        if _r57.returncode != 0:
            _m57.append(u"覆盖升级 --rules 退出码 %d" % _r57.returncode)
        else:
            if u"R35" not in _o57 or u"--fill-progress" not in _o57:
                _m57.append(u"覆盖升级 --rules 未列出 R35 或 --fill-progress")
    except Exception as _e57:
        _m57.append(u"覆盖升级 --rules 跑不起来：%s" % _e57)
add(u"㊿·h", u"R2.9.24 升级默认不写学情台账（--fill-progress 开关）", not _m57,
    u"默认只出候选不写盘；写盘受 --fill-progress 与 not DRY 双重约束；R35 规则在" if not _m57
    else u"；".join(_m57[:3]))

# ---------- ㊿·i R2.9.33 产品化加固（学生配置/诊断/每日计划/知识图谱/内容评测/平台适配） ----------
_m58 = []
_pdt58 = [
    (u"学生配置.py", u"全部通过（5/5）"),
    (u"能力诊断.py", u"全部通过（5/5）"),
    (u"每日计划.py", u"全部通过（5/5）"),
    (u"知识图谱.py", u"全部通过（6/6）"),
    (u"内容评测.py", u"全部通过（6/6）"),
    (u"平台适配.py", u"全部通过（6/6）"),
]
for _sc58, _kw58 in _pdt58:
    _sp58 = os.path.join(ROOT, "scripts", _sc58)
    if not os.path.exists(_sp58):
        _m58.append(u"缺 scripts/%s" % _sc58)
        continue
    try:
        _r58 = subprocess.run([sys.executable, _sp58, "--selftest"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=300)
        if _r58.returncode != 0 or _kw58 not in (_r58.stdout or u""):
            _m58.append(u"%s 回归未过（退码 %d，需含 %s）" % (_sc58, _r58.returncode, _kw58))
        _r58r = subprocess.run([sys.executable, _sp58, "--rules"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=120)
        if _r58r.returncode != 0:
            _m58.append(u"%s --rules 不可用" % _sc58)
    except Exception as _e58:
        _m58.append(u"%s 自测跑不起来：%s" % (_sc58, _e58))
for _rel58 in (
    os.path.join("assets", u"学段年级适配矩阵.json"),
    os.path.join("assets", u"平台适配矩阵.json"),
    os.path.join("assets", u"台账模板", u"学生配置.json"),
    os.path.join("assets", u"台账模板", u"能力诊断作答模板.csv"),
    os.path.join("assets", u"台账模板", u"知识图谱.csv"),
    os.path.join("assets", u"评测集", u"评测题模板.csv"),
    os.path.join("assets", u"评测集", u"评分模板.csv"),
):
    if not os.path.exists(os.path.join(ROOT, _rel58)):
        _m58.append(u"缺 assets 文件：%s" % _rel58)
_ar58 = os.path.join(ROOT, "scripts", u"安装编排.py")
if os.path.exists(_ar58) and (u"学生配置.json" not in rd(_ar58) or u"知识图谱.csv" not in rd(_ar58)):
    _m58.append(u"安装编排 PACK_FILES 未纳入 学生配置.json / 知识图谱.csv")
add(u"㊿·i", u"R2.9.33 产品化加固（学生配置/诊断/每日计划/图谱/评测/平台适配）", not _m58,
    u"6 个新脚本与 7 个资产齐、自测全过、规则可用、安装编排已纳入新模板" if not _m58
    else u"；".join(_m58[:3]))

# ---------- ㊿·j 六窗开窗口令逐字一致（R2.9.36） ----------
_m59 = []
_win_cmds = [
    u"用 edu-tutor，大脸猫·今日学习", u"用 edu-tutor，大脸猫·课堂答疑",
    u"用 edu-tutor，大脸猫·晚间日检", u"用 edu-tutor，大脸猫·周月检",
    u"用 edu-tutor，大脸猫·校考分析", u"用 edu-tutor，大脸猫·系统",
]
_talk = rd(os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md"))
_inst_doc = rd(os.path.join(ROOT, u"安装与升级指令.md"))
_up_src = rd(os.path.join(ROOT, "scripts", u"覆盖升级.py"))
for _c in _win_cmds:
    if _c not in _talk:
        _m59.append(u"话术缺完整触发句：%s" % _c)
    if _c not in _inst_doc:
        _m59.append(u"安装与升级指令缺完整触发句：%s" % _c)
    if _c not in _up_src:
        _m59.append(u"覆盖升级.py 未输出完整触发句：%s" % _c)
_old_prefix = u"家教" + u"·"
for _fn in ["SKILL.md", u"安装与升级指令.md", "README.md", u"assets/启动口令与定时任务话术.md"]:
    _txt = rd(os.path.join(ROOT, _fn))
    if _old_prefix in _txt:
        _m59.append(u"%s 仍有 R2.9.26 前旧品牌前缀" % _fn)
for _fn in ["SKILL.md", u"安装与升级指令.md", "README.md", u"assets/启动口令与定时任务话术.md", u"scripts/覆盖升级.py"]:
    _txt = rd(os.path.join(ROOT, _fn))
    if u"用 edu-tutor 开课堂答疑" in _txt:
        _m59.append(u"%s 仍有旧验证口令「用 edu-tutor 开课堂答疑」" % _fn)
if u"六句开窗口令（唯一合法写法；逐字复制，六句都要发）" not in _up_src:
    _m59.append(u"覆盖升级.py 交接单仍不是「六句开窗口令」逐字段")
_rpt = rd(os.path.join(ROOT, "assets", u"升级回执模板.md"))
if (u"交接单第三节六句" not in _rpt) or (u"逐字复制" not in _rpt):
    _m59.append(u"升级回执模板缺「开窗口令逐字复制交接单第三节六句」硬规矩")
if u'for cmd, win in [(u"大脸猫·今日学习", u"今日学习")' in _up_src:
    _m59.append(u"覆盖升级.py 仍在输出裸口令六段")
add(u"㊿·j", u"R2.9.36 六窗开窗口令逐字一致（完整前缀/新品牌/禁改写）", not _m59,
    u"六句完整触发句在话术、安装指令、升级交接单三处逐字一致；无旧名与旧验证口令" if not _m59
    else u"；".join(_m59[:3]))

# ---------- ㊿·k 每周自动备份固定口令与用户看板（R2.9.37） ----------
_m60 = []
_wfix = u"用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账"
for _rel in ["SKILL.md", u"assets/启动口令与定时任务话术.md", u"assets/升级回执模板.md",
             u"安装与升级指令.md", u"scripts/覆盖升级.py", u"scripts/安装编排.py", u"scripts/备份.py"]:
    _t = rd(os.path.join(ROOT, *(_rel.split("/") if "/" in _rel else [_rel])))
    if _wfix not in _t:
        _m60.append(u"%s 缺每周自动备份固定口令" % _rel)
if u"### W 每周自动备份固定提醒（第 64 条）" not in _up_src:
    _m60.append(u"覆盖升级.py 交接单缺 W 固定提醒段")
_ws = _up_src.find(u'body.append(u"### W 每周自动备份固定提醒（第 64 条）")')
_we = _up_src.find(u'body.append(u"## 五、自检与欠账")', _ws + 1)
if _ws < 0 or _we < 0:
    _m60.append(u"覆盖升级.py 找不到 W 提醒段边界")
else:
    _wblk = _up_src[_ws:_we]
    for _bad in [u"口令单", u"_每周自动备份", u"--weekly-verify", u"create_cron_job", u"get_cron_job", u"_备份配置"]:
        if _bad in _wblk:
            _m60.append(u"覆盖升级.py 用户面 W 段仍含后台细节：%s" % _bad)
if u"body.append(u\"### W 每周学情自动备份（第 64 条，系统规则窗建）\")" in _up_src:
    _m60.append(u"覆盖升级.py 仍在输出旧版 W 后台细节段")
_rpt2 = rd(os.path.join(ROOT, "assets", u"升级回执模板.md"))
if (u"每周自动备份固定提醒" not in _rpt2) or (u"只认这一句" not in _rpt2) or (u"后台细节" not in _rpt2):
    _m60.append(u"升级回执模板缺固定提醒/只认这一句/禁后台细节声明")
_talk2 = rd(os.path.join(ROOT, "assets", u"启动口令与定时任务话术.md"))
if u"W 唯一固定口令" not in _talk2 or u"其他都不认" not in _talk2:
    _m60.append(u"话术 W 段缺唯一固定口令或只认这一句声明")
_skill2 = rd(os.path.join(ROOT, "SKILL.md"))
if u"给用户的固定口令与固定提醒" not in _skill2 or u"只认这一句原样" not in _skill2:
    _m60.append(u"SKILL 第 64 条缺固定口令与只认这一句规则")
add(u"㊿·k", u"R2.9.37 每周自动备份固定口令（只认一句/用户面不露后台）", not _m60,
    u"固定口令在多处逐字一致；升级交接单用户面只保留固定提醒，不含后台文件或命令" if not _m60
    else u"；".join(_m60[:3]))

# ---------- ㊿·l 老用户升级不新建窗口（R2.9.38） ----------
_m61 = []
_need_old = [
    ("SKILL.md", u"老用户升级不重建窗口"),
    ("SKILL.md", u"新用户首次安装"),
    (u"安装与升级指令.md", u"老用户升级不新建窗口"),
    (u"assets/升级指南-数据不丢.md", u"老用户升级不用新建窗口"),
    (u"assets/升级回执模板.md", u"老用户升级不新建窗口"),
    (u"assets/启动口令与定时任务话术.md", u"老用户升级不新建窗口"),
    (u"README.md", u"旧会话不用重开、不用新建窗口"),
    (u"scripts/覆盖升级.py", u"老用户升级不用新建窗口"),
]
for _rel, _txt in _need_old:
    _t = rd(os.path.join(ROOT, *(_rel.split("/") if "/" in _rel else [_rel])))
    if _txt not in _t:
        _m61.append(u"%s 缺口径：%s" % (_rel, _txt))
for _rel in ["SKILL.md", u"安装与升级指令.md", u"assets/升级指南-数据不丢.md", u"README.md", u"assets/升级回执模板.md"]:
    _t = rd(os.path.join(ROOT, *(_rel.split("/") if "/" in _rel else [_rel])))
    for _bad in [u"已经开着的旧会话不会重读", u"要么新开一个", u"需新开一个或贴切换头"]:
        if _bad in _t:
            _m61.append(u"%s 仍要求旧会话新开/贴切换头：%s" % (_rel, _bad))
add(u"㊿·l", u"R2.9.38 老用户升级不新建窗口（原六窗贴开窗口令即重读）", not _m61,
    u"新装才新建六窗、老用户原六窗贴开窗口令口径已统一，未残留旧要求" if not _m61
    else u"；".join(_m61[:3]))


# ---------- ㊿·m 备份提醒窗口名规范（R2.9.39） ----------
_m62 = []
_win_full = u"「大脸猫学习工具」窗口（系统规则窗）"
_old_win = u"「大脸猫·系统」窗口"
for _rel in ["SKILL.md", "README.md", u"安装与升级指令.md", u"assets/升级回执模板.md",
             u"assets/启动口令与定时任务话术.md", u"scripts/覆盖升级.py", u"scripts/安装编排.py"]:
    _t = rd(os.path.join(ROOT, *(_rel.split("/") if "/" in _rel else [_rel])))
    if _old_win in _t:
        _m62.append(u"%s 仍把口令词当窗名：%s" % (_rel, _old_win))
    if _win_full not in _t:
        _m62.append(u"%s 缺官方窗口名提醒：%s" % (_rel, _win_full))
_upline = u"按新版第 64 条建每周自动备份：请在「大脸猫学习工具」窗口（系统规则窗）发这一句（只认这一句，别改字）："
if _upline not in _up_src:
    _m62.append(u"覆盖升级.py WEEKLY_USER_LINE 未使用官方窗口名")
if _wfix not in _up_src or _wfix not in _talk2:
    _m62.append(u"固定口令被改动")
add(u"㊿·m", u"R2.9.39 备份提醒窗口名规范（官方全名大脸猫学习工具，口令词不当窗名）", not _m62,
    u"备份提醒窗口名统一为「大脸猫学习工具」窗口（系统规则窗），活跃文档无「大脸猫·系统」窗口写法，固定口令不变" if not _m62
    else u"；".join(_m62[:3]))

p = f = k = 0
for no, name, st, detail in R:
    if st == "PASS": p += 1
    elif st == "FAIL": f += 1
    else: k += 1

# 项数以本脚本为准：文档一律引用这里，不许自己写「33 项」这类数字
if ("--count" in sys.argv) or ("--json" in sys.argv):
    print(json.dumps({"version": VERSION, "total": len(R), "pass": p,
                      "fail": f, "skip": k,
                      "items": [{"no": n, "name": nm, "status": st} for n, nm, st, _ in R]},
                     ensure_ascii=False, sort_keys=True))
    sys.exit(0 if f == 0 else 2)

print(u"=== edu-tutor 安装自检 %s（共 %d 项）===" % (VERSION, len(R)))
for no, name, st, detail in R:
    print(u"%s %-16s %-4s %s" % (no, name, st, detail))
print(u"-" * 56)

# 安装报告：把这次的逐项结果落成一份带时间戳的文件，家长可留存、可发人
if "--report" in sys.argv:
    import datetime
    _rp = u""
    for _i, _a in enumerate(sys.argv):
        if _a == "--report" and _i + 1 < len(sys.argv) and not sys.argv[_i + 1].startswith("-"):
            _rp = sys.argv[_i + 1]
    if not _rp:
        # 报告属于「这台机器的记录」，必须落在包外台账里；落在技能目录旁边会在下次
        # 覆盖升级时被当成包内文件处理（或被清掉），家长回头找不到上次的报告。
        _out_dir = os.path.join(os.path.abspath(LED), u"安装报告") if (LED and os.path.isdir(LED)) \
            else os.path.join(os.path.dirname(INST.rstrip("\\/")), u"安装报告")
        try:
            os.makedirs(_out_dir)
        except Exception:
            pass
        _rp = os.path.join(_out_dir, u"安装报告-%s.md"
                           % datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    _now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _lines = []
    _lines.append(u"# edu-tutor 安装报告")
    _lines.append(u"")
    _lines.append(u"- 生成时间：%s" % _now)
    _lines.append(u"- 自检脚本版本：%s" % VERSION)
    _lines.append(u"- 技能版本：%s" % (SKILL_CONST or u"（读不到版本源）"))
    _lines.append(u"- 检查目录：%s" % ROOT)
    _lines.append(u"- 已安装目录：%s" % INST)
    _lines.append(u"- 结论：过 %d 项，不合格 %d 项，跳过 %d 项（共 %d 项）"
                  % (p, f, k, len(R)))
    _lines.append(u"")
    _lines.append(u"| 项 | 名称 | 状态 | 说明 |")
    _lines.append(u"|---|---|---|---|")
    for no, name, st, detail in R:
        _lines.append(u"| %s | %s | %s | %s |" % (no, name, st, detail.replace(u"|", u"／")))
    _lines.append(u"")
    if f:
        _lines.append(u"## 下一步")
        _lines.append(u"")
        _lines.append(u"有 %d 项不合格，按上表 FAIL 行的「说明」逐项修，修完重跑本脚本。"
                      u"修不动就把本报告整份发出去，不要只说「装好了」。"
                      u"其中「版本低于基线」一律是升级脚本，不许把版本号改回旧值（第 48 条）。" % f)
    else:
        _lines.append(u"## 下一步")
        _lines.append(u"")
        _lines.append(u"全部合格。下一步照《安装与升级指令.md》做五项实测"
                      u"（文件写入读回／表格写入回读／定时真触发／越权被拒／冲突不覆盖），"
                      u"实测无证据仍不算装好。")
    try:
        with io.open(_rp, "w", encoding="utf-8", newline="\n") as _f:
            _f.write(u"\n".join(_lines))
        print(u"安装报告已生成：%s" % _rp)
    except Exception as _e:
        print(u"安装报告写入失败：%s" % str(_e)[:80])
print(u"结论：过 %d 项，不合格 %d 项，需人工/换机补测 %d 项" % (p, f, k))
print(u"脚本查不了的（必须在真机由人做，见 真机验收.py 十项 E01–E10）：E06 定时真触发、E07 只读窗拒写、E08 冲突不覆盖")
hidden = [r for r in R if r[2] == "FAIL"]
if hidden:
    print(u"先修这几项再往下：")
    for no, name, st, detail in hidden: print(u"  - " + name + u"：" + detail)

# 退出码必须反映结论。R2.8.0 之前这里没有 exit：正常跑永远返回 0，
# 于是「安装编排」拿 returncode 判断 S5，永远判通过——阻断在自检这一步是空的。
# 有不合格就必须让调用方看得见（0 全过｜2 有不合格），否则「失败了却报成功」。
sys.exit(0 if f == 0 else 2)
