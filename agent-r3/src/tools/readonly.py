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
import sys
import json
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
for _p in (HERE, SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402

VERSION = "R1"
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


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== 只读工具层 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_tools_")
    bad = 0
    total = 5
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

        after = C.sha256_file(csvp)
        if before != after:
            ok1 = False
            print(u"警告：错题库 CSV 在自测过程中被改动")
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5))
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
        print(u"需要 --tool recheck_queue|scan_todo|daily_plan|write_status")
        return 2
    if not ledger or ledger is True or not os.path.isdir(ledger):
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