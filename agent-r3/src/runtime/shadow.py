# -*- coding: utf-8 -*-
"""R3 影子模式对拍（VERSION R2 · 支持三窗多工具只读输出对拍）
- 影子产物只位于 <台账>/_r3/shadow/<date>/<session_id>/
- 对拍 1：影子保存的复测队列工具输出 vs 直接调用 R2 复测队列.py --json（逐字段）
- 对拍 2：影子会话前后 R2 来源文件指纹是否一致（证明没写 R2）
- 对拍 3：审计哈希链是否完整

用法：
  python agent-r3/src/runtime/shadow.py --ledger "<学情台账>" --today 2026-12-23 [--json]
  python agent-r3/src/runtime/shadow.py --ledger "<学情台账>" --shadow "<影子 tool_recheck_queue.json>" --group "<影子会话目录>" --json
  python agent-r3/src/runtime/shadow.py --rules | --selftest
退出码：0 对拍一致｜1 有差异｜2 参数/缺影子文件
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
TOOLS = os.path.join(SRC, "tools")
STATE = os.path.join(SRC, "state")
for _p in (SRC, TOOLS, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import audit  # noqa: E402
import readonly as RO  # noqa: E402

VERSION = "R2"
COMPARE_KEYS = ["version", "today", "backlog", "overdue", "backlog_mode", "quota",
                "class_counts", "new_count", "c_cap", "c_accepted", "c_candidates",
                "queue", "c_pool", "tail"]

RULES = [
    ("H01", "影子对拍只读：不写 R2 主数据、不改影子文件"),
    ("H02", "复测队列对拍键：version/today/backlog/overdue/backlog_mode/quota/class_counts/new_count/c_cap/c_accepted/c_candidates/queue/c_pool/tail"),
    ("H03", "任何一键不等即列差异明细，对拍结论 ok=false；不静默取整或忽略"),
    ("H04", "同时校验影子会话前后 R2 来源文件指纹一致、审计哈希链完整"),
    ("H05", "默认取最新一份影子会话的 tool_recheck_queue.json；可用 --shadow 指定"),
    ("H06", "多工具对拍（--tools）：对指定（或最近）影子会话目录内全部 tool_*.json 重新调同名只读工具逐项比对，覆盖 AG-QA 课表/进度缺日、AG-WEEKLY 复测队列/六维纯函数、AG-EXAM 六维纯函数及原有工具"),
    ("H07", "多工具对拍同样核对会话后 R2 指纹未变与审计哈希链完整；任一工具输出有差异即整体 ok=false"),
]


def latest_shadow_file(ledger, filename):
    root = store.paths(ledger)["shadow"]
    hits = []
    if not os.path.isdir(root):
        return None
    for base, dirs, files in os.walk(root):
        if filename in files:
            p = os.path.join(base, filename)
            try:
                hits.append((os.path.getmtime(p), p))
            except OSError:
                pass
    if not hits:
        return None
    hits.sort()
    return hits[-1][1]


def compare_recheck(ledger, today=None, shadow_json=None, group_dir=None):
    direct = RO.t_recheck_queue(ledger, today=today)
    if not direct.get("ok"):
        return {"ok": False, "compared": False, "reason": u"直接调用 R2 复测队列失败：%s" % direct.get("message"),
                "diff": []}
    sp = shadow_json or latest_shadow_file(ledger, "tool_recheck_queue.json")
    if not sp or not os.path.isfile(sp):
        return {"ok": False, "compared": False, "reason": u"找不到影子复测队列输出（先跑 AG-DAILY 影子会话）",
                "diff": []}
    shadow = C.read_json(sp, None)
    if not isinstance(shadow, dict):
        return {"ok": False, "compared": False, "reason": u"影子输出不是合法 JSON：%s" % sp, "diff": []}
    d = direct["data"]
    diff = []
    checked = []
    for k in COMPARE_KEYS:
        checked.append(k)
        a = d.get(k)
        b = shadow.get(k)
        if a != b:
            diff.append({"key": k, "direct": a, "shadow": b})
    # R2 来源指纹 & 审计链
    chain = audit.verify_chain(ledger)
    fp_info = {"checked": False, "ok": True, "diff": []}
    meta_path = os.path.join(os.path.dirname(sp), "source_fingerprints.json")
    meta = C.read_json(meta_path, None)
    if isinstance(meta, dict):
        before = meta.get("before") or {}
        after = store.r2_source_fingerprints(ledger)
        fdiff = []
        for k in sorted(set(before.keys()) | set(after.keys())):
            if before.get(k) != after.get(k):
                fdiff.append({"file": k, "before": before.get(k), "after": after.get(k)})
        fp_info = {"checked": True, "ok": len(fdiff) == 0, "diff": fdiff}
    ok = (len(diff) == 0 and chain["ok"] and fp_info["ok"])
    return {
        "ok": ok,
        "compared": True,
        "shadow_file": sp,
        "checked_keys": checked,
        "diff_count": len(diff),
        "diff": diff,
        "r2_fingerprints": fp_info,
        "audit_chain": {"ok": chain["ok"], "checked": chain["checked"], "errors": chain["errors"][:20]},
        "today": d.get("today"),
    }


def _find_group_dir(ledger, group_dir=None, role=None, today=None):
    if group_dir:
        return os.path.abspath(group_dir) if os.path.isdir(group_dir) else None
    root = store.paths(ledger)["shadow"]
    if not os.path.isdir(root):
        return None
    cands = []
    for base, dirs, files in os.walk(root):
        if "snapshot_summary.json" in files or any(f.startswith("tool_") for f in files):
            cands.append(base)
    # 按路径字符串稳定排序（<date>/LS-YYYYMMDD-<ROLE>-NN 字典序即时间序，不受同秒 mtime 并列影响）
    cands.sort()
    if role:
        good = []
        for c in reversed(cands):
            bn = os.path.basename(c)
            pr = C.read_json(os.path.join(c, "proposals_result.json"), {}) or {}
            pr_role = pr.get("actor_role") or (pr.get("data") or {}).get("actor_role")
            if (("-" + role + "-") in bn) or pr_role == role:
                good.append(c)
        if today:
            todays = [c for c in good if os.path.basename(os.path.dirname(c)) == today]
            if todays:
                return todays[-1]
        return good[0] if good else None
    if today:
        todays_all = [c for c in reversed(cands) if os.path.basename(os.path.dirname(c)) == today]
        if todays_all:
            return todays_all[0]
    return cands[-1] if cands else None


def _rerun_tool(ledger, fname, today):
    ds = today or C.today_date().strftime("%Y-%m-%d")
    if fname.startswith("tool_scan_todo_all"):
        return RO.t_scan_todo(ledger, all_windows=True)
    if fname.startswith("tool_scan_todo_win"):
        m = fname[len("tool_scan_todo_win"):].split(".")[0]
        return RO.t_scan_todo(ledger, win=m)
    if fname == "tool_recheck_queue.json":
        # 与总控 collect_readonly 入参保持一致：先试带 csv_path（若 S 表存在）
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        return RO.t_recheck_queue(ledger, today=ds, csv_path=csvp) if os.path.isfile(csvp) else RO.t_recheck_queue(ledger, today=ds)
    if fname == "tool_daily_plan.json":
        return RO.t_daily_plan(ledger, today=ds)
    if fname == "tool_write_status.json":
        return RO.t_write_status(ledger)
    if fname == "tool_timetable.json":
        return RO.t_timetable(ledger, date_s=ds)
    if fname == "tool_progress_missing.json":
        return RO.t_progress_missing(ledger, today=ds)
    if fname == "tool_six_dim_stats.json":
        return RO.t_six_dim_stats(ledger, today=ds)
    return None


def compare_shadow_tools(ledger, today=None, group_dir=None, role=None):
    gd = _find_group_dir(ledger, group_dir=group_dir, role=role, today=today)
    if not gd:
        return {"ok": False, "compared": False, "reason": u"找不到匹配的影子会话目录", "tools": {}}
    tname = os.path.basename(gd)
    try:
        ds = today or os.path.basename(os.path.dirname(gd))
        if not C.is_iso_date(ds):
            ds = today or C.today_date().strftime("%Y-%m-%d")
    except Exception:
        ds = today or C.today_date().strftime("%Y-%m-%d")
    files = sorted(f for f in os.listdir(gd) if f.startswith("tool_") and f.endswith(".json"))
    out_tools = {}
    for fn in files:
        old = C.read_json(os.path.join(gd, fn), None)
        rr = _rerun_tool(ledger, fn, ds)
        if rr is None:
            out_tools[fn] = {"ok": True, "skipped": True, "reason": u"未知工具文件，跳过"}
            continue
        if not rr.get("ok"):
            out_tools[fn] = {"ok": False, "reason": rr.get("message")}
            continue
        cur = rr.get("data")
        same = (json.dumps(old, ensure_ascii=False, sort_keys=True) ==
                json.dumps(cur, ensure_ascii=False, sort_keys=True))
        dkeys = []
        if isinstance(old, dict) and isinstance(cur, dict):
            for k in sorted(set(old.keys()) | set(cur.keys())):
                if old.get(k) != cur.get(k):
                    dkeys.append(k)
        out_tools[fn] = {"ok": same, "skipped": False, "diff_keys": dkeys[:20]}
    meta = C.read_json(os.path.join(gd, "source_fingerprints.json"), {}) or {}
    before = meta.get("before") or {}
    after = store.r2_source_fingerprints(ledger)
    fdiff = [k for k in sorted(set(before.keys()) | set(after.keys())) if before.get(k) != after.get(k)]
    chain = audit.verify_chain(ledger)
    tools_ok = all(v.get("ok") for v in out_tools.values())
    ok = bool(tools_ok and not fdiff and chain.get("ok") and files)
    return {"ok": ok, "compared": bool(files), "group_dir": gd,
            "today": ds, "tool_count": len(files), "tools": out_tools,
            "r2_fingerprints_ok": (len(fdiff) == 0), "r2_diff": fdiff[:20],
            "audit_chain": {"ok": chain.get("ok"), "checked": chain.get("checked")}}


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def run_selftest():
    import fixtures as F
    print(u"=== 影子对拍 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_shadow_")
    bad = 0
    total = 6
    try:
        import orchestrator as O
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        run = O.run_shadow_session(ledger, "AG-DAILY", today="2026-12-23")
        r1 = compare_recheck(ledger, today="2026-12-23")
        ok1 = (run["ok"] and r1["compared"] and r1["ok"] and r1["diff_count"] == 0
               and len(r1["checked_keys"]) == len(COMPARE_KEYS))
        print(u"案例1 影子会话后复测队列与 R2 直接调用逐字段一致：%s" % (u"过" if ok1 else u"不合格"))

        sp = r1.get("shadow_file")
        sh = C.read_json(sp, {})
        orig_quota = sh.get("quota")
        sh["quota"] = 99
        store.atomic_write_json(sp, sh)
        r2 = compare_recheck(ledger, today="2026-12-23")
        ok2 = (r2["compared"] and (not r2["ok"]) and any(x["key"] == "quota" for x in r2["diff"]))
        print(u"案例2 篡改影子 quota 后对拍能报差异：%s" % (u"过" if ok2 else u"不合格"))

        # 恢复影子文件再测指纹差异检测
        sh["quota"] = orig_quota
        store.atomic_write_json(sp, sh)
        r2b = compare_recheck(ledger, today="2026-12-23")
        meta = C.read_json(os.path.join(os.path.dirname(sp), "source_fingerprints.json"), {})
        meta["before"][u"S卷-学期/错题库-S.csv"] = "0" * 64
        store.atomic_write_json(os.path.join(os.path.dirname(sp), "source_fingerprints.json"), meta)
        r3 = compare_recheck(ledger, today="2026-12-23")
        ok3 = (r2b["ok"] and (not r3["ok"]) and r3["r2_fingerprints"]["checked"]
               and not r3["r2_fingerprints"]["ok"])
        print(u"案例3 影子会话前后 R2 指纹不一致可被发现：%s" % (u"过" if ok3 else u"不合格"))

        # 审计链正常
        ok4 = audit.verify_chain(ledger)["ok"]
        print(u"案例4 影子会话审计哈希链完整：%s" % (u"过" if ok4 else u"不合格"))
        ledger_c = os.path.join(tmp, u"ledger_p5_s")
        F.make_sample_ledger(ledger_c, today="2026-12-23")
        run_c = O.run_session(ledger_c, "AG-WEEKLY", today="2026-12-23", mode="shadow")
        gd_c = os.path.join(store.r3_root(ledger_c), run_c["data"]["artifact_dir"])
        rc5 = compare_shadow_tools(ledger_c, today="2026-12-23", group_dir=gd_c)
        rc5_auto = compare_shadow_tools(ledger_c, today="2026-12-23", role="AG-WEEKLY")
        ok5 = bool(run_c["ok"] and rc5["ok"] and rc5["compared"] and rc5["tool_count"] >= 3
                   and rc5_auto["ok"] and rc5_auto.get("group_dir") == gd_c)
        print(u"案例5 多工具对拍：AG-WEEKLY 影子会话全部 tool_* 输出与 R2 现调一致：%s" % (u"过" if ok5 else u"不合格"))

        tf_c = os.path.join(gd_c, "tool_six_dim_stats.json")
        obj_c = C.read_json(tf_c, {})
        obj_c["available"] = True if not obj_c.get("available") else False
        store.atomic_write_json(tf_c, obj_c)
        rc6 = compare_shadow_tools(ledger_c, today="2026-12-23", group_dir=gd_c)
        ok6 = (rc6["compared"] and (not rc6["ok"]) and not rc6["tools"]["tool_six_dim_stats.json"]["ok"])
        print(u"案例6 多工具对拍：篡改六维统计影子结果可被检出差异：%s" % (u"过" if ok6 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 影子对拍 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", None)
    if not ledger or ledger is True or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    today = arg("--today", None)
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    if "--tools" in sys.argv:
        gdir = arg("--group", None)
        role_a = arg("--role", None)
        ds_t = arg("--today", None)
        rd = compare_shadow_tools(ledger, today=ds_t if isinstance(ds_t, str) else None,
                                  group_dir=gdir if isinstance(gdir, str) else None,
                                  role=role_a if isinstance(role_a, str) else None)
        res_t = {"ok": rd["ok"], "code": 0 if rd["ok"] else 1,
                 "message": u"影子多工具对拍：%s" % (u"全部一致" if rd["ok"] else u"存在差异或未完成对拍"),
                 "data": rd}
        C.output_envelope(res_t, as_json=("--json" in sys.argv), title=u"R3 影子多工具对拍 %s" % VERSION)
        if "--json" not in sys.argv:
            C.print_sediment_footer()
        return res_t["code"]
    shadow_json = arg("--shadow", None)
    res_data = compare_recheck(ledger, today=today,
                               shadow_json=os.path.abspath(shadow_json) if isinstance(shadow_json, str) else None)
    res = {"ok": res_data["ok"], "code": 0 if res_data["ok"] else 1,
           "message": u"影子对拍：%s" % (u"一致" if res_data["ok"] else res_data.get("reason") or u"存在差异"),
           "data": res_data}
    C.output_envelope(res, as_json=("--json" in sys.argv), title=u"R3 影子对拍 %s" % VERSION)
    if "--json" not in sys.argv:
        C.print_sediment_footer()
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())