# -*- coding: utf-8 -*-
"""edu-tutor 跨智能体平台适配层（R2.9.33 产品化 P0/P1）
VERSION: R1

解决“同一份提示词复制到别的 Agent 不等于可移植”的缺口：
  1. 读取 assets/平台适配矩阵.json（windows / ipad-linux / chat-agent）；
  2. 按 --platform 或本机自动推断平台，列出声明能力与缺失能力；
  3. --probe 对 Python / 可写目录 / 定时二进制做本地能力探测，声明支持但探测失败即降级；
  4. 按 features 输出每项缺失能力的降级说明，缺 Python 时列出必须降级的脚本；
  5. 写 学情台账/_平台适配报告.json 与 _平台适配报告.md。

能力边界：
  - 平台“能调用”不等于“长期能运行”：静态矩阵 + 本机探测不能替代双设备 E01–E10 与真实恢复演练；
  - 报告固定标 static_only=true，production_ready_claim_allowed=false，直到真机回执补齐；
  - 飞书/图片/语音/文档/长时运行无法由本脚本离线验证，统一标「需平台实测」而不是假装通过。

用法：
  python scripts\\平台适配.py [--platform auto|windows|ipad-linux|chat-agent] [--probe] [--json]
  python scripts\\平台适配.py --ledger "<台账>" --platform windows --probe
  python scripts\\平台适配.py --rules
  python scripts\\平台适配.py --selftest
退出码：0 成功｜2 参数/平台名错｜3 矩阵缺失｜4 写入失败
"""
import io, os, sys, json, shutil, tempfile, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

VERSION = "R1"
SCHEMA = "edu-platform-adaptation/v1"
ROOT = os.path.dirname(HERE)
MATRIX_PATH = os.path.join(ROOT, "assets", u"平台适配矩阵.json")
OUT_JSON = u"_平台适配报告.json"
OUT_MD = u"_平台适配报告.md"
CAPS = ["python", "filesystem", "cron", "feishu", "image", "voice", "doc", "long_running"]
CAP_LABELS = {"python": u"Python 脚本", "filesystem": u"本地文件", "cron": u"定时任务",
              "feishu": u"飞书连接器", "image": u"图片/拍照", "voice": u"语音",
              "doc": u"文档能力", "long_running": u"长期运行"}

RULES = [
    ("P01", u"平台能力只认 assets/平台适配矩阵.json 的声明；--platform 不在矩阵内直接报错，不模糊匹配"),
    ("P02", u"未显式指定 --platform 时 auto 只按 os.name 推断 windows 或 ipad-linux，并在报告里标 auto_inferred=true"),
    ("P03", u"--probe 只探测本机 Python/可写目录/定时二进制；声明支持但探测失败按缺失能力降级"),
    ("P04", u"飞书/图片/语音/文档/长时运行离线无法验证，统一标「需平台实测」，不假装通过"),
    ("P05", u"缺 Python 时必须列出降级为规则执行卡的脚本清单；缺文件系统不得宣称数据不丢；缺定时不得宣称长期自动"),
    ("P06", u"任何平台在补齐双设备 E01–E10 与真实恢复演练前，production_ready_claim_allowed 恒为 false"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default


def load_matrix(path=None):
    with io.open(path or MATRIX_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def auto_platform():
    return "windows" if os.name == "nt" else "ipad-linux"


def probe():
    out = {}
    out["python"] = {"ok": True, "detail": sys.version.split()[0]}
    tmp_ok = False
    try:
        d = tempfile.mkdtemp(prefix="edu_plat_probe_")
        p = os.path.join(d, "probe.txt")
        with io.open(p, "w", encoding="utf-8") as f:
            f.write("ok")
        tmp_ok = os.path.isfile(p) and io.open(p, "r", encoding="utf-8").read() == "ok"
        shutil.rmtree(d, ignore_errors=True)
    except Exception as e:
        out["filesystem"] = {"ok": False, "detail": str(e)}
    if "filesystem" not in out:
        out["filesystem"] = {"ok": tmp_ok, "detail": u"临时目录可写" if tmp_ok else u"临时目录不可写"}
    if os.name == "nt":
        ok = shutil.which("schtasks") is not None
        out["cron"] = {"ok": ok, "detail": u"检测到 schtasks.exe，不代表已建定时任务" if ok else u"未找到 schtasks.exe"}
    else:
        ok = shutil.which("crontab") is not None or os.path.isdir("/etc/cron.d")
        out["cron"] = {"ok": ok, "detail": u"检测到 crontab/cron.d，不代表 cron 服务在运行" if ok else u"未找到 crontab/cron.d"}
    for cap in ("feishu", "image", "voice", "doc", "long_running"):
        out[cap] = {"ok": None, "detail": u"离线脚本无法验证，需平台实测回执"}
    return out


def analyze(matrix, platform, do_probe=False, probe_data=None):
    platforms = matrix.get("platforms") or {}
    if platform not in platforms:
        raise ValueError(u"平台名不在适配矩阵：%s（可选：%s）" % (platform, u"、".join(sorted(platforms.keys()))))
    caps = platforms[platform] or {}
    declared = dict((c, bool(caps.get(c))) for c in CAPS if c in caps)
    features = matrix.get("features") or {}
    pdata = probe_data if probe_data is not None else (probe() if do_probe else {})
    effective_missing = []
    warnings = []
    probed = {}
    for c in CAPS:
        if c not in declared:
            continue
        if not declared[c]:
            effective_missing.append(c)
            continue
        if do_probe and c in pdata and pdata[c].get("ok") is False:
            effective_missing.append(c)
            warnings.append(u"能力「%s」在矩阵声明为支持，但本机探测失败：%s" % (CAP_LABELS.get(c, c), pdata[c].get("detail")))
        if do_probe and c in pdata:
            ok = pdata[c].get("ok")
            probed[c] = "支持" if ok is True else ("不支持" if ok is False else "需平台实测")
    degrade = []
    for c in effective_missing:
        feat = features.get(c) or {}
        degrade.append({"capability": c, "label": CAP_LABELS.get(c, c), "action": feat.get("missing") or u"该能力缺失：按最小能力降级执行，不宣称相关功能可用"})
    missing_scripts = []
    if "python" in effective_missing:
        missing_scripts = list((features.get("python") or {}).get("scripts") or [])
    recs = []
    if "python" in effective_missing:
        recs.append(u"无 Python：改用规则执行卡，以下脚本标未验收：%s" % (u"、".join(missing_scripts) or u"确定性脚本"))
    if "filesystem" in effective_missing:
        recs.append(u"无本地文件：台账改平台文档承载，不宣称数据不丢与跨窗历史完整")
    if "cron" in effective_missing:
        recs.append(u"无定时：取消自动定时，家长手动发开窗口令，不宣称长期自动运行")
    if "feishu" in effective_missing:
        recs.append(u"无飞书：只保留本地台账与 CSV，五表同步改人工导出")
    if "long_running" in effective_missing:
        recs.append(u"未验证长期运行：保持生产可用闸门关闭，补齐 Windows 与 iPad 云端 Linux 的 E01–E10 与真实恢复演练")
    if not effective_missing:
        recs.append(u"能力声明齐全，但静态矩阵不等于真机证据：仍需双设备 E01–E10 与恢复演练回执才能写生产可用")
    ready = False
    not_ready_reason = u"静态矩阵与本地探测不能替代双设备 E01–E10 与真实恢复演练"
    if effective_missing:
        not_ready_reason = u"存在缺失/探测失败能力：%s；%s" % (u"、".join(effective_missing), not_ready_reason)
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "platform": platform,
        "platform_label": caps.get("label") or platform,
        "declared": declared,
        "probe_used": bool(do_probe),
        "probed": probed,
        "missing_capabilities": effective_missing,
        "degradations": degrade,
        "missing_scripts": missing_scripts,
        "warnings": warnings,
        "recommendations": recs,
        "static_only": True,
        "production_ready_claim_allowed": ready,
        "production_ready_reason": not_ready_reason,
        "evidence_required": [
            u"Windows 完整 E01–E10 回执",
            u"iPad 云端 Linux 完整 E01–E10 回执",
            u"至少一次真实异盘加密备份恢复演练记录",
        ],
    }


def render_md(doc):
    L = [u"# 平台适配报告", u"",
         u"- 平台：%s（%s）｜生成：%s｜探测：%s" % (
             doc["platform_label"], doc["platform"], doc["generated_at"],
             u"已执行" if doc["probe_used"] else u"未执行（仅矩阵声明）"),
         u"- 缺失/降级能力：%s" % (u"、".join(CAP_LABELS.get(c, c) for c in doc["missing_capabilities"]) or u"无"),
         u"- 静态报告：是｜允许宣称生产可用：%s" % (u"是" if doc["production_ready_claim_allowed"] else u"否"),
         u"- 原因：%s" % doc["production_ready_reason"], u"",
         u"## 能力对照", u"", u"| 能力 | 矩阵声明 | 本机探测 |", u"| --- | --- | --- |"]
    for c in CAPS:
        if c not in doc["declared"]:
            continue
        L.append(u"| %s | %s | %s |" % (CAP_LABELS.get(c, c), u"支持" if doc["declared"][c] else u"缺失",
                                        doc["probed"].get(c, u"—")))
    if doc["degradations"]:
        L += [u"", u"## 降级策略", u""]
        for d in doc["degradations"]:
            L.append(u"- %s：%s" % (d["label"], d["action"]))
    if doc["recommendations"]:
        L += [u"", u"## 执行建议", u""]
        for r in doc["recommendations"]:
            L.append(u"- %s" % r)
    if doc["warnings"]:
        L += [u"", u"## 探测告警", u""]
        for w in doc["warnings"]:
            L.append(u"- %s" % w)
    L += [u"", u"## 生产可用前必须补齐的证据", u""]
    for e in doc["evidence_required"]:
        L.append(u"- %s" % e)
    L.append(u"")
    return u"\n".join(L)


def run_selftest():
    print(u"=== 平台适配 回归集（%s） ===" % VERSION)
    bad = 0
    try:
        mx = load_matrix()
    except Exception as e:
        print(u"矩阵读取失败：%s" % e)
        return 1
    ok0 = (mx.get("schema") == "edu-platform-matrix/v1" and set(["windows", "ipad-linux", "chat-agent"]).issubset(mx.get("platforms", {}).keys()))
    print(u"案例1 平台适配矩阵可读取且含三类平台：%s" % (u"过" if ok0 else u"不合格")); bad += 0 if ok0 else 1

    d1 = analyze(mx, "windows", True, {"python": {"ok": True}, "filesystem": {"ok": True}, "cron": {"ok": True}})
    ok1 = (d1["missing_capabilities"] == [] and d1["production_ready_claim_allowed"] is False and d1["static_only"] is True)
    print(u"案例2 Windows 声明齐全仍不自动宣称生产可用：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

    d2 = analyze(mx, "chat-agent", False)
    ok2 = ("python" in d2["missing_capabilities"] and "daily" not in u" ".join(d2["missing_scripts"])
           and u"每日计划" in d2["missing_scripts"] and "long_running" in d2["missing_capabilities"]
           and any(u"规则执行卡" in r for r in d2["recommendations"]))
    print(u"案例3 通用对话智能体缺 Python 时列降级脚本：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

    d3 = analyze(mx, "ipad-linux", False)
    ok3 = (d3["missing_capabilities"] == ["long_running"]
           and any(u"E01–E10" in r for r in d3["recommendations"]))
    print(u"案例4 iPad 云端 Linux 未验证长期运行不得写生产可用：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

    d4 = analyze(mx, "windows", True, {"python": {"ok": True}, "filesystem": {"ok": True},
                                       "cron": {"ok": False, "detail": u"未找到 schtasks.exe"}})
    ok4 = ("cron" in d4["missing_capabilities"] and any(u"探测失败" in w for w in d4["warnings"])
           and any(u"手动" in r for r in d4["recommendations"]))
    print(u"案例5 声明支持但探测失败按缺失降级：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

    pdata = probe()
    ok5 = isinstance(pdata.get("python", {}).get("ok"), bool) and auto_platform() in mx["platforms"]
    bad_val = False
    try:
        analyze(mx, "unknown-platform")
    except ValueError:
        bad_val = True
    ok5 = ok5 and bad_val
    print(u"案例6 本机探测与非法平台名拒绝：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    print(u"-" * 36)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 平台适配 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    try:
        mx = load_matrix()
    except Exception as e:
        print(u"读取平台适配矩阵失败：%s" % e)
        return 3
    pl = arg("--platform", "auto")
    auto = False
    if not pl or pl is True or pl == "auto":
        pl = auto_platform()
        auto = True
    if pl not in (mx.get("platforms") or {}):
        print(u"未知平台：%s；可选：auto、%s" % (pl, u"、".join(sorted((mx.get("platforms") or {}).keys()))))
        return 2
    do_probe = "--probe" in sys.argv
    doc = analyze(mx, pl, do_probe)
    doc["auto_inferred"] = auto
    ledger = arg("--ledger", u"")
    if ledger and ledger is not True and os.path.isdir(ledger):
        try:
            with io.open(os.path.join(ledger, OUT_JSON), "w", encoding="utf-8", newline="\n") as f:
                json.dump(doc, f, ensure_ascii=False, indent=2)
            with io.open(os.path.join(ledger, OUT_MD), "w", encoding="utf-8", newline="\n") as f:
                f.write(render_md(doc))
        except Exception as e:
            print(u"写入平台适配报告失败：%s" % e)
            return 4
        if "--json" in sys.argv:
            print(json.dumps(doc, ensure_ascii=False, indent=2))
        else:
            print(render_md(doc))
        print(u"已写入：%s / %s" % (os.path.join(ledger, OUT_JSON), os.path.join(ledger, OUT_MD)))
        return 0
    print(json.dumps(doc, ensure_ascii=False, indent=2) if "--json" in sys.argv else render_md(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())