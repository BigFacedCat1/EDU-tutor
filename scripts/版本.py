# -*- coding: utf-8 -*-
"""edu-tutor 唯一版本源（版本号的单一真相）
VERSION: R3

它解决什么：
  版本号原先散落在 SKILL.md 版本行、各脚本 docstring、README、安装与升级指令、
  会话切换头，以及安装自检的判据里。散落带来的不是"麻烦"，是"自我否定"：

    自检里写死 'VERSION = "R2"' 这种字面值 → 脚本一旦升到 R3，安装完全正确
    也会被判失败；而最省事的"修复"就是把脚本版本改回 R2 —— 版本倒退，自检全绿。

  这是最危险的一类失败：检查器和被检查对象互相掩护，错误被"修好"了。

  本文件把这些收成一处：技能版本只写在 SKILL_VERSION，脚本最低要求在
  SCRIPT_BASELINE，文档必须与常量一致。其他任何地方出现的版本号都能追到这里。

铁律（--rules 可打印）：
  V1 唯一源：技能版本只写在 SKILL_VERSION，别处不各自维护。
  V2 只升不降：版本号只许增；"为了让自检通过而回退版本号"是事故，不是修复。
  V3 判据用基线不用字面值：自检只判"可解析且 ≥ 基线"；脚本升到更高版本必须判合格。
  V4 历史不可篡改：archive/版本沿革.md 里出现过的最高版本是下限，当前低于它即不合格。
  V5 文件名里的版本是历史命名：assets/会话切换头-R2.5.md 这类名字带旧号，不代表内容版本，
     内容版本由本文件校验；不改名以免断链。
  V9 当前版本只一处：活跃文档与 assets 里写死的当前版本号必须等于 SKILL_VERSION；
     正文里「（R2.9.x 新增）」这类规则引入记录是历史标注，不是当前版本，不参与比对。

用法：
  python scripts\\版本.py                 # 人读：一致性校验结论
  python scripts\\版本.py --json          # 机器读：给安装自检／升级器／归档脚本
  python scripts\\版本.py --get skill     # 只取技能版本号（脚本拼接用）
  python scripts\\版本.py --rules
  python scripts\\版本.py --selftest      # 回归集

退出码：0 一致／2 有冲突／4 读不到必要文件
"""
import io, os, re, sys, json, subprocess

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R3"

# ================================================================
# 唯一版本源：升版只改这里，别处不许再写死版本号
# ================================================================
SKILL_VERSION = "R2.9.35"
WORKFLOW_VERSION = "V2.1.3"

# 各脚本"最低可接受版本"。只作下限用：脚本自己升到更高版本一律判合格。
SCRIPT_BASELINE = {
    u"安装自检": "R44",
    u"实例校验": "R5",
    u"覆盖升级": "R20",
    u"定时体检": "R2",
    u"版本归档": "R2",
    u"环境检测": "R6",
    u"待办扫描": "R2",
    u"播报整理": "R2",
    u"编号迁移": "R1",
    u"共享层写入": "R2",
    u"数据目录检查": "R1",
    u"安装编排": "R10",
    u"备份": "R4",
    u"数据到期扫描": "R1",
    u"隐私权限验收": "R1",
        u"真机验收": "R2",
    u"升级核对": "R1",
    u"升级前同步": "R1",
    u"家长向导": "R5",
    u"飞书建表": "R2",
    u"教材识别": "R2",
    u"自动验收": "R2",
    u"总报告": "R4",
    u"六维统计": "R4",
    u"星期课表": "R1",
    u"进度线索": "R1",
    u"打包发布": "R2",
    u"复测队列": "R1",
    u"家长报告": "R2",
    u"学生配置": "R1",
    u"能力诊断": "R1",
    u"每日计划": "R1",
    u"知识图谱": "R1",
    u"内容评测": "R1",
    u"平台适配": "R1",
}

# 必须承载版本行、且版本号必须等于 SKILL_VERSION 的文档
DOC_VERSION_FILES = [
    (u"SKILL.md", r"技能版本\**\s*[：:]\s*(R[0-9][0-9.]*)"),
    (u"安装与升级指令.md", r"版本\s*[：:]\s*(R[0-9][0-9.]*)"),
    (u"assets/会话切换头-R2.5.md", r"【版本】[^\n｜|]*?(R[0-9][0-9.]*)"),
]

RULES = [
    ("V1", "唯一源：技能版本只写在 SKILL_VERSION，文档、脚本、自检一律引用它，不许各自维护"),
    ("V2", "只升不降：版本号只许增；为了让自检通过而回退版本号＝事故，属重大缺陷不是修复"),
    ("V3", "判据用基线不用字面值：只判「可解析且 ≥ 基线」，脚本升到更高版本必须判合格"),
    ("V4", "历史不可篡改：archive/版本沿革.md 出现过的最高版本是下限，当前低于它即不合格"),
    ("V5", "文件名里的版本是历史命名，不代表内容版本；内容由本文件校验，不改名以免断链"),
    ("V6", "基线表必须覆盖 scripts 下每个脚本；新增脚本漏登记即不合格，防止无人校验"),
    ("V7", "自检项数以安装自检.py 输出为准：文档不许写死「33 项」这类数字，要引用脚本"),
    ("V8", "升级流程只在《安装与升级指令.md》定义一次，别处一律指向它，不重复写步骤"),
    ("V9", "当前版本只一处：活跃文档与 assets 里写死「版本=／版本：／当前版本：／技能版本：／skill_version」的，必须等于 SKILL_VERSION；括号里的历史标注不算"),
]

# 唯一升级流程的权威文件（别的文件只许指向它）
UPGRADE_DOC = u"安装与升级指令.md"

# 自检项数的一致性：文档里若出现「NN 项自检／自检 NN 项」，必须等于脚本实际项数
COUNT_PATTERNS = [
    r"(\d+)\s*项自检",
    r"自检\s*(\d+)\s*项",
    r"跑完\s*(\d+)\s*项",
    r"(\d+)\s*项过",
]
# 写死「XX 项文档核对」一律不许：中文数字没法与真实项数自动比对，必然漂移
DOCCOUNT_PATTERN = r"([一二三四五六七八九十百]+|\d+)\s*项文档核对"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HISTORY = os.path.join(ROOT, "archive", u"版本沿革.md")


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


def vkey(v):
    """把 R2.6.38 / R19 / V2.1.3 转成可比较元组。解析不了返回 ()。"""
    if not v:
        return ()
    m = re.match(r"^\s*[RVrv]?([0-9]+(?:\.[0-9]+)*)\s*$", v.strip())
    if not m:
        return ()
    return tuple(int(x) for x in m.group(1).split("."))


def cmpver(a, b):
    """a>b 返回 1，相等 0，a<b 返回 -1；不同量纲（段数不同）按高位补齐比较。"""
    ka, kb = vkey(a), vkey(b)
    if not ka or not kb:
        return 0
    n = max(len(ka), len(kb))
    ka = ka + (0,) * (n - len(ka))
    kb = kb + (0,) * (n - len(kb))
    return (ka > kb) - (ka < kb)


def script_version(name):
    """从脚本里解析 VERSION。优先真常量 VERSION = "Rx"，回退 docstring 的 VERSION: Rx。"""
    p = os.path.join(HERE, name + ".py")
    t = rd(p)
    if not t:
        return "", u"文件不存在"
    m = re.search(r'(?m)^VERSION\s*=\s*["\']([^"\']+)["\']', t)
    if m:
        return m.group(1).strip(), u""
    m = re.search(r"VERSION\s*[:：]\s*([RV][0-9][0-9.]*)", t)
    if m:
        return m.group(1).strip(), u"（只有 docstring 标注，无 VERSION 常量）"
    return "", u"读不到 VERSION"


def history_max():
    """从冷区版本沿革里取出现过的最高技能版本。冷区默认不主动读，这里是唯一例外，
    因为它承担 V4「历史不可篡改」的兜底判据，只读、只取最大值、不进上下文。"""
    t = rd(HISTORY)
    if not t:
        return "", []
    # 这里原来写的是 r"R2\.6\.[0-9]+"：只认 R2.6.x，R2.7 / R2.8 以后全都读不到，
    # 于是「历史最高」永远停在 R2.6.38，V4 从 R2.7.0 起就悄悄失效了——
    # 把版本号改回 R2.7.0，自检照样全绿，这正是本函数要防的那件事。
    # 判据必须跟着版本号形态走：R<主>.<次>[.<修订>]，不许写死某一段。
    # R2.8.4 再修一处：原来扫的是整份文档，于是**正文里提到一个更高的版本号**
    # （比如写说明时提到「原计划叫 R2.9.0」）就会被当成历史最高，
    # 把当前版本判成「倒退」，装得完全正确也过不了自检。
    # 历史只认表格行：以「| R…」开头的那一列，正文叙述一律不算数。
    rows = [ln for ln in t.split("\n") if ln.lstrip().startswith("| R")]
    vs = []
    for ln in rows:
        m = re.match(r"\s*\|\s*(R[0-9]+\.[0-9]+(?:\.[0-9]+)?)\s*\|", ln)
        if m:
            vs.append(m.group(1))
    if not vs:  # 表格形态变了也留一条兜底，免得整个判据静默失效
        vs = re.findall(r"^\s*\|\s*(R[0-9]+\.[0-9]+(?:\.[0-9]+)?)", t, re.M)
    vs = sorted(set(vs), key=lambda x: vkey(x))
    return (vs[-1] if vs else ""), vs


def selfcheck_count():
    """跑安装自检 --count 拿权威项数。项数只由脚本说了算，文档不许自己编。"""
    p = os.path.join(HERE, u"安装自检.py")
    if not os.path.exists(p):
        return 0
    try:
        # 关键：带回环开关，禁止自检反过来再调本文件，否则两边互相调用直到死锁
        env = dict(os.environ)
        env["EDU_NO_VERSIONS"] = "1"
        r = subprocess.run([sys.executable, p, "--count"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=env, timeout=60)
        for ln in (r.stdout or "").split("\n"):
            if ln.strip().startswith("{"):
                return int(json.loads(ln.strip()).get("total") or 0)
    except Exception:
        pass
    return 0


# 活跃文档（不含冷区与 .git）：自检数字、升级流程都在这几份里
ACTIVE_DOCS = [
    "README.md",
    "SKILL.md",
    u"安装与升级指令.md",
    u"assets/升级指南-数据不丢.md",
    u"assets/换设备迁移清单.md",
    u"assets/启动口令与定时任务话术.md",
]


# V9：会被读成「当前版本」的硬编码位置（assets 下模板里的历史标注不在此列）
V9_PATTERNS = [
    re.compile(r"(?:^|\n)\s*>?\s*(?<!基准)(?<!上一)版本\s*\**\s*[=：:]\s*\**\s*(R[0-9][0-9.]*)"),
    re.compile(r"当前(?:技能)?版本\**\s*[：:]\s*\**\s*(R[0-9][0-9.]*)"),
    re.compile(r"技能版本\**\s*[：:]\s*\**\s*(R[0-9][0-9.]*)"),
    re.compile(r'"skill_version"\s*:\s*"(R[0-9][0-9.]*)"'),
]


def v9_scan():
    """返回 [(相对路径, 版本值, 命中片段)]：活跃文档与 assets 里写死的当前版本号。"""
    hits = []
    targets = [u"SKILL.md", u"README.md", UPGRADE_DOC]
    adir = os.path.join(ROOT, "assets")
    for dp, dn, fn in os.walk(adir):
        for x in sorted(fn):
            if x.lower().endswith((".md", ".json")):
                targets.append(os.path.relpath(os.path.join(dp, x), ROOT).replace("\\", "/"))
    for rel in targets:
        t = rd(rel)
        if not t:
            continue
        for pat in V9_PATTERNS:
            for m in pat.finditer(t):
                hits.append((rel, m.group(1), m.group(0).strip()[:40]))
    return hits


def check():
    issues = []
    warn = []

    if not vkey(SKILL_VERSION):
        issues.append(u"SKILL_VERSION 写成了解析不了的值：%r" % SKILL_VERSION)

    # V1：文档版本行必须等于常量
    for rel, pat in DOC_VERSION_FILES:
        p = os.path.join(ROOT, *rel.split("/"))
        t = rd(p)
        if not t:
            issues.append(u"缺文档：%s" % rel)
            continue
        m = re.search(pat, t)
        if not m:
            issues.append(u"%s 里读不到版本行" % rel)
        elif m.group(1).strip() != SKILL_VERSION:
            issues.append(u"%s 版本行是 %s，与常量 %s 不一致"
                          % (rel, m.group(1).strip(), SKILL_VERSION))

    # README 宽松：至少要出现当前版本号，防止长期不更新
    rt = rd(os.path.join(ROOT, "README.md"))
    if rt and SKILL_VERSION not in rt:
        warn.append(u"README.md 未出现当前版本 %s（建议同步，非硬性）" % SKILL_VERSION)

    # V3+V6：脚本只判「可解析且 ≥ 基线」，并核对基线表覆盖度
    scripts = {}
    for fn in sorted(os.listdir(HERE)):
        if not fn.endswith(".py") or fn in ("版本.py", "__init__.py", "upgrade.py", "install.py"):
            continue
        scripts[fn[:-3]] = None
    for name in scripts:
        if name not in SCRIPT_BASELINE:
            issues.append(u"scripts/%s.py 未登记基线（V6：新增脚本必须登记）" % name)
    for name, base in sorted(SCRIPT_BASELINE.items()):
        got, note = script_version(name)
        scripts[name] = got
        if not got:
            issues.append(u"scripts/%s.py %s" % (name, note or u"读不到版本"))
            continue
        if cmpver(got, base) < 0:
            issues.append(u"scripts/%s.py 版本 %s 低于基线 %s —— 应升级脚本，"
                          u"不许把版本号改回旧值（V2）" % (name, got, base))
        elif cmpver(got, base) > 0:
            warn.append(u"scripts/%s.py 已是 %s（基线 %s），可把基线抬上去" % (name, got, base))

    # V4：单调性
    hmax, allv = history_max()
    if not hmax:
        warn.append(u"archive/版本沿革.md 读不到历史版本，跳过单调性校验")
    elif cmpver(SKILL_VERSION, hmax) < 0:
        issues.append(u"版本倒退：当前 %s 低于版本沿革里的历史最高 %s —— "
                      u"发布过的版本不许假装没发生（V4）" % (SKILL_VERSION, hmax))

    # V7：自检项数唯一。文档里出现的「NN 项自检」必须等于脚本实际项数
    n_real = selfcheck_count()
    if n_real:
        for rel in ACTIVE_DOCS:
            t = rd(os.path.join(ROOT, *rel.split("/")))
            if not t:
                continue
            for pat in COUNT_PATTERNS:
                for m in re.finditer(pat, t):
                    got = int(m.group(1))
                    if got != n_real:
                        issues.append(u"%s 写「%s」，自检实际 %d 项 —— 项数以脚本为准（V7）"
                                      % (rel, m.group(0), n_real))
    else:
        warn.append(u"取不到安装自检项数，跳过数字一致性校验")

    # V8：升级流程唯一。权威在《安装与升级指令.md》，别处出现完整步骤即视为分叉
    up = rd(os.path.join(ROOT, UPGRADE_DOC))
    if not up:
        issues.append(u"缺 %s（唯一升级流程的权威文件）" % UPGRADE_DOC)
    else:
        for rel in ACTIVE_DOCS:
            if rel == UPGRADE_DOC or rel.startswith("assets/"):
                continue
            t = rd(os.path.join(ROOT, *rel.split("/")))
            if not t:
                continue
            if (u"解压技能包到" in t) and (u"安装与升级指令.md" not in t):
                issues.append(u"%s 重复描述了升级步骤却未指向《%s》—— 升级流程只定义一次（V8）"
                              % (rel, UPGRADE_DOC))

    # V7 补充：写死「XX 项文档核对」一律报，中文数字无法自动核对，必然漂移
    for rel in ACTIVE_DOCS:
        t = rd(os.path.join(ROOT, *rel.split("/")))
        if not t:
            continue
        for m in re.finditer(DOCCOUNT_PATTERN, t):
            issues.append(u"%s 写死「%s」——核对项数以《%s》为准，不许写死（V7）"
                          % (rel, m.group(0), UPGRADE_DOC))

    # V9：活跃文档与 assets 里写死的「当前版本」必须等于 SKILL_VERSION
    for rel, got, frag in v9_scan():
        if got != SKILL_VERSION:
            issues.append(u"%s 写死当前版本 %s（%s），与唯一版本源 %s 不一致 —— 当前版本只一处（V9）"
                          % (rel, got, frag, SKILL_VERSION))

    return {
        "ok": not issues,
        "skill_version": SKILL_VERSION,
        "workflow_version": WORKFLOW_VERSION,
        "scripts": scripts,
        "baseline": SCRIPT_BASELINE,
        "history_max": hmax,
        "history_count": len(allv),
        "issues": issues,
        "warn": warn,
    }


def run_selftest():
    print(u"=== 版本源 回归集（%s）===" % VERSION)
    ok1 = (cmpver("R2.6.38", "R2.6.37") == 1) and (cmpver("R2.6.37", "R2.6.38") == -1) \
        and (cmpver("R2.6.38", "R2.6.38") == 0)
    print(u"案例1 技能版本比较：%s" % (u"过" if ok1 else u"不合格"))

    # 关键回归：脚本升到高于基线必须判合格（这是原先自我否定的那一条）
    ok2 = (cmpver("R20", "R19") == 1) and (cmpver("R3", "R2") == 1)
    print(u"案例2 脚本高于基线视为正常升级：%s（R20>R19、R3>R2）"
          % (u"过" if ok2 else u"不合格"))

    ok3 = (cmpver("R1", "R2") == -1) and (cmpver("R14", "R15") == -1)
    print(u"案例3 低于基线判不合格：%s（R1<R2、R14<R15）" % (u"过" if ok3 else u"不合格"))

    r = check()
    ok4 = bool(r["skill_version"])
    print(u"案例4 读到唯一版本源：%s（%s）" % (u"过" if ok4 else u"不合格",
                                          r["skill_version"] or u"未读到"))
    ok5 = (r["history_max"] == "" or cmpver(r["skill_version"], r["history_max"]) >= 0)
    print(u"案例5 不倒退于历史最高：%s（当前 %s / 历史 %s）"
          % (u"过" if ok5 else u"不合格", r["skill_version"], r["history_max"] or u"—"))

    # 案例6（R2.8.4）：正文里提到一个更高版本号，不许被当成历史最高。
    # 否则「写说明时提一句原计划的版本」就会把当前版本判成倒退——装对了也过不了。
    global HISTORY
    _old_h = HISTORY
    _tmp = None
    ok6 = False
    try:
        import tempfile
        _fd, _tmp = tempfile.mkstemp(suffix=".md", text=True)
        with os.fdopen(_fd, "w", encoding="utf-8") as _f:
            _f.write(u"| R2.8.3 | 2026-12-15 | abc1234 | 表格里的真版本 |\n")
            _f.write(u"\n正文提到：原计划叫 R2.9.0，实际只发布到 R2.8.3。\n")
        HISTORY = _tmp
        _hm, _all = history_max()
        ok6 = (_hm == "R2.8.3")
        _detail6 = u"%s（正文里的 R2.9.0 被正确排除）" % (_hm or u"—")
    except Exception as _e:
        _detail6 = u"跑不起来：%s" % _e
    finally:
        HISTORY = _old_h
        if _tmp and os.path.exists(_tmp):
            try:
                os.remove(_tmp)
            except Exception:
                pass
    print(u"案例6 正文提到更高版本不算历史：%s%s"
          % (u"过" if ok6 else u"不合格", (u" " + _detail6) if ok6 else (u" " + _detail6)))
    return 0 if (ok1 and ok2 and ok3 and ok4 and ok5 and ok6) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 唯一版本源 %s · 铁律 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        print(u"")
        print(u"当前：技能版本 %s｜工作流 %s" % (SKILL_VERSION, WORKFLOW_VERSION))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--get" in sys.argv:
        want = "skill"
        for i, a in enumerate(sys.argv):
            if a == "--get" and i + 1 < len(sys.argv):
                want = sys.argv[i + 1]
        if want == "workflow":
            print(WORKFLOW_VERSION)
        elif want == "self":
            print(VERSION)
        else:
            print(SKILL_VERSION)
        return 0

    r = check()
    if "--json" in sys.argv:
        print(json.dumps(r, ensure_ascii=False, sort_keys=True))
        return 0 if r["ok"] else 2

    print(u"=== edu-tutor 唯一版本源 %s ===" % VERSION)
    print(u"技能版本：%s（工作流 %s）" % (r["skill_version"], r["workflow_version"]))
    print(u"历史最高：%s（版本沿革共记录 %d 个版本）"
          % (r["history_max"] or u"—", r["history_count"]))
    print(u"")
    print(u"脚本版本（只判不低于基线）：")
    for name, base in sorted(r["baseline"].items()):
        got = r["scripts"].get(name) or u"—"
        flag = u""
        if got and got != u"—":
            c = cmpver(got, base)
            flag = u"✓" if c >= 0 else u"✗ 低于基线"
        print(u"  %-8s %-6s 基线 %-5s %s" % (name, got, base, flag))
    print(u"")
    if r["issues"]:
        print(u"结论：发现 %d 处不一致" % len(r["issues"]))
        for x in r["issues"]:
            print(u"  - " + x)
        print(u"")
        print(u"注意：遇到「版本低于基线」，唯一正确动作是把脚本升到新版本；")
        print(u"      把版本号改回旧值让检查通过，属重大缺陷（V2）。")
        return 2
    print(u"结论：文档、脚本、自检引用同一版本源，一致。")
    if r["warn"]:
        print(u"")
        print(u"提示（不影响合格）：")
        for x in r["warn"]:
            print(u"  - " + x)
    print(u"")
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return 0


if __name__ == "__main__":
    sys.exit(main())