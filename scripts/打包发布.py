# -*- coding: utf-8 -*-
"""edu-tutor 发布打包
VERSION: R2（R2.9.30，2026-12-22；P0-1：以 版本.py 为唯一版本源生成轻量版/完整版 zip，校验安装文档文件名；P2-8：每个包另写同名 .sha256 伴随文件并纳入 --check）
用途：从仓库根生成当前版本的轻量版与完整版安装包，并写 SHA256SUMS 与每包 .sha256。
规则：
  R01 版本号只读 scripts/版本.py 的 SKILL_VERSION，脚本与文件名不写死版本号
  R02 轻量版只含 SKILL.md + references/ + assets/，绝不含 scripts/ 与 archive/
  R03 完整版 = 轻量版内容 + scripts/ + archive/ + packs/ + 根目录安装文件
  R04 包名固定 edu-tutor-<版本>-轻量版.zip / edu-tutor-<版本>-完整版.zip，安装文档必须引用实际文件名
  R05 每个包写 _manifest.json（文件清单+大小+sha256）并在输出目录写 SHA256SUMS.txt；--check 可复核
  R06 每个包另写同名 .sha256 伴随文件（<包名>.sha256，内容为「哈希  包名」），缺失或不匹配即 --check 失败
沉淀（改规则时填）：是什么／哪一次升级／够不够转正
"""
import io
import os
import sys
import json
import hashlib
import zipfile
import tempfile
import shutil

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
RULES = [
    ("R01", "版本号只读 scripts/版本.py 的 SKILL_VERSION，脚本与文件名不写死版本号"),
    ("R02", "轻量版只含 SKILL.md + references/ + assets/，绝不含 scripts/ 与 archive/"),
    ("R03", "完整版 = 轻量版内容 + scripts/ + archive/ + packs/ + 根目录安装文件"),
    ("R04", "包名固定 edu-tutor-<版本>-轻量版.zip / edu-tutor-<版本>-完整版.zip，安装文档必须引用实际文件名"),
    ("R05", "每个包写 _manifest.json（文件清单+大小+sha256）并在输出目录写 SHA256SUMS.txt；--check 可复核"),
    ("R06", "每个包另写同名 .sha256 伴随文件（<包名>.sha256，内容为「哈希  包名」），缺失或不匹配即 --check 失败"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DOC = os.path.join(ROOT, u"安装与升级指令.md")

LIGHT_ITEMS = ["SKILL.md", "references", "assets"]
FULL_EXTRA_ITEMS = ["scripts", "archive", "packs", "README.md", "\u5b89\u88c5\u4e0e\u5347\u7ea7\u6307\u4ee4.md", "LICENSE", "\u4e00\u952e\u5347\u7ea7.bat", "\u4e00\u952e\u5347\u7ea7.sh", "\u4e00\u952e\u5b89\u88c5.bat", "\u4e00\u952e\u5b89\u88c5.sh"]
SKIP_DIRS = {"__pycache__", ".git", "_自检", "学情台账"}
SKIP_EXTS = {".pyc", ".pyo"}


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return default


def skill_version():
    vp = os.path.join(HERE, u"版本.py")
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    try:
        import 版本 as _v
        return str(_v.SKILL_VERSION).strip()
    except Exception:
        with io.open(vp, "r", encoding="utf-8") as f:
            for ln in f:
                s = ln.strip()
                if s.startswith("SKILL_VERSION"):
                    return s.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(u"读不到版本.py 的 SKILL_VERSION")


def pkg_names(ver):
    return (u"edu-tutor-%s-轻量版.zip" % ver, u"edu-tutor-%s-完整版.zip" % ver)


def sha256_file(p):
    h = hashlib.sha256()
    with io.open(p, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def collect_items(items):
    out = []
    for it in items:
        src = os.path.join(ROOT, it)
        if not os.path.exists(src):
            raise SystemExit(u"缺文件/目录：%s" % it)
        if os.path.isfile(src):
            out.append((it.replace("\\", "/"), src))
            continue
        for dp, dns, fns in os.walk(src):
            dns[:] = sorted([d for d in dns if d not in SKIP_DIRS])
            for fn in sorted(fns):
                if os.path.splitext(fn)[1].lower() in SKIP_EXTS:
                    continue
                fp = os.path.join(dp, fn)
                rel = os.path.relpath(fp, ROOT).replace("\\", "/")
                out.append((rel, fp))
    return out


def build_one(zip_path, items, ver, kind):
    entries = collect_items(items)
    manifest = {"version": ver, "kind": kind, "files": []}
    tmp = zip_path + ".tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for rel, fp in entries:
            arc = "edu-tutor/" + rel
            z.write(fp, arc)
            manifest["files"].append({"path": rel, "size": os.path.getsize(fp), "sha256": sha256_file(fp)})
        mb = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        z.writestr("edu-tutor/_manifest.json", mb)
    os.replace(tmp, zip_path)
    return len(entries)


def check_doc_names(ver):
    with io.open(DOC, "r", encoding="utf-8") as f:
        doc = f.read()
    light, full = pkg_names(ver)
    miss = [n for n in (light, full) if n not in doc]
    return miss


def cmd_build(out_dir):
    ver = skill_version()
    miss = check_doc_names(ver)
    if miss:
        raise SystemExit(u"安装与升级指令.md 未引用当前包名：%s" % u"、".join(miss))
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    light, full = pkg_names(ver)
    n1 = build_one(os.path.join(out_dir, light), LIGHT_ITEMS, ver, "light")
    n2 = build_one(os.path.join(out_dir, full), LIGHT_ITEMS + FULL_EXTRA_ITEMS, ver, "full")
    sums = []
    for name in (light, full):
        h = sha256_file(os.path.join(out_dir, name))
        sums.append("%s  %s" % (h, name))
        side = os.path.join(out_dir, name + ".sha256")
        with io.open(side, "w", encoding="utf-8", newline="\n") as f:
            f.write("%s  %s\n" % (h, name))
    sp = os.path.join(out_dir, "SHA256SUMS.txt")
    with io.open(sp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(sums) + "\n")
    print(u"=== edu-tutor 发布打包 R2 ===")
    print(u"技能版本：%s（来源：scripts/版本.py）" % ver)
    print(u"输出目录：%s" % out_dir)
    print(u"轻量版：%s（%d 个文件）" % (light, n1))
    print(u"完整版：%s（%d 个文件）" % (full, n2))
    print(u"校验值：%s（另附每包同名 .sha256）" % sp)
    print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
    print(u"- 是什么：")
    print(u"- 哪一次升级：")
    print(u"- 够不够转正：")
    return 0


def check_zip(zp, ver, kind):
    if not os.path.isfile(zp):
        return [u"缺包：%s" % os.path.basename(zp)]
    issues = []
    with zipfile.ZipFile(zp, "r") as z:
        names = z.namelist()
        if "edu-tutor/_manifest.json" not in names:
            return [u"%s 缺 _manifest.json" % os.path.basename(zp)]
        man = json.loads(z.read("edu-tutor/_manifest.json").decode("utf-8"))
        if man.get("version") != ver:
            issues.append(u"%s 清单版本=%s != %s" % (os.path.basename(zp), man.get("version"), ver))
        real = set(n for n in names if n != "edu-tutor/_manifest.json" and not n.endswith("/"))
        listed = set("edu-tutor/" + x["path"] for x in man.get("files", []))
        if real != listed:
            issues.append(u"%s 文件清单与 zip 不一致" % os.path.basename(zp))
        if kind == "light":
            bad = [n for n in real if n.startswith("edu-tutor/scripts/") or n.startswith("edu-tutor/archive/")]
            if bad:
                issues.append(u"轻量版混入 scripts/archive：%s" % bad[:3])
        else:
            for need in ("edu-tutor/scripts/版本.py", "edu-tutor/archive/版本沿革.md", "edu-tutor/SKILL.md"):
                if need not in real:
                    issues.append(u"完整版缺 %s" % need)
    return issues


def cmd_check(out_dir):
    ver = skill_version()
    light, full = pkg_names(ver)
    issues = []
    miss = check_doc_names(ver)
    if miss:
        issues.append(u"安装文档未引用：" + u"、".join(miss))
    issues += check_zip(os.path.join(out_dir, light), ver, "light")
    issues += check_zip(os.path.join(out_dir, full), ver, "full")
    sp = os.path.join(out_dir, "SHA256SUMS.txt")
    if not os.path.isfile(sp):
        issues.append(u"缺 SHA256SUMS.txt")
    else:
        with io.open(sp, "r", encoding="utf-8") as f:
            lines = [x.strip() for x in f if x.strip()]
        got = dict((x.split("  ", 1)[1], x.split("  ", 1)[0]) for x in lines if "  " in x)
        for name in (light, full):
            p = os.path.join(out_dir, name)
            if os.path.isfile(p) and got.get(name) != sha256_file(p):
                issues.append(u"SHA256 不匹配：%s" % name)
    for name in (light, full):
        p = os.path.join(out_dir, name)
        side = p + ".sha256"
        if not os.path.isfile(side):
            issues.append(u"缺伴随校验值：%s.sha256" % name)
        elif os.path.isfile(p):
            with io.open(side, "r", encoding="utf-8") as f:
                line = f.read().strip()
            parts = line.split("  ", 1)
            if len(parts) != 2 or parts[1] != name or parts[0] != sha256_file(p):
                issues.append(u".sha256 不匹配：%s.sha256" % name)
    print(u"=== edu-tutor 发布包复核 R2 ===")
    print(u"技能版本：%s" % ver)
    if issues:
        for x in issues:
            print(u"[FAIL] " + x)
        return 1
    print(u"通过：%s、%s 与安装文档、SHA256SUMS、每包 .sha256 一致" % (light, full))
    return 0


def cmd_selftest():
    print(u"=== 打包发布 %s · 自测 ===" % VERSION)
    ver = skill_version()
    light, full = pkg_names(ver)
    issues = []
    # case 1: names derive from version source
    if light != u"edu-tutor-%s-轻量版.zip" % ver:
        issues.append("case1 包名未跟版本源")
    print(u"案例1 包名跟版本源：%s（%s / %s）" % (u"过" if not issues else u"不合格", light, full))
    tmp = tempfile.mkdtemp(prefix="edu_pkg_")
    try:
        # build with a temp doc copy? doc is in repo, already updated; build directly
        rc = cmd_build(tmp)
        if rc != 0:
            issues.append("case2 打包失败")
        # case 2: light no scripts
        with zipfile.ZipFile(os.path.join(tmp, light), "r") as z:
            names = z.namelist()
        ok2 = not any("/scripts/" in n or "/archive/" in n for n in names) and "edu-tutor/SKILL.md" in names
        if not ok2:
            issues.append("case2 轻量版边界")
        print(u"案例2 轻量版不含 scripts/archive：%s" % (u"过" if ok2 else u"不合格"))
        # case 3: full includes scripts and archive
        with zipfile.ZipFile(os.path.join(tmp, full), "r") as z:
            names = z.namelist()
        ok3 = "edu-tutor/scripts/版本.py" in names and "edu-tutor/archive/版本沿革.md" in names
        if not ok3:
            issues.append("case3 完整版缺件")
        print(u"案例3 完整版含 scripts/archive：%s" % (u"过" if ok3 else u"不合格"))
        # case 4: check passes
        rc4 = cmd_check(tmp)
        if rc4 != 0:
            issues.append("case4 复核未通过")
        print(u"案例4 --check 通过：%s" % (u"过" if rc4 == 0 else u"不合格"))
        # case 5: sidecar .sha256 exists and matches
        ok5 = True
        for nm in (light, full):
            p = os.path.join(tmp, nm)
            side = p + ".sha256"
            if not os.path.isfile(side):
                ok5 = False
                continue
            with io.open(side, "r", encoding="utf-8") as f:
                line = f.read().strip()
            if line != "%s  %s" % (sha256_file(p), nm):
                ok5 = False
        if not ok5:
            issues.append("case5 伴随校验值缺失或不匹配")
        print(u"案例5 每包 .sha256 伴随校验值：%s" % (u"过" if ok5 else u"不合格"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"结论：%s" % (u"全部通过" if not issues else u"不合格 %d 项" % len(issues)))
    return 0 if not issues else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 打包发布 %s 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return cmd_selftest()
    out = arg("--out", os.path.dirname(ROOT))
    if "--check" in sys.argv:
        return cmd_check(out)
    if "--build" in sys.argv or len(sys.argv) == 1:
        return cmd_build(out)
    print(u"用法：python scripts\\打包发布.py --build [--out DIR] | --check [--out DIR] | --rules | --selftest")
    return 2


if __name__ == "__main__":
    sys.exit(main())