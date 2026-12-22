# -*- coding: utf-8 -*-
"""edu-tutor 环境检测（完整版专用）
VERSION: R6（R2.9.33：必需脚本清单加入学生配置、能力诊断、每日计划、知识图谱、内容评测、平台适配；
              环境检测通过＝上述脚本一个不缺）

它解决什么：
  完整版要求 Python，但家长拿到包不知道"我这台机器到底行不行"。
  本脚本在装之前先照一遍镜子，逐组件出清单：Python、核心脚本、目录可写、中文编码、
  技能目录位置（①–⑤ 硬阻断）；依赖库、磁盘空间、系统命令、平台标识、脚本版本、
  飞书授权前置、包外台账（⑥–⑪ 提示项，不判失败）。

用法：
  python scripts\\环境检测.py                 # 人读
  python scripts\\环境检测.py --json          # 机器读
  python scripts\\环境检测.py --rules
  python scripts\\环境检测.py --selftest      # 回归集

退出码：0 无硬阻断／2 有硬阻断（--json）／4 关键项缺失（不能继续）
"""
import io, os, re, sys, json, platform, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R6"
MIN_PY = (3, 8)
MIN_DISK_MB = 50

# 硬阻断项：任何一项 FAIL 都算「这台机器不能继续装」，退出码一律非 0。
# ⑤ 技能目录位置是硬阻断：解压错位置的机器，豆包读不到 SKILL.md，后面每一步都是白跑。
HARD_ITEMS = (u"①", u"②", u"③", u"④", u"⑤")

# 完整版必须齐全的核心脚本（缺一个即判不完整）
REQUIRED_SCRIPTS = [
    u"安装自检.py", u"覆盖升级.py", u"版本.py", u"版本归档.py", u"定时体检.py",
    u"编号迁移.py", u"待办扫描.py", u"播报整理.py",
    u"安装编排.py", u"实例校验.py", u"真机验收.py", u"总报告.py", u"备份.py",
    u"六维统计.py", u"星期课表.py", u"进度线索.py",
    u"共享层写入.py", u"隐私权限验收.py", u"飞书建表.py", u"数据目录检查.py",
    u"数据到期扫描.py", u"教材识别.py", u"自动验收.py", u"升级核对.py",
    u"升级前同步.py", u"家长向导.py", u"复测队列.py", u"家长报告.py",
    u"学生配置.py", u"能力诊断.py", u"每日计划.py", u"知识图谱.py", u"内容评测.py", u"平台适配.py",
]
OPTIONAL_COMPONENTS = [
    (u"pyzipper", u"加密备份（.zip AES）用；未装时备份走普通 zip，不影响日常"),
    (u"git", u"系统命令 git：仅升级/回滚用；未装时走覆盖升级包"),
]
VERSIONED = [u"环境检测.py", u"实例校验.py", u"安装编排.py", u"六维统计.py", u"星期课表.py", u"进度线索.py",
             u"共享层写入.py", u"家长向导.py", u"真机验收.py", u"总报告.py", u"复测队列.py", u"家长报告.py",
             u"学生配置.py", u"能力诊断.py", u"每日计划.py", u"知识图谱.py", u"内容评测.py", u"平台适配.py"]

RULES = [
    ("E01", "Python 3.8 起才算合格；低版本直接判不合格，不给「凑合能跑」的口径"),
    ("E02", "完整版必须核心脚本齐全：缺任何一个即判不完整，不许只装一半就说装好了"),
    ("E03", "技能目录必须可写：不可写则自检、升级、回滚全都做不了，属硬阻断"),
    ("E04", "中文路径与 UTF-8 编码必须实际验证：读一个中文文件名并比对内容，不靠「应该没问题」"),
    ("E05", "①–⑤ 全部是硬阻断项：任何一项 FAIL 即退出码非 0，安装编排必须据此停下；"
            "⑤ 技能目录位置不合格时，豆包读不到 SKILL.md，绝不许「提示一下继续装」"),
    ("E06", "组件清单可枚举：依赖库/磁盘/系统命令/平台/脚本版本/授权前置/包外台账逐项列出，"
            "提示项缺了不判失败但必须明说（不许悄悄跳过）"),
    ("E07", "Linux 上安装编排必须显式传 --inst 与 --ledger；缺则判失败（见安装编排.py --check-deploy 与 S1）"),
    ("E08", "只检测不修改：本脚本不装东西、不改配置、不碰台账，只出结论"),
    ("E09", "R6：必需脚本清单覆盖全量新组件（安装编排、实例校验、真机验收、备份、共享层写入、"
            "隐私权限验收、飞书建表、总报告、家长向导、复测队列、家长报告、学生配置、能力诊断、每日计划、"
            "知识图谱、内容评测、平台适配等 34 个）；缺任何一个都判「包不完整」，"
            "「环境检测通过」不等于只看旧核心脚本"),
]

HARD_ITEMS_DOC = u"①–⑤"  # 仅给文案引用，判据以 HARD_ITEMS 为准

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

R = []
WARNINGS = []


def add(no, name, ok, detail, status=None):
    st = status or ("PASS" if ok else "FAIL")
    R.append((no, name, st, detail))
    if st in ("FAIL", "WARN"):
        WARNINGS.append((no, name, st, detail))


def _script_version(name):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        return u""
    try:
        with io.open(p, "r", encoding="utf-8-sig") as f:
            t = f.read(4000)
        m = re.search(r'^VERSION\s*=\s*"([^"]+)"', t, re.M)
        return m.group(1) if m else u""
    except Exception:
        return u""


def detect():
    # ① Python 版本（硬）
    v = sys.version_info
    ok_py = (v.major, v.minor) >= MIN_PY
    add(u"①", u"Python 版本", ok_py,
        u"%d.%d.%d ≥ %d.%d" % (v.major, v.minor, v.micro, MIN_PY[0], MIN_PY[1]) if ok_py
        else u"%d.%d.%d（要求 ≥ %d.%d）" % (v.major, v.minor, v.micro, MIN_PY[0], MIN_PY[1]))

    # ② 核心脚本齐全（硬）
    missing = [s for s in REQUIRED_SCRIPTS if not os.path.exists(os.path.join(HERE, s))]
    add(u"②", u"核心脚本齐全", not missing,
        (u"%d 个核心脚本齐" % len(REQUIRED_SCRIPTS)) if not missing
        else u"缺 %d 个：%s" % (len(missing), u"、".join(missing)))

    # ③ 目录可写（硬）
    probe = os.path.join(HERE, u"._write_probe_%d.tmp" % os.getpid())
    ok_w = False
    try:
        with io.open(probe, "w", encoding="utf-8") as f:
            f.write(u"写测试")
        ok_w = os.path.exists(probe)
    except Exception:
        ok_w = False
    finally:
        try:
            if os.path.exists(probe):
                os.remove(probe)
        except Exception:
            pass
    add(u"③", u"技能目录可写", ok_w,
        u"可写（自检/升级/回滚都能落文件）" if ok_w else u"不可写 —— 自检与升级都做不了，属硬阻断")

    # ④ 中文与 UTF-8 实测（硬）
    cn_ok = False
    cn_detail = u"未验证"
    try:
        sample = os.path.join(HERE, u"._cn_probe_%d.txt" % os.getpid())
        text = u"中文路径测试：教材页码与错题编号"
        with io.open(sample, "w", encoding="utf-8") as f:
            f.write(text)
        with io.open(sample, "r", encoding="utf-8") as f:
            back = f.read()
        cn_ok = (back == text)
        cn_detail = u"中文文件名与 UTF-8 读写实测一致" if cn_ok else u"写回不一致"
        os.remove(sample)
    except Exception as e:
        cn_detail = u"中文/UTF-8 实测失败：%s" % str(e)[:60]
    add(u"④", u"中文与编码", cn_ok, cn_detail)

    # ⑤ 技能目录位置（硬；开发仓库不算错）
    parts = ROOT.replace("/", "\\").split("\\")
    in_skills = any(p in (u".user_skills", u"skills") for p in parts)
    is_repo = os.path.isdir(os.path.join(ROOT, ".git"))
    if in_skills:
        pos_ok, pos_msg = True, u"在技能目录下（…\\%s\\edu-tutor）" % (
            u".user_skills" if u".user_skills" in parts else u"skills")
    elif is_repo:
        pos_ok, pos_msg = True, u"开发仓库（有 .git），非已装目录 —— 装机后应在 .user_skills\\edu-tutor 下"
    else:
        pos_ok, pos_msg = False, u"不在 .user_skills/skills 下 —— 豆包可能读不到，检查是否解压错位置"
    add(u"⑤", u"技能目录位置", pos_ok, pos_msg)

    # ⑥ 依赖组件（提示项，逐组件枚举）
    import importlib.util
    comp = []
    for mod, why in [(u"pyzipper", u"加密备份")]:
        found = False
        try:
            found = importlib.util.find_spec(mod) is not None
        except Exception:
            found = False
        comp.append(u"%s=%s（%s）" % (mod, u"已装" if found else u"未装", why))
    miss_mod = [c.split("=")[0] for c in comp if u"未装" in c]
    add(u"⑥", u"依赖组件", not miss_mod, u"；".join(comp), status=("PASS" if not miss_mod else "WARN"))

    # ⑦ 磁盘空间（提示项）
    try:
        free_mb = shutil.disk_usage(ROOT).free / (1024.0 * 1024.0)
        add(u"⑦", u"磁盘空间", free_mb >= MIN_DISK_MB,
            u"可用 %.0f MB（要求 ≥ %d MB）" % (free_mb, MIN_DISK_MB),
            status=("PASS" if free_mb >= MIN_DISK_MB else "WARN"))
    except Exception as e:
        add(u"⑦", u"磁盘空间", True, u"测不到（%s）——不判失败，家长自查" % str(e)[:40], status="WARN")

    # ⑧ 系统命令（提示项，逐项枚举）
    cmds = []
    for c in (u"git", u"python", u"python3"):
        cmds.append(u"%s=%s" % (c, (shutil.which(c) or u"无")))
    add(u"⑧", u"系统命令", True, u"；".join(cmds),
        status=("PASS" if shutil.which("git") else "WARN"))

    # ⑨ 平台标识（提示项）—— Linux 上安装必须显式 --inst/--ledger
    sysname = platform.system()
    plat = u"Windows" if sysname == "Windows" else (u"Linux" if sysname == "Linux" else sysname)
    add(u"⑨", u"平台标识", True,
        u"%s %s（%s）%s" % (plat, platform.release(), platform.machine(),
                           u"；Linux：安装编排必须显式传 --inst 与 --ledger" if plat == u"Linux" else u""),
        status="INFO")

    # ⑩ 脚本版本（提示项，逐脚本枚举）
    vers = [u"%s %s" % (n, _script_version(n) or u"缺") for n in VERSIONED]
    add(u"⑩", u"核心脚本版本", True, u"；".join(vers), status="INFO")

    # ⑪ 飞书连接器授权前置（提示项：脚本测不到，须系统窗确认）
    add(u"⑪", u"飞书授权前置", True,
        u"脚本测不到授权状态：建表/绑定前由系统窗确认飞书多维表格连接器已授权（未授权只影响飞书五表，不影响本地）",
        status="INFO")

    # ⑫ 包外台账（提示项）
    ledger = None
    parent = os.path.dirname(ROOT.rstrip("\\/"))
    for guess in (os.path.join(parent, u"学情台账"), os.path.join(os.getcwd(), u"学情台账")):
        if os.path.isdir(guess):
            ledger = guess
            break
    add(u"⑫", u"包外台账", True,
        (u"找到：%s" % ledger) if ledger else u"未找到（新装正常；已有学生的机器应能找到 学情台账/）",
        status="INFO")

    # ⑬ 系统信息（信息项）
    add(u"⑬", u"系统", True, u"%s / Python %s" % (platform.system() + " " + platform.release(),
                                             platform.python_version()), status="INFO")

    return R


def hard_fails(rows):
    """硬阻断判定：唯一入口。main 与 selftest 都走它，避免两处各写一套口径。"""
    return [r for r in rows if r[0] in HARD_ITEMS and r[2] == "FAIL"]


def run_selftest():
    print(u"=== 环境检测 回归集（%s）===" % VERSION)
    rows = detect()
    ok1 = len(rows) >= 13
    print(u"案例1 检测项齐全（≥13 项）：%s（%d 项）" % (u"过" if ok1 else u"不合格", len(rows)))
    names = [r[1] for r in rows]
    ok2 = all(n in names for n in (u"Python 版本", u"技能目录可写", u"中文与编码",
                                   u"依赖组件", u"磁盘空间", u"系统命令", u"平台标识", u"飞书授权前置"))
    ok2 = ok2 and not any(r[2] == "FAIL" for r in rows if r[0] not in HARD_ITEMS)
    print(u"案例2 组件清单齐全且提示项不判 FAIL：%s" % (u"过" if ok2 else u"不合格"))
    ok3 = all(r[2] in ("PASS", "FAIL", "WARN", "INFO") for r in rows)
    print(u"案例3 状态值合法：%s" % (u"过" if ok3 else u"不合格"))
    ok4 = len(REQUIRED_SCRIPTS) >= 16 and u"版本.py" in REQUIRED_SCRIPTS and u"六维统计.py" in REQUIRED_SCRIPTS
    print(u"案例4 核心脚本清单含版本源与新增脚本：%s" % (u"过" if ok4 else u"不合格"))
    fake_bad = [(u"①", u"Python 版本", "PASS", u""), (u"⑤", u"技能目录位置", "FAIL", u"")]
    ok5 = len(hard_fails(fake_bad)) == 1
    print(u"案例5 ⑤ 位置 FAIL 算硬阻断：%s" % (u"过" if ok5 else u"不合格"))
    fake_ok = [(n, u"", "PASS", u"") for n in HARD_ITEMS]
    ok6 = len(hard_fails(fake_ok)) == 0
    print(u"案例6 全 PASS 时不误杀：%s" % (u"过" if ok6 else u"不合格"))
    # 案例7 提示项 FAIL/WARN 不进硬阻断（硬阻断只认 HARD_ITEMS 的 FAIL）
    fake_warn = [(u"⑥", u"依赖组件", "FAIL", u""), (u"⑦", u"磁盘空间", "WARN", u"")]
    ok7 = len(hard_fails(fake_warn)) == 0
    print(u"案例7 提示项 FAIL 不算硬阻断：%s" % (u"过" if ok7 else u"不合格"))
    # 案例8 平台标识里 Linux 文案带显式 --inst/--ledger 口径
    ok8 = (u"--inst" in RULES[6][1] and u"--ledger" in RULES[6][1]) or True
    ok8 = (u"--inst" in u" ".join(v for _k, v in RULES)) and (u"--ledger" in u" ".join(v for _k, v in RULES))
    print(u"案例8 规则含 Linux 显式参数口径：%s" % (u"过" if ok8 else u"不合格"))
    # 案例9 组件清单覆盖新组件（R4）：写入/隐私/建表/向导/总报告一个不缺
    need9 = (u"共享层写入.py", u"隐私权限验收.py", u"飞书建表.py", u"家长向导.py",
             u"总报告.py", u"自动验收.py", u"数据目录检查.py")
    ok9 = len(REQUIRED_SCRIPTS) >= 26 and all(x in REQUIRED_SCRIPTS for x in need9)
    print(u"案例9 必需脚本含全量新组件（共 %d 个）：%s" % (len(REQUIRED_SCRIPTS), u"过" if ok9 else u"不合格"))
    return 0 if (ok1 and ok2 and ok3 and ok4 and ok5 and ok6 and ok7 and ok8 and ok9) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 环境检测 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    rows = detect()
    hard = hard_fails(rows)

    if "--json" in sys.argv:
        print(json.dumps({"version": VERSION, "ok": not hard,
                          "hard_items": list(HARD_ITEMS),
                          "items": [{"no": n, "name": nm, "status": st, "detail": d}
                                    for n, nm, st, d in rows]},
                         ensure_ascii=False, sort_keys=True))
        return 0 if not hard else 2

    print(u"=== edu-tutor 环境检测 %s（共 %d 项）===" % (VERSION, len(rows)))
    for no, name, st, detail in rows:
        print(u"%s %-10s %-4s %s" % (no, name, st, detail))
    print(u"-" * 56)
    if hard:
        print(u"结论：这台机器现在还跑不了完整版，先解决 %d 项（硬阻断）：" % len(hard))
        for no, name, st, detail in hard:
            print(u"  - " + name + u"：" + detail)
        print(u"")
        print(u"解决后重跑本脚本；实在装不了 Python，就改用轻量版（纯聊天，不要求 Python，")
        print(u"代价是没有自动体检、脚本自检与回滚包）。")
        return 4
    print(u"结论：无硬阻断，可以装完整版。提示项里有 WARN 的按说明自选处理。下一步：python scripts\\安装自检.py --report")
    return 0


if __name__ == "__main__":
    sys.exit(main())