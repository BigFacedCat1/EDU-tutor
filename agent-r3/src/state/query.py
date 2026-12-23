# -*- coding: utf-8 -*-
"""R3 状态库只读查询（VERSION R1）
对 V1 快照做只读查询：按实体/主键/字段过滤、汇总、跨窗待办状态位。
不写任何文件。

用法：
  python agent-r3/src/state/query.py --snapshot "<快照.json>" --summary
  python agent-r3/src/state/query.py --snapshot "<快照.json>" --entity error_item --filter subject=MAT
  python agent-r3/src/state/query.py --snapshot "<快照.json>" --pending
  python agent-r3/src/state/query.py --ledger "<学情台账>" --pending --json
  python agent-r3/src/state/query.py --rules | --selftest
退出码：0 成功｜2 参数/读不到快照
"""
import os
import sys
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
for _p in (HERE, SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import snapshot_builder as SB  # noqa: E402

VERSION = "R1"
PENDING_FILL = u"补填=待窗3"
PENDING_PROGRESS = u"状态=待落表"
PENDING_RECHECK = u"复测排期=待窗3"
PENDING_SCHEDULE = u"排期=待排"

RULES = [
    ("Q01", "只读快照，不写任何文件；--ledger 时在内存里构建快照，不落盘"),
    ("Q02", "按实体查：--entity 返回该实体数组；--id 只取该实体第一条"),
    ("Q03", "--filter key=value 可重复，多个条件按 AND 匹配；值按字符串相等比较"),
    ("Q04", "--pending 固定返回六类状态位：补填待窗3、复测排期待窗3、排期待排、积压、到期未复测、转交待认领"),
    ("Q05", "--summary 输出各实体条数 + 错题/复测/转交关键计数 + 校验结论"),
    ("Q06", "查询结果只含快照内已有字段，不臆造缺失值"),
]


def arg_many(name):
    out = []
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            out.append(sys.argv[i + 1])
        elif a.startswith(name + "="):
            out.append(a[len(name) + 1:])
    return out


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


class StateView(object):
    def __init__(self, snapshot):
        self.snap = snapshot
        self.entities = snapshot.get("entities") or {}

    def list(self, entity):
        return self.entities.get(entity) or []

    def get(self, entity, pk_value):
        for it in self.list(entity):
            for k in ("record_id", "kp_id", "recheck_id", "paper_id", "session_id",
                      "plan_id", "event_id", "audit_id", "tb_id", "ticket_id",
                      "student_id", "subject_code"):
                if k in it and str(it.get(k)) == str(pk_value):
                    return it
        return None

    def filter(self, entity, pairs):
        rows = self.list(entity)
        if not pairs:
            return rows
        out = []
        for it in rows:
            good = True
            for kv in pairs:
                if "=" not in kv:
                    continue
                k, v = kv.split("=", 1)
                val = it.get(k)
                if isinstance(val, bool):
                    val = "true" if val else "false"
                if str(val if val is not None else "") != v:
                    good = False
                    break
            if good:
                out.append(it)
        return out

    def pending(self):
        errs = self.list("error_item")
        tasks = self.list("recheck_task")
        ho = self.list("handoff_ticket")
        today = self.snap.get("today") or C.today_date().strftime("%Y-%m-%d")
        res = {
            "补填待窗3": [],
            "复测排期待窗3": [],
            "排期待排": [],
            "积压": [],
            "到期未复测": [],
            "转交待认领": [],
        }
        for e in errs:
            tags = e.get("deep_trace_tags") or ""
            rid = e.get("record_id")
            if PENDING_FILL in tags:
                res["补填待窗3"].append({"id": rid, "subject": e.get("subject"),
                                       "origin": e.get("origin")})
            if PENDING_RECHECK in tags:
                res["复测排期待窗3"].append({"id": rid, "subject": e.get("subject"),
                                          "origin": e.get("origin")})
            if PENDING_SCHEDULE in tags:
                res["排期待排"].append({"id": rid, "subject": e.get("subject"),
                                      "due": e.get("recheck_date")})
            if e.get("derived.is_backlog"):
                res["积压"].append({"id": rid, "subject": e.get("subject"),
                                  "last_action_at": e.get("last_action_at")})
            if e.get("derived.is_overdue"):
                res["到期未复测"].append({"id": rid, "subject": e.get("subject"),
                                       "due": e.get("recheck_date")})
        for h in ho:
            if h.get("status") == u"待认领":
                res["转交待认领"].append({"id": h.get("ticket_id"), "to": h.get("to_agent"),
                                       "item": h.get("item"), "created_at": h.get("created_at")})
        counts = dict((k, len(v)) for k, v in res.items())
        return {"today": today, "counts": counts, "items": res}

    def summary(self):
        counts = dict((k, len(v)) for k, v in self.entities.items())
        errs = self.list("error_item")
        tasks = self.list("recheck_task")
        ho = self.list("handoff_ticket")
        pending = self.pending()
        return {
            "schema": self.snap.get("schema"),
            "today": self.snap.get("today"),
            "counts": counts,
            "error": {
                "total": len(errs),
                "backlog": sum(1 for e in errs if e.get("derived.is_backlog")),
                "overdue": sum(1 for e in errs if e.get("derived.is_overdue")),
                "pending_fill": pending["counts"].get("补填待窗3", 0),
            },
            "recheck_task": {
                "total": len(tasks),
                "waiting": sum(1 for t in tasks if t.get("state") == u"待排"),
                "scheduled": sum(1 for t in tasks if t.get("state") == u"已排"),
                "done": sum(1 for t in tasks if t.get("state") == u"已完成"),
            },
            "handoff": {
                "total": len(ho),
                "waiting": sum(1 for h in ho if h.get("status") == u"待认领"),
            },
            "validation": self.snap.get("meta", {}).get("validation", {}),
        }


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== 状态库查询 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_query_")
    bad = 0
    total = 4
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        snap = SB.build_snapshot(ledger, today="2026-12-23")
        v = StateView(snap)
        ok1 = len(v.list("error_item")) == 5 and v.get("error_item", "RJ-1215-01") is not None
        print(u"案例1 按实体/主键查询到错题：%s" % (u"过" if ok1 else u"不合格"))
        rows = v.filter("error_item", ["subject=MAT"])
        ok2 = len(rows) == 2
        print(u"案例2 按字段过滤（数学 2 条）：%s" % (u"过" if ok2 else u"不合格"))
        p = v.pending()
        ok3 = (p["counts"].get("补填待窗3") == 1 and p["counts"].get("排期待排") == 1
               and p["counts"].get("转交待认领") == 1 and p["counts"].get("到期未复测", 0) >= 2)
        print(u"案例3 六类状态位可查（补填1/待排1/转交1/到期≥2）：%s" % (u"过" if ok3 else u"不合格"))
        s = v.summary()
        ok4 = (s["error"]["total"] == 5 and s["handoff"]["waiting"] == 1
               and s["validation"].get("ok") is True)
        print(u"案例4 汇总计数与校验结论一致：%s" % (u"过" if ok4 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 状态库查询 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    as_json = "--json" in sys.argv
    snap_path = arg("--snapshot", None)
    ledger = arg("--ledger", None)
    snap = None
    if snap_path and snap_path is not True:
        snap = C.read_json(os.path.abspath(snap_path), None)
        if not isinstance(snap, dict):
            print(u"快照读不到或不是合法 JSON：%s" % snap_path)
            return 2
    elif ledger and ledger is not True and os.path.isdir(ledger):
        snap = SB.build_snapshot(ledger, today=arg("--today", None))
    else:
        print(u"需要 --snapshot <快照.json> 或 --ledger <学情台账>")
        return 2

    v = StateView(snap)
    out = None
    if "--summary" in sys.argv:
        out = {"ok": True, "code": 0, "message": u"状态库汇总", "data": v.summary()}
    elif "--pending" in sys.argv:
        out = {"ok": True, "code": 0, "message": u"跨窗状态位待办", "data": v.pending()}
    else:
        entity = arg("--entity", None)
        if not entity or entity is True:
            print(u"需要 --entity <实体名>，或 --summary / --pending")
            return 2
        ent = [k for k in (snap.get("entities") or {}).keys() if k == entity]
        if not ent:
            print(u"未知实体：%s" % entity)
            return 2
        pk = arg("--id", None)
        if pk and pk is not True:
            row = v.get(entity, pk)
            rows = [row] if row else []
        else:
            rows = v.filter(entity, arg_many("--filter"))
        fields = arg("--fields", None)
        if fields and fields is not True:
            keep = [x.strip() for x in fields.split(",") if x.strip()]
            rows = [dict((k, r.get(k)) for k in keep) for r in rows]
        out = {"ok": True, "code": 0, "message": u"%s 查询到 %d 条" % (entity, len(rows)),
               "data": {"entity": entity, "rows": rows}}
    C.output_envelope(out, as_json=as_json, title=u"R3 状态库查询 %s" % VERSION)
    if not as_json:
        C.print_sediment_footer()
    return 0


if __name__ == "__main__":
    sys.exit(main())