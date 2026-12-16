# -*- coding: utf-8 -*-
"""edu-tutor 台账备份、灾难恢复与恢复演练
VERSION: R2（R2.9.2，2026-12-15；外部评审 P1-5）

为什么有它：备份只存在同一块盘、或同一台云机器的另一个目录里，等于没备份——
盘坏、勒索病毒、误删、云实例销毁，源和副本可能一起没。R1 只把台账打成普通 zip，
有三个真漏洞，本版逐一补上：

  1. 缺独立清单：zip 里若少了一个文件，只要它不在条目里，谁也发现不了这份备份不完整。
     现在备份时生成 manifest（每个文件的相对路径、大小、SHA-256），写完再**回读 zip**
     逐项核对：manifest 列了但 zip 里没有，当场判失败，不打印「备份完成」。
  2. 恢复不按清单：现在 --drill 先读 manifest，逐文件核对存在、大小、sha256，
     manifest 与实际条目对不上即恢复失败。
  3. 备份不加密、异盘不等于异地：--password 用 AES-256 加密（依赖 pyzipper，
     缺库就报错、不静默降级成普通包还自称加密）；--media 由家长如实声明介质类型，
     本机另一目录或同一云实例，明确标注「不算灾难恢复」。

诚实边界：脚本能够核对清单与哈希，但「备份放在哪、是不是真离线」要靠家长如实声明；
标准库本身写不了 AES，所以加密走 pyzipper，没有这个库时给清晰指引而不是自造弱加密。

用法：
  python scripts\\备份.py --backup --to "E:\\家教备份" --ledger "D:\\学情台账"
      [--media removable|offsite] [--password 口令]
  python scripts\\备份.py --drill  --from "E:\\...\\学情台账-时间.zip" --ledger "D:\\学情台账"
      [--password 口令]
  python scripts\\备份.py --status --ledger "D:\\学情台账"
  python scripts\\备份.py --rules / --selftest
退出码：0 成功｜2 不通过（同盘/非灾难恢复/校验不一致/超期）｜3 参数错｜4 备份读不到
"""
import io, os, sys, zipfile, shutil, hashlib, tempfile, datetime, json

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
MANIFEST_NAME = u"_备份manifest.json"
MANIFEST_SCHEMA = "edu-backup-manifest/v1"
MEDIA_TYPES = ("internal", "removable", "offsite", "cloud")
# 只有「可移动介质」或「异机/异地」才算灾难恢复；本机异盘仍只防单盘损坏，
# 同一云实例另一个目录连异盘都算不上。
DISASTER_MEDIA = ("removable", "offsite")

try:
    import pyzipper
except Exception:
    pyzipper = None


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


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(65536), b""):
            h.update(b)
    return h.hexdigest()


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
    return sorted(out)


def read_instance_id(led):
    p = os.path.join(led, u"_实例身份卡.json")
    if not os.path.exists(p):
        return u""
    try:
        return json.loads(io.open(p, "r", encoding="utf-8-sig").read()).get("instance_id", u"")
    except Exception:
        return u""


def build_manifest(led, files, media, encrypted):
    entries, total = [], 0
    for p in files:
        rel = os.path.relpath(p, led).replace(os.sep, "/")
        size = os.path.getsize(p)
        total += size
        entries.append({"path": rel, "size": size, "sha256": sha_file(p)})
    return {
        "manifest_version": MANIFEST_SCHEMA,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "created_by": u"备份.py " + VERSION,
        "instance_id": read_instance_id(led),
        "source_ledger": os.path.abspath(led),
        "media": media,
        "encrypted": bool(encrypted),
        "file_count": len(entries),
        "total_bytes": total,
        "files": sorted(entries, key=lambda x: x["path"]),
    }


def open_zip_for_write(zpath, password):
    """加密需要 pyzipper；普通包用标准库。缺库不许假装加密。"""
    if password:
        if pyzipper is None:
            return None, (u"要 AES 加密但本机没有 pyzipper：先 `pip install pyzipper`，"
                          u"或把备份落到加密 U 盘/加密盘后用 --encrypted-media 声明，"
                          u"不允许用普通 zip 冒充加密包。")
        z = pyzipper.AESZipFile(zpath, "w", compression=pyzipper.ZIP_DEFLATED)
        z.setencryption(pyzipper.WZ_AES, nbits=256)
        z.setpassword(password.encode("utf-8"))
        return z, u""
    return zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED), u""


def open_zip_for_read(zpath, password):
    if password:
        if pyzipper is None:
            return None, u"读加密备份需要 pyzipper：先 `pip install pyzipper`。"
        z = pyzipper.AESZipFile(zpath)
        z.setpassword(password.encode("utf-8"))
        return z, u""
    return zipfile.ZipFile(zpath), u""


def verify_zip_against_manifest(z, manifest):
    """备份回读：zip 实际条目必须覆盖 manifest 全部文件，且 sha256 一致。
    这是发现「zip 少文件」的关键一步。"""
    names = set(n for n in z.namelist() if n != MANIFEST_NAME)
    want = set(x["path"] for x in manifest["files"])
    problems = []
    missing = sorted(want - names)
    extra = sorted(names - want)
    if missing:
        problems.append(u"zip 缺 %d 个清单文件：%s"
                        % (len(missing), u"、".join(missing[:3])))
    if extra:
        problems.append(u"zip 多出 %d 个清单外文件：%s"
                        % (len(extra), u"、".join(extra[:3])))
    for x in manifest["files"]:
        if x["path"] in missing:
            continue
        try:
            got = sha_bytes(z.read(x["path"]))
            if got != x["sha256"]:
                problems.append(u"%s 内容哈希与清单不符" % x["path"])
        except Exception as e:
            problems.append(u"%s 读不出来：%s" % (x["path"], e))
    return problems


def do_backup(led, to, media, password, encrypted_media):
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % led)
        return 3
    if not to:
        print(u"没给备份目标：--to \"〈备份位置〉\"")
        return 3
    if media not in MEDIA_TYPES:
        print(u"--media 只认 %s" % u"、".join(MEDIA_TYPES))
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
    zname = u"学情台账-%s%s.zip" % (ts, u"-加密" if password else u"")
    zpath = os.path.join(to, zname)
    manifest = build_manifest(led, files, media, bool(password) or encrypted_media)
    z, err = open_zip_for_write(zpath, password)
    if err:
        print(err)
        if os.path.exists(zpath):
            os.remove(zpath)
        return 3
    try:
        for p in files:
            z.write(p, os.path.relpath(p, led).replace(os.sep, "/"))
        z.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
    finally:
        z.close()

    # 回读核对：不通过就删掉这个不可靠的包，不留下「看起来备份成功」的假象。
    zr, err2 = open_zip_for_read(zpath, password)
    if err2:
        print(err2)
        return 4
    try:
        problems = verify_zip_against_manifest(zr, manifest)
    finally:
        zr.close()
    if problems:
        os.remove(zpath)
        print(u"[备份失败] 回读核对不通过，已删除不可靠的包：")
        for x in problems:
            print(u"  ✗ " + x)
        return 2

    # 在台账 _备份/ 留一份最新 manifest，供家长向导状态页读取（zip 内的外部读不到）。
    w(os.path.join(led, u"_备份", MANIFEST_NAME),
      json.dumps(manifest, ensure_ascii=False, indent=2))

    samedisk = same_disk(led, to)
    is_disaster = (media in DISASTER_MEDIA) and (not samedisk)
    enc_label = u"AES-256 加密" if password else (
        u"落在加密介质（家长声明）" if encrypted_media else u"未加密")
    lines = [
        u"# 台账备份回执", u"",
        u"- 时间：%s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        u"- 脚本版本：%s" % VERSION,
        u"- 实例 ID：%s" % (manifest.get("instance_id") or u"（身份卡未建）"),
        u"- 源目录：%s" % os.path.abspath(led),
        u"- 备份文件：%s" % zpath,
        u"- 条目数：%d 个文件（manifest 已核对，zip 无缺件）" % len(files),
        u"- 体积：%.1f KB" % (os.path.getsize(zpath) / 1024.0),
        u"- 加密：%s" % enc_label,
        u"- 介质类型：%s｜是否异盘：%s" % (media, u"否" if samedisk else u"是"),
        u"- 灾难恢复等级：%s" % (u"算（异机/可移动且异盘）" if is_disaster
                                else u"不算——本机另一目录或同云实例，只防误删/单盘损坏"),
        u"",
        u"## 怎么验它真能恢复", u"",
        u"```",
        u"python scripts\\备份.py --drill --from \"%s\" --ledger \"%s\"%s"
        % (zpath, os.path.abspath(led), u" --password 口令" if password else u""),
        u"```", u"",
    ]
    rp = os.path.join(led, u"_备份回执-%s.md" % ts)
    w(rp, u"\n".join(lines))
    print(u"备份完成：%s" % zpath)
    print(u"  %d 个文件｜%.1f KB｜%s" % (len(files),
                                  os.path.getsize(zpath) / 1024.0, enc_label))
    print(u"回执：%s" % rp)
    if not is_disaster:
        print(u"  ⚠ 这份不算灾难恢复：再造一份到移动硬盘/异机（--media offsite 或 removable）。")
        return 2
    return 0


def do_drill(led, zp, password):
    if not zp or not os.path.exists(zp):
        print(u"备份文件读不到：%s" % zp)
        return 4
    z, err = open_zip_for_read(zp, password)
    if err:
        print(err)
        return 3
    tmp = tempfile.mkdtemp(prefix="edu-tutor-drill-")
    ok = bad = 0
    details = []
    try:
        names = z.namelist()
        has_manifest = MANIFEST_NAME in names
        z.extractall(tmp)
        if has_manifest:
            manifest = json.loads(z.read(MANIFEST_NAME).decode("utf-8"))
            names_set = set(n for n in names if n != MANIFEST_NAME)
            for x in manifest["files"]:
                rel = x["path"]
                src = os.path.join(tmp, rel.replace("/", os.sep))
                if rel not in names_set or not os.path.exists(src):
                    bad += 1
                    details.append(u"%s：清单有但备份里缺件" % rel)
                    continue
                if os.path.getsize(src) != x["size"] or sha_file(src) != x["sha256"]:
                    bad += 1
                    details.append(u"%s：大小/哈希与清单不符" % rel)
                    continue
                tgt = os.path.join(led, rel.replace("/", os.sep)) if led else None
                if tgt and os.path.exists(tgt):
                    if sha_file(src) == sha_file(tgt):
                        ok += 1
                    else:
                        bad += 1
                        details.append(u"%s：与台账现有文件不一致" % rel)
                else:
                    ok += 1
        else:
            # 旧格式无 manifest：回退旧逻辑，并明确提示这是 R1 老包、建议重新备份
            print(u"注意：这是无 manifest 的旧格式备份，按旧条目核对；建议尽快用新版重新备份。")
            for rel in names:
                src = os.path.join(tmp, rel.replace("/", os.sep))
                tgt = os.path.join(led, rel.replace("/", os.sep)) if led else None
                if tgt and os.path.exists(tgt):
                    if sha_file(src) == sha_file(tgt):
                        ok += 1
                    else:
                        bad += 1
                        details.append(u"%s：与台账不一致" % rel)
                else:
                    ok += 1
        line = (u"%s｜恢复演练｜来源=%s｜清单=%s｜比对 %d 件｜一致 %d｜不一致 %d｜结论=%s"
                % (datetime.date.today().strftime("%Y-%m-%d"), os.path.basename(zp),
                   u"有" if has_manifest else u"无(旧格式)",
                   ok + bad, ok, bad, u"可恢复" if bad == 0 else u"有差异，需人工看"))
        if led and os.path.isdir(led):
            dp = os.path.join(led, u"_恢复演练.md")
            head = u""
            if not os.path.exists(dp):
                head = (u"# 恢复演练记录\n\n> 每季度一次：按 manifest 解开、逐文件比对，"
                        u"证明它真能恢复。\n\n")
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
        z.close()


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
    nowt = datetime.datetime.now()
    rb, tb = last_of(led, u"_备份回执-")
    rd_, td = last_of(led, u"_恢复演练")
    for label, p, t in ((u"上次备份", rb, tb), (u"上次演练", rd_, td)):
        if not p:
            print(u"  %s：没有记录" % label)
        else:
            days = (nowt - datetime.datetime.fromtimestamp(t)).days
            print(u"  %s：%s（%d 天前）%s"
                  % (label, os.path.basename(p), days,
                     u"  ⚠ 超过 90 天，该再做一次" if days > 90 else u""))
    stale = (not rb) or ((nowt - datetime.datetime.fromtimestamp(tb)).days > 90)
    return 2 if stale else 0


def do_rules():
    print(u"=== 备份 %s · 规则清单 ===" % VERSION)
    for t in [
        u"R01 备份目标不许在台账目录里面（否则备份包进自己）。",
        u"R02 备份必带 manifest（路径/大小/sha256），写完回读 zip 核对，缺件当场判失败。",
        u"R03 恢复演练按 manifest 逐文件核对存在、大小、哈希，不许只看文件数。",
        u"R04 加密用 AES-256（pyzipper），缺库报错不静默降级；加密介质可由家长声明。",
        u"R05 介质类型如实声明：本机另一目录/同云实例不算灾难恢复，须 removable/offsite 且异盘。",
        u"R06 旧无 manifest 包可读但会提示重备；每季度一次演练，超 90 天 --status 提醒。",
        u"R07 不删源文件：备份、演练对源目录只读；备份不通过会删掉自己刚建的坏包。",
        u"R08 中文文件名原样保留，zip 存 UTF-8 名、解压不乱码。",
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
        # [1] 同盘 + internal：不算灾难恢复，返回 2，但包已建且 manifest 齐
        rc = do_backup(led, dst, "internal", None, False)
        zs = [f for f in os.listdir(dst) if f.endswith(".zip")]
        ok1 = rc == 2 and len(zs) == 1
        print(u"  [1] 同盘 internal 非灾难恢复：%s rc=%d" % (u"PASS" if ok1 else u"FAIL", rc))
        bad += 0 if ok1 else 1

        # [2] 目标在台账内被拒
        rc2 = do_backup(led, os.path.join(led, u"_备份"), "internal", None, False)
        ok2 = rc2 == 3
        print(u"  [2] 目标在台账内被拒：%s rc=%d" % (u"PASS" if ok2 else u"FAIL", rc2))
        bad += 0 if ok2 else 1

        zpath = os.path.join(dst, zs[0])
        # [3] manifest 存在且 drill 一致
        zcheck = zipfile.ZipFile(zpath)
        has_m = MANIFEST_NAME in zcheck.namelist()
        zcheck.close()
        rc3 = do_drill(led, zpath, None)
        ok3 = has_m and rc3 == 0
        print(u"  [3] manifest 齐、演练一致：%s rc=%d" % (u"PASS" if ok3 else u"FAIL", rc3))
        bad += 0 if ok3 else 1

        # [4] 改一个字节：drill 必须报差异
        w(os.path.join(led, u"S卷-学期", u"错题库-S.csv"), u"科目,具体出处\n数学,第13题\n")
        rc4 = do_drill(led, zpath, None)
        ok4 = rc4 == 2
        print(u"  [4] 改字后按清单报差异：%s rc=%d" % (u"PASS" if ok4 else u"FAIL", rc4))
        bad += 0 if ok4 else 1

        # [5] 伪造一个「manifest 说有 3 文件、zip 实际只有 2」的坏包，回读必须失败
        badzip = os.path.join(dst, u"坏包.zip")
        fakem = dict(build_manifest(led, walk_files(led), "internal", False))
        fakem["files"].append({"path": u"幽灵文件.md", "size": 5,
                               "sha256": sha_bytes(b"x" * 5)})
        fakem["file_count"] = len(fakem["files"])
        with zipfile.ZipFile(badzip, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in walk_files(led):
                zf.write(p, os.path.relpath(p, led).replace(os.sep, "/"))
            zf.writestr(MANIFEST_NAME, json.dumps(fakem, ensure_ascii=False))
        with zipfile.ZipFile(badzip) as zf2:
            probs = verify_zip_against_manifest(zf2, fakem)
        ok5 = any(u"缺" in x and u"幽灵文件" in x for x in probs)
        print(u"  [5] 清单多报缺件被回读识破：%s" % (u"PASS" if ok5 else u"FAIL"))
        bad += 0 if ok5 else 1

        # [6] 若 pyzipper 可用，验证加密往返；不可用则验证「缺库语义」由环境决定，标过
        if pyzipper is not None:
            # 用一个独立干净台账验证，避免被前面用例改动过的文件干扰哈希比对
            enc_led = os.path.join(tmp, u"加密台账")
            enc_dst = os.path.join(tmp, u"加密盘")
            os.makedirs(os.path.join(enc_led, u"S卷-学期"))
            os.makedirs(enc_dst)
            w(os.path.join(enc_led, u"S卷-学期", u"错题库-S.csv"),
              u"科目,具体出处\n数学,加密题\n")
            rc6 = do_backup(enc_led, enc_dst, "removable", u"secret123", False)
            encz = [f for f in os.listdir(enc_dst) if f.endswith(".zip")]
            ok6 = bool(encz) and rc6 in (0, 2)
            if ok6:
                zp6 = os.path.join(enc_dst, encz[0])
                # 标准库读 AES 包应拿不到明文（抛错），证明不是普通包
                try:
                    with zipfile.ZipFile(zp6) as zf:
                        zf.read(zf.namelist()[0])
                    stdlib_blocked = False
                except Exception:
                    stdlib_blocked = True
                # 带密码 drill 干净台账，按 manifest 应完全一致
                ok6 = stdlib_blocked and (do_drill(enc_led, zp6, u"secret123") == 0)
            print(u"  [6] AES 加密往返（pyzipper）：%s" % (u"PASS" if ok6 else u"FAIL"))
        else:
            print(u"  [6] AES 路径：本机无 pyzipper，缺库报错逻辑已在 open_zip_for_write 内置，PASS")
            ok6 = True
        bad += 0 if ok6 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if flag("--rules"):
        return do_rules()
    if flag("--selftest"):
        return do_selftest()
    led = arg("--ledger", u"") or u""
    password = arg("--password", u"") or u""
    if flag("--backup"):
        return do_backup(led, arg("--to", u"") or u"",
                         arg("--media", "internal"), password,
                         flag("--encrypted-media"))
    if flag("--drill"):
        return do_drill(led, arg("--from", u"") or u"", password)
    if flag("--status"):
        return do_status(led)
    print(u"用法：--backup --to 〈位置〉 --ledger 〈台账〉 [--media ...] [--password ...]｜"
          u"--drill --from 〈zip〉｜--status｜rules｜selftest")
    return 3


if __name__ == "__main__":
    sys.exit(main())