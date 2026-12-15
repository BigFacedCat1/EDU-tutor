# -*- coding: utf-8 -*-
"""edu-tutor 版本归档（冷热分层边界校验与归档索引）
VERSION: R2（R2.6.38，2026-12-15）

它解决什么：
  系统随版本不断升级，历史口令、历史流水、旧版包若都堆在运行时会读取的热区，
  文件会越来越大、并可能被读进上下文耗 token。这个脚本把「热区只留当前版本、
  历史进冷区 archive」的边界固定下来并可机器校验，不靠肉眼。

冷热分层：
  热区（运行时读取）：SKILL.md、references、assets、scripts；只保留当前版本说明。
  冷区（默认不主动读取）：archive/——版本沿革、增长流水-历史、冷区说明。
  旧安装包（zip）不进技能目录，放在项目工作区 版本归档/旧版包。

能力边界（必须说清）：
  本脚本不做破坏性移动。历史内容的语义归档由 AI 在系统规则窗发「归档旧版本」时执行，
  脚本负责校验边界是否合规、列出已归档版本，给安装自检与升级器当判据。

用法：
  python scripts\\版本归档.py --check            # 校验冷热边界，出结论
  python scripts\\版本归档.py --check --json     # 给升级器/自检读
  python scripts\\版本归档.py --index            # 列出已归档版本
  python scripts\\版本归档.py --rules
  python scripts\\版本归档.py --selftest         # 回归集

退出码：0 边界合规／2 有不合规项／4 冷区结构读不到
"""
import io, os, sys, re

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R2"

RULES = [
    ("A01", "热区只留当前版本：SKILL.md 版本行只写当前版本，历史沿革移入冷区，不在主文件展开"),
    ("A02", "热区 references/edu-tutor-log.md 保留待转正工作区与门槛，已转正历史只留归档指针、不堆历史表"),
    ("A03", "冷区 archive 必备三件：README（冷区说明与 token 边界）、版本沿革、增长流水-历史"),
    ("A04", "冷区默认不主动读取：只有发「查看版本沿革」或排查历史时才 Read，按需 grep 不整目录加载"),
    ("A05", "旧安装包 zip 不进技能目录、不进 git，统一放项目工作区 版本归档/旧版包，只占磁盘不耗 token"),
    ("A06", "本脚本只校验不破坏：不移动不删除文件，把合规结论交给安装自检、升级器与系统规则窗"),
    ("A07", "版本源唯一：scripts/版本.py 的 SKILL_VERSION 是唯一版本来源，SKILL 版本行必须等于它；版本号只升不降"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ARCHIVE = os.path.join(ROOT, "archive")
SKILL = os.path.join(ROOT, "SKILL.md")
HOTLOG = os.path.join(ROOT, "references", "edu-tutor-log.md")

COLD_FILES = ["README.md", "版本沿革.md", "增长流水-历史.md"]
# 已归档到冷区、热区不应再出现的历史特征串
HOT_FORBIDDEN = [u"初始建包", u"R2.6.35 定防呆", u"R2.6.34 触发必须带技能名"]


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


def current_version(text):
    m = re.search(r"技能版本[^：]*：\s*(R[0-9.]+)", text)
    return m.group(1) if m else u""


def check():
    issues = []
    skill_txt = rd(SKILL)
    log_txt = rd(HOTLOG)
    if not skill_txt:
        return None, [u"读不到 SKILL.md"]
    cur = current_version(skill_txt)
    if not cur:
        issues.append(u"SKILL.md 未识别到当前技能版本号")

    # 冷区三件
    for name in COLD_FILES:
        p = os.path.join(ARCHIVE, name)
        if not os.path.isfile(p):
            issues.append(u"冷区缺文件：archive/%s" % name)

    # 冷区版本沿革含当前版本
    hist = rd(os.path.join(ARCHIVE, "版本沿革.md"))
    if hist and cur and cur not in hist:
        issues.append(u"版本沿革未收录当前版本 %s" % cur)

    # 热区 log 含归档指针、不含历史表
    if u"archive/" not in log_txt or u"增长流水-历史" not in log_txt:
        issues.append(u"热区 log 缺少指向冷区的归档指针")
    for bad in HOT_FORBIDDEN:
        if bad in skill_txt or bad in log_txt:
            issues.append(u"热区残留历史沿革串：%s" % bad)

    # 版本源唯一（第 48 条）：scripts/版本.py 才是版本出处，SKILL 版本行必须等于它
    vt = rd(os.path.join(HERE, u"版本.py"))
    if not vt:
        issues.append(u"缺 scripts/版本.py（唯一版本源）")
    else:
        m = re.search(r'(?m)^SKILL_VERSION\s*=\s*["\']([^"\']+)["\']', vt)
        const = m.group(1).strip() if m else u""
        if not const:
            issues.append(u"版本.py 读不到 SKILL_VERSION")
        elif cur and const != cur:
            issues.append(u"版本源 SKILL_VERSION=%s 与 SKILL.md 版本行 %s 不一致"
                          % (const, cur))

    return cur, issues


def archived_versions():
    txt = rd(os.path.join(ARCHIVE, "版本沿革.md"))
    return sorted(set(re.findall(u"R2\\.6\\.[0-9]+|R2\\.[0-9]+|R1", txt)))


def run_selftest():
    print(u"=== 版本归档 回归集（%s）===" % VERSION)
    cur, issues = check()
    ok1 = bool(cur)
    print(u"案例1 识别当前版本：%s（%s）" % (u"过" if ok1 else u"不合格", cur or u"未识别"))
    ok2 = isinstance(issues, list) and not issues
    print(u"案例2 冷热边界合规：%s%s" % (u"过" if ok2 else u"不合格",
                                    (u"" if ok2 else u"｜" + u"；".join(issues))))
    vs = archived_versions()
    ok3 = len(vs) > 0
    print(u"案例3 归档索引可列：%s（%d 个版本）" % (u"过" if ok3 else u"不合格", len(vs)))
    return 0 if (ok1 and ok2 and ok3) else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 版本归档 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--index" in sys.argv:
        vs = archived_versions()
        print(u"已归档版本（共 %d 个）：" % len(vs))
        for v in vs:
            print(u"  " + v)
        return 0

    cur, issues = check()
    if issues is None:
        print(u"冷区结构读不到，无法校验：%s" % ARCHIVE)
        return 4

    if "--json" in sys.argv:
        import json
        print(json.dumps({"version": VERSION, "current": cur,
                          "compliant": not issues, "issues": issues,
                          "archived": archived_versions()}, ensure_ascii=False))
        return 0 if not issues else 2

    print(u"=== edu-tutor 版本归档 %s（当前版本 %s）===" % (VERSION, cur or u"未识别"))
    if not issues:
        print(u"冷热边界合规：热区只留当前版本，历史在冷区 archive，默认不主动读取。")
    else:
        print(u"发现 %d 处不合规：" % len(issues))
        for x in issues:
            print(u"  - " + x)
        print(u"处理：在系统规则窗发「归档旧版本」，把对应历史移入冷区后重跑本校验。")
    return 0 if not issues else 2


if __name__ == "__main__":
    sys.exit(main())
