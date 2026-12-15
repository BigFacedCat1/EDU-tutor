# -*- coding: utf-8 -*-
"""edu-tutor 数据目录与加密体检
VERSION: R1

它解决什么：
  第 34 条写着「学情台账/、教材/ 必须放在加密位置（BitLocker／VeraCrypt／至少 EFS）」，
  但安装的时候没有人真去查一次。规则写在纸上，机器上一句「装好了」就过去了——
  家长的错题、成绩、试卷照片就这样躺在未加密的盘里，谁都以为已经保护过了。

  本脚本把「有没有保护」变成一次可复核的检查，并且输出一份能被人自己验的报告：
  报告带 sha256 指纹，事后一条命令就能确认它有没有被人改过。

三档结论（这是关键设计）：
  · 阻断：会直接导致数据丢失或外泄的硬问题——数据目录在技能目录里（覆盖升级必被冲掉）、
    目录不可写、在云盘同步目录里且未加密。有阻断项时安装不许宣布完成。
  · 需加固：目录安全但盘没加密。安装可以继续，但报告必须如实写「未加密」，
    并且安装回执里要带这一行。家庭场景常常做不到全盘加密，所以不假装失败，
    也不假装通过——记下来，让家长知道现状。
  · 通过：目录位置正确且已有加密（EFS 或卷加密任一）。

为什么不用「必须加密否则失败」当判据：
  那样最省事的通过方式就是撒谎或忽略。判据必须落在「有没有如实出报告、报告能不能被复核」上，
  而不是落在「结论必须是好消息」上。

用法：
  python scripts\\数据目录检查.py --ledger "D:\\家教\\学情台账" --report
  python scripts\\数据目录检查.py --ledger "D:\\家教\\学情台账" --json
  python scripts\\数据目录检查.py --verify "D:\\家教\\数据目录体检-20261215-2103.md"
  python scripts\\数据目录检查.py --rules
  python scripts\\数据目录检查.py --selftest

退出码：0 通过或需加固／2 有阻断项／3 参数错／4 报告复验不一致
"""
import io, os, sys, json, time, hashlib, platform, subprocess, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R1"
REPORT_PREFIX = u"数据目录体检-"
FP_MARK = u"报告指纹 sha256: "

RULES = [
    ("D1", "数据目录必须存在且可写：不存在先建，不可写等于装了个不能用的系统"),
    ("D2", "数据目录不许放在技能目录内：覆盖升级会连数据一起冲掉，这是不可恢复的丢失"),
    ("D3", "不许把台账放进云盘同步目录（OneDrive／坚果云／iCloud 等）而未加密：等于自动外传"),
    ("D4", "加密判定取「EFS 文件加密」或「卷加密」任一：Windows 看 EFS 属性与 BitLocker，Linux 看 LUKS 映射"),
    ("D5", "未加密不判失败，但必须如实写进报告与安装回执：假装通过比不加密更危险"),
    ("D6", "报告带 sha256 指纹，可用 --verify 复核；指纹不符＝报告被改过，结论不认"),
    ("D7", "阻断项存在时退出码 2，安装不许宣布完成；需加固时退出码 0，但要如实回执"),
]

CIRC, CROSS = u"✓", u"✗"
SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLOUD_HINTS = ["onedrive", "dropbox", "nutstore", u"坚果云", "icloud", "baidunetdisk",
               u"百度网盘", "weiyun", "google drive", u"阿里云盘", "alist"]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            return sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    return default


def say(msg=u""):
    print(msg)
    sys.stdout.flush()


def now():
    return datetime.datetime.now()


def rd(p):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except Exception:
            return ""
    return ""


def sha256_text(t):
    return hashlib.sha256(t.encode("utf-8")).hexdigest()


# ---------------- 加密判定 ----------------
FILE_ATTRIBUTE_ENCRYPTED = 0x4000


def efs_state(path):
    """返回 True/False/None（None＝不适用或读不到）。EFS 加密的文件与目录在 Windows 上带 0x4000 属性。"""
    if os.name != "nt":
        return None
    try:
        st = os.stat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & FILE_ATTRIBUTE_ENCRYPTED)
    except Exception:
        return None


def bitlocker_state(path):
    """返回 (on: bool|None, 说明)。用 manage-bde，普通用户可读，家庭版会返回不支持。"""
    if os.name != "nt":
        return None, u"非 Windows"
    drive = os.path.splitdrive(os.path.abspath(path))[0] or "C:"
    try:
        r = subprocess.run(["manage-bde", "-status", drive], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=25)
    except Exception as e:
        return None, u"manage-bde 调不起来（%s）" % e
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    low = out.lower()
    if u"不支持" in out or "not supported" in low or u"此版本" in out:
        return None, u"此 Windows 版本不支持 BitLocker（家庭版常见）"
    on_hit = (u"保护已开启" in out) or ("protection on" in low)
    off_hit = (u"保护已关闭" in out) or ("protection off" in low) \
        or (u"完全解密" in out) or ("fully decrypted" in low)
    if on_hit:
        return True, u"%s 卷加密已开启（manage-bde：保护已开启）" % drive
    if off_hit:
        return False, u"%s 卷未加密（manage-bde：保护已关闭或完全解密）" % drive
    return None, u"manage-bde 输出无法判定（%s）" % out.replace("\n", " ")[:80]


def luks_state(path):
    """Linux：看目标所在挂载点是不是 dm-crypt（/dev/mapper/*）。"""
    if os.name == "nt":
        return None, u"非 Linux"
    try:
        r = subprocess.run(["findmnt", "-no", "SOURCE,FSTYPE", "-T", path],
                           capture_output=True, text=True, timeout=15)
        line = (r.stdout or "").strip()
    except Exception as e:
        return None, u"findmnt 不可用（%s）" % e
    if not line:
        return None, u"findmnt 无输出"
    src = line.split()[0]
    if "/dev/mapper/" in src or "crypt" in src.lower():
        return True, u"挂载源 %s 为加密映射（dm-crypt/LUKS）" % src
    return False, u"挂载源 %s 不是加密映射" % src


def encryption_verdict(path):
    """综合判定，返回 (encrypted: bool|None, 证据列表, 自己怎么验)"""
    ev = []
    efs = efs_state(path)
    if efs is True:
        ev.append(u"EFS：目录本身已加密")
    elif efs is False:
        ev.append(u"EFS：目录本身未加密")
    bl, blnote = bitlocker_state(path)
    ev.append(u"卷加密：" + blnote)
    lu, lunote = luks_state(path)
    if os.name != "nt":
        ev.append(u"LUKS：" + lunote)
    encrypted = None
    if efs is True or bl is True or lu is True:
        encrypted = True
    elif efs is False and bl is False:
        encrypted = False
    howto = (u"Windows：设置 → 隐私和安全性 → 设备加密（家庭版）或 控制面板 → BitLocker（专业版）；"
             u"或用 VeraCrypt 建加密容器把台账放进去；最小方案：对 学情台账 目录右键 → 属性 → 高级 → 加密内容")
    return encrypted, ev, howto


# ---------------- 逐项检查 ----------------
def cloud_hit(path):
    low = path.lower()
    return [h for h in CLOUD_HINTS if h in low]


def writable(path):
    probe = os.path.join(path, u".edu_write_probe_%d.tmp" % os.getpid())
    try:
        with io.open(probe, "w", encoding="utf-8") as f:
            f.write(u"probe")
        os.remove(probe)
        return True, u"实测写入并删除成功"
    except Exception as e:
        try:
            os.remove(probe)
        except Exception:
            pass
        return False, u"写入失败（%s）" % e


def run_checks(ledger):
    items = []

    def add(code, name, verdict, evidence, howto):
        items.append({"code": code, "name": name, "verdict": verdict,
                      "evidence": evidence, "howto": howto})

    exists = os.path.isdir(ledger)
    if not exists:
        add("D1", u"数据目录存在且可写", u"阻断",
            u"目录不存在：%s" % ledger,
            u"先建这个目录（或确认路径写错），再重跑本检查")
        add("D2", u"不在技能目录内", u"跳过", u"目录不存在，无从判断", u"—")
        add("D3", u"不在云盘同步目录", u"跳过", u"目录不存在，无从判断", u"—")
        add("D4", u"加密状态", u"跳过", u"目录不存在，无从判断", u"—")
        return items

    ok, note = writable(ledger)
    add("D1", u"数据目录存在且可写", u"通过" if ok else u"阻断", note,
        u"自己在目录里新建一个文件再删掉，删得掉就是可写")

    inside = os.path.abspath(ledger).lower().startswith(SKILL_ROOT.lower())
    add("D2", u"不在技能目录内", u"阻断" if inside else u"通过",
        (u"数据目录在技能目录里：%s" % SKILL_ROOT) if inside
        else u"数据目录在技能目录之外（技能目录 %s）" % SKILL_ROOT,
        u"把台账移到技能目录外面，例如 D:\\家教\\学情台账；技能目录只放规则与脚本")

    hits = cloud_hit(ledger)
    enc, ev, howto = encryption_verdict(ledger)
    if hits and enc is not True:
        add("D3", u"不在云盘同步目录", u"阻断",
            u"路径含云盘目录名：%s，且未加密——数据会被自动同步上传" % u"、".join(hits),
            u"把台账移出云盘目录；或先加密再放")
    elif hits:
        add("D3", u"不在云盘同步目录", u"警告",
            u"路径在云盘目录里（%s），但目录已加密" % u"、".join(hits), u"建议仍移出云盘目录")
    else:
        add("D3", u"不在云盘同步目录", u"通过", u"路径未命中常见云盘目录名", u"—")

    if enc is True:
        add("D4", u"加密状态", u"通过", u"；".join(ev), howto)
    elif enc is False:
        add("D4", u"加密状态", u"警告", u"；".join(ev),
            howto + u"。做不到全盘加密也没关系，但这条会写进报告和安装回执，别当成已保护")
    else:
        add("D4", u"加密状态", u"警告", u"；".join(ev) + u"；无法判定按未加密看待",
            howto + u"。判不出来的情况一律按未加密算，不当成通过")
    return items


def summarize(items):
    v = [i["verdict"] for i in items]
    if u"阻断" in v:
        return u"阻断"
    if u"警告" in v:
        return u"需加固"
    if u"通过" in v:
        return u"通过"
    return u"跳过"


# ---------------- 报告 ----------------
def build_report(ledger, items, stamp):
    total = summarize(items)
    host = platform.node() or u"未知"
    lines = []
    lines.append(u"# 数据目录与加密体检报告")
    lines.append(u"")
    lines.append(u"| 项 | 值 |")
    lines.append(u"|---|---|")
    lines.append(u"| 生成时间 | %s |" % stamp.strftime("%Y-%m-%d %H:%M:%S"))
    lines.append(u"| 检查脚本版本 | %s |" % VERSION)
    lines.append(u"| 主机 | %s |" % host)
    lines.append(u"| 系统 | %s %s |" % (platform.system(), platform.release()))
    lines.append(u"| Python | %s |" % platform.python_version())
    lines.append(u"| 数据目录 | `%s` |" % ledger)
    lines.append(u"| **总结论** | **%s** |" % total)
    lines.append(u"")
    lines.append(u"## 家长版一句话")
    lines.append(u"")
    if total == u"通过":
        lines.append(u"台账放在安全的位置，而且已经加密了。这条可以放心。")
    elif total == u"需加固":
        lines.append(u"台账位置是对的，但**这个盘没有加密**——电脑丢了或被人打开，错题和成绩能被直接看到。"
                     u"不是不能用，是少了一层锁。怎么加锁见下表最后一行。")
    else:
        lines.append(u"**先别开始用。** 下面标「阻断」的那几条会导致数据丢失或外泄，按最后一列改完再装。")
    lines.append(u"")
    lines.append(u"## 逐项结论")
    lines.append(u"")
    lines.append(u"| 项 | 结论 | 依据（机器看到的） | 你自己怎么验 |")
    lines.append(u"|---|---|---|---|")
    for i in items:
        lines.append(u"| %s %s | %s | %s | %s |"
                     % (i["code"], i["name"], i["verdict"], i["evidence"], i["howto"]))
    lines.append(u"")
    lines.append(u"## 怎么复核这份报告（两条命令）")
    lines.append(u"")
    lines.append(u"1. 重新跑一次检查，看结论是否一致：")
    lines.append(u"   `python scripts\\数据目录检查.py --ledger \"%s\"`" % ledger)
    lines.append(u"2. 确认这份报告没有被改过：")
    lines.append(u"   `python scripts\\数据目录检查.py --verify \"<本文件路径>\"`")
    lines.append(u"")
    lines.append(u"报告末尾那一行指纹，是上面全部内容的 sha256。有人改过任何一个字，复核都会报不一致。")
    lines.append(u"")
    return u"\n".join(lines)


def write_report(path, body):
    # 先归一尾部换行，保证「写入时的指纹」与「复核时的指纹」算的是同一段文本
    body = body.rstrip("\n")
    fp = sha256_text(body)
    full = body + u"\n\n<!-- %s%s -->\n" % (FP_MARK, fp)
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(full)
    return fp


def verify_report(path):
    if not os.path.exists(path):
        say(u"[停] 报告不存在：%s" % path)
        return 4
    t = rd(path)
    # 指纹行形如：<!-- 报告指纹 sha256: <64位> -->，正文是它前面的全部内容
    mark = u"<!-- " + FP_MARK
    idx = t.rfind(mark)
    if idx < 0:
        say(u"[不一致] 这份文件没有指纹行，不是本脚本出的报告（或指纹被删掉了）")
        return 4
    end = t.find("-->", idx)
    recorded = t[idx + len(mark):end if end > 0 else len(t)].strip()
    body = t[:idx].rstrip("\n")
    actual = sha256_text(body)
    say(u"报告：%s" % os.path.basename(path))
    say(u"记录指纹：%s" % recorded)
    say(u"实测指纹：%s" % actual)
    if recorded == actual:
        say(u"")
        say(u"结论：一致。报告自生成后未被改动。")
        return 0
    say(u"")
    say(u"结论：不一致。报告内容与指纹不匹配——被改过、或被别的工具重存过。结论不认。")
    return 4


def latest_report(dirs):
    best, best_t = "", -1
    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        try:
            for fn in os.listdir(d):
                if fn.startswith(REPORT_PREFIX) and fn.endswith(".md"):
                    p = os.path.join(d, fn)
                    t = os.path.getmtime(p)
                    if t > best_t:
                        best, best_t = p, t
        except Exception:
            continue
    return best


def run_selftest():
    say(u"=== 数据目录检查 回归集（%s）===" % VERSION)
    import tempfile
    ok1 = ok2 = ok3 = ok4 = True
    d = tempfile.mkdtemp(prefix="edu_dc_")
    led = os.path.join(d, u"学情台账")
    os.makedirs(led)

    items = run_checks(led)
    ok1 = any(i["code"] == "D1" and i["verdict"] == u"通过" for i in items)
    say(u"案例1 目录可写判通过：%s" % (u"过" if ok1 else u"不合格"))

    body = build_report(led, items, now())
    rp = os.path.join(d, REPORT_PREFIX + "20261215-0000.md")
    fp = write_report(rp, body)
    ok2 = bool(fp) and len(fp) == 64
    say(u"案例2 报告生成且带 64 位指纹：%s" % (u"过" if ok2 else u"不合格"))

    import contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_ok = verify_report(rp)
    ok3 = (rc_ok == 0)
    say(u"案例3 未改动时复核一致：%s" % (u"过" if ok3 else u"不合格"))

    with io.open(rp, "r", encoding="utf-8") as f:
        t = f.read()
    with io.open(rp, "w", encoding="utf-8", newline="\n") as f:
        f.write(t.replace(u"| **总结论** |", u"| **总结论（改过）** |", 1))
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        rc_bad = verify_report(rp)
    ok4 = (rc_bad == 4)
    say(u"案例4 被改一个字后复核报不一致：%s" % (u"过" if ok4 else u"不合格"))

    try:
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
        os.rmdir(led)
        os.rmdir(d)
    except Exception:
        pass
    return 0 if (ok1 and ok2 and ok3 and ok4) else 1


def main():
    if "--rules" in sys.argv:
        say(u"=== 数据目录与加密体检 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            say(u"%s  %s" % (k, v))
        say(u"")
        say(u"一句话：查的是「有没有如实检查过、报告能不能被复核」，不是「结论必须好看」。")
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--verify" in sys.argv:
        return verify_report(arg("--verify") or "")

    ledger = arg("--ledger") or os.path.join(os.getcwd(), u"学情台账")
    ledger = os.path.abspath(ledger)
    want_report = "--report" in sys.argv
    as_json = "--json" in sys.argv

    items = run_checks(ledger)
    total = summarize(items)

    if as_json:
        say(json.dumps({"ok": total != u"阻断", "verdict": total,
                        "ledger": ledger, "items": items, "version": VERSION},
                       ensure_ascii=False, sort_keys=True))
        return 0 if total != u"阻断" else 2

    say(u"=== 数据目录与加密体检 %s ===" % VERSION)
    say(u"数据目录：%s" % ledger)
    say(u"")
    for i in items:
        say(u"%s %-16s %-4s %s" % (i["code"], i["name"], i["verdict"], i["evidence"]))
    say(u"")
    say(u"总结论：%s" % total)
    if total == u"阻断":
        say(u"")
        say(u"有阻断项：安装不许宣布完成。按每行的「你自己怎么验」那一列改完再重跑。")
    elif total == u"需加固":
        say(u"")
        say(u"目录位置没问题，但盘没加密。安装可以继续，但安装回执必须如实带一行「台账未加密」。")
        say(u"别把它当成「已经保护好了」——报告里写的就是现状。")

    if want_report:
        stamp = now()
        out = arg("--out") or os.path.join(os.path.dirname(ledger),
                                           REPORT_PREFIX + stamp.strftime("%Y%m%d-%H%M%S") + ".md")
        out = os.path.abspath(out)
        fp = write_report(out, build_report(ledger, items, stamp))
        say(u"")
        say(u"报告已写：%s" % out)
        say(u"报告指纹：%s" % fp)
        say(u"复核命令：python scripts\\数据目录检查.py --verify \"%s\"" % out)

    return 0 if total != u"阻断" else 2


if __name__ == "__main__":
    sys.exit(main())