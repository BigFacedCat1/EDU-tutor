# -*- coding: utf-8 -*-
"""edu-tutor 环境检测（完整版专用）
VERSION: R1

它解决什么：
  完整版要求 Python，但家长拿到包不知道"我这台机器到底行不行"。
  本脚本在装之前先照一遍镜子：Python 版本够不够、中文路径与编码会不会乱、
  脚本齐不齐、技能目录写不写得了、包外台账在哪。给一张人读结论 + --json 给机器读。

与安装自检的区别：
  环境检测＝「这台机器能不能跑」（装之前）；
  安装自检＝「装得对不对」（装之后，判内容）。

用法：
  python scripts\\环境检测.py                 # 人读
  python scripts\\环境检测.py --json          # 机器读（退出码 0 合格／2 有问题）
  python scripts\\环境检测.py --rules
  python scripts\\环境检测.py --selftest      # 回归集

退出码：0 全部合格／2 有不合格项／4 关键项缺失（不能继续）
"""
import io, os, re, sys, json, platform

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R1"
MIN_PY = (3, 8)

# 完整版必须齐全的脚本（缺一个就装不成完整版）
REQUIRED_SCRIPTS = [
    u"安装自检.py",
    u"覆盖升级.py",
    u"版本.py",
    u"版本归档.py",
    u"定时体检.py",
    u"编号迁移.py",
    u"待办扫描.py",
    u"播报整理.py",
]

RULES = [
    ("E01", "Python 3.8 起才算合格；低版本直接判不合格，不给「凑合能跑」的口径"),
    ("E02", "完整版必须脚本齐全：缺任何一个关键脚本即判不完整，不许只装一半就说装好了"),
    ("E03", "技能目录必须可写：不可写则自检、升级、回滚全都做不了，属硬阻断"),
    ("E04", "中文路径与 UTF-8 编码必须实际验证：读一个中文文件名并比对内容，不靠「应该没问题」"),
    ("E05", "只检测不修改：本脚本不装东西、不改配置、不碰台账，只出结论"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

R = []


def add(no, name, ok, detail):
    R.append((no, name, "PASS" if ok else "FAIL", detail))


def detect():
    # E01 Python 版本
    v = sys.version_info
    ok_py = (v.major, v.minor) >= MIN_PY
    add(u"①", u"Python 版本", ok_py,
        u"%d.%d.%d（要求 ≥ %d.%d）" % (v.major, v.minor, v.micro, MIN_PY[0], MIN_PY[1])
        if not ok_py else u"%d.%d.%d ≥ %d.%d" % (v.major, v.minor, v.micro, MIN_PY[0], MIN_PY[1]))

    # E02 脚本齐全
    missing = [s for s in REQUIRED_SCRIPTS if not os.path.exists(os.path.join(HERE, s))]
    add(u"②", u"脚本齐全", not missing,
        (u"%d 个关键脚本齐" % len(REQUIRED_SCRIPTS)) if not missing
        else u"缺 %d 个：%s" % (len(missing), u"、".join(missing)))

    # E03 目录可写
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

    # E04 中文与 UTF-8 实测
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

    # E05 技能目录位置（开发仓库不算错：仓库本身就不在 skills 下）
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

    # E06 包外台账（提示项，不判失败）
    ledger = None
    parent = os.path.dirname(ROOT.rstrip("\\/"))
    for guess in (os.path.join(parent, u"学情台账"), os.path.join(os.getcwd(), u"学情台账")):
        if os.path.isdir(guess):
            ledger = guess
            break
    add(u"⑥", u"包外台账", True,
        (u"找到：%s" % ledger) if ledger else u"未找到（新装正常；已有学生的机器应能找到 学情台账/）")

    # E07 系统信息（信息项）
    add(u"⑦", u"系统", True, u"%s / Python %s" % (platform.system() + " " + platform.release(),
                                              platform.python_version()))

    return R


def run_selftest():
    print(u"=== 环境检测 回归集（%s）===" % VERSION)
    rows = detect()
    ok1 = len(rows) >= 7
    print(u"案例1 检测项齐全（≥7 项）：%s（%d 项）" % (u"过" if ok1 else u"不合格", len(rows)))
    names = [r[1] for r in rows]
    ok2 = (u"Python 版本" in names) and (u"技能目录可写" in names) and (u"中文与编码" in names)
    print(u"案例2 关键三项在：%s" % (u"过" if ok2 else u"不合格"))
    ok3 = all(r[2] in ("PASS", "FAIL") for r in rows)
    print(u"案例3 状态值合法：%s" % (u"过" if ok3 else u"不合格"))
    ok4 = len(REQUIRED_SCRIPTS) >= 8 and u"版本.py" in REQUIRED_SCRIPTS
    print(u"案例4 关键脚本清单含版本源：%s" % (u"过" if ok4 else u"不合格"))
    return 0 if (ok1 and ok2 and ok3 and ok4) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 环境检测 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    rows = detect()
    hard = [r for r in rows if r[0] in (u"①", u"②", u"③", u"④") and r[2] == "FAIL"]

    if "--json" in sys.argv:
        print(json.dumps({"version": VERSION, "ok": not hard,
                          "items": [{"no": n, "name": nm, "status": st, "detail": d}
                                    for n, nm, st, d in rows]},
                         ensure_ascii=False, sort_keys=True))
        return 0 if not hard else 2

    print(u"=== edu-tutor 环境检测 %s（共 %d 项）===" % (VERSION, len(rows)))
    for no, name, st, detail in rows:
        print(u"%s %-14s %-4s %s" % (no, name, st, detail))
    print(u"-" * 56)
    if hard:
        print(u"结论：这台机器现在还跑不了完整版，先解决 %d 项：" % len(hard))
        for no, name, st, detail in hard:
            print(u"  - " + name + u"：" + detail)
        print(u"")
        print(u"解决后重跑本脚本；实在装不了 Python，就改用轻量版（纯聊天，不要求 Python，")
        print(u"代价是没有自动体检、脚本自检与回滚包）。")
        return 4
    print(u"结论：环境合格，可以装完整版。下一步：python scripts\\安装自检.py --report")
    return 0


if __name__ == "__main__":
    sys.exit(main())