# -*- coding: utf-8 -*-
"""R3 调度器 SCHED（VERSION R1 · P2 任务表）
任务表：<台账>/_r3/schedule.json（schema edu-r3-schedule/v1）
- 幂等：同 idem_key 重复登记直接返回已有任务
- 优先级：复测到期 > 用户消息 > 窗口任务/手动 > C 新数据 > B 半成品 > A 越界指路
- 失败：单任务最多尝试 max_attempts（默认 2）；用完置 失败，不阻塞其他任务
- 本机（开发机）不建真实定时；定时触发由客户端按设计 D8 负责，本模块只提供任务登记与状态流转

用法：
  python agent-r3/src/runtime/scheduler.py --ledger "<学情台账>" --list
  python agent-r3/src/runtime/scheduler.py --ledger "<学情台账>" --add --role AG-DAILY --kind 窗口任务 --idem-key window:2026-12-23:AG-DAILY --at "2026-12-23 20:00:00"
  python agent-r3/src/runtime/scheduler.py --ledger "<学情台账>" --complete --task-id SC-20261223-001
  python agent-r3/src/runtime/scheduler.py --rules | --selftest
"""
import os
import sys
import json
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import r3common as C  # noqa: E402
import store  # noqa: E402

VERSION = "R1"
SCHEMA = "edu-r3-schedule/v1"
STATES = [u"待执行", u"执行中", u"已执行", u"已跳过", u"失败"]
KINDS = [u"复测到期", u"用户消息", u"窗口任务", u"手动", u"C新数据待消费", u"B半成品交接", u"A越界指路"]
KIND_PRIORITY = {
    u"复测到期": 1, u"用户消息": 2, u"窗口任务": 3, u"手动": 3,
    u"C新数据待消费": 4, u"B半成品交接": 5, u"A越界指路": 6,
}

RULES = [
    ("D01", "任务表存 <台账>/_r3/schedule.json；只写 _r3，不碰 R2 主数据"),
    ("D02", "同 idem_key 幂等：重复 add 返回已有任务，created=false"),
    ("D03", "优先级：复测到期(1) > 用户消息(2) > 窗口任务/手动(3) > C新数据(4) > B半成品(5) > A越界指路(6)"),
    ("D04", "状态：待执行 → 执行中 → 已执行 / 待执行(失败重试) / 失败 / 已跳过"),
    ("D05", "失败重试最多 max_attempts=2 次；超过置失败并留 last_error"),
    ("D06", "task_id 规则 SC-YYYYMMDD-三位序号；跨日按日期分号"),
]


def priority_of(task):
    return KIND_PRIORITY.get(task.get("kind") or u"窗口任务", 3)


def _load(ledger):
    p = store.paths(ledger)
    data = C.read_json(p["schedule"], None)
    if not isinstance(data, dict):
        data = {"schema": SCHEMA, "tasks": [], "updated_at": None}
    data.setdefault("tasks", [])
    return data


def _save(ledger, data):
    p = store.ensure_runtime(ledger)
    data["updated_at"] = C.now_str()
    store.atomic_write_json(p["schedule"], data)


def _next_task_id(ledger, tasks):
    day = C.today_date().strftime("%Y%m%d")
    mx = 0
    for t in tasks:
        tid = t.get("task_id") or ""
        if tid.startswith("SC-%s-" % day):
            try:
                mx = max(mx, int(tid.rsplit("-", 1)[1]))
            except Exception:
                pass
    return "SC-%s-%03d" % (day, mx + 1)


def add_task(ledger, role, kind, idem_key, scheduled_for=None, payload=None, window=None,
             max_attempts=2):
    """登记任务；同 idem_key 已存在则返回已有任务。返回 (task, created)。"""
    if kind not in KINDS:
        raise ValueError(u"未知任务类型：%s" % kind)
    p = store.ensure_runtime(ledger)
    with store.FileLock(os.path.join(p["root"], "schedule")):
        data = _load(ledger)
        for t in data["tasks"]:
            if t.get("idem_key") == idem_key:
                return t, False
        now = C.now_str()
        task = {
            "task_id": _next_task_id(ledger, data["tasks"]),
            "role": role,
            "window": window,
            "kind": kind,
            "idem_key": idem_key,
            "scheduled_for": scheduled_for or now,
            "state": u"待执行",
            "priority": priority_of({"kind": kind}),
            "payload": payload or {},
            "attempts": 0,
            "max_attempts": int(max_attempts or 2),
            "last_error": "",
            "session_id": None,
            "created_at": now,
            "updated_at": now,
        }
        data["tasks"].append(task)
        _save(ledger, data)
        return task, True


def _find(data, task_id):
    for t in data["tasks"]:
        if t.get("task_id") == task_id:
            return t
    return None


def get_task(ledger, task_id):
    return _find(_load(ledger), task_id)


def list_tasks(ledger, state=None):
    data = _load(ledger)
    rows = data["tasks"]
    if state:
        rows = [t for t in rows if t.get("state") == state]
    return sorted(rows, key=lambda t: (priority_of(t), t.get("scheduled_for") or "", t.get("task_id") or ""))


def claim_task(ledger, task_id):
    p = store.ensure_runtime(ledger)
    with store.FileLock(os.path.join(p["root"], "schedule")):
        data = _load(ledger)
        t = _find(data, task_id)
        if not t:
            return None, u"任务不存在"
        if t.get("state") != u"待执行":
            return None, u"任务当前状态不是待执行：%s" % t.get("state")
        t["state"] = u"执行中"
        t["attempts"] = int(t.get("attempts") or 0) + 1
        t["updated_at"] = C.now_str()
        _save(ledger, data)
        return t, ""


def complete_task(ledger, task_id, session_id=None):
    p = store.ensure_runtime(ledger)
    with store.FileLock(os.path.join(p["root"], "schedule")):
        data = _load(ledger)
        t = _find(data, task_id)
        if not t:
            return None
        t["state"] = u"已执行"
        t["session_id"] = session_id or t.get("session_id")
        t["last_error"] = ""
        t["updated_at"] = C.now_str()
        _save(ledger, data)
        return t


def fail_task(ledger, task_id, error=""):
    p = store.ensure_runtime(ledger)
    with store.FileLock(os.path.join(p["root"], "schedule")):
        data = _load(ledger)
        t = _find(data, task_id)
        if not t:
            return None
        attempts = int(t.get("attempts") or 0)
        maxa = int(t.get("max_attempts") or 2)
        t["last_error"] = u"%s" % (error or "")
        t["state"] = u"失败" if attempts >= maxa else u"待执行"
        t["updated_at"] = C.now_str()
        _save(ledger, data)
        return t


def skip_task(ledger, task_id, reason=""):
    p = store.ensure_runtime(ledger)
    with store.FileLock(os.path.join(p["root"], "schedule")):
        data = _load(ledger)
        t = _find(data, task_id)
        if not t:
            return None
        t["state"] = u"已跳过"
        t["last_error"] = u"%s" % (reason or "")
        t["updated_at"] = C.now_str()
        _save(ledger, data)
        return t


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
    print(u"=== 调度器 SCHED 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_sched_")
    bad = 0
    total = 4
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")

        t1, c1 = add_task(ledger, "AG-DAILY", u"窗口任务", "window:2026-12-23:AG-DAILY",
                          "2026-12-23 20:00:00")
        t2, c2 = add_task(ledger, "AG-DAILY", u"窗口任务", "window:2026-12-23:AG-DAILY",
                          "2026-12-23 20:00:00")
        ok1 = (c1 is True and c2 is False and t1["task_id"] == t2["task_id"]
               and len(list_tasks(ledger)) == 1)
        print(u"案例1 同 idem_key 幂等，只建 1 条任务：%s" % (u"过" if ok1 else u"不合格"))

        add_task(ledger, "AG-INDEX", u"A越界指路", "handoff:T-0009", "2026-12-23 09:00:00")
        add_task(ledger, "AG-DAILY", u"复测到期", "due:2026-12-23:RJ-1215-01", "2026-12-23 19:30:00")
        rows = list_tasks(ledger)
        ok2 = (priority_of(rows[0]) == 1 and priority_of(rows[-1]) == 6
               and len(rows) == 3)
        print(u"案例2 任务按优先级排序（复测到期在前、A类在后）：%s" % (u"过" if ok2 else u"不合格"))

        claimed, err = claim_task(ledger, t1["task_id"])
        done = complete_task(ledger, t1["task_id"], session_id="LS-20261223-AG-DAILY-01")
        ok3 = (err == "" and claimed["state"] == u"执行中" and done["state"] == u"已执行"
               and done["attempts"] == 1 and done["session_id"] == "LS-20261223-AG-DAILY-01")
        print(u"案例3 认领→完成状态流转与 attempts 计数：%s" % (u"过" if ok3 else u"不合格"))

        ta, _ = add_task(ledger, "AG-QA", u"用户消息", "user:2026-12-23:01")
        claim_task(ledger, ta["task_id"])
        f1 = fail_task(ledger, ta["task_id"], "超时")
        ok4a = f1["state"] == u"待执行"
        claim_task(ledger, ta["task_id"])
        f2 = fail_task(ledger, ta["task_id"], "再次超时")
        ok4 = ok4a and f2["state"] == u"失败" and f2["attempts"] == 2
        print(u"案例4 失败重试 1 次后置失败并留错误：%s" % (u"过" if ok4 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 调度器 SCHED %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = arg("--ledger", None)
    if not ledger or ledger is True or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    as_json = "--json" in sys.argv
    if "--add" in sys.argv:
        role = arg("--role", None)
        kind = arg("--kind", u"窗口任务")
        idem = arg("--idem-key", None)
        if not role or not idem:
            print(u"--add 需要 --role 与 --idem-key")
            return 2
        payload_raw = arg("--payload", "{}")
        try:
            payload = json.loads(payload_raw if payload_raw is not True else "{}")
        except Exception:
            payload = {}
        task, created = add_task(ledger, role, kind, idem, arg("--at", None), payload,
                                 arg("--window", None))
        res = {"ok": True, "code": 0,
               "message": u"任务已登记" if created else u"幂等命中：已存在同 idem_key 任务",
               "data": {"created": created, "task": task}}
    elif "--complete" in sys.argv or "--fail" in sys.argv or "--skip" in sys.argv:
        tid = arg("--task-id", None)
        if not tid:
            print(u"需要 --task-id")
            return 2
        if "--complete" in sys.argv:
            t = complete_task(ledger, tid, arg("--session-id", None))
        elif "--fail" in sys.argv:
            t = fail_task(ledger, tid, arg("--error", ""))
        else:
            t = skip_task(ledger, tid, arg("--reason", ""))
        if not t:
            print(u"任务不存在：%s" % tid)
            return 2
        res = {"ok": True, "code": 0, "message": u"任务已更新", "data": {"task": t}}
    else:
        rows = list_tasks(ledger, state=arg("--state", None))
        res = {"ok": True, "code": 0, "message": u"共 %d 条任务" % len(rows), "data": {"tasks": rows}}
    C.output_envelope(res, as_json=as_json, title=u"R3 调度器 %s" % VERSION)
    if not as_json:
        C.print_sediment_footer()
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())