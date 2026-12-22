# -*- coding: utf-8 -*-
"""edu-tutor 一键安装（ASCII 入口，供 bat/sh 调用）
VERSION: R1（R2.9.31）
只做三件事：找 Python 由 bat/sh 负责；缺 --ledger 时问家长台账目录；
补 --inst 后原样转给 scripts/安装编排.py（逻辑只有一份）。
"""
import io, os, sys, runpy

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TARGET = os.path.join(HERE, u"安装编排.py")


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def main():
    if "--rules" in sys.argv:
        print(u"=== 安装入口 %s · 规则 ===" % VERSION)
        print("I01  只转调 scripts/安装编排.py，不复制安装逻辑")
        print("I02  未传 --ledger 时交互询问包外台账目录；不把台账放进技能目录")
        print("I03  始终显式补 --inst，Linux 与 Windows 同一守卫")
        return 0
    if not os.path.isfile(TARGET):
        print(u"[停] 缺 scripts/安装编排.py，包不完整。")
        return 5
    args = list(sys.argv[1:])
    if not any(a == "--ledger" or a.startswith("--ledger=") for a in args) and not any(
            a in ("--status", "--reset", "--dry-run", "-h", "--help") for a in args):
        print(u"=== 大脸猫学习工具 · 一键安装 ===")
        print(u"请先准备一个包外的台账目录（不要放在技能文件夹里），例如 D:\\孩子学习\\学情台账。")
        try:
            led = input(u"台账目录（直接回车退出）：").strip().strip('"')
        except Exception:
            led = ""
        if not led:
            print(u"未提供台账目录，已退出。")
            return 4
        args = ["--ledger", os.path.abspath(os.path.expanduser(led))] + args
    if not any(a == "--inst" or a.startswith("--inst=") for a in args):
        args = ["--inst", ROOT] + args
    sys.argv = [TARGET] + args
    runpy.run_path(TARGET, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
