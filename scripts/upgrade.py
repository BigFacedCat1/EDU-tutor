# -*- coding: utf-8 -*-
"""英文名入口：等同 scripts/覆盖升级.py
VERSION: R1（2026-12-13）

为什么要有它：Windows 的 .bat 在 cmd + chcp 65001 下把中文文件名传给 Python 会变成
????.py，导致「找不到文件」。所以一键升级.bat 只调这个纯 ASCII 名字的入口，
它再把参数原样转给 覆盖升级.py。两边逻辑只有一份，不存在不同步。
"""
import os, sys, runpy

here = os.path.dirname(os.path.abspath(__file__))
target = os.path.join(here, u"覆盖升级.py")
if not os.path.exists(target):
    print("[停] 缺 scripts/覆盖升级.py，包不完整。")
    sys.exit(5)
sys.argv[0] = target
runpy.run_path(target, run_name="__main__")
