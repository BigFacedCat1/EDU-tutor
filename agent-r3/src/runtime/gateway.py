# -*- coding: utf-8 -*-
"""R3 写入网关 GW（VERSION R4 · P2 影子模式 + P3/P3.1 白名单真实写入）
所有写操作提案的必经入口：
  权限门（policy）→ 字段/值校验 →
    shadow：影子落盘（_r3/shadow/）→ 审计（哈希链）→ 事件日志；
    real  ：实时读 R2 现网记录 → writer 经 R2 `共享层写入.py` 落盘 → 审计/事件。
P3/P3.1 真实写入白名单（P10）：AG-DAILY error_item 复测结果更新；AG-INDEX handoff_ticket
建单/认领/结案；单次提交只允许 1 个动作；其余提议仍只走影子或拒绝。

用法：
  python agent-r3/src/runtime/gateway.py --ledger "<学情台账>" --role AG-DAILY \
      --op update --entity handoff_ticket --entity-id T-0001 \
      --payload '{"status":"已认领","claimed_at":"2026-12-23 20:10:00"}' --json
  python agent-r3/src/runtime/gateway.py --ledger "<学情台账>" --mode real --role AG-DAILY \
      --op update --entity error_item --entity-id RJ-1215-01 \
      --payload '{"mastery_status":"24小时独立通过","recheck_date":"2026-12-30","last_action_at":"2026-12-23"}' --json
  python agent-r3/src/runtime/gateway.py --ledger "<学情台账>" --verify-audit --json
  python agent-r3/src/runtime/gateway.py --rules | --selftest
退出码：0 全部通过｜1 有拒绝项或写盘失败｜2 参数/读错误
"""
import os
import re
import sys
import json
import uuid
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import policy  # noqa: E402
import audit  # noqa: E402
import session as S  # noqa: E402
import model as M  # noqa: E402
import writer as WR  # noqa: E402
import snapshot_builder as SB  # noqa: E402

VERSION = "R4"
RULES = policy.RULES + [
    ("G01", "网关是唯一写入口：所有动作先过权限门；shadow 只落 _r3/shadow/，real 只经 writer 走 R2 共享层，拒绝也写审计与告警事件"),
    ("G02", "影子产物只写 <台账>/_r3/shadow/<date>/<session_id>/，文件名 <序号>-<实体>-<主键>.json"),
    ("G03", "每次提交生成 correlation_id，串联审计记录与事件日志"),
    ("G04", "审计哈希链：record_hash=sha256(prev_hash+记录体)，prev_hash=上一条 record_hash"),
    ("G05", "系统时间戳（created_at/updated_at）由网关在权限门通过后补齐，不要求提案方填写"),
    ("G06", "real 模式单次提交仅允许 1 个动作；update 实时读 R2 现网、找不到按 P11 拒绝；权限门拒绝不写盘"),
    ("G07", "real 成功写审计 allowed=true + 事件(状态迁移/写入)；写盘失败写审计 allowed=true policy_ref=W_FAIL + 告警事件，网关 ok=false"),
    ("G08", "real 模式由网关补齐系统字段：update 补 claimed_at/closed_at/last_action_at；create 转交单补 ticket_id/created_at/status/dedupe_key/trigger_type（ticket_id 覆盖，不接受指定）；业务日期仍由提案方给"),
    ("G09", "real create 只允许 AG-INDEX 建转交单（handoff_ticket，自动续号插入未结表）；其余 create 一律 P10 拒绝（按 R2 第30条窗口1不写教学台账）"),
]


def _safe(s):
    return re.sub(r"[^0-9A-Za-z_.\-]+", "_", u"%s" % (s or "NA"))[:60]


def _new_correlation():
    return "CR-%s-%s" % (C.today_date().strftime("%Y%m%d"), uuid.uuid4().hex[:8])


def _entity_id_of(entity, action, ent):
    eid = action.get("entity_id")
    if eid:
        return u"%s" % eid
    pk = ent.get("primary_key")
    payload = action.get("payload") or {}
    if isinstance(pk, str):
        return u"%s" % (payload.get(pk) or "")
    if isinstance(pk, list):
        return "-".join(u"%s" % (payload.get(k) or "") for k in pk)
    return ""


class Gateway(object):
    def __init__(self, ledger, model=None, mode="shadow"):
        self.ledger = os.path.abspath(ledger)
        self.model = model or M.load_model()
        self.mode = mode

    def _shadow_path(self, session, seq, entity, eid):
        date_s = (session or {}).get("date") or C.today_date().strftime("%Y-%m-%d")
        sid = (session or {}).get("session_id") or "no-session"
        p = store.ensure_runtime(self.ledger, "shadow")
        d = os.path.join(p["shadow"], date_s, sid)
        store.ensure_dir(d)
        return os.path.join(d, "%02d-%s-%s.json" % (seq, _safe(entity), _safe(eid)))

    def submit(self, actor_role, session, actions, correlation_id=None):
        if self.mode == "real":
            return self._submit_real(actor_role, session, actions, correlation_id)
        if isinstance(session, str):
            sess = S.get_session(self.ledger, session) or {"session_id": session, "date": None}
        else:
            sess = session or {}
        sid = sess.get("session_id")
        cid = correlation_id or _new_correlation()
        results = []
        shadow_files = []
        event_ids = []
        audit_ids = []
        denied = 0
        for i, act in enumerate(actions or [], 1):
            op = (act.get("op") or act.get("action") or "update").strip()
            entity = act.get("entity") or ""
            payload = dict(act.get("payload") or {})
            existing = dict(act.get("existing") or {})
            ent = policy.entity_def(entity, self.model)
            eid = _entity_id_of(entity, act, ent or {})
            now = C.now_str()
            # create 时允许用 entity_id 充当主键
            check_payload = dict(payload)
            if ent and op == "create":
                pk = ent.get("primary_key")
                if isinstance(pk, str) and pk not in check_payload and eid:
                    check_payload[pk] = eid
            res = policy.check_operation(actor_role, entity, op, check_payload, existing,
                                         self.model, mode=self.mode)
            allowed = res["allowed"]
            pref = res["policy_ref"]
            reason = res["reason"]
            if allowed:
                out_payload = dict(check_payload)
                fields = dict((f.get("name"), f) for f in (ent.get("fields") or []))
                for ts_field in ("created_at", "updated_at"):
                    if ts_field == "created_at" and op != "create":
                        continue
                    if ts_field in fields and ts_field not in out_payload:
                        out_payload[ts_field] = now
                shadow_file = self._shadow_path(sess, i, entity, eid)
                art = {
                    "mode": "shadow",
                    "note": u"影子里草稿：已验证权限与字段，未写 R2 现网",
                    "correlation_id": cid,
                    "session_id": sid,
                    "actor_role": actor_role,
                    "op": op,
                    "entity": entity,
                    "entity_id": eid,
                    "payload": out_payload,
                    "existing_keys": sorted(existing.keys())[:20],
                    "staged_at": now,
                    "reason": act.get("reason") or "",
                }
                store.atomic_write_json(shadow_file, art)
                rel = os.path.relpath(shadow_file, store.r3_root(self.ledger)).replace("\\", "/")
                shadow_files.append(rel)
                changes = [{"field": k, "before": existing.get(k), "after": v} for k, v in out_payload.items()]
                au = audit.append_audit(self.ledger, actor_role, op, entity, eid, changes,
                                        allowed=True, reason=act.get("reason") or "",
                                        policy_ref="OK", session_id=sid, correlation_id=cid, ts=now)
                ev = audit.append_event(self.ledger, u"影子对拍", actor_role, entity, eid,
                                        "shadow_stage", before={}, after=out_payload,
                                        severity="info", session_id=sid, correlation_id=cid,
                                        source=u"网关",
                                        payload={"shadow_file": rel, "policy_ref": "OK"}, occurred_at=now)
                results.append({"index": i, "allowed": True, "policy_ref": "OK", "reason": "",
                                "op": op, "entity": entity, "entity_id": eid,
                                "shadow_file": rel, "audit_id": au["audit_id"], "event_id": ev["event_id"]})
                audit_ids.append(au["audit_id"])
                event_ids.append(ev["event_id"])
            else:
                denied += 1
                au = audit.append_audit(self.ledger, actor_role, op, entity, eid,
                                        [{"field": k, "before": existing.get(k), "after": v}
                                         for k, v in payload.items()],
                                        allowed=False, reason=reason, policy_ref=pref,
                                        session_id=sid, correlation_id=cid, ts=now)
                ev = audit.append_event(self.ledger, u"告警", actor_role, entity, eid,
                                        "permission_denied", before={}, after=payload,
                                        severity="warn", session_id=sid, correlation_id=cid,
                                        source=u"网关",
                                        payload={"policy_ref": pref, "reason": reason}, occurred_at=now)
                results.append({"index": i, "allowed": False, "policy_ref": pref, "reason": reason,
                                "op": op, "entity": entity, "entity_id": eid,
                                "audit_id": au["audit_id"], "event_id": ev["event_id"]})
                audit_ids.append(au["audit_id"])
                event_ids.append(ev["event_id"])
        ok = denied == 0
        return {
            "ok": ok,
            "code": 0 if ok else 1,
            "message": (u"全部 %d 项通过权限门并写入影子目录" % len(results)) if ok else
                       (u"%d 项中 %d 项被拒绝（已写审计与告警）" % (len(results), denied)),
            "data": {
                "correlation_id": cid,
                "session_id": sid,
                "actor_role": actor_role,
                "mode": self.mode,
                "total": len(results),
                "allowed": len(results) - denied,
                "denied": denied,
                "results": results,
                "shadow_files": shadow_files,
                "event_ids": event_ids,
                "audit_ids": audit_ids,
                "written": 0,
            },
        }

    def _deny_real(self, actor_role, sid, cid, op, entity, eid, payload, existing,
                   policy_ref, reason, now):
        au = audit.append_audit(self.ledger, actor_role, op, entity, eid,
                                [{"field": k, "before": existing.get(k), "after": v}
                                 for k, v in payload.items()],
                                allowed=False, reason=reason, policy_ref=policy_ref,
                                session_id=sid, correlation_id=cid, ts=now)
        ev = audit.append_event(self.ledger, u"告警", actor_role, entity, eid,
                                "permission_denied", before={}, after=payload,
                                severity="warn", session_id=sid, correlation_id=cid,
                                source=u"网关",
                                payload={"policy_ref": policy_ref, "reason": reason, "mode": "real"},
                                occurred_at=now)
        return au, ev

    def _submit_real(self, actor_role, session, actions, correlation_id=None):
        if isinstance(session, str):
            sess = S.get_session(self.ledger, session) or {"session_id": session, "date": None}
        else:
            sess = session or {}
        sid = sess.get("session_id")
        cid = correlation_id or _new_correlation()
        actions = list(actions or [])
        now = C.now_str()
        if len(actions) != 1:
            results, audit_ids, event_ids = [], [], []
            if not actions:
                return {"ok": False, "code": 1, "message": u"真实写入没有动作",
                        "data": {"correlation_id": cid, "session_id": sid, "actor_role": actor_role,
                                 "mode": "real", "total": 0, "allowed": 0, "written": 0,
                                 "denied": 0, "results": [], "shadow_files": [],
                                 "event_ids": [], "audit_ids": []}}
            for i, act in enumerate(actions, 1):
                op = (act.get("op") or act.get("action") or "update").strip()
                entity = act.get("entity") or ""
                payload = dict(act.get("payload") or {})
                eid = _entity_id_of(entity, act, policy.entity_def(entity, self.model) or {})
                reason = u"真实写入单次提交只允许 1 个动作（收到 %d 个）" % len(actions)
                au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, {},
                                         "P10", reason, now)
                audit_ids.append(au["audit_id"])
                event_ids.append(ev["event_id"])
                results.append({"index": i, "allowed": False, "written": False,
                                "policy_ref": "P10", "reason": reason, "op": op,
                                "entity": entity, "entity_id": eid,
                                "audit_id": au["audit_id"], "event_id": ev["event_id"]})
            return {"ok": False, "code": 1,
                    "message": u"真实写入单次提交只允许 1 个动作（收到 %d 个）" % len(actions),
                    "data": {"correlation_id": cid, "session_id": sid, "actor_role": actor_role,
                             "mode": "real", "total": len(actions), "allowed": 0, "written": 0,
                             "denied": len(actions), "results": results, "shadow_files": [],
                             "event_ids": event_ids, "audit_ids": audit_ids}}

        act = actions[0]
        op = (act.get("op") or act.get("action") or "update").strip()
        entity = act.get("entity") or ""
        payload = dict(act.get("payload") or {})
        ent = policy.entity_def(entity, self.model)
        eid = _entity_id_of(entity, act, ent or {})
        reason = act.get("reason") or ""
        base = {"correlation_id": cid, "session_id": sid, "actor_role": actor_role, "mode": "real"}

        # P10 白名单预检：非白名单直接按 P10 拒绝（不加载记录、不写盘）
        spec = policy.REAL_ALLOW.get((actor_role, entity))
        if not spec or op not in spec["ops"] or any(k not in spec["fields"] for k in payload.keys()):
            res = policy.check_operation(actor_role, entity, op, payload, {}, self.model, mode="real")
            au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, {},
                                     res["policy_ref"], res["reason"], now)
            return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % res["reason"],
                    "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                 results=[{"index": 1, "allowed": False, "written": False,
                                           "policy_ref": res["policy_ref"], "reason": res["reason"],
                                           "op": op, "entity": entity, "entity_id": eid,
                                           "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                 event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}

        # P11：实时从 R2 现网读取 existing，不信任提案方；create 做重复检查
        existing = {}
        if op == "create":
            if entity == "handoff_ticket":
                payload["ticket_id"] = WR.next_ticket_id(self.ledger)
                eid = payload["ticket_id"]
                if not payload.get("created_at"):
                    payload["created_at"] = now
                if not payload.get("status"):
                    payload["status"] = u"待认领"
                if not payload.get("trigger_type"):
                    payload["trigger_type"] = SB._infer_trigger(payload.get("item") or "")
                if not payload.get("dedupe_key"):
                    payload["dedupe_key"] = u"%s|%s|%s|%s" % (
                        (payload.get("created_at") or "")[:10], payload.get("from_agent") or "",
                        payload.get("to_agent") or "", payload.get("item") or "")
                if WR.handoff_exists_dedupe(self.ledger, payload["dedupe_key"]):
                    why = u"重复转交单（dedupe_key 已存在）：%s" % payload["dedupe_key"]
                    au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, {},
                                             "P12", why, now)
                    return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                            "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                         results=[{"index": 1, "allowed": False, "written": False,
                                                   "policy_ref": "P12", "reason": why, "op": op,
                                                   "entity": entity, "entity_id": eid,
                                                   "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                         event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            else:
                eid = _entity_id_of(entity, act, ent or {})
        else:
            if not eid:
                au, ev = self._deny_real(actor_role, sid, cid, op, entity, "", payload, {},
                                         "P11", u"真实写入缺 entity_id，无法读取现网记录", now)
                return {"ok": False, "code": 1, "message": u"真实写入被拒绝：缺 entity_id",
                        "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                     results=[{"index": 1, "allowed": False, "written": False,
                                               "policy_ref": "P11", "reason": u"缺 entity_id",
                                               "op": op, "entity": entity, "entity_id": "",
                                               "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                     event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            live, _meta = WR.load_existing(self.ledger, entity, eid)
            if live is None:
                why = u"R2 现网找不到记录：%s %s" % (entity, eid)
                au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, {},
                                         "P11", why, now)
                return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                        "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                     results=[{"index": 1, "allowed": False, "written": False,
                                               "policy_ref": "P11", "reason": why, "op": op,
                                               "entity": entity, "entity_id": eid,
                                               "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                     event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            existing = live
            # G08 网关补系统时间戳（不改业务日期）
            if entity == "handoff_ticket":
                if payload.get("status") == u"已认领" and not payload.get("claimed_at"):
                    payload["claimed_at"] = now
                if payload.get("status") in (u"已完成", u"已作废") and not payload.get("closed_at"):
                    payload["closed_at"] = now
            elif entity == "error_item":
                if not payload.get("last_action_at"):
                    payload["last_action_at"] = now[:10]

        res = policy.check_operation(actor_role, entity, op, payload, existing, self.model, mode="real")
        if not res["allowed"]:
            au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, existing,
                                     res["policy_ref"], res["reason"], now)
            return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % res["reason"],
                    "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                 results=[{"index": 1, "allowed": False, "written": False,
                                           "policy_ref": res["policy_ref"], "reason": res["reason"],
                                           "op": op, "entity": entity, "entity_id": eid,
                                           "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                 event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}

        wr = WR.apply(self.ledger, actor_role, sid,
                      {"op": op, "entity": entity, "entity_id": eid},
                      payload, existing=existing, correlation_id=cid, reason=reason)
        before_sub = dict((k, existing.get(k)) for k in payload.keys())
        after_sub = dict((k, payload.get(k)) for k in payload.keys())
        changes = [{"field": k, "before": existing.get(k), "after": v} for k, v in payload.items()]
        wr_payload = {
            "mode": "real", "target_file": wr.get("target_file"),
            "before_sha256": wr.get("before_sha256"), "after_sha256": wr.get("after_sha256"),
            "shared_layer_rc": wr.get("shared_layer_rc"), "s7": wr.get("s7"),
            "error": wr.get("error"),
        }
        if wr.get("ok"):
            au = audit.append_audit(self.ledger, actor_role, op, entity, eid, changes,
                                    allowed=True, reason=reason, policy_ref="OK",
                                    session_id=sid, correlation_id=cid, ts=now)
            ev_type = u"状态迁移" if entity in ("error_item", "handoff_ticket") else u"写入"
            ev = audit.append_event(self.ledger, ev_type, actor_role, entity, eid,
                                    "real_write", before=before_sub, after=after_sub,
                                    severity="info", session_id=sid, correlation_id=cid,
                                    source=u"网关", payload=dict(wr_payload, policy_ref="OK"),
                                    occurred_at=now)
            changed_files = [wr.get("target_file")] if wr.get("target_file") else []
            if (wr.get("s7") or {}).get("ok"):
                changed_files.append(WR.S7_NAME)
            item = {"index": 1, "allowed": True, "written": True, "policy_ref": "OK",
                    "reason": "", "op": op, "entity": entity, "entity_id": eid,
                    "target_file": wr.get("target_file"),
                    "changed_files": changed_files,
                    "before_sha256": wr.get("before_sha256"),
                    "after_sha256": wr.get("after_sha256"),
                    "shared_layer_rc": wr.get("shared_layer_rc"), "s7": wr.get("s7"),
                    "audit_id": au["audit_id"], "event_id": ev["event_id"]}
            return {"ok": True, "code": 0, "message": u"真实写入完成（经 R2 共享层）",
                    "data": dict(base, total=1, allowed=1, written=1, denied=0,
                                 results=[item], shadow_files=[],
                                 event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}

        msg = wr.get("message") or u"真实写入失败"
        au = audit.append_audit(self.ledger, actor_role, op, entity, eid, changes,
                                allowed=True, reason=msg, policy_ref="W_FAIL",
                                session_id=sid, correlation_id=cid, ts=now)
        ev = audit.append_event(self.ledger, u"告警", actor_role, entity, eid,
                                "write_failed", before=before_sub, after=after_sub,
                                severity="error", session_id=sid, correlation_id=cid,
                                source=u"网关", payload=dict(wr_payload, policy_ref="W_FAIL",
                                                             reason=msg), occurred_at=now)
        item = {"index": 1, "allowed": True, "written": False, "policy_ref": "W_FAIL",
                "reason": msg, "op": op, "entity": entity, "entity_id": eid,
                "target_file": wr.get("target_file"), "error": wr.get("error"),
                "shared_layer_rc": wr.get("shared_layer_rc"),
                "before_sha256": wr.get("before_sha256"), "after_sha256": wr.get("after_sha256"),
                "audit_id": au["audit_id"], "event_id": ev["event_id"]}
        return {"ok": False, "code": 1, "message": u"真实写入失败：%s" % msg,
                "data": dict(base, total=1, allowed=1, written=0, denied=0,
                             results=[item], shadow_files=[],
                             event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}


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
    import snapshot_builder as SB
    print(u"=== 网关 GW 自测（%s 影子模式 + P3 白名单真实写入） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_gw_")
    bad = 0
    total = 8
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        before = C.sha256_file(csvp)
        gw = Gateway(ledger)
        sess = S.start_session(ledger, "AG-DAILY", today="2026-12-23")

        # 1 合法影子认领
        r1 = gw.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "existing": {"ticket_id": "T-0001", "status": u"待认领", "to_agent": "AG-DAILY"},
            "payload": {"status": u"已认领", "claimed_at": "2026-12-23 20:30:00"},
            "reason": u"日检窗认领线索落表",
        }])
        shadow_file = os.path.join(store.r3_root(ledger), r1["data"]["shadow_files"][0]) if r1["data"]["shadow_files"] else ""
        ok1 = (r1["ok"] and r1["data"]["allowed"] == 1 and os.path.isfile(shadow_file)
               and audit.verify_chain(ledger)["ok"])
        print(u"案例1 合法写提案落影子目录且审计链有效：%s" % (u"过" if ok1 else u"不合格"))

        # 2 影子越权字段（AG-DAILY 改 record_id）
        r2 = gw.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
            "existing": {"record_id": "RJ-1215-01"},
            "payload": {"record_id": "RJ-9999-99"},
        }])
        n_shadow = len([1 for root, ds, fs in os.walk(os.path.join(store.r3_root(ledger), "shadow")) for x in fs])
        ok2 = ((not r2["ok"]) and r2["data"]["denied"] == 1
               and r2["data"]["results"][0]["policy_ref"] == "P05"
               and n_shadow == 1 and audit.verify_chain(ledger)["ok"])
        print(u"案例2 越权字段被 P05 拒绝、不留影子文件、写审计告警：%s" % (u"过" if ok2 else u"不合格"))

        # 3 非白名单真实写入（AG-DAILY 改转交单）仍被 P10 拒绝
        gw_real = Gateway(ledger, mode="real")
        r3 = gw_real.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "payload": {"status": u"已认领"},
        }])
        ok3 = ((not r3["ok"]) and r3["data"]["results"][0]["policy_ref"] == "P10"
               and C.sha256_file(csvp) == before)
        print(u"案例3 非白名单真实写入被 P10 拒绝且 R2 文件未改：%s" % (u"过" if ok3 else u"不合格"))

        # 4 白名单真实写入：AG-DAILY 复测结果回写 CSV（经 R2 共享层）
        r4 = gw_real.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
            "payload": {"mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
                        "last_action_at": "2026-12-23"},
            "reason": u"自测复测通过",
        }])
        txt4 = C.read_text(csvp)
        ok4 = (r4["ok"] and r4["data"]["written"] == 1
               and r4["data"]["results"][0].get("target_file") == u"S卷-学期/错题库-S.csv"
               and u"24小时独立通过" in txt4 and len(txt4.split("\n")[0].split(",")) == 17
               and os.path.isfile(os.path.join(ledger, "_写入日志.jsonl"))
               and audit.verify_chain(ledger)["ok"])
        print(u"案例4 AG-DAILY 复测结果经共享层回写 CSV、审计链有效：%s" % (u"过" if ok4 else u"不合格"))

        # 5 白名单真实写入：AG-INDEX 转交单认领→结案
        WR._add_ticket_to_fixture(ledger, u"| 2 | 2026-12-23 09:00 | 窗口 2 | 窗口 1 | 今日清单确认 | “清单再发一遍” | 待认领 | 当天 |")
        r5a = gw_real.submit("AG-INDEX", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": {"status": u"已认领"}, "reason": u"自测认领"}])
        r5b = gw_real.submit("AG-INDEX", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": {"status": u"已完成", "result": u"已重发清单"}, "reason": u"自测结案"}])
        snaps = SB.build_handoffs(ledger, [])
        t2 = next((x for x in snaps if x.get("ticket_id") == "T-0002"), {})
        ok5 = (r5a["ok"] and r5b["ok"] and t2.get("status") == u"已完成"
               and t2.get("result") == u"已重发清单" and audit.verify_chain(ledger)["ok"])
        print(u"案例5 AG-INDEX 转交单认领/结案经共享层落盘且快照读到已完成：%s" % (u"过" if ok5 else u"不合格"))

        # 6 AG-INDEX 转交单建单（网关自动续号 T-0003）
        sess_idx = S.start_session(ledger, "AG-INDEX", today="2026-12-23")
        r7 = gw_real.submit("AG-INDEX", sess_idx, [{
            "op": "create", "entity": "handoff_ticket",
            "payload": {"from_agent": "AG-INDEX", "to_agent": "AG-DAILY",
                        "item": u"新错录入待补维度", "quote": u"先记一行",
                        "trigger_type": u"B半成品交接", "status": u"待认领",
                        "created_at": "2026-12-23 13:00:00",
                        "dedupe_key": u"2026-12-23|AG-INDEX|AG-DAILY|新错录入待补维度",
                        "deadline": u"当晚"},
            "reason": u"自测建单"}])
        t3 = next((x for x in SB.build_handoffs(ledger, []) if x.get("ticket_id") == "T-0003"), {})
        ok7 = (r7["ok"] and r7["data"]["written"] == 1
               and r7["data"]["results"][0].get("entity_id") == "T-0003"
               and t3.get("status") == u"待认领" and t3.get("to_agent") == "AG-DAILY"
               and audit.verify_chain(ledger)["ok"])
        print(u"案例6 AG-INDEX 转交单建单经共享层插入未结表、自动分配 T-0003：%s"
              % (u"过" if ok7 else u"不合格"))

        # 7 AG-INDEX 新错题初始录入按 R2 第30条拒绝（P10），CSV 不变
        sha7 = C.sha256_file(csvp)
        r8 = gw_real.submit("AG-INDEX", sess_idx, [{
            "op": "create", "entity": "error_item",
            "payload": {"record_id": "RJ-1223-07", "subject": "MAT", "source": u"答疑",
                        "origin": u"自测新错 第2题", "entered_at": "2026-12-23"},
            "reason": u"自测新错录入"}])
        ok8 = ((not r8["ok"]) and r8["data"]["results"][0]["policy_ref"] == "P10"
               and C.sha256_file(csvp) == sha7 and audit.verify_chain(ledger)["ok"])
        print(u"案例7 AG-INDEX 新错题初始录入被 P10 拒绝且 R2 错题 CSV 未变：%s"
              % (u"过" if ok8 else u"不合格"))

        # 8 篡改审计被链校验发现 + R2 CSV 保持案例4后的状态
        csv_after = C.sha256_file(csvp)
        apath_dir = os.path.join(store.r3_root(ledger), "audit")
        files = sorted(os.listdir(apath_dir))
        ap = os.path.join(apath_dir, files[0])
        txt = C.read_text(ap)
        lines = txt.splitlines()
        if lines:
            first = json.loads(lines[0])
            first["allowed"] = not first["allowed"]
            lines[0] = json.dumps(first, ensure_ascii=False)
            store.atomic_write_text(ap, "\n".join(lines) + "\n")
        ok6 = (not audit.verify_chain(ledger)["ok"]) and (C.sha256_file(csvp) == csv_after)
        print(u"案例8 篡改审计可被哈希链发现且 R2 错题 CSV 未变：%s" % (u"过" if ok6 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6, ok7, ok8))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 网关 GW %s · 规则 ===" % VERSION)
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

    if "--verify-audit" in sys.argv:
        v = audit.verify_chain(ledger)
        res = {"ok": v["ok"], "code": 0 if v["ok"] else 1,
               "message": u"审计哈希链校验：%s" % (u"通过" if v["ok"] else u"不通过"),
               "data": v}
        C.output_envelope(res, as_json=as_json, title=u"R3 审计链校验 %s" % VERSION)
        if not as_json:
            C.print_sediment_footer()
        return res["code"]

    if "--list-audit" in sys.argv:
        rows = audit.list_audit(ledger, limit=50)
        res = {"ok": True, "code": 0, "message": u"最近 %d 条审计" % len(rows), "data": {"rows": rows}}
        C.output_envelope(res, as_json=as_json, title=u"R3 审计记录 %s" % VERSION)
        if not as_json:
            C.print_sediment_footer()
        return 0

    role = arg("--role", None)
    if not role or role is True:
        print(u"需要 --role（如 AG-DAILY）")
        return 2
    mode = arg("--mode", "shadow")
    if mode is True or mode not in ("shadow", "real"):
        print(u"--mode 只能是 shadow 或 real")
        return 2
    sid = arg("--session-id", None)
    if sid and sid is not True:
        sess = S.get_session(ledger, sid)
        if not sess:
            print(u"会话不存在：%s" % sid)
            return 2
    else:
        sess = S.start_session(ledger, role if role in S.SESSION_ROLES else "ORCH",
                               trigger=u"手动", shadow=(mode == "shadow"))

    # 动作来源：--actions-file / --actions，或单动作参数
    actions = None
    af = arg("--actions-file", None)
    aj = arg("--actions", None)
    if af and af is not True:
        actions = C.read_json(os.path.abspath(af), None)
    elif aj and aj is not True:
        try:
            actions = json.loads(aj)
        except Exception as e:
            print(u"--actions JSON 解析失败：%s" % e)
            return 2
    if actions is None:
        payload_raw = arg("--payload", "{}")
        try:
            payload = json.loads(payload_raw if payload_raw is not True else "{}")
        except Exception as e:
            print(u"--payload JSON 解析失败：%s" % e)
            return 2
        actions = [{
            "op": arg("--op", "update"),
            "entity": arg("--entity", ""),
            "entity_id": arg("--entity-id", None),
            "payload": payload,
            "existing": json.loads(arg("--existing", "{}") or "{}"),
            "reason": arg("--reason", "") or "",
        }]
    if not isinstance(actions, list) or not actions:
        print(u"动作列表为空")
        return 2
    gw = Gateway(ledger, mode=mode)
    res = gw.submit(role, sess, actions)
    title = (u"R3 网关 GW %s｜真实写入（P3 白名单）" % VERSION if mode == "real"
             else u"R3 网关 GW %s｜影子模式" % VERSION)
    C.output_envelope(res, as_json=as_json, title=title)
    if not as_json:
        C.print_sediment_footer()
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())