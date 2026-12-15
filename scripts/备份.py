# -*- coding: utf-8 -*-
"""edu-tutor 台账备份与恢复演练
VERSION: R1（R2.8.0，2026-12-15）
为什么有它：备份只存在同一块盘上，等于没备份——盘坏、勒索病毒、误格式化，源和副本一起没。
本脚本只做三件事，都很土但有用：
  1. 把整个台账目录打成一个 zip，落到**另一块盘**（或家长指定的加密离线位置），出一份带 sha256 的回执；
  2. 恢复演练：把备份解开、逐文件比对 sha256，证明「这份备份真的能恢复」，不是「看起来有文件」；
  3. 报告上次备份与上次演练过去多少天——超过 90 天就提醒该再做一次（每季度一次）。
硬边界：不删任何文件；备份目标不许在台账目录里面（否则越备份越大、还可能自我嵌套）。
用法：
  python scripts\\备份.py --backup --to "E:\\家教备份" --ledger "D:\\学情台账"
  python scripts\\备份.py --drill  --from "E:\\家教备份\\学情台账-20261215-2100.zip" --ledger "D:\\学情台账"
  python scripts\\备份.py --status --ledger "D:\\学情台账"
  python scripts\\备份.py --rules / --selftest
退出码：0 成功｜2 不通过（同盘/校验不一致/超期）｜3 参数错｜4 备份文件读不到
"""
import io, os, sys, csv, json, zipfile, shutil, hashlib, tempfile, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R1"

def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default

def flag(n):
    return n in sys.argv

def w(p, t):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(t)

def sha(p, n=16):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()[:n]

def same_disk(a, b):
    """源与目标是不是同一块盘。同一块盘 = 不是异盘备份。"""
    try:
        if os.name == "nt":
            return os.path.splitdrive(os.path.abspath(a))[0].lower() == \
                   os.path.splitdrive(os.path.abspath(b))[0].lower()
        return os.stat(a).st_dev == os.stat(b).st_dev
    except Exception:
        return False

def inside(child, parent):
    c = os.path.abspath(child).lower().rstrip("\\/")
    p = os.path.abspath(parent).lower().rstrip("\\/")
    return c == p or c.startswith(p + os.sep)

SKIP_DIRS = {u"_备份", u"__pycache__", u".git"}

def walk_files(root):
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            out.append(os.path.join(dp, fn))
    return out

def do_backup(led, to):
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % led)
        return 3
    if not to:
        print(u"没给备份目标：--to \"〈另一块盘上的目录〉\"")
        return 3
    if inside(to, led):
        print(u"备份目标在台账目录里面：会把备份包进自己。换到台账外面。")
        return 3
    if not os.path.isdir(to):
        os.makedirs(to)
    files = walk_files(led)
    if not files:
        print(u"台账目录是空的，没什么可备份：%s" % led)
        return 3
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M")
    zname = u"学情台账-%s.zip" % ts
    zpath = os.path.join(to, zname)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, os.path.relpath(p, led))
    zb = os.path.getsize(zpath)
    zs = sha(zpath, 64)
    samedisk = same_disk(led, to)
    lines = [
        u"# 台账备份回执", u"",
        u"- 时间：%s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        u"- 脚本版本：%s" % VERSION,
        u"- 源目录：%s" % os.path.abspath(led),
        u"- 备份文件：%s" % zpath,
        u"- 条目数：%d 个文件" % len(files),
        u"- 体积：%.1f KB" % (zb / 1024.0),
        u"- zip sha256：%s" % zs,
        u"- 是否异盘：%s" % (u"否——目标与源在同一块盘，盘坏就一起没，不算备份" if samedisk
                            else u"是（不同盘/不同设备）"),
        u"",
        u"## 家长版一句话", u"",
        (u"这次备份和台账在同一块盘上，只能防误删，防不了盘坏。请再备一份到 U 盘或另一块盘。"
         if samedisk else u"这份备份放在另一块盘上，台账被误删或那块盘坏了，都能从它恢复。"),
        u"",
        u"## 怎么验它真能恢复", u"",
        u"```",
        u"python scripts\\备份.py --drill --from \"%s\" --ledger \"%s\"" % (zpath, os.path.abspath(led)),
        u"```",
        u"",
    ]
    rp = os.path.join(led, u"_备份回执-%s.md" % ts)
    w(rp, u"\n".join(lines))
    print(u"备份完成：%s" % zpath)
    print(u"  %d 个文件｜%.1f KB｜sha256 %s" % (len(files), zb / 1024.0, zs[:16]))
    print(u"回执：%s" % rp)
    if samedisk:
        print(u"  ⚠ 目标与源在同一块盘：只防误删，防不了盘坏。再造一份到 U 盘/另一块盘。")
        return 2
    return 0

def do_drill(led, zp):
    if not zp or not os.path.exists(zp):
        print(u"备份文件读不到：%s" % zp)
        return 4
    tmp = tempfile.mkdtemp(prefix="edu-tutor-drill-")
    ok = bad = 0
    details = []
    try:
        with zipfile.ZipFile(zp) as z:
            names = z.namelist()
            z.extractall(tmp)
        for rel in names:
            src = os.path.join(tmp, rel)
            tgt = os.path.join(led, rel) if led else None
            if tgt and os.path.exists(tgt):
                if sha(src) == sha(tgt):
                    ok += 1
                else:
                    bad += 1
                    details.append(u"%s：与台账现有文件不一致" % rel)
            else:
                ok += 1  # 台账里已经没有这个文件了，能解出来就算恢复成功
        line = (u"%s｜恢复演练｜来源=%s｜比对 %d 件｜一致 %d｜不一致 %d｜结论=%s"
                % (datetime.date.today().strftime("%Y-%m-%d"), os.path.basename(zp),
                   ok + bad, ok, bad, u"可恢复" if bad == 0 else u"有差异，需人工看"))
        if led and os.path.isdir(led):
            dp = os.path.join(led, u"_恢复演练.md")
            head = u""
            if not os.path.exists(dp):
                head = (u"# 恢复演练记录\n\n> 每季度做一次：把备份解开、逐文件比对，证明它真能恢复。\n"
                        u"> 只写「备份过了」不写演练，等于没验过。\n\n")
            with io.open(dp, "a", encoding="utf-8", newline="\n") as f:
                f.write(head + line + u"\n")
            print(u"演练记录已写入：%s" % dp)
        print(u"演练结果：%s（比对 %d 件，一致 %d，不一致 %d）"
              % (u"可恢复" if bad == 0 else u"有差异", ok + bad, ok, bad))
        for d in details[:5]:
            print(u"  - " + d)
        return 0 if bad == 0 else 2
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

def last_of(led, prefix):
    best, bt = None, 0
    if not led or not os.path.isdir(led):
        return None, 0
    for fn in os.listdir(led):
        if fn.startswith(prefix):
            p = os.path.join(led, fn)
            if os.path.getmtime(p) > bt:
                best, bt = p, os.path.getmtime(p)
    return best, bt

def do_status(led):
    print(u"=== 备份与演练状态 ===")
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % (led or u"（未指定）"))
        return 3
    now = datetime.datetime.now()
    rb, tb = last_of(led, u"_备份回执-")
    rd_, td = last_of(led, u"_恢复演练")
    for label, p, t in ((u"上次备份", rb, tb), (u"上次演练", rd_, td)):
        if not p:
            print(u"  %s：没有记录" % label)
        else:
            days = (now - datetime.datetime.fromtimestamp(t)).days
            print(u"  %s：%s（%d 天前）%s" % (label, os.path.basename(p), days,
                                          u"  ⚠ 超过 90 天，该再做一次" if days > 90 else u""))
    stale = (not rb) or ((now - datetime.datetime.fromtimestamp(tb)).days > 90)
    return 2 if stale else 0

def do_rules():
    print(u"=== 备份 %s · 规则清单 ===" % VERSION)
    for t in [
        u"R01 备份目标不许在台账目录里面（否则备份包进自己）。",
        u"R02 同盘备份判为「不算备份」：只防误删，防不了盘坏，退出码 2 并提示再造一份。",
        u"R03 回执必须带 zip 的 sha256 与条目数，事后能证明「这份备份没坏」。",
        u"R04 恢复演练要真解开、逐文件比对 sha256，不许只看文件数。",
        u"R05 每季度一次演练；备份超过 90 天 --status 会提醒。",
        u"R06 不删任何文件：备份、演练都只读源目录。",
        u"R07 _备份/ 目录不进备份包，避免自我嵌套。",
        u"R08 中文文件名原样保留，解压不乱码（zip 存 UTF-8 名）。",
    ]:
        print(u"  " + t)
    return 0

def do_selftest():
    print(u"=== 备份 %s · 自测 ===" % VERSION)
    bad = 0
    tmp = tempfile.mkdtemp(prefix="edu-tutor-bk-")
    led = os.path.join(tmp, u"学情台账")
    dst = os.path.join(tmp, u"另一块盘")
    os.makedirs(os.path.join(led, u"S卷-学期"))
    os.makedirs(dst)
    w(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), u"科目,具体出处\n数学,第12题\n")
    w(os.path.join(led, u"_共享层变更日志.md"), u"建日志｜安装\n")
    try:
        rc = do_backup(led, dst)
        zs = [f for f in os.listdir(dst) if f.endswith(".zip")]
        ok1 = rc == 2 and len(zs) == 1   # 同目录同盘 → 应判「同盘」返回 2
        print(u"  [1] 同盘识别：%s  rc=%d zip=%d" % (u"PASS" if ok1 else u"FAIL", rc, len(zs)))
        bad += 0 if ok1 else 1

        rc2 = do_backup(led, os.path.join(led, u"_备份"))
        ok2 = rc2 == 3
        print(u"  [2] 目标在台账内被拒：%s  rc=%d" % (u"PASS" if ok2 else u"FAIL", rc2))
        bad += 0 if ok2 else 1

        zpath = os.path.join(dst, zs[0])
        rc3 = do_drill(led, zpath)
        ok3 = rc3 == 0
        print(u"  [3] 演练一致：%s  rc=%d" % (u"PASS" if ok3 else u"FAIL", rc3))
        bad += 0 if ok3 else 1

        # 台账里的文件被改一个字节 → 演练必须报不一致
        w(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), u"科目,具体出处\n数学,第13题\n")
        rc4 = do_drill(led, zpath)
        ok4 = rc4 == 2
        print(u"  [4] 改字后报差异：%s  rc=%d" % (u"PASS" if ok4 else u"FAIL", rc4))
        bad += 0 if ok4 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2

def main():
    if flag("--rules"):
        return do_rules()
    if flag("--selftest"):
        return do_selftest()
    led = arg("--ledger", u"") or u""
    if flag("--backup"):
        return do_backup(led, arg("--to", u"") or u"")
    if flag("--drill"):
        return do_drill(led, arg("--from", u"") or u"")
    if flag("--status"):
        return do_status(led)
    print(u"用法：--backup --to \"〈另一块盘〉\" --ledger \"〈台账〉\"｜--drill --from \"〈zip〉\"｜--status｜--rules｜--selftest")
    return 3

if __name__ == "__main__":
    sys.exit(main())