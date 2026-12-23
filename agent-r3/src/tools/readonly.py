# -*- coding: utf-8 -*-
"""R3 只读工具层封装（VERSION R1）
把 R2.9.39 的确定性只读脚本包成统一返回结构的工具：
  t_recheck_queue  -> scripts/复测队列.py --json（只算不写）
  t_scan_todo      -> scripts/待办扫描.py（只读）
  t_daily_plan     -> scripts/每日计划.py --no-write --json（不落盘）
  t_write_status   -> scripts/共享层写入.py --status（只读指纹检查）

硬边界：只调用只读/不落盘参数；不传 --tag-out、不传 --out；不写 R2 文件。

用法：
  python agent-r3/src/tools/readonly.py --tool recheck_queue --ledger "<学情台账>" --today 2026-12-23 --json
  python agent-r3/src/tools/readonly.py --tool scan_todo --ledger "<学情台账>" --win 3
  python agent-r3/src/tools/readonly.py --tool daily_plan --ledger "<学情台账>" --today 2026-12-23 --json
  python agent-r3/src/tools/readonly.py --tool write_status --ledger "<学情台账>"
  python agent-r3/src/tools/readonly.py --rules | --selftest
退出码：0 成功｜2 参数/上游失败
"""
import os
import re
import sys
import json
import datetime
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
for _p in (HERE, SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402

VERSION = "R2"
# 本文件位于 agent-r3/src/tools/，向上三级才是仓库根（含 scripts/ 的 R2.9.39）
REPO_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
DEFAULT_SCRIPTS = os.path.join(REPO_ROOT, "scripts")

RULES = [
    ("T01", "只调用 R2 脚本的只读/不落盘参数（复测队列 --json、待办扫描、每日计划 --no-write --json、共享层 --status）"),
    ("T02", "不传 --tag-out / --out / --replace / --append-line；本工具层禁止写 R2 文件"),
    ("T03", "统一返回信封 {ok, code, data, message, upstream_code, script, argv}"),
    ("T04", "子进程用当前 Python 解释器，PYTHONIOENCODING=utf-8，超时 60 秒"),
    ("T05", "上游非 0 退出码原样带出，不静默降级、不重试"),
    ("T06", "JSON 工具解析失败即 ok=false，保留原始输出片段便于排查"),
    ("T07", "业务性非零退出码不视为工具故障：课表 rc=2([不猜])、进度线索 rc=2(含「昨天没有做课堂答疑」)与六维无数据均返回 ok=true 并用 data.status/available 表达，upstream_code 原样保留"),
    ("T08", "进度线索只准调 --missing/--schema/--list 等只读模式（严禁 --append，因其直写课时进度线索.md 绕过共享层）；六维统计只调 importlib 纯函数（严禁 --ledger 写盘模式与 refresh_six），落盘交给 writer 经共享层"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def _scripts_dir(override=None):
    d = override or arg("--scripts-dir", None)
    if d and d is not True:
        return os.path.abspath(d)
    return DEFAULT_SCRIPTS


def _run(script_path, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    argv = [sys.executable, script_path] + list(args)
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, env=env, cwd=REPO_ROOT)
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception as e:
        return 99, "", u"%s" % e


def _envelope(ok, code, message, data=None, upstream_code=None, script=None, argv=None,
              raw_stdout=None, raw_stderr=None):
    out = {
        "ok": bool(ok),
        "code": code,
        "message": message,
        "data": data if data is not None else {},
        "script": script,
        "argv": argv or [],
        "upstream_code": upstream_code,
    }
    if raw_stderr:
        out["stderr_tail"] = raw_stderr[-500:]
    if raw_stdout is not None and data is None:
        out["stdout_tail"] = raw_stdout[-500:]
    return out


def t_recheck_queue(ledger, today=None, csv_path=None, scripts_dir=None):
    sd = _scripts_dir(scripts_dir)
    script = os.path.join(sd, u"复测队列.py")
    csvp = csv_path or os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
    if not os.path.isfile(csvp):
        return _envelope(False, 2, u"找不到错题 CSV：%s" % csvp, script=script)
    args = ["--input", csvp, "--today", today or C.today_date().strftime("%Y-%m-%d"), "--json"]
    rc, so, se = _run(script, args)
    if rc != 0:
        return _envelope(False, 2, u"复测队列上游失败 rc=%s" % rc, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    try:
        data = json.loads(so)
    except Exception as e:
        return _envelope(False, 2, u"复测队列 JSON 解析失败：%s" % e, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    return _envelope(True, 0, u"复测队列计算完成（只读）", data=data, upstream_code=rc,
                     script=script, argv=args)


def t_scan_todo(ledger, win=None, all_windows=False, queue=False, scripts_dir=None):
    sd = _scripts_dir(scripts_dir)
    script = os.path.join(sd, u"待办扫描.py")
    args = ["--ledger", ledger]
    if all_windows:
        args.append("--all")
    else:
        args += ["--win", str(win or "3")]
    if queue:
        args.append("--queue")
    rc, so, se = _run(script, args)
    if rc != 0:
        return _envelope(False, 2, u"待办扫描上游失败 rc=%s" % rc, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    # 解析「窗口 N：待办 M 件」计数，仅作展示
    counts = {}
    for ln in so.splitlines():
        if ln.startswith(u"窗口 "):
            try:
                head, rest = ln.split(u"：", 1)
                n = int(rest.split(u"件", 1)[0].replace(u"待办", u"").strip())
                counts[head.strip()] = n
            except Exception:
                pass
    data = {"stdout": so, "counts": counts, "line_count": len(so.splitlines())}
    return _envelope(True, 0, u"待办扫描完成（只读）", data=data, upstream_code=rc,
                     script=script, argv=args)


def t_daily_plan(ledger, today=None, scripts_dir=None):
    sd = _scripts_dir(scripts_dir)
    script = os.path.join(sd, u"每日计划.py")
    args = ["--ledger", ledger, "--today", today or C.today_date().strftime("%Y-%m-%d"),
            "--no-write", "--json"]
    rc, so, se = _run(script, args)
    if rc != 0:
        return _envelope(False, 2, u"每日计划上游失败 rc=%s" % rc, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    try:
        data = json.loads(so)
    except Exception as e:
        return _envelope(False, 2, u"每日计划 JSON 解析失败：%s" % e, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    return _envelope(True, 0, u"每日计划计算完成（--no-write，不落盘）", data=data,
                     upstream_code=rc, script=script, argv=args)


def t_write_status(ledger, scripts_dir=None):
    sd = _scripts_dir(scripts_dir)
    script = os.path.join(sd, u"共享层写入.py")
    args = ["--ledger", ledger, "--status"]
    rc, so, se = _run(script, args)
    if rc != 0:
        return _envelope(False, 2, u"共享层写入状态上游失败 rc=%s" % rc, upstream_code=rc,
                         script=script, argv=args, raw_stdout=so, raw_stderr=se)
    return _envelope(True, 0, u"共享层写入状态（只读指纹检查）",
                     data={"stdout": so}, upstream_code=rc, script=script, argv=args)


_SIX_MOD_CACHE = {}


def _load_r2_module(filename, cache_key):
    import importlib.util
    if cache_key in _SIX_MOD_CACHE:
        return _SIX_MOD_CACHE[cache_key]
    script = os.path.join(DEFAULT_SCRIPTS, filename)
    spec = importlib.util.spec_from_file_location(cache_key, script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _SIX_MOD_CACHE[cache_key] = mod
    return mod


def _watch_files_digest(ledger, rels):
    out = {}
    for r in rels:
        p = os.path.join(ledger, *r.split("/"))
        if os.path.isfile(p):
            out[r] = C.sha256_file(p)
    return out


def t_timetable(ledger, date_s=None):
    """星期课表.py 只读调用（绝不传 --init）。rc=2 为业务性课表缺项，ok=True。"""
    script = os.path.join(DEFAULT_SCRIPTS, u"星期课表.py")
    ds = date_s or C.today_date().strftime("%Y-%m-%d")
    args = ["--ledger", ledger, "--date", ds, "--json"]
    rc, so, se = _run(script, args)
    if rc == 0:
        try:
            d = json.loads(so)
        except Exception:
            return _envelope(False, 2, u"星期课表 JSON 解析失败", script=script, argv=args,
                             upstream_code=rc, raw_stdout=so, raw_stderr=se)
        return _envelope(True, 0, u"星期课表查询成功",
                         data={"status": "found", "found": True, "date": ds, "plan": d},
                         upstream_code=rc, script=script, argv=args)
    if rc == 2:
        return _envelope(True, 0, u"课表缺项或当天无列（不猜）",
                         data={"status": "not_found", "found": False, "date": ds,
                               "reason": so.strip(), "plan": None},
                         upstream_code=rc, script=script, argv=args)
    return _envelope(False, rc or 2, u"星期课表调用失败：%s" % (so or se)[-200:],
                     upstream_code=rc, script=script, argv=args, raw_stderr=se)


def t_progress_missing(ledger, today=None):
    """进度线索缺日扫描（只读 --missing）+ S7 未落表进度线索编号（只读 S7）。"""
    script = os.path.join(DEFAULT_SCRIPTS, u"进度线索.py")
    ds = today or C.today_date().strftime("%Y-%m-%d")
    args = ["--ledger", ledger, "--missing", "--today", ds]
    rc, so, se = _run(script, args)
    s7_txt = C.read_text(os.path.join(ledger, u"_共享层变更日志.md"))
    clue_ids = set()
    landed_ids = set()
    for ln in s7_txt.splitlines():
        ids = re.findall(r"#L[0-9]{4}-[0-9]+", ln)
        if not ids:
            continue
        if u"进度线索" in ln and u"进度落表" not in ln:
            for x in ids:
                clue_ids.add(x)
        elif u"进度落表" in ln:
            for x in ids:
                landed_ids.add(x)
    unlanded = sorted(clue_ids - landed_ids)
    common = {"today": ds, "stdout": so.strip(), "unlanded_s7": unlanded,
              "unlanded_s7_count": len(unlanded)}
    if rc == 0:
        st = "no_baseline" if u"无进度记录" in so else "continuous"
        common.update({"status": st, "has_gap": False})
        return _envelope(True, 0, u"进度线索缺日扫描完成（%s）" % st, data=common,
                         upstream_code=rc, script=script, argv=args)
    if rc == 2 and u"昨天没有做课堂答疑" in so:
        common.update({"status": "has_gap", "has_gap": True})
        return _envelope(True, 0, u"检出课堂答疑缺日，需按日期逐日补问", data=common,
                         upstream_code=rc, script=script, argv=args)
    return _envelope(False, rc or 2, u"进度线索扫描失败：%s" % (so or se)[-200:],
                     data=common, upstream_code=rc, script=script, argv=args, raw_stderr=se)


def t_progress_schema():
    script = os.path.join(DEFAULT_SCRIPTS, u"进度线索.py")
    rc, so, se = _run(script, ["--schema"])
    if rc != 0:
        return _envelope(False, rc or 2, u"进度线索 --schema 失败", upstream_code=rc,
                         script=script, argv=["--schema"], raw_stderr=se)
    try:
        obj = json.loads(so)
    except Exception:
        return _envelope(False, 2, u"进度线索 --schema JSON 解析失败", upstream_code=rc,
                         script=script, argv=["--schema"], raw_stdout=so)
    return _envelope(True, 0, u"读取进度线索字段规范", data=obj,
                     upstream_code=rc, script=script, argv=["--schema"])


def t_six_dim_stats(ledger, today=None, last_review=None):
    """直接调用 R2 六维统计.py 的纯函数 load_dir/aggregate/build_focus。
    零子进程写盘、不写 六维长期统计.json/.md、不触发 家长报告 直写。"""
    ledger = os.path.abspath(ledger)
    watch = [u"六维长期统计.json", u"六维长期统计.md", u"家长报告.json", u"家长报告.md",
             u"家长报告-同步.txt"]
    six_dir = os.path.join(ledger, u"校考六维")
    watch.extend(u"校考六维/" + fn for fn in sorted(os.listdir(six_dir))
                 if fn.endswith(".csv")) if os.path.isdir(six_dir) else None
    before_fp = _watch_files_digest(ledger, watch)
    try:
        mod = _load_r2_module(u"六维统计.py", "r3_r2_six_stats_pure")
        ds = today or C.today_date().strftime("%Y-%m-%d")
        today_d = datetime.datetime.strptime(ds[:10], "%Y-%m-%d").date()
        lr_d = None
        if last_review and C.is_iso_date(last_review):
            lr_d = datetime.datetime.strptime(last_review[:10], "%Y-%m-%d").date()
        recs = mod.load_dir(ledger)
        rows_all = []
        for w in mod.WINDOWS:
            rows_all.extend(mod.aggregate(recs, today_d, w, last_review=lr_d))
        clean = [dict((k, v) for k, v in r.items() if not k.startswith("_")) for r in rows_all]
        focus = mod.build_focus(rows_all) if rows_all else []
        after_fp = _watch_files_digest(ledger, watch)
        if before_fp != after_fp:
            return _envelope(False, 2, u"内部只读自检失败：六维统计前后文件指纹变化", upstream_code=0)
        data = {
            "available": bool(clean), "record_count": len(recs),
            "today": today_d.strftime("%Y-%m-%d"),
            "last_review": lr_d.strftime("%Y-%m-%d") if lr_d else "",
            "rows": clean, "focus": focus,
            "reason": u"" if clean else u"数据不足：没有可统计的六维记录（Q4 不计）",
        }
        return _envelope(True, 0, u"六维统计纯函数计算完成" if clean else u"六维统计无可用数据（Q4 不计）",
                         data=data, upstream_code=0,
                         script=os.path.join(DEFAULT_SCRIPTS, u"六维统计.py"), argv=["<in-process pure>"])
    except Exception as e:
        return _envelope(False, 2, u"六维统计纯函数调用异常：%s" % e, upstream_code=99)


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== 只读工具层 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_tools_")
    bad = 0
    total = 8
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        before = C.sha256_file(csvp)

        r1 = t_recheck_queue(ledger, today="2026-12-23")
        ok1 = (r1["ok"] and isinstance(r1["data"].get("quota"), int)
               and 0 < r1["data"].get("quota") <= 4 and u"到期未复测" in (r1["data"].get("tail") or ""))
        print(u"案例1 复测队列只读封装返回名额(≤4)与固定尾行：%s" % (u"过" if ok1 else u"不合格"))

        # 回归对照：直接跑 R2 脚本，核心数字一致
        rc, so, _ = _run(os.path.join(DEFAULT_SCRIPTS, u"复测队列.py"),
                         ["--input", csvp, "--today", "2026-12-23", "--json"])
        direct = json.loads(so) if rc == 0 else {}
        ok2 = (rc == 0 and direct.get("quota") == r1["data"].get("quota")
               and direct.get("overdue") == r1["data"].get("overdue")
               and direct.get("backlog") == r1["data"].get("backlog"))
        print(u"案例2 回归对照：封装结果与直接跑 R2 脚本数字一致：%s" % (u"过" if ok2 else u"不合格"))

        r3 = t_scan_todo(ledger, win="3")
        ok3 = (r3["ok"] and u"晚间日检" in r3["data"]["stdout"]
               and u"今日复测调度" in r3["data"]["stdout"])
        print(u"案例3 待办扫描只读封装（窗口3含复测调度）：%s" % (u"过" if ok3 else u"不合格"))

        r4 = t_daily_plan(ledger, today="2026-12-23")
        plan_written = os.path.exists(os.path.join(ledger, u"_每日学习计划.json"))
        ok4 = (r4["ok"] and r4["data"].get("schema") == "edu-daily-plan/v1" and not plan_written)
        print(u"案例4 每日计划 --no-write 封装且不落盘：%s" % (u"过" if ok4 else u"不合格"))

        r5 = t_write_status(ledger)
        ok5 = (r5["ok"] and u"共享层写入状态" in r5["data"].get("stdout", ""))
        print(u"案例5 共享层 --status 只读封装：%s" % (u"过" if ok5 else u"不合格"))

        r6 = t_timetable(ledger, date_s="2026-12-23")
        ok6 = (r6["ok"] and r6["data"].get("found") is False and r6["upstream_code"] == 2
               and not os.path.exists(os.path.join(ledger, u"星期课表.md")))
        print(u"案例6 星期课表缺表返回业务态 found=false 且不建课表：%s" % (u"过" if ok6 else u"不合格"))

        r7 = t_progress_missing(ledger, today="2026-12-23")
        ok7 = (r7["ok"] and r7["data"].get("status") == "no_baseline"
               and not os.path.exists(os.path.join(ledger, u"课时进度线索.md")))
        print(u"案例7 进度线索缺日扫描无基线不硬判且不写课时进度线索.md：%s" % (u"过" if ok7 else u"不合格"))

        r8 = t_six_dim_stats(ledger, today="2026-12-23")
        ok8 = (r8["ok"] and r8["data"].get("available") is False
               and not os.path.exists(os.path.join(ledger, u"六维长期统计.json")))
        print(u"案例8 六维统计纯函数无数据时 available=false 且不落盘：%s" % (u"过" if ok8 else u"不合格"))

        after = C.sha256_file(csvp)
        if before != after:
            ok1 = False
            print(u"警告：错题库 CSV 在自测过程中被改动")
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6, ok7, ok8))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 只读工具层 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    tool = arg("--tool", None)
    ledger = arg("--ledger", None)
    if not tool or tool is True:
        print(u"需要 --tool recheck_queue|scan_todo|daily_plan|write_status|timetable|progress_missing|progress_schema|six_dim_stats")
        return 2
    if tool != "progress_schema" and (not ledger or ledger is True or not os.path.isdir(ledger)):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    today = arg("--today", None)
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    if tool == "recheck_queue":
        res = t_recheck_queue(ledger, today=today, csv_path=arg("--csv", None))
    elif tool == "scan_todo":
        res = t_scan_todo(ledger, win=arg("--win", "3"),
                          all_windows=("--all" in sys.argv), queue=("--queue" in sys.argv))
    elif tool == "daily_plan":
        res = t_daily_plan(ledger, today=today)
    elif tool == "write_status":
        res = t_write_status(ledger)
    elif tool == "timetable":
        res = t_timetable(ledger, date_s=today or arg("--date", None))
    elif tool == "progress_missing":
        res = t_progress_missing(ledger, today=today)
    elif tool == "progress_schema":
        res = t_progress_schema()
    elif tool == "six_dim_stats":
        res = t_six_dim_stats(ledger, today=today)
    else:
        print(u"未知 --tool：%s" % tool)
        return 2
    C.output_envelope(res, as_json=("--json" in sys.argv),
                      title=u"R3 只读工具 %s｜%s" % (tool, VERSION))
    if "--json" not in sys.argv:
        C.print_sediment_footer()
    return 0 if res.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())