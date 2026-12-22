# -*- coding: utf-8 -*-
"""edu-tutor 家长报告自动生成（校考六维 -> 家长报告 -> 小程序同步包）
VERSION: R2（R2.9.33：优先读取 学情台账/学生配置.json 覆盖孩子昵称/年级，并附带学段/学期等字段；
              未建配置时沿用 _家长向导答案.json；仍输出 家长报告.json / 家长报告.md / 家长报告-同步.txt）

它解决什么：
  六维长期统计原来只产出内部统计表，家长看不到「哪里稳定丢分、下周练什么」。
  本脚本把 六维长期统计.json 自动转成家长能看懂的一页报告，并同时产出一个可整段复制
  或作为文件发送到微信的轻量同步文本（紧凑 JSON），小程序端只做本地解析、不上传云端。

能力边界（诚实）：
  - 只聚合本地 学情台账/校考六维/*.csv（经 六维统计.py 计算），不口算、不编造百分比。
  - 不替家长上传云端、不写飞书、不调用小程序接口；同步由家长在小程序手动触发。
  - 无数据时生成空态报告（available=false），不硬编薄弱维度。

用法：
  python scripts\\家长报告.py --ledger "<学情台账>"              # 先刷新六维统计，再生成报告
  python scripts\\家长报告.py --ledger "<学情台账>" --from-six  # 只按现有六维 JSON 生成报告
  python scripts\\家长报告.py --ledger "<学情台账>" --json      # 打印同步用 JSON
  python scripts\\家长报告.py --rules
  python scripts\\家长报告.py --selftest
退出码：0 成功｜2 参数/目录错误｜4 写入失败
"""
import io, os, sys, re, json, csv, glob, subprocess, datetime, tempfile, shutil

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R2"
SCHEMA = "edu-parent-report/v1"
REPORT_JSON = u"家长报告.json"
REPORT_MD = u"家长报告.md"
REPORT_SYNC = u"家长报告-同步.txt"
SIX_JSON = u"六维长期统计.json"
ANSWER_NAME = u"_家长向导答案.json"
SIX_INPUT_DIR = u"校考六维"
DIMS = [u"基础识记", u"术语辨析", u"概念理解", u"应用能力", u"答题规范", u"应试策略"]

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import 学生配置 as _stu
except Exception:
    _stu = None

RULES = [
    ("R01", u"自动生成：六维统计 --ledger 成功后自动刷新 家长报告.json/.md/-同步.txt；家长向导 --report/--all 也自动刷新"),
    ("R02", u"只聚合本地 校考六维/*.csv 经六维统计得出的结果，不口算、不编造百分比"),
    ("R03", u"同步包 schema=edu-parent-report/v1，单行紧凑 JSON，不包含本机路径/账号/密钥等隐私信息"),
    ("R04", u"报告必须含孩子昵称与年级、各科薄弱维度、得分率、失分贡献率、置信度、下周训练重点和六维明细"),
    ("R05", u"无六维数据时写「暂无校考六维数据」并生成空态报告，不硬编薄弱维度"),
    ("R06", u"孩子昵称/年级优先取 学情台账/学生配置.json（存在时覆盖），未建配置时沿用 _家长向导答案.json；同步包可多带 stage/term 字段，小程序旧版可忽略"),
]


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def _read_json(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _read_text(path):
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return u""


def _skill_version():
    try:
        txt = _read_text(os.path.join(HERE, u"版本.py"))
        m = re.search(r'SKILL_VERSION\s*=\s*["\'](R[0-9.]+)["\']', txt)
        if m:
            return m.group(1)
    except Exception:
        pass
    return u""


def _pct_num(v):
    s = (u"%s" % (v or u"")).replace(u"％", u"%").replace(u"%", u"").strip()
    try:
        n = float(s)
    except Exception:
        return None
    return max(0.0, min(100.0, n))


def refresh_six(ledger, quiet=True):
    """校考六维有 CSV 时先跑六维统计（--no-parent 防递归）。返回 (ok, note)。"""
    d = os.path.join(ledger, SIX_INPUT_DIR)
    csvs = sorted(glob.glob(os.path.join(d, u"*.csv"))) if os.path.isdir(d) else []
    if not csvs:
        return False, u"校考六维目录暂无 CSV"
    six = os.path.join(HERE, u"六维统计.py")
    if not os.path.isfile(six):
        return False, u"缺少六维统计.py"
    try:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        r = subprocess.run([sys.executable, six, "--ledger", ledger, "--no-parent"],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, env=env)
        if r.returncode == 0:
            return True, u"六维统计已刷新"
        if r.returncode == 3:
            return False, u"校考六维记录不足（Q4 不计），生成空态报告"
        if not quiet:
            try:
                print(r.stdout.decode("utf-8", "replace"))
            except Exception:
                pass
        return False, u"六维统计退出码 %d，沿用现有六维 JSON（如有）" % r.returncode
    except Exception as e:
        return False, u"六维统计调用失败：%s" % e


def _latest_rows(rows):
    """只取当前时间窗=累计中生成日期最新的一批行，避免旧统计历史行重复占位。"""
    acc = [r for r in rows if r.get(u"时间窗") == u"累计"] or list(rows)
    dates = sorted(set((r.get(u"生成日期") or u"") for r in acc), reverse=True)
    if dates and dates[0]:
        latest = [r for r in acc if (r.get(u"生成日期") or u"") == dates[0]]
        if latest:
            return latest
    return acc


def build_payload(ledger):
    answers = _read_json(os.path.join(ledger, ANSWER_NAME)) or {}
    nickname = (answers.get("child_nickname") or u"孩子").strip() or u"孩子"
    grade = (answers.get("grade") or u"").strip()
    cfg_stage = cfg_term = cfg_region = cfg_textbook = u""
    config_used = False
    if _stu is not None:
        try:
            cfg, cinfo = _stu.load(ledger)
            if cinfo.get("exists"):
                config_used = True
                nickname = ((cfg.get("child_nickname") or u"").strip() or nickname)
                grade = ((cfg.get("grade") or u"").strip() or grade)
                cfg_stage = (cfg.get("stage") or u"").strip()
                cfg_term = (cfg.get("term") or u"").strip()
                cfg_region = (cfg.get("region") or u"").strip()
                cfg_textbook = (cfg.get("textbook_version") or u"").strip()
        except Exception:
            pass
    six = _read_json(os.path.join(ledger, SIX_JSON)) or {}
    rows = six.get("rows") or []
    focus = six.get("focus") or []
    last_review = (six.get("last_review") or u"").strip()
    base = _latest_rows(rows)

    subjects = []
    for f in focus:
        sub = f.get(u"科目") or u"未知"
        sr = [r for r in base if r.get(u"科目") == sub and r.get(u"维度") not in (u"未归因", u"", None)]
        dims = []
        for dim in DIMS:
            hit = None
            for r in sr:
                if r.get(u"维度") == dim:
                    hit = r
                    break
            if not hit:
                continue
            n = _pct_num(hit.get(u"维度得分率"))
            dims.append({"name": dim,
                         "score_rate": hit.get(u"维度得分率") or u"无数据",
                         "loss_share": hit.get(u"失分贡献率") or u"无数据",
                         "bar": int(round(n)) if n is not None else 0})
        first = sr[0] if sr else {}
        subjects.append({
            "subject": sub,
            "window": f.get(u"时间窗") or u"累计",
            "confidence": f.get(u"置信度") or u"",
            "sample": first.get(u"样本数") or u"0",
            "coverage": first.get(u"证据覆盖率") or u"无数据",
            "weak_dim": f.get(u"薄弱维度") or u"",
            "weak_score_rate": f.get(u"薄弱维度得分率") or u"无数据",
            "weak_loss_share": f.get(u"薄弱维度失分贡献率") or u"无数据",
            "top_loss_dim": f.get(u"最大失分维度") or u"",
            "top_loss_share": f.get(u"最大失分贡献率") or u"无数据",
            "next_focus": f.get(u"下周训练重点") or u"",
            "dims": dims,
        })

    available = bool(subjects)
    if available:
        highlights = [u"共统计 %d 个科目；薄弱项按累计六维数据自动计算。" % len(subjects)]
        highlights.append(u"最近复核日期：%s" % (last_review or u"未记录（建议完成一次复测后更新）"))
        if len(subjects) > 1:
            highlights.append(u"优先跟进：%s" % u"；".join(
                u"%s「%s」" % (s["subject"], s["weak_dim"]) for s in subjects[:3]))
    else:
        highlights = [u"暂无校考六维数据：完成一次校考六维录入并运行统计后，本报告会自动更新。"]
    next_week = [s["next_focus"] for s in subjects if s.get("next_focus")]
    if not next_week:
        next_week = [u"先完成一次校考六维记录，生成薄弱维度后再排下周训练重点。"]

    payload = {
        "schema": SCHEMA,
        "version": VERSION,
        "generated_at": _now(),
        "title": u"家长报告",
        "child": {"nickname": nickname, "grade": grade,
                  "stage": cfg_stage, "term": cfg_term,
                  "region": cfg_region, "textbook_version": cfg_textbook},
        "available": available,
        "last_review": last_review,
        "subject_count": len(subjects),
        "subjects": subjects,
        "next_week": next_week,
        "highlights": highlights,
        "source": {
            "name": u"大脸猫学习工具",
            "six_stats_schema": six.get("schema") or u"",
            "skill_version": _skill_version(),
            "student_config_used": config_used,
        },
        "sync_hint": u"把本文件全文复制到剪贴板，或把「%s」发到微信文件传输助手；打开学情小账本 → 学情 → 家长报告，点一键同步或选择文件。" % REPORT_SYNC,
    }
    return payload


def render_md(payload):
    child = payload.get("child") or {}
    lines = [u"# 家长报告", u"",
             u"- 生成时间：%s" % payload.get("generated_at", u""),
             u"- 孩子：%s（%s %s %s）" % (child.get("nickname") or u"孩子",
                                         child.get("stage") or u"",
                                         child.get("grade") or u"未填年级",
                                         child.get("term") or u""),
             u"- 数据范围：校考六维长期统计（累计）",
             u""]
    if payload.get("available"):
        lines += [u"## 总体提示", u""]
        for h in payload.get("highlights") or []:
            lines.append(u"- %s" % h)
        lines += [u"", u"## 各科六维", u""]
        for s in payload.get("subjects") or []:
            lines.append(u"### %s" % s.get("subject", u"科目"))
            lines.append(u"- 置信度：%s（样本 %s，证据覆盖率 %s）" % (
                s.get("confidence") or u"—", s.get("sample") or u"—", s.get("coverage") or u"—"))
            lines.append(u"- 薄弱维度：%s（得分率 %s，失分贡献率 %s）" % (
                s.get("weak_dim") or u"—", s.get("weak_score_rate") or u"—", s.get("weak_loss_share") or u"—"))
            lines.append(u"- 最大失分：%s（%s）" % (s.get("top_loss_dim") or u"—", s.get("top_loss_share") or u"—"))
            lines.append(u"")
            lines.append(u"| 维度 | 得分率 | 失分贡献率 |")
            lines.append(u"| --- | --- | --- |")
            for d in s.get("dims") or []:
                lines.append(u"| %s | %s | %s |" % (d.get("name"), d.get("score_rate"), d.get("loss_share")))
            lines.append(u"")
    else:
        lines += [u"暂无校考六维数据：完成一次校考六维录入并运行统计后，本报告会自动更新。", u""]
    lines += [u"## 下周训练重点", u""]
    for x in payload.get("next_week") or []:
        lines.append(u"- %s" % x)
    lines += [u"", u"## 同步到微信小程序「学情小账本」", u"",
              u"1. 把同目录下 `%s` 全文复制到剪贴板（或发到微信文件传输助手）。" % REPORT_SYNC,
              u"2. 打开小程序，进入「学情」→「家长报告」。",
              u"3. 点「从剪贴板一键同步」或「选择同步文件」；数据只保存在本机，不上传云端。",
              u""]
    return u"\n".join(lines)


def write_outputs(ledger, payload):
    jp = os.path.join(ledger, REPORT_JSON)
    mp = os.path.join(ledger, REPORT_MD)
    sp = os.path.join(ledger, REPORT_SYNC)
    sync_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    try:
        with io.open(jp, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        with io.open(mp, "w", encoding="utf-8", newline="\n") as f:
            f.write(render_md(payload))
        with io.open(sp, "w", encoding="utf-8", newline="\n") as f:
            f.write(sync_text)
    except Exception as e:
        print(u"写入家长报告失败：%s" % e)
        return 4
    return 0


def run(ledger, from_six=False, quiet=False):
    if not ledger or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    note = u""
    if not from_six:
        _, note = refresh_six(ledger, quiet)
        if note and not quiet:
            print(u"[六维统计] " + note)
    payload = build_payload(ledger)
    rc = write_outputs(ledger, payload)
    if rc:
        return rc
    if not quiet:
        print(u"家长报告已生成：%s（%s）" % (os.path.join(ledger, REPORT_MD), u"有数据" if payload["available"] else u"暂无数据"))
        print(u"同步包：%s" % os.path.join(ledger, REPORT_SYNC))
        print(u"同步方式：把同步包全文复制到剪贴板，或发到微信文件传输助手；在小程序「学情 → 家长报告」点一键同步/选择文件。")
    return 0


def run_selftest():
    print(u"=== 家长报告 回归集（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_parent_report_")
    bad = 0
    old = os.environ.get("PYTHONIOENCODING")
    try:
        ledger = os.path.join(tmp, u"学情台账")
        sixd = os.path.join(ledger, SIX_INPUT_DIR)
        os.makedirs(sixd)
        today = datetime.date.today().strftime("%Y-%m-%d")
        csvp = os.path.join(sixd, u"校考六维-示例.csv")
        cols = [u"考卷编号", u"科目", u"维度", u"六维得分", u"满分", u"失分原因", u"训练动作",
                u"复测日期", u"数据质量(Q档)", u"证据覆盖率", u"日期", u"最近复核日期"]
        vals = [(u"语文", u"9"), (u"数学", u"7")]  # 让数学出现低分维度
        with io.open(csvp, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(cols)
            # 6 个维度 x 2 科，数学「应用能力」5/10 为薄弱项
            for subj in (u"数学", u"语文"):
                for dim in DIMS:
                    sc = 10
                    if subj == u"数学" and dim == u"应用能力":
                        sc = 5
                    w.writerow([u"KJ-1222-01", subj, dim, sc, 10, u"审题", u"同类题", today,
                                u"Q1", u"有", today, today])
        # 写入答案（孩子昵称/年级）
        with io.open(os.path.join(ledger, ANSWER_NAME), "w", encoding="utf-8") as f:
            json.dump({"child_nickname": u"小满", "grade": u"初一"}, f, ensure_ascii=False)

        rc1 = run(ledger, quiet=True)
        pj = _read_json(os.path.join(ledger, REPORT_JSON))
        sync_p = os.path.join(ledger, REPORT_SYNC)
        sync_txt = _read_text(sync_p)
        sync_obj = json.loads(sync_txt) if sync_txt else None
        ok1 = (rc1 == 0 and pj and pj.get("schema") == SCHEMA and pj.get("available") is True
               and pj.get("child", {}).get("nickname") == u"小满"
               and os.path.isfile(os.path.join(ledger, REPORT_MD))
               and os.path.isfile(os.path.join(ledger, SIX_JSON))
               and sync_obj and sync_obj.get("schema") == SCHEMA)
        print(u"案例1 自动刷新六维并生成 JSON/MD/同步包：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1

        subs = (pj or {}).get("subjects") or []
        m = [s for s in subs if s.get("subject") == u"数学"]
        ok2 = (len(subs) == 2 and len(m) == 1 and m[0].get("weak_dim") == u"应用能力"
               and len(m[0].get("dims") or []) == 6)
        print(u"案例2 各科六维明细齐全且定位薄弱维度：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1

        ok3 = (len((pj or {}).get("next_week") or []) >= 1
               and u"应用能力" in ((pj or {}).get("next_week") or [""])[0]
               and len(sync_txt) < 50000 and (u"学情台账" not in sync_txt) and (tmp not in sync_txt))
        print(u"案例3 下周训练重点明确且同步包不含本机路径：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1

        # 空态报告
        empty = os.path.join(tmp, u"空台账")
        os.makedirs(empty)
        rc4 = run(empty, quiet=True)
        p4 = _read_json(os.path.join(empty, REPORT_JSON))
        ok4 = (rc4 == 0 and p4 and p4.get("available") is False and p4.get("subjects") == []
               and os.path.isfile(os.path.join(empty, REPORT_SYNC)))
        print(u"案例4 无数据生成空态报告且不编造百分比：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1

        # 六维统计 --ledger 结束自动触发家长报告（模拟：删掉报告后只跑六维）
        for x in (REPORT_JSON, REPORT_MD, REPORT_SYNC):
            try:
                os.remove(os.path.join(ledger, x))
            except Exception:
                pass
        six = os.path.join(HERE, u"六维统计.py")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        r5 = subprocess.run([sys.executable, six, "--ledger", ledger],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120, env=env)
        ok5 = (r5.returncode == 0 and os.path.isfile(os.path.join(ledger, REPORT_SYNC))
               and (_read_json(os.path.join(ledger, REPORT_JSON)) or {}).get("schema") == SCHEMA)
        print(u"案例5 六维统计成功后自动生成家长报告：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1

        if _stu is None:
            print(u"案例6 学生配置覆盖昵称/年级：不合格（缺 学生配置.py）"); bad += 1
        else:
            _stu.init_config(ledger, {"child_nickname": u"暖暖", "stage": u"初中",
                                      "grade": u"初二", "term": u"上学期"})
            rc6 = run(ledger, from_six=True, quiet=True)
            p6 = _read_json(os.path.join(ledger, REPORT_JSON)) or {}
            c6 = p6.get("child") or {}
            ok6 = (rc6 == 0 and c6.get("nickname") == u"暖暖" and c6.get("grade") == u"初二"
                   and c6.get("stage") == u"初中" and c6.get("term") == u"上学期"
                   and (p6.get("source") or {}).get("student_config_used") is True
                   and u"暖暖" in _read_text(os.path.join(ledger, REPORT_MD)))
            print(u"案例6 学生配置覆盖昵称/年级并写入报告：%s" % (u"过" if ok6 else u"不合格")); bad += 0 if ok6 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if old is not None:
            os.environ["PYTHONIOENCODING"] = old
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 家长报告 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = u""
    for i, a in enumerate(sys.argv):
        if a == "--ledger" and i + 1 < len(sys.argv):
            ledger = sys.argv[i + 1]
    if "--json" in sys.argv:
        if not ledger or not os.path.isdir(ledger):
            print(u"需要 --ledger 指向存在的学情台账目录。")
            return 2
        if "--from-six" not in sys.argv:
            refresh_six(ledger, quiet=True)
        print(json.dumps(build_payload(ledger), ensure_ascii=False, indent=2))
        return 0
    return run(ledger, from_six="--from-six" in sys.argv, quiet="--quiet" in sys.argv)


if __name__ == "__main__":
    sys.exit(main())