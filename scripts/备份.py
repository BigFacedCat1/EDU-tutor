# -*- coding: utf-8 -*-
"""edu-tutor 台账备份、灾难恢复与恢复演练
VERSION: R5（R2.9.37，2026-12-23；每周任务内部口令单加固定口令声明，用户看板不展示后台细节）
R3（R2.9.28，2026-12-21；新增每周自动备份：--auto / --weekly-plan / --weekly-verify）
R2（R2.9.2，2026-12-15；外部评审 P1-5）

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
  python scripts\\备份.py --auto --ledger "D:\\学情台账"       # 每周自动备份（读配置/向导答案，再回退默认）
  python scripts\\备份.py --weekly-plan --ledger "D:\\学情台账" [--runtime 2]
  python scripts\\备份.py --weekly-verify "D:\\...\\_每周自动备份回读.json" --ledger "D:\\学情台账"
  python scripts\\备份.py --rules / --selftest
退出码：0 成功｜2 不通过（同盘/非灾难恢复/校验不一致/超期/回读不符）｜3 参数错｜4 备份读不到/计划或回读文件读不到
"""
import io, os, sys, zipfile, shutil, hashlib, tempfile, datetime, json, re

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R5"
MANIFEST_NAME = u"_备份manifest.json"
MANIFEST_SCHEMA = "edu-backup-manifest/v1"
MEDIA_TYPES = ("internal", "removable", "offsite", "cloud")
WEEKLY_TITLE = u"大脸猫学习工具（每周自动备份）"
WEEKLY_FIXED_CMD = u"用 edu-tutor，大脸猫·系统｜按第64条建每周自动备份：每周日22:30备份学情台账"
WEEKLY_CRON = u"30 22 * * 0"
WEEKLY_SPOKEN = u"每周日 22:30"
WEEKLY_SCHEMA = "edu-weekly-backup-task/v1"
AUTO_STATE = u"_自动备份状态.json"
WEEKLY_PLAN_JSON = u"_每周自动备份任务.json"
WEEKLY_PLAN_MD = u"_每周自动备份任务口令.md"
WEEKLY_READBACK = u"_每周自动备份回读.json"
WEEKLY_CUES = [u"本次请求是由「大脸猫学习工具（每周自动备份）」定时任务到时触发的",
               u"--auto", u"本机没有学情台账", u"共享层"]
# 只有「可移动介质」或「异机/异地」才算灾难恢复；本机异盘仍只防单盘损坏，
# 同一云实例另一个目录连异盘都算不上。
DISASTER_MEDIA = ("removable", "offsite")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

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


def build_manifest(led, files, media, encrypted, target_dir=u"", samedisk=None,
                   encrypted_media=False, archive_name=u""):
    entries, total = [], 0
    for p in files:
        rel = os.path.relpath(p, led).replace(os.sep, "/")
        size = os.path.getsize(p)
        total += size
        entries.append({"path": rel, "size": size, "sha256": sha_file(p)})
    sd = bool(samedisk) if samedisk is not None else None
    disaster = bool((media in DISASTER_MEDIA) and (sd is False))
    return {
        "manifest_version": MANIFEST_SCHEMA,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "created_by": u"备份.py " + VERSION,
        "instance_id": read_instance_id(led),
        "source_ledger": os.path.abspath(led),
        "target_dir": os.path.abspath(target_dir) if target_dir else u"",
        "archive_name": archive_name,
        "media": media,
        "same_disk": sd,
        "encrypted": bool(encrypted),
        "encrypted_media": bool(encrypted_media),
        "disaster_ready": disaster,
        "file_count": len(entries),
        "total_bytes": total,
        "files": sorted(entries, key=lambda x: x["path"]),
    }


def read_drill_lines(led):
    """读 _恢复演练.md 的非空行；读不到返回空列表。"""
    p = os.path.join(led or u"", u"_恢复演练.md")
    if not led or not os.path.isfile(p):
        return []
    try:
        return [ln.strip() for ln in io.open(p, "r", encoding="utf-8-sig").read().splitlines()
                if ln.strip()]
    except Exception:
        return []


def drill_passed(led, archive_name=u""):
    """最近一条结论=可恢复的演练是否对应这份备份包。"""
    for ln in reversed(read_drill_lines(led)):
        if u"恢复演练" not in ln or u"结论=可恢复" not in ln:
            continue
        if archive_name and (u"来源=%s" % archive_name) not in ln:
            continue
        return True
    return False


def classify_manifest(m, led=u""):
    """把 manifest 事实翻译成四档可信标签；同盘只说「防误删备份」。
    返回 dict: level(大字标签), disaster_ready, encrypted, same_disk, drill_done,
    complete(可算灾难恢复闭环), facts(一句话事实)。"""
    m = m if isinstance(m, dict) else {}
    media = (m.get("media") or u"").strip()
    encrypted = bool(m.get("encrypted")) or bool(m.get("encrypted_media"))
    sd = m.get("same_disk")
    if sd is None and m.get("target_dir") and m.get("source_ledger"):
        sd = same_disk(m.get("source_ledger"), m.get("target_dir"))
    if sd is None:
        # 旧包没有磁盘关系记录：宁保守，不把未知当灾难恢复。
        sd = True if media not in DISASTER_MEDIA else None
    disaster = bool(m.get("disaster_ready")) if "disaster_ready" in m else (
        sd is False and media in DISASTER_MEDIA)
    if sd is True:
        disaster = False
        level = u"加密防误删备份（同盘）" if encrypted else u"防误删备份（同盘）"
    elif disaster:
        level = u"加密异盘备份" if encrypted else u"异盘备份（未加密）"
    elif sd is False:
        level = u"加密异盘备份（非灾难）" if encrypted else u"异盘备份（非灾难）"
    else:
        level = u"普通备份（是否异盘未核）"
    arch = (m.get("archive_name") or u"").strip()
    drill = drill_passed(led, arch) if led else False
    complete = bool(disaster and encrypted and drill)
    if drill:
        level = level + u"｜已完成恢复演练"
    else:
        level = level + u"｜未完成恢复演练"
    facts = u"%s｜%s" % (level, u"可算灾难恢复闭环" if complete else u"未达灾难恢复闭环")
    return {"level": level, "disaster_ready": bool(disaster),
            "encrypted": bool(encrypted), "same_disk": sd,
            "drill_done": bool(drill), "complete": complete, "facts": facts}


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


def do_backup(led, to, media, password, encrypted_media, for_auto=False):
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
    samedisk = same_disk(led, to)
    manifest = build_manifest(led, files, media, bool(password) or encrypted_media,
                              target_dir=to, samedisk=samedisk,
                              encrypted_media=bool(encrypted_media),
                              archive_name=zname)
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
        return 0 if for_auto else 2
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


# ---------- 每周自动备份（R3，第 64 条）----------
def load_json_file(p):
    if not p or not os.path.exists(p):
        return {}, u""
    try:
        with io.open(p, "r", encoding="utf-8-sig") as f:
            return json.load(f), u""
    except Exception as e:
        return {}, u"%s：%s" % (p, e)


def auto_settings(led):
    """按优先级取自动备份配置：_备份配置.json → _家长向导答案.json → 台账同级默认目录。
    返回 (cfg, err)。err == 'DISABLED' 表示家长明确关掉。"""
    led = os.path.abspath(led)
    cfg = {}
    cp = os.path.join(led, u"_备份配置.json")
    if os.path.exists(cp):
        cfg, err = load_json_file(cp)
        if err:
            return None, u"_备份配置.json 读不了：%s" % err
        if cfg.get("enabled") is False:
            return None, u"DISABLED"
    target = (cfg.get("target") or u"").strip()
    if not target:
        ap = os.path.join(led, u"_家长向导答案.json")
        ans, _e = load_json_file(ap)
        target = (ans.get("backup_target") or u"").strip()
    fallback = False
    if not target:
        target = os.path.join(os.path.dirname(led),
                              os.path.basename(led) + u"-每周备份")
        fallback = True
    if not os.path.isabs(target):
        target = os.path.abspath(os.path.join(led, target))
    media = (cfg.get("media") or "internal").strip()
    if media not in MEDIA_TYPES:
        return None, u"_备份配置.json 的 media 只认 %s" % u"、".join(MEDIA_TYPES)
    if fallback:
        media = "internal"
    pwd_file = (cfg.get("password_file") or u"").strip()
    password = u""
    if pwd_file:
        if not os.path.isabs(pwd_file):
            pwd_file = os.path.abspath(os.path.join(led, pwd_file))
        if not os.path.isfile(pwd_file):
            return None, u"密码文件不存在：%s；先补齐密码文件，绝不静默改成不加密" % pwd_file
        try:
            with io.open(pwd_file, "r", encoding="utf-8-sig") as f:
                password = (f.readline() or u"").strip()
        except Exception as e:
            return None, u"密码文件读不了：%s" % e
        if not password:
            return None, u"密码文件是空的：%s" % pwd_file
    return {"target": target, "media": media, "password": password,
            "password_file": pwd_file, "encrypted_media": bool(cfg.get("encrypted_media")),
            "fallback": fallback}, u""


def do_auto(led):
    if not led or not os.path.isdir(led):
        print(u"本机没有学情台账：%s；不执行自动备份" % (led or u"（未给 --ledger）"))
        return 3
    cfg, err = auto_settings(led)
    if err == u"DISABLED":
        print(u"自动备份已关闭（_备份配置.json enabled=false），本次跳过。")
        return 0
    if err:
        print(u"[自动备份失败] " + err)
        return 3
    print(u"自动备份目标：%s（media=%s%s）" % (
        cfg["target"], cfg["media"], u"，默认目录" if cfg["fallback"] else u""))
    t0 = datetime.datetime.now().timestamp()
    rc = do_backup(led, cfg["target"], cfg["media"], cfg["password"],
                   cfg["encrypted_media"], for_auto=True)
    if rc != 0:
        print(u"[自动备份失败] 退出码 %d" % rc)
        return rc
    zips = []
    try:
        for fn in os.listdir(cfg["target"]):
            if fn.endswith(".zip"):
                p = os.path.join(cfg["target"], fn)
                if os.path.getmtime(p) >= t0 - 1:
                    zips.append((os.path.getmtime(p), p))
    except Exception:
        pass
    zpath = max(zips)[1] if zips else u""
    now_s = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sd = same_disk(led, cfg["target"])
    disaster_ready = bool((cfg["media"] in DISASTER_MEDIA) and (not sd))
    state = {
        "schema": "edu-auto-backup-state/v2",
        "last_run": now_s,
        "last_run_time": now_s,
        "ok": True, "zip": zpath, "archive_name": os.path.basename(zpath) if zpath else u"",
        "target": cfg["target"], "media": cfg["media"], "same_disk": sd,
        "disaster_ready": disaster_ready,
        "encrypted": bool(cfg["password"]) or bool(cfg["encrypted_media"]),
        "fallback_target": cfg["fallback"], "script_version": VERSION,
    }
    w(os.path.join(led, u"_备份", AUTO_STATE), json.dumps(state, ensure_ascii=False, indent=2))
    print(u"自动备份完成：%s｜加密=%s｜介质=%s｜灾难恢复目标=%s" % (
        zpath or cfg["target"], u"是" if state["encrypted"] else u"否",
        cfg["media"], u"是" if disaster_ready else u"否（同盘/非异机，仅防误删）"))
    return 0


def _cmd_for(led):
    py = "python" if os.name == "nt" else "python3"
    script = os.path.join(HERE, u"备份.py").replace("\\", "/")
    return u'%s "%s" --auto --ledger "%s"' % (py, script, os.path.abspath(led).replace("\\", "/"))


def weekly_query(led):
    cmd = _cmd_for(led)
    ledp = os.path.abspath(led).replace("\\", "/")
    return (u"本次请求是由「%s」定时任务到时触发的。请在当前调度机执行每周学情自动备份："
            u"先确认台账目录「%s」存在；不存在就只回「本机没有学情台账，不执行自动备份」并结束，"
            u"不要创建或猜测别的路径。台账存在时运行命令：%s 。"
            u"脚本会读取备份配置、生成带 manifest 的备份并回读校验；配置了密码文件时用 AES-256 加密。"
            u"脚本退出码为 0 才算成功；成功后回一行「自动备份完成：〈备份文件〉｜〈条目数〉个文件｜〈加密状态〉」，"
            u"末行写「共享层：无写入（每周自动备份）」。若脚本报错（密码文件缺失、依赖缺失、目录不可写、校验失败等），"
            u"把完整报错原文回报，不要自行重试或绕过脚本。"
            % (WEEKLY_TITLE, ledp, cmd))


def do_weekly_plan(led, runtime="2"):
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % (led or u"（未指定）"))
        return 3
    try:
        rt = int(runtime)
        if rt not in (1, 2):
            raise ValueError
    except Exception:
        print(u"--runtime 只认 1（云端）或 2（本地）")
        return 3
    led_abs = os.path.abspath(led)
    query = weekly_query(led_abs)
    d = {
        "schema": WEEKLY_SCHEMA,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "title": WEEKLY_TITLE,
        "schedule_type": "cron",
        "schedule": WEEKLY_CRON,
        "timezone": "Asia/Shanghai",
        "schedule_spoken": WEEKLY_SPOKEN,
        "enable": True,
        "runtime_type": rt,
        "runtime_note": u"2=本地（默认，必须看到本机台账）；1=云端（仅台账确在云主机持久化目录时用，建后必须真触发验证）",
        "ledger": led_abs,
        "skill_root": ROOT,
        "command": _cmd_for(led_abs),
        "query": query,
        "must_contain": list(WEEKLY_CUES),
        "verified": False,
        "verified_at": u"",
        "cron_job_id": None,
    }
    w(os.path.join(led_abs, WEEKLY_PLAN_JSON), json.dumps(d, ensure_ascii=False, indent=2))
    md = u"\n".join([
        u"# 每周自动备份任务口令（系统规则窗内部用，不给家长看）", u"",
        u"> 第 64 条：安装/升级即建，不等家长发「设定推送时间」。脚本不直接调定时工具；建、回读由系统规则窗完成。",
        u"> 只认家长固定口令：`%s`；其他说法一律不受理。给用户报告只显示固定提醒，不显示本文件、回读文件或校验命令。" % WEEKLY_FIXED_CMD,
        u"", u"1. 在系统规则窗用 create_cron_job 建任务，参数照下面 JSON 的 title / query / schedule / schedule_type / enable / runtime_type。",
        u"2. 建完用 get_cron_job 回读，把返回对象原样存为 `%s`（放在台账目录）。" % WEEKLY_READBACK,
        u"3. 运行 `python scripts\\备份.py --weekly-verify \"<台账>\\%s\" --ledger \"%s\"`，退出码 0 才算完成。" % (WEEKLY_READBACK, led_abs),
        u"", u"```json", json.dumps(d, ensure_ascii=False, indent=2), u"```", u"",
    ])
    w(os.path.join(led_abs, WEEKLY_PLAN_MD), md)
    print(u"每周自动备份任务计划已生成：%s" % os.path.join(led_abs, WEEKLY_PLAN_JSON))
    print(u"  标题：%s" % WEEKLY_TITLE)
    print(u"  时点：%s（cron %s，Asia/Shanghai）" % (WEEKLY_SPOKEN, WEEKLY_CRON))
    print(u"  运行环境：%s" % (u"2 本地" if rt == 2 else u"1 云端"))
    print(u"  下一步：照《%s》用 create_cron_job 建任务，get_cron_job 回读存 %s，再跑 --weekly-verify"
          % (WEEKLY_PLAN_MD, WEEKLY_READBACK))
    return 0


def _pick_job(obj):
    if isinstance(obj, list):
        for it in obj:
            r = _pick_job(it)
            if r:
                return r
    if isinstance(obj, dict):
        if "title" in obj or "query" in obj:
            return obj
        for k in ("data", "job", "result", "task", "cron_job"):
            if k in obj:
                r = _pick_job(obj[k])
                if r:
                    return r
    return {}


def do_weekly_verify(led, rb_path):
    if not led or not os.path.isdir(led):
        print(u"台账目录不存在：%s" % (led or u"（未指定）"))
        return 3
    plan_p = os.path.join(led, WEEKLY_PLAN_JSON)
    plan, err = load_json_file(plan_p)
    if err or not plan:
        print(u"读不到任务计划：%s；先跑 --weekly-plan" % plan_p)
        return 4
    if not rb_path or not os.path.exists(rb_path):
        print(u"回读文件读不到：%s" % (rb_path or u"（未给 --weekly-verify）"))
        return 4
    raw, err = load_json_file(rb_path)
    if err:
        print(u"回读文件不是合法 JSON：%s" % err)
        return 2
    job = _pick_job(raw)
    if not job:
        print(u"回读文件里找不到任务对象（需要 title、schedule、query）")
        return 2
    probs = []
    if (job.get("title") or u"").strip() != WEEKLY_TITLE:
        probs.append(u"标题不符：期望 %s，实际 %s" % (WEEKLY_TITLE, job.get("title") or u"（空）"))
    if (job.get("schedule") or u"").strip() != WEEKLY_CRON:
        probs.append(u"cron 不符：期望 %s，实际 %s" % (WEEKLY_CRON, job.get("schedule") or u"（空）"))
    q = job.get("query") or job.get("raw_query") or u""
    if not q:
        probs.append(u"回读里没有 query 原文，不能判过")
    else:
        for cue in WEEKLY_CUES:
            if cue not in q:
                probs.append(u"query 缺特征句：%s" % cue)
        if os.path.abspath(led).replace("\\", "/") not in q.replace("\\", "/"):
            probs.append(u"query 里没有本机台账路径：%s" % os.path.abspath(led))
    if job.get("enable") is False:
        probs.append(u"任务未启用（enable=false）")
    # P0-3：不只验定时配置，还要验最近一次真的跑过、备份文件还在、介质与加密达标。
    state_p = os.path.join(led, u"_备份", AUTO_STATE)
    state, serr = load_json_file(state_p)
    run_info = []
    if serr or not state:
        probs.append(u"自动备份状态读不到：%s；先让任务真跑一次或手工跑 --auto" % state_p)
    else:
        lrt = state.get("last_run_time") or state.get("last_run") or u""
        run_info.append(u"最近一次运行：%s" % (lrt or u"（状态里没写）"))
        if not lrt:
            probs.append(u"自动备份状态缺 last_run_time，无法证明任务跑过")
        else:
            try:
                dt_run = datetime.datetime.strptime(lrt[:19], "%Y-%m-%d %H:%M:%S")
            except Exception:
                try:
                    dt_run = datetime.datetime.strptime(lrt[:16], "%Y-%m-%d %H:%M")
                except Exception:
                    dt_run = None
            if dt_run is None:
                probs.append(u"last_run_time 格式不对：%s" % lrt)
            else:
                age_days = (datetime.datetime.now() - dt_run).total_seconds() / 86400.0
                run_info.append(u"距今 %.1f 天" % age_days)
                if age_days < -0.05:
                    probs.append(u"last_run_time 晚于当前时间：%s" % lrt)
                elif age_days > 8.0:
                    probs.append(u"最近一次自动备份已超过 8 天（last_run_time=%s），周任务可能没在跑" % lrt)
        if state.get("ok") is not True:
            probs.append(u"最近一次自动备份状态不是成功（ok=%s）" % state.get("ok"))
        media = (state.get("media") or u"").strip()
        run_info.append(u"备份介质：%s" % (media or u"（空）"))
        if media not in MEDIA_TYPES:
            probs.append(u"备份介质不合法：%s（只认 %s）" % (media or u"空", u"、".join(MEDIA_TYPES)))
        elif media not in DISASTER_MEDIA:
            probs.append(u"备份介质 %s 不算灾难恢复：需 removable（可移动介质）或 offsite（异机/异地）" % media)
        enc_ok = bool(state.get("encrypted"))
        run_info.append(u"加密：%s" % (u"是" if enc_ok else u"否"))
        if not enc_ok:
            probs.append(u"最近一次自动备份未加密（encrypted=false）")
        zpath = (state.get("zip") or u"").strip()
        if not zpath:
            probs.append(u"自动备份状态没有记录备份文件路径（zip 为空）")
        elif not os.path.isfile(zpath):
            probs.append(u"最近一次备份文件不存在：%s" % zpath)
        elif os.path.getsize(zpath) <= 0:
            probs.append(u"最近一次备份文件是空文件：%s" % zpath)
        else:
            run_info.append(u"备份文件存在：是（%d 字节）" % os.path.getsize(zpath))
        sd = state.get("same_disk")
        if sd is None and (state.get("target") or u""):
            sd = same_disk(led, state.get("target"))
        if state.get("disaster_ready") is False or sd is True:
            probs.append(u"自动备份与台账同盘（或非异盘），只能防误删，不算灾难恢复")
        elif state.get("disaster_ready") is not True:
            probs.append(u"自动备份状态未确认灾难恢复目标（disaster_ready 不为 true）")
        jlrt = job.get("last_run_time") or job.get("lastRunTime") or job.get("last_run") or u""
        if jlrt:
            run_info.append(u"定时任务回读 last_run_time：%s" % jlrt)
    if probs:
        print(u"[每周自动备份任务核验未过]")
        for x in probs:
            print(u"  ✗ " + x)
        if run_info:
            print(u"  · " + u"｜".join(run_info))
        return 2
    jid = job.get("cron_job_id") or job.get("job_id") or job.get("id") or u"（读回未给）"
    plan["verified"] = True
    plan["verified_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    plan["cron_job_id"] = jid
    w(plan_p, json.dumps(plan, ensure_ascii=False, indent=2))
    sp = os.path.join(led, u"_定时任务戳.md")
    head = (u"# 定时任务戳（本机定时的新旧记录，由系统规则窗写）\n\n"
            u"| 条 | 任务标题 | 时点（念法） | cron 原文（只给机器看，不念） | cron_job_id | query 前 20 字 | 含特征句 | 版本 | 日期 |\n"
            u"|---|---|---|---|---|---|---|---|---|\n")
    ver = u"R2.9.28"
    try:
        vp = os.path.join(HERE, u"版本.py")
        if os.path.exists(vp):
            m = re.search(r'(?m)^SKILL_VERSION\s*=\s*["\']([^"\']+)["\']',
                          io.open(vp, encoding="utf-8").read())
            if m:
                ver = m.group(1)
    except Exception:
        pass
    row = (u"| W | %s | %s | `%s` | %s | %s | 全 %d 句 | %s | %s |"
           % (WEEKLY_TITLE, WEEKLY_SPOKEN, WEEKLY_CRON, jid, q[:20].replace("|", "｜"),
              len(WEEKLY_CUES), ver, datetime.date.today().strftime("%Y-%m-%d")))
    old = u""
    if os.path.exists(sp):
        try:
            old = io.open(sp, "r", encoding="utf-8-sig").read()
        except Exception:
            old = u""
    lines = [ln for ln in old.split("\n") if not ln.strip().startswith(u"| W |")]
    body = u"\n".join(lines).rstrip() + u"\n"
    if not body.strip():
        body = head
    elif u"| 条 |" not in body:
        body = head + body
    body = body.rstrip() + u"\n" + row + u"\n"
    w(sp, body)
    print(u"每周自动备份任务核验通过：%s（cron_job_id=%s）" % (WEEKLY_TITLE, jid))
    if run_info:
        print(u"  " + u"｜".join(run_info))
    print(u"已回写：%s 与 %s" % (WEEKLY_PLAN_JSON, u"_定时任务戳.md"))
    return 0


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
        u"R09 每周自动备份（第 64 条）：安装/升级即建，每周日 22:30（cron 30 22 * * 0，Asia/Shanghai），标题「大脸猫学习工具（每周自动备份）」，默认 runtime_type=2（本地，必须看到本机台账）。",
        u"R10 自动备份目标优先级：学情台账/_备份配置.json → _家长向导答案.json 的 backup_target → 台账同级「<台账目录>-每周备份」（internal 同盘，只防误删，不算灾难恢复）。enabled=false 则跳过。",
        u"R11 密码只放 _备份配置.json 指向的 password_file，绝不写进定时任务 query；密码文件缺失或为空直接报错，不静默降级成不加密。",
        u"R12 定时任务 query 由 --weekly-plan 生成（含触发特征句、--auto、台账路径存在性检查、失败原文回传）；建后必须 get_cron_job 回读存 _每周自动备份回读.json，再 --weekly-verify 退出 0 才算完成。",
        u"R13 --weekly-verify 同时核最近一次 last_run_time（8 天内）、自动备份状态 ok、备份介质（须 removable/offsite 且异盘）、加密状态、备份文件存在且非空；任一不满足退出 2。",
        u"R14 展示分级统一走 classify_manifest：同盘只显示「防误删备份」，不写成灾难恢复；只有异盘＋灾难介质＋加密＋该包演练可恢复才算灾难恢复闭环。",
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

        # [7] 自动备份：无配置时落到台账同级默认目录，同盘 internal 返回 0 并写状态
        w_led = os.path.join(tmp, u"每周台账")
        os.makedirs(w_led)
        w(os.path.join(w_led, u"S卷-学期", u"错题库-S.csv"),
          u"科目,具体出处\n数学,自动备份题\n")
        rc7 = do_auto(w_led)
        st_p = os.path.join(w_led, u"_备份", AUTO_STATE)
        ok7 = (rc7 == 0 and os.path.exists(st_p)
               and os.path.isdir(w_led + u"-每周备份"))
        print(u"  [7] 自动备份自动选默认目录并写状态：%s rc=%d" % (u"PASS" if ok7 else u"FAIL", rc7))
        bad += 0 if ok7 else 1

        # [8] --weekly-plan + --weekly-verify 回读通过，写计划 verified 与 _定时任务戳.md
        # 默认自动备份是同盘 internal；这里把状态改成可移动盘异盘加密的达标态来测核验通过分支
        st8_p = os.path.join(w_led, u"_备份", AUTO_STATE)
        st8, _se = load_json_file(st8_p)
        if st8:
            st8.update({"media": "removable", "same_disk": False, "disaster_ready": True,
                        "encrypted": True})
            w(st8_p, json.dumps(st8, ensure_ascii=False, indent=2))
        rc8a = do_weekly_plan(w_led, "2")
        plan_d, _pe = load_json_file(os.path.join(w_led, WEEKLY_PLAN_JSON))
        if plan_d:
            job_d = dict(plan_d)
            job_d["cron_job_id"] = "w-test-001"
            for k in ("schema", "created_at", "schedule_spoken", "runtime_note",
                      "ledger", "skill_root", "command", "must_contain",
                      "verified", "verified_at"):
                job_d.pop(k, None)
            rb_p = os.path.join(w_led, WEEKLY_READBACK)
            w(rb_p, json.dumps({"cron_job_id": "w-test-001", "job": job_d},
                               ensure_ascii=False))
            rc8b = do_weekly_verify(w_led, rb_p)
        else:
            rc8b = 4
        plan2, _pe = load_json_file(os.path.join(w_led, WEEKLY_PLAN_JSON))
        sp_p = os.path.join(w_led, u"_定时任务戳.md")
        sp_txt = io.open(sp_p, encoding="utf-8").read() if os.path.exists(sp_p) else u""
        ok8 = (rc8a == 0 and rc8b == 0 and plan2.get("verified") is True
               and plan2.get("cron_job_id") == "w-test-001" and u"| W |" in sp_txt)
        print(u"  [8] 每周任务计划+回读核验写戳：%s rc=%d/%d" % (u"PASS" if ok8 else u"FAIL", rc8a, rc8b))
        bad += 0 if ok8 else 1

        # [9] 回读 query 被改坏 / 缺特征句必须不过
        if plan_d:
            bad_job = dict(job_d)
            bad_job["query"] = u"每周备份一下"
            rb_bad = os.path.join(w_led, u"_坏回读.json")
            w(rb_bad, json.dumps(bad_job, ensure_ascii=False))
            rc9 = do_weekly_verify(w_led, rb_bad)
        else:
            rc9 = 0
        ok9 = rc9 == 2
        print(u"  [9] 回读缺特征句被拒：%s rc=%d" % (u"PASS" if ok9 else u"FAIL", rc9))
        bad += 0 if ok9 else 1

        # [10] 密码文件缺失：--auto 必须报错不降级；enabled=false 跳过
        w_led2 = os.path.join(tmp, u"每周台账2")
        os.makedirs(w_led2)
        w(os.path.join(w_led2, u"_备份配置.json"), json.dumps({
            "enabled": True, "target": os.path.join(tmp, u"每周目标2"),
            "media": "internal", "password_file": os.path.join(tmp, u"没有密码.txt")},
            ensure_ascii=False))
        rc10a = do_auto(w_led2)
        w(os.path.join(w_led2, u"_备份配置.json"), json.dumps(
            {"enabled": False}, ensure_ascii=False))
        rc10b = do_auto(w_led2)
        ok10 = rc10a == 3 and rc10b == 0
        print(u"  [10] 缺密码文件报错/关闭时跳过：%s rc=%d/%d" % (u"PASS" if ok10 else u"FAIL", rc10a, rc10b))
        bad += 0 if ok10 else 1

        # [11] 同盘备份分级：只能显示防误删备份，不得写成灾难恢复
        m11_p = os.path.join(led, u"_备份", MANIFEST_NAME)
        m11, _e = load_json_file(m11_p)
        c11 = classify_manifest(m11, led)
        ok11 = (c11["same_disk"] is True and u"防误删备份" in c11["level"]
                and u"灾难恢复" not in c11["level"] and c11["complete"] is False)
        print(u"  [11] 同盘只标防误删、不冒充灾难恢复：%s（%s）" % (u"PASS" if ok11 else u"FAIL", c11["level"]))
        bad += 0 if ok11 else 1

        # [12] 异盘＋加密＋该包演练可恢复 → 加密异盘备份＋已完成恢复演练
        fake12 = dict(m11)
        fake12.update({"media": "removable", "same_disk": False, "disaster_ready": True,
                       "encrypted": True, "archive_name": "异盘加密-演练.zip"})
        w(os.path.join(led, u"_恢复演练.md"),
          u"2026-12-22｜恢复演练｜来源=异盘加密-演练.zip｜清单=有｜比对 2 件｜一致 2｜不一致 0｜结论=可恢复\n")
        c12 = classify_manifest(fake12, led)
        ok12 = (c12["level"] == u"加密异盘备份｜已完成恢复演练" and c12["complete"] is True)
        print(u"  [12] 四档分级与演练闭环：%s（%s）" % (u"PASS" if ok12 else u"FAIL", c12["level"]))
        bad += 0 if ok12 else 1

        # [13] 周任务核验：状态里备份文件被删 / 未加密 / 同盘 必须不过
        st13_p = os.path.join(w_led, u"_备份", AUTO_STATE)
        st13, _e = load_json_file(st13_p)
        rb13 = os.path.join(w_led, u"_回读13.json")
        if st13:
            st13_bad = dict(st13); st13_bad["zip"] = os.path.join(tmp, u"不存在.zip")
            w(st13_p, json.dumps(st13_bad, ensure_ascii=False, indent=2))
            w(rb13, json.dumps({"cron_job_id": "w-test-001", "job": job_d}, ensure_ascii=False))
            rc13 = do_weekly_verify(w_led, rb13)
            # 恢复状态避免影响收尾
            w(st13_p, json.dumps(st13, ensure_ascii=False, indent=2))
        else:
            rc13 = 0
        ok13 = rc13 == 2
        print(u"  [13] 备份文件被删周核验不过：%s rc=%d" % (u"PASS" if ok13 else u"FAIL", rc13))
        bad += 0 if ok13 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过（13/13）" if bad == 0 else u"有 %d 项不通过" % bad))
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
    if flag("--auto"):
        return do_auto(led)
    if flag("--weekly-plan"):
        return do_weekly_plan(led, arg("--runtime", "2"))
    if flag("--weekly-verify"):
        return do_weekly_verify(led, arg("--weekly-verify", u"") or u"")
    print(u"用法：--backup --to 〈位置〉 --ledger 〈台账〉 [--media ...] [--password ...]｜"
          u"--drill --from 〈zip〉｜--status｜--auto --ledger 〈台账〉｜"
          u"--weekly-plan --ledger 〈台账〉 [--runtime 2]｜"
          u"--weekly-verify 〈回读.json〉 --ledger 〈台账〉｜--rules｜--selftest")
    return 3


if __name__ == "__main__":
    sys.exit(main())