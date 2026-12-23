# -*- coding: utf-8 -*-
"""R3 总控循环 ORCH（VERSION R2 · 影子模式 + P3 白名单真实写入）
实现九步总控循环的可运行骨架：
  1 加载角色白名单 → 2 内存构建快照 → 3 领任务 → 4 选只读工具 → 5 调工具
  → 6 生成写提案 → 7 网关权限校验 → 8 影子落盘/真实写入 + 事件/审计 → 9 会话收尾 + 转交/任务
shadow：只写 <台账>/_r3/（sessions / shadow / events / audit / schedule），绝不写 R2 主数据。
real  ：仅 AG-DAILY / AG-INDEX，经网关 P3 白名单调用 R2 共享层；会话产物写 _r3/writes/；
        仅允许预期目标文件变化，其余 R2 文件指纹必须不变。

用法：
  python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-DAILY --today 2026-12-23 --json
  python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-INDEX --today 2026-12-23 --idem-key window:2026-12-23:AG-INDEX
  python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --mode real --role AG-DAILY --today 2026-12-23 --idem-key real:2026-12-23:AG-DAILY --actions-file "<回写动作.json>" --json
  python agent-r3/src/runtime/orchestrator.py --rules | --selftest
退出码：0 成功｜1 有失败项｜2 参数错误/模式不允许
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
TOOLS = os.path.join(SRC, "tools")
for _p in (SRC, STATE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import policy  # noqa: E402
import audit  # noqa: E402
import session as S  # noqa: E402
import scheduler  # noqa: E402
import gateway as GW  # noqa: E402
import readonly as RO  # noqa: E402
import snapshot_builder as SB  # noqa: E402
import model as M  # noqa: E402
import writer as WR  # noqa: E402

VERSION = "R2"
AGENT_ROLES = list(policy.AGENTS)
REAL_ROLES = ["AG-DAILY", "AG-INDEX"]
WINDOW = {"AG-INDEX": 1, "AG-QA": 2, "AG-DAILY": 3, "AG-WEEKLY": 4, "AG-EXAM": 5, "AG-RULE": 6}

RULES = [
    ("O01", "一次 run_session = 一个学习会话（session_id=LS-YYYYMMDD-<角色码>-NN）；shadow 标 shadow=true，real 标 false"),
    ("O02", "快照在内存里由 snapshot_builder 构建，读 R2 来源文件但不落 R2 目录"),
    ("O03", "角色只用只读工具：待办扫描、复测队列、每日计划(--no-write)、共享层 status"),
    ("O04", "所有写意图只能作为写提案提交网关；本模块不直接写 R2 文件或共享层"),
    ("O05", "shadow 产物写 <台账>/_r3/shadow/<date>/<session_id>/；real 会话产物写 <台账>/_r3/writes/<date>/<session_id>/"),
    ("O06", "shadow 会话前后 R2 来源指纹必须完全一致；real 会话只允许本次实际写入的目标文件（含 S7）变化，其余不一致即失败"),
    ("O07", "带 idem_key 的重复调用幂等返回已有任务结果，不重复开会话、不重复写盘"),
    ("O08", "失败时任务 attempts+1（最多 2 次），并记录错误原因"),
    ("O09", "real 模式仅开放 AG-DAILY（需 --actions-file 给复测结果动作）与 AG-INDEX（自动认领到本角色的待认领转交单）；其余角色拒绝"),
    ("O10", "real 模式必须显式带 idem_key 或 task_id；CLI 不自动生成幂等键"),
]

DEFAULT_IDEM_PREFIX = "manual"


def _date_s(today=None):
    if today:
        return C.today_date(today).strftime("%Y-%m-%d")
    return C.today_date().strftime("%Y-%m-%d")


def _shadow_dir(ledger, date_s, sid):
    p = store.ensure_runtime(ledger, "shadow")
    d = os.path.join(p["shadow"], date_s, sid)
    store.ensure_dir(d)
    return d


def _write_shadow_json(shadow_dir, name, obj):
    path = os.path.join(shadow_dir, name)
    store.atomic_write_json(path, obj)
    return path


def collect_readonly(ledger, role, today):
    """按角色调只读工具，返回 (saved_files: {name: data}, status: {name: ok/message}, errors)。"""
    outputs = {}
    status = {}
    errors = []
    win = WINDOW.get(role, 3)
    if role == "AG-WEEKLY":
        st = RO.t_scan_todo(ledger, all_windows=True)
        st_name = "tool_scan_todo_all.json"
    else:
        st = RO.t_scan_todo(ledger, win=str(win))
        st_name = "tool_scan_todo_win%d.json" % win
    outputs[st_name] = st.get("data")
    status["scan_todo"] = {"ok": st.get("ok"), "message": st.get("message")}
    if not st.get("ok"):
        errors.append(u"scan_todo: %s" % st.get("message"))

    if role in ("AG-DAILY", "AG-INDEX"):
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        if role == "AG-DAILY":
            rq = RO.t_recheck_queue(ledger, today=today, csv_path=csvp)
            outputs["tool_recheck_queue.json"] = rq.get("data")
            status["recheck_queue"] = {"ok": rq.get("ok"), "message": rq.get("message")}
            if not rq.get("ok"):
                errors.append(u"recheck_queue: %s" % rq.get("message"))
        dp = RO.t_daily_plan(ledger, today=today)
        outputs["tool_daily_plan.json"] = dp.get("data")
        status["daily_plan"] = {"ok": dp.get("ok"), "message": dp.get("message")}
        if not dp.get("ok"):
            errors.append(u"daily_plan: %s" % dp.get("message"))

    if role == "AG-RULE":
        ws = RO.t_write_status(ledger)
        outputs["tool_write_status.json"] = ws.get("data")
        status["write_status"] = {"ok": ws.get("ok"), "message": ws.get("message")}
        if not ws.get("ok"):
            errors.append(u"write_status: %s" % ws.get("message"))
    return outputs, status, errors, st_name


def _writes_dir(ledger, date_s, sid):
    p = store.ensure_runtime(ledger, "writes")
    d = os.path.join(p["writes"], date_s, sid)
    store.ensure_dir(d)
    return d


def _norm_fp(fp):
    return {str(k).replace("\\", "/"): v for k, v in (fp or {}).items()}


def build_proposals(role, snapshot, sess, today, mode="shadow", actions=None):
    """生成写提案。
    shadow：演示合法提案（认领本角色待认领转交单）。
    real  ：外部给的动作原样透传（网关 P10/P12 校验）；AG-INDEX 未给动作时自动生成认领本角色待认领单提案。
    """
    proposals = []
    now = C.now_str()
    if mode == "real":
        if actions:
            for a in actions:
                if not isinstance(a, dict):
                    continue
                item = dict(a)
                item.setdefault("op", "update")
                item.setdefault("reason", u"真实会话 %s" % sess.get("session_id"))
                proposals.append(item)
            return proposals
        if role == "AG-INDEX":
            for t in (snapshot.get("entities") or {}).get("handoff_ticket") or []:
                if t.get("status") == u"待认领" and t.get("to_agent") == "AG-INDEX":
                    proposals.append({
                        "op": "update",
                        "entity": "handoff_ticket",
                        "entity_id": t.get("ticket_id"),
                        "existing": t,
                        "payload": {"status": u"已认领", "claimed_at": now},
                        "reason": u"真实会话 %s 认领转交单：%s" % (sess.get("session_id"), t.get("item") or ""),
                    })
        return proposals
    for t in (snapshot.get("entities") or {}).get("handoff_ticket") or []:
        if t.get("status") == u"待认领" and t.get("to_agent") == role:
            proposals.append({
                "op": "update",
                "entity": "handoff_ticket",
                "entity_id": t.get("ticket_id"),
                "existing": t,
                "payload": {"status": u"已认领", "claimed_at": now},
                "reason": u"影子会话 %s 认领转交单：%s" % (sess.get("session_id"), t.get("item") or ""),
            })
    return proposals


def run_session(ledger, role, today=None, task_id=None, idem_key=None, trigger=u"手动",
                mode="shadow", actions=None):
    if role not in AGENT_ROLES:
        return {"ok": False, "code": 2, "message": u"角色必须是六个子 Agent 之一：%s" % role, "data": {}}
    if mode not in ("shadow", "real"):
        return {"ok": False, "code": 2, "message": u"mode 只能是 shadow 或 real", "data": {}}
    if mode == "real" and role not in REAL_ROLES:
        return {"ok": False, "code": 2,
                "message": u"real 模式仅开放 %s；%s 只能影子运行" % (u"/".join(REAL_ROLES), role),
                "data": {}}
    if mode == "real" and not idem_key and not task_id:
        return {"ok": False, "code": 2, "message": u"real 模式必须显式给 idem_key 或 task_id", "data": {}}
    date_s = _date_s(today)
    # 幂等 / 任务认领
    task = None
    if idem_key:
        task, created = scheduler.add_task(ledger, role, u"窗口任务", idem_key,
                                           scheduled_for="%s 20:00:00" % date_s,
                                           payload={"role": role, "date": date_s, "mode": mode},
                                           window=WINDOW.get(role))
        if not created and task.get("state") == u"已执行":
            sess = S.get_session(ledger, task.get("session_id") or "") or {}
            return {
                "ok": True, "code": 0, "message": u"幂等命中：该任务已执行，不重复开会话",
                "data": {"idempotent": True, "mode": mode, "task": task, "session": sess},
            }
        if not created and task.get("state") == u"执行中":
            return {"ok": False, "code": 1, "message": u"幂等命中：任务正在执行中",
                    "data": {"idempotent": True, "mode": mode, "task": task}}
        task_id = task.get("task_id")
    if task_id:
        task, err = scheduler.claim_task(ledger, task_id)
        if err:
            return {"ok": False, "code": 1, "message": u"任务认领失败：%s" % err,
                    "data": {"task_id": task_id, "mode": mode}}

    before_fp = store.r2_source_fingerprints(ledger)
    sess = S.start_session(ledger, role, today=date_s, trigger=trigger, shadow=(mode == "shadow"))
    sid = sess["session_id"]
    adir = _shadow_dir(ledger, date_s, sid) if mode == "shadow" else _writes_dir(ledger, date_s, sid)
    _write_shadow_json(adir, "source_fingerprints.json", {"before": before_fp, "session_id": sid, "mode": mode})

    snapshot = SB.build_snapshot(ledger, today=date_s)
    _write_shadow_json(adir, "snapshot_summary.json", {
        "schema": snapshot.get("schema"),
        "today": snapshot.get("today"),
        "counts": (snapshot.get("meta") or {}).get("counts"),
        "validation_ok": ((snapshot.get("meta") or {}).get("validation") or {}).get("ok"),
        "warnings": len((snapshot.get("meta") or {}).get("validation", {}).get("warnings") or []),
    })

    tool_outputs, tool_status, tool_errors, st_name = collect_readonly(ledger, role, date_s)
    saved_rels = []
    for name, data in tool_outputs.items():
        if data is not None:
            _write_shadow_json(adir, name, data)
            saved_rels.append(os.path.relpath(os.path.join(adir, name), store.r3_root(ledger)).replace("\\", "/"))

    proposals = build_proposals(role, snapshot, sess, date_s, mode=mode, actions=actions)
    gw = GW.Gateway(ledger, mode=mode)
    if proposals:
        gw_res = gw.submit(role, sess, proposals)
    else:
        gw_res = {"ok": True, "code": 0, "message": u"本轮无写提案",
                  "data": {"mode": mode, "total": 0, "allowed": 0, "written": 0, "denied": 0,
                           "results": [], "shadow_files": [], "event_ids": [], "audit_ids": []}}
    _write_shadow_json(adir, "proposals_result.json", gw_res)
    saved_rels.append(os.path.relpath(os.path.join(adir, "proposals_result.json"), store.r3_root(ledger)).replace("\\", "/"))
    for rel in gw_res["data"].get("shadow_files") or []:
        if rel not in saved_rels:
            saved_rels.append(rel)
    for cf in (gw_res["data"].get("written_files") or []):
        if cf not in saved_rels:
            saved_rels.append(cf)

    after_fp = store.r2_source_fingerprints(ledger)
    bfp, afp = _norm_fp(before_fp), _norm_fp(after_fp)
    all_keys = sorted(set(bfp) | set(afp))
    changed_files = [k for k in all_keys if bfp.get(k) != afp.get(k)]
    r2_untouched = (len(changed_files) == 0)
    expected = []
    for r in gw_res["data"].get("results") or []:
        if r.get("written"):
            for cf in (r.get("changed_files") or ([r.get("target_file")] if r.get("target_file") else [])):
                if cf:
                    expected.append(str(cf).replace("\\", "/"))
    expected = sorted(set(expected))
    unexpected = [k for k in changed_files if k not in expected]
    missing = [k for k in expected if k not in changed_files]
    r2_consistent = (not unexpected) and (not missing) and (r2_untouched if mode == "shadow" else True)
    chain = audit.verify_chain(ledger)
    tools_ok = len(tool_errors) == 0
    run_ok = bool(tools_ok and r2_consistent and gw_res.get("ok") and chain.get("ok"))

    if mode == "shadow":
        summary = (u"%s %s：只读工具 %d 项%s；写提案 %d（通过 %d/拒绝 %d）；R2 未改=%s；审计链=%s" % (
            role, date_s, len(tool_status), u"全部成功" if tools_ok else u"有失败",
            gw_res["data"].get("total", 0), gw_res["data"].get("allowed", 0), gw_res["data"].get("denied", 0),
            u"是" if r2_untouched else u"否", u"完整" if chain.get("ok") else u"异常"))
    else:
        summary = (u"%s %s：真实写入会话（P3 白名单，影子=%d）；写提案 %d（允许 %d/实际写入 %d/拒绝 %d）；"
                   u"R2 变化符合预期=%s（实际变化 %d/预期 %d/意外 %d/缺失 %d）；审计链=%s" % (
                       role, date_s, int(sess.get("shadow", False)),
                       gw_res["data"].get("total", 0), gw_res["data"].get("allowed", 0),
                       gw_res["data"].get("written", 0), gw_res["data"].get("denied", 0),
                       u"是" if r2_consistent else u"否", len(changed_files), len(expected),
                       len(unexpected), len(missing), u"完整" if chain.get("ok") else u"异常"))
    final = S.finish_session(ledger, sid, summary=summary, output_refs=saved_rels,
                             status=u"已完成" if (tools_ok and r2_consistent) else u"已中止")

    if task_id:
        if run_ok:
            task = scheduler.complete_task(ledger, task_id, session_id=sid)
        else:
            err_msg = u"; ".join(tool_errors) or (u"" if gw_res.get("ok") else gw_res.get("message") or u"") or summary
            task = scheduler.fail_task(ledger, task_id, error=err_msg)

    data = {
        "idempotent": False,
        "mode": mode,
        "session": final,
        "artifact_dir": os.path.relpath(adir, store.r3_root(ledger)).replace("\\", "/"),
        "tools": tool_status,
        "tool_errors": tool_errors,
        "proposals": gw_res["data"],
        "r2_untouched": r2_untouched,
        "r2_consistent": r2_consistent,
        "changed_files": changed_files,
        "expected_changed": expected,
        "unexpected_changed": unexpected,
        "missing_expected": missing,
        "audit_chain": {"ok": chain.get("ok"), "checked": chain.get("checked")},
        "task": task,
    }
    if mode == "shadow":
        data["shadow_dir"] = data["artifact_dir"]
    return {"ok": run_ok, "code": 0 if run_ok else 1, "message": summary, "data": data}


def run_shadow_session(ledger, role, today=None, task_id=None, idem_key=None, trigger=u"手动"):
    """P2 兼容包装：固定 shadow 模式。"""
    return run_session(ledger, role, today=today, task_id=task_id, idem_key=idem_key,
                       trigger=trigger, mode="shadow")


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
    print(u"=== 总控循环 ORCH 自测（%s 影子模式 + P3 白名单真实写入） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_orch_")
    bad = 0
    total = 6
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        before = C.sha256_file(csvp)

        r1 = run_shadow_session(ledger, "AG-DAILY", today="2026-12-23")
        d1 = r1["data"]
        sdir = os.path.join(store.r3_root(ledger), d1["shadow_dir"])
        ok1 = (r1["ok"] and d1["session"]["session_id"] == "LS-20261223-AG-DAILY-01"
               and os.path.isfile(os.path.join(sdir, "tool_recheck_queue.json"))
               and os.path.isfile(os.path.join(sdir, "snapshot_summary.json"))
               and d1["proposals"]["allowed"] == 1 and d1["r2_untouched"]
               and audit.verify_chain(ledger)["ok"])
        print(u"案例1 AG-DAILY 影子会话跑通：认领提案 1 项通过、产物在 shadow、审计链完整：%s" % (u"过" if ok1 else u"不合格"))

        r2 = run_shadow_session(ledger, "AG-INDEX", today="2026-12-23")
        d2 = r2["data"]
        sdir2 = os.path.join(store.r3_root(ledger), d2["shadow_dir"])
        ok2 = (r2["ok"] and d2["session"]["session_id"] == "LS-20261223-AG-INDEX-01"
               and os.path.isfile(os.path.join(sdir2, "tool_scan_todo_win1.json"))
               and d2["proposals"]["total"] == 0 and d2["r2_untouched"])
        print(u"案例2 AG-INDEX 影子会话跑通：只读定位、无写提案、R2 未改：%s" % (u"过" if ok2 else u"不合格"))

        r3 = run_shadow_session(ledger, "AG-DAILY", today="2026-12-23")
        ok3 = (r3["ok"] and r3["data"]["session"]["session_id"] == "LS-20261223-AG-DAILY-02")
        print(u"案例3 同日再次运行 AG-DAILY 会话序号递增为 -02：%s" % (u"过" if ok3 else u"不合格"))

        r4a = run_shadow_session(ledger, "AG-QA", today="2026-12-23", idem_key="window:2026-12-23:AG-QA")
        r4b = run_shadow_session(ledger, "AG-QA", today="2026-12-23", idem_key="window:2026-12-23:AG-QA")
        ok4 = (r4a["ok"] and r4a["data"]["task"]["state"] == u"已执行"
               and r4a["data"]["task"]["session_id"] == r4a["data"]["session"]["session_id"]
               and r4b["ok"] and r4b["data"].get("idempotent") is True
               and C.sha256_file(csvp) == before)
        print(u"案例4 任务幂等：首次执行并回写 session_id，重复调用不重开会话：%s" % (u"过" if ok4 else u"不合格"))
        if C.sha256_file(csvp) != before:
            ok1 = False

        # 5 真实写入：AG-DAILY 复测结果回写 error_item（经网关 P3 白名单 + 共享层）
        actions = [{
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
            "payload": {"mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
                        "last_action_at": "2026-12-23"},
            "reason": u"自测：复测通过回写",
        }]
        r5 = run_session(ledger, "AG-DAILY", today="2026-12-23",
                         idem_key="real:2026-12-23:AG-DAILY", mode="real", actions=actions)
        d5 = r5["data"]
        wdir5 = os.path.join(store.r3_root(ledger), d5["artifact_dir"])
        csv5 = C.sha256_file(csvp)
        ok5 = (r5["ok"] and d5["mode"] == "real" and d5["session"].get("shadow") is False
               and os.path.isfile(os.path.join(wdir5, "proposals_result.json"))
               and d5["proposals"].get("written") == 1 and d5["r2_consistent"]
               and (not d5["r2_untouched"]) and d5["task"]["state"] == u"已执行"
               and u"24小时独立通过" in C.read_text(csvp)
               and u"S卷-学期/错题库-S.csv" in d5["changed_files"]
               and u"_共享层变更日志.md" in d5["expected_changed"]
               and audit.verify_chain(ledger)["ok"])
        print(u"案例5 AG-DAILY 真实写入：复测结果经共享层回写 CSV、会话 shadow=false、产物在 writes：%s" % (u"过" if ok5 else u"不合格"))

        # 6 真实写入：AG-INDEX 认领到本角色的待认领转交单 T-0002 + 幂等
        WR._add_ticket_to_fixture(ledger, u"| 2 | 2026-12-23 09:00 | 窗口 2 | 窗口 1 | 今日清单确认 | “清单再发一遍” | 待认领 | 当天 |")
        r6 = run_session(ledger, "AG-INDEX", today="2026-12-23",
                         idem_key="real:2026-12-23:AG-INDEX", mode="real")
        d6 = r6["data"]
        r6b = run_session(ledger, "AG-INDEX", today="2026-12-23",
                          idem_key="real:2026-12-23:AG-INDEX", mode="real")
        t2 = next((x for x in SB.build_handoffs(ledger, []) if x.get("ticket_id") == "T-0002"), {})
        ok6 = (r6["ok"] and d6["mode"] == "real" and d6["session"].get("shadow") is False
               and d6["proposals"].get("written") == 1 and d6["r2_consistent"]
               and t2.get("status") == u"已认领"
               and r6b["ok"] and r6b["data"].get("idempotent") is True
               and C.sha256_file(csvp) == csv5
               and audit.verify_chain(ledger)["ok"])
        print(u"案例6 AG-INDEX 真实写入：自动认领 T-0002 经共享层落盘、重复调用幂等不写盘、CSV 未变：%s" % (u"过" if ok6 else u"不合格"))

        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def _load_actions(actions_file, actions_json):
    if actions_json:
        try:
            obj = json.loads(actions_json)
        except Exception as e:
            return None, u"--actions JSON 解析失败：%s" % e
        if not isinstance(obj, list):
            return None, u"--actions 必须是 JSON 数组"
        return obj, None
    if actions_file:
        p = actions_file if os.path.isabs(actions_file) else os.path.abspath(actions_file)
        if not os.path.isfile(p):
            return None, u"--actions-file 不存在：%s" % actions_file
        try:
            obj = json.loads(C.read_text(p))
        except Exception as e:
            return None, u"--actions-file 解析失败：%s" % e
        if isinstance(obj, dict) and isinstance(obj.get("actions"), list):
            obj = obj["actions"]
        if not isinstance(obj, list):
            return None, u"动作文件必须是 JSON 数组（或 {\"actions\": [...]}）"
        return obj, None
    return None, None


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 总控循环 ORCH %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", None)
    if not ledger or ledger is True or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    role = arg("--role", None)
    if not role or role is True:
        print(u"需要 --role（AG-INDEX/AG-QA/AG-DAILY/AG-WEEKLY/AG-EXAM/AG-RULE）")
        return 2
    mode = arg("--mode", "shadow")
    if mode is True or mode not in ("shadow", "real"):
        print(u"--mode 只能是 shadow 或 real")
        return 2
    today = arg("--today", None)
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    af = arg("--actions-file", None)
    aj = arg("--actions", None)
    actions, aerr = _load_actions(af if af is not True else None, aj if aj is not True else None)
    if aerr:
        print(aerr)
        return 2
    if mode == "real" and role not in REAL_ROLES:
        print(u"real 模式仅开放 %s；%s 只能影子运行" % (u"/".join(REAL_ROLES), role))
        return 2
    task_id = arg("--task-id", None)
    if task_id is True:
        task_id = None
    idem = arg("--idem-key", None)
    if not idem or idem is True:
        if task_id:
            idem = None
        elif mode == "real":
            print(u"real 模式必须显式给 --idem-key（或 --task-id），防止重复写盘。")
            return 2
        else:
            idem = "%s:%s:%s:%s" % (DEFAULT_IDEM_PREFIX, _date_s(today), role,
                                    C.now_str().replace("-", "").replace(":", "").replace(" ", "-"))
    res = run_session(ledger, role, today=today, task_id=task_id, idem_key=idem,
                      mode=mode, actions=actions)
    title = (u"R3 总控循环 %s｜真实写入（P3 白名单）" % VERSION if mode == "real"
             else u"R3 总控循环 %s｜影子模式" % VERSION)
    C.output_envelope(res, as_json=("--json" in sys.argv), title=title)
    if "--json" not in sys.argv:
        C.print_sediment_footer()
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())