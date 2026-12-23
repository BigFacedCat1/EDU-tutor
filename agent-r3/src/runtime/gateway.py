# -*- coding: utf-8 -*-
"""R3 写入网关 GW（VERSION R6 · 影子模式 + P3/P3.1/P4/P5 白名单真实写入）
所有写操作提案的必经入口：
  权限门（policy）→ 字段/值校验 →
    shadow：影子落盘（_r3/shadow/）→ 审计（哈希链）→ 事件日志；
    real  ：实时读 R2 现网记录 → writer 经 R2 `共享层写入.py` 落盘 → 审计/事件。
P3/P3.1/P4.0 真实写入白名单（P10）：AG-DAILY error_item 复测结果更新与 daily_plan 固化；
AG-INDEX handoff_ticket 建单/认领/结案；单次提交只允许 1 个动作；其余提议仍只走影子或拒绝。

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
import io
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

VERSION = "R6"
RULES = policy.RULES + [
    ("G01", "网关是唯一写入口：所有动作先过权限门；shadow 只落 _r3/shadow/，real 只经 writer 走 R2 共享层，拒绝也写审计与告警事件"),
    ("G02", "影子产物只写 <台账>/_r3/shadow/<date>/<session_id>/，文件名 <序号>-<实体>-<主键>.json"),
    ("G03", "每次提交生成 correlation_id，串联审计记录与事件日志"),
    ("G04", "审计哈希链：record_hash=sha256(prev_hash+记录体)，prev_hash=上一条 record_hash"),
    ("G05", "系统时间戳（created_at/updated_at）由网关在权限门通过后补齐，不要求提案方填写"),
    ("G06", "real 模式单次提交仅允许 1 个动作；update 实时读 R2 现网、找不到按 P11 拒绝；权限门拒绝不写盘"),
    ("G07", "real 成功写审计 allowed=true + 事件(状态迁移/写入)；写盘失败写审计 allowed=true policy_ref=W_FAIL + 告警事件，网关 ok=false"),
    ("G08", "real 模式由网关补齐系统字段：update 补 claimed_at/closed_at/last_action_at；create 转交单补 ticket_id/created_at/status/dedupe_key/trigger_type（ticket_id 覆盖，不接受指定）；业务日期仍由提案方给"),
    ("G09", "real create 只允许 AG-INDEX 建转交单（handoff_ticket，自动续号插入未结表）与 AG-DAILY 固化每日计划（daily_plan）；其余 create 一律 P10 拒绝（按 R2 第30条窗口1不写教学台账）"),
    ("G10", "P4.0 每日计划固化：real create daily_plan 由网关强制 plan_id=DP-<plan_date>、补默认 status=已发布/generated_at/weekday；同日期已存在按 P11 拒绝；目标只写 _r3/daily_plan 与 S7"),
    ("G11", "P5 真实写入白名单扩展（按 R2 属主收敛）：AG-QA 新增 HL 错题/进度线索(B类)/转交单；AG-WEEKLY 更新 S1 阶段字段/巩固池回退错题/ZY 新增错题/周排期/转交单；AG-EXAM 新增考卷与六维/统计刷新/XK 错题/Q档改判/转交单；AG-RULE 仍不开 real"),
    ("G12", "网关补默认仅限缺省值：source/status/时间戳/排期标签可补默认，显式传入的越权或非法业务值不篡改、交权限门 P05/P09/P12 拒绝；create 强制补齐补填=待窗3 或 复测排期=待窗3 标签，补填四字段绝不代填"),
    ("G13", "系统主键/编号网关确定性生成：HL/ZY/XK 错题起号按 MMDD 扫描现有最大序号续号；学习会话号 LS-YYYYMMDD-ROLE-NN 扫描 _r3 已占用号续号；考卷号 KJ-<学期标签>-<科目中文>-<考试类型>-NNN 续号；recheck_task 排期提案 recheck_id 与快照槽位编码 WK/MK 对齐"),
    ("G14", "changed_files 优先采用 writer 按前后 sha256 实测的变化文件清单（补 S7 去重），保证多文件写入（考卷+六维+长期统计+家长报告+S7）在总控指纹对账时 expected==actual"),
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

    def _identity_student_id(self):
        card = C.read_json(os.path.join(self.ledger, u"_实例身份卡.json"), {}) or {}
        iid = card.get("instance_id")
        if iid:
            return u"%s" % iid
        prof, _ = WR.load_existing(self.ledger, "student_profile", None)
        return (prof or {}).get("student_id") or u"student"

    def _next_ls_session_id(self, date_s, role):
        compact = date_s.replace("-", "")
        prefix = u"LS-%s-%s-" % (compact, role)
        mx = 0
        for sub in (u"sessions", u"learning_session"):
            d = os.path.join(store.r3_root(self.ledger), sub)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                base = fn[:-5] if fn.endswith(".json") else fn
                if base.startswith(prefix):
                    tail = base[len(prefix):]
                    if tail.isdigit():
                        mx = max(mx, int(tail))
        return u"%s%02d" % (prefix, mx + 1)

    def _next_paper_id(self, payload):
        ed = payload.get("exam_date") or C.today_date().strftime("%Y-%m-%d")
        if not C.is_iso_date(ed):
            ed = C.today_date().strftime("%Y-%m-%d")
        yr = ed[:4]
        mo = int(ed[5:7])
        term = u"%s%s" % (yr, u"春" if 2 <= mo <= 7 else u"秋")
        sub_cn = C.SUBJECT_NAMES.get(payload.get("subject_code"), payload.get("subject_code") or u"科目")
        etype = payload.get("exam_type") or u"校考"
        prefix = u"KJ-%s-%s-%s-" % (term, sub_cn, etype)
        existing_ids = set()
        r3d = os.path.join(store.r3_root(self.ledger), u"exam_paper")
        if os.path.isdir(r3d):
            for fn in os.listdir(r3d):
                if fn.endswith(".json"):
                    existing_ids.add(fn[:-5])
        csvp = os.path.join(self.ledger, *SB.EXAM_PAPER_CSV_REL.split("/"))
        if os.path.isfile(csvp):
            import csv as _csv
            for row in _csv.reader(io.StringIO(C.read_text(csvp))):
                if row:
                    existing_ids.add(row[0].strip())
        mx = 0
        for pid in existing_ids:
            if pid.startswith(prefix):
                tail = pid[len(prefix):]
                if tail.isdigit():
                    mx = max(mx, int(tail))
        return u"%s%03d" % (prefix, mx + 1)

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
        pre_fields = spec.get("create_fields") if (spec and op == "create") else (
            spec.get("update_fields") if spec else None)
        if pre_fields is None and spec:
            pre_fields = spec["fields"]
        if not spec or op not in spec["ops"] or any(k not in (pre_fields or ()) for k in payload.keys()):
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
                payload.setdefault("from_agent", actor_role)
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
            elif entity == "daily_plan":
                pd = payload.get("plan_date")
                if isinstance(pd, str) and C.is_iso_date(pd):
                    payload["plan_id"] = "DP-%s" % pd
                    eid = payload["plan_id"]
                else:
                    eid = payload.get("plan_id") or act.get("entity_id") or ""
                if not payload.get("status"):
                    payload["status"] = u"已发布"
                if not payload.get("generated_at"):
                    payload["generated_at"] = now
                if not payload.get("weekday") and isinstance(pd, str) and C.is_iso_date(pd):
                    payload["weekday"] = WR.WEEKDAYS[C.today_date(pd).weekday()]
                live_plan, _meta_plan = WR.load_existing(self.ledger, "daily_plan", eid) if eid else (None, {})
                if live_plan is not None:
                    why = u"该日期每日计划已固化，拒绝重复创建：%s" % eid
                    au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, live_plan,
                                             "P11", why, now)
                    return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                            "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                         results=[{"index": 1, "allowed": False, "written": False,
                                                   "policy_ref": "P11", "reason": why, "op": op,
                                                   "entity": entity, "entity_id": eid,
                                                   "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                         event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            elif entity == "error_item":
                eid = payload.get("record_id") or act.get("entity_id") or ""
                if not eid:
                    prefix = WR.ROLE_PREFIX.get(actor_role, "HL")
                    eid = WR.next_error_id(self.ledger, prefix, (sess.get("date") or now[:10]))
                payload["record_id"] = eid
                if "source" not in payload:
                    payload["source"] = {u"AG-QA": u"答疑", u"AG-WEEKLY": u"周检", u"AG-EXAM": u"校"}.get(actor_role, u"")
                if not payload.get("entered_at"):
                    payload["entered_at"] = now
                if "q_grade" not in payload and payload.get("exam_nature") in policy.Q_INIT_MAP:
                    payload["q_grade"] = policy.Q_INIT_MAP[payload["exam_nature"]]
                tags = payload.get("deep_trace_tags") or ""
                req_tag = u"复测排期=待窗3" if actor_role == "AG-EXAM" else u"补填=待窗3"
                if req_tag not in tags:
                    tags = (tags + u"｜" if tags else "") + req_tag
                payload["deep_trace_tags"] = tags
                live_err, _me = WR.load_error_item(self.ledger, eid)
                if live_err is not None:
                    why = u"错题记录编号已存在，拒绝重复起号：%s" % eid
                    au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, live_err,
                                             "P11", why, now)
                    return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                            "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                         results=[{"index": 1, "allowed": False, "written": False,
                                                   "policy_ref": "P11", "reason": why, "op": op,
                                                   "entity": entity, "entity_id": eid,
                                                   "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                         event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            elif entity == "learning_session":
                eid = payload.get("session_id") or act.get("entity_id") or ""
                if not eid:
                    eid = self._next_ls_session_id(sess.get("date") or now[:10], actor_role)
                payload["session_id"] = eid
                payload.setdefault("agent_role", actor_role)
                payload.setdefault("student_id", self._identity_student_id())
                payload.setdefault("window", 2)
                payload.setdefault("date", sess.get("date") or now[:10])
                payload.setdefault("started_at", now)
                payload.setdefault("status", u"已完成")
                payload.setdefault("trigger", u"用户")
                payload.setdefault("shadow", False)
                live_ls, _mls = WR.load_existing(self.ledger, "learning_session", eid)
                if live_ls is not None:
                    why = u"学习会话记录已存在：%s" % eid
                    au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, live_ls,
                                             "P11", why, now)
                    return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                            "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                         results=[{"index": 1, "allowed": False, "written": False,
                                                   "policy_ref": "P11", "reason": why, "op": op,
                                                   "entity": entity, "entity_id": eid,
                                                   "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                         event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
            elif entity == "recheck_task":
                ids = payload.get("error_ids")
                if not isinstance(ids, list) or not ids:
                    if payload.get("error_id"):
                        ids = [payload["error_id"]]
                        payload["error_ids"] = ids
                if "slot_class" not in payload:
                    payload["slot_class"] = u"C周检"
                _slot_for_code = u"C周检" if payload["slot_class"] == u"周检" else payload["slot_class"]
                _st_first = u""
                if ids:
                    _e_first, _ = WR.load_error_item(self.ledger, ids[0])
                    _st_first = (_e_first or {}).get("mastery_status") or ""
                if "round_type" not in payload:
                    if _slot_for_code == u"C周检":
                        payload["round_type"] = u"周检抽检"
                    else:
                        payload["round_type"] = SB.ROUND_FROM_STATUS.get(_st_first, "24h")
                payload.setdefault("state", u"已排")
                payload.setdefault("quota", min(4, max(1, len(ids or []))))
                # 排期落盘以 scheduled_date 写入官方排期表；scheduled_date / due_date 只给其一或都未给时自动对齐
                if not payload.get("scheduled_date") and payload.get("due_date"):
                    payload["scheduled_date"] = payload["due_date"]
                if not payload.get("scheduled_date") and not payload.get("due_date"):
                    e0, _m0 = WR.load_error_item(self.ledger, ids[0]) if ids else (None, {})
                    rd0 = (e0 or {}).get("recheck_date") or ""
                    payload["scheduled_date"] = rd0 if C.is_iso_date(rd0) else (sess.get("date") or now[:10])
                if not payload.get("due_date") and payload.get("scheduled_date"):
                    payload["due_date"] = payload["scheduled_date"]
                # 有状态排期前置核对（policy 保持纯函数）：S2 存在、未退出、原复测日期非空且未排过期
                if ids and payload.get("slot_class") in (u"周检", u"C周检", u"保底", u"积压"):
                    _sched, _slots, _ex = SB.parse_schedule(self.ledger, [])
                    _bad_why = None
                    for _rid in ids:
                        _e0, _ = WR.load_error_item(self.ledger, _rid)
                        if not _e0:
                            _bad_why = u"排期错题 %s 不在 S2 台账中" % _rid
                            break
                        _st0 = _e0.get("mastery_status") or ""
                        if u"已退出" in _st0:
                            _bad_why = u"排期错题 %s 已退出，不得排入周月检" % _rid
                            break
                        if not _e0.get("recheck_date") or not C.is_iso_date(_e0.get("recheck_date")):
                            _bad_why = u"排期错题 %s 原复测日期为空，不能进入周排期快照" % _rid
                            break
                        if _rid in _sched:
                            _bad_why = u"排期错题 %s 已在排期表中有排期，不重复排期" % _rid
                            break
                    if _bad_why:
                        why = _bad_why
                        au, ev = self._deny_real(actor_role, sid, cid, op, entity, act.get("entity_id") or "", payload, {},
                                                 "P12", why, now)
                        return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                                "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                             results=[{"index": 1, "allowed": False, "written": False,
                                                       "policy_ref": "P12", "reason": why, "op": op,
                                                       "entity": entity, "entity_id": act.get("entity_id") or "",
                                                       "audit_id": au["audit_id"], "event_id": ev["event_id"]}],
                                             event_ids=[ev["event_id"]], audit_ids=[au["audit_id"]])}
                if ids:
                    if _slot_for_code == u"C周检":
                        _code0 = "WK"
                    else:
                        _code0 = SB.ROUND_CODE.get(SB.ROUND_FROM_STATUS.get(_st_first, "24h"), "24H")
                    rcid = u"RT-%s-%s" % (ids[0], _code0)
                else:
                    rcid = _entity_id_of(entity, act, ent or {})
                payload["recheck_id"] = rcid
                if ids:
                    payload.setdefault("error_id", ids[0])
                eid = rcid
            elif entity == "exam_paper":
                pid = payload.get("paper_id") or act.get("entity_id") or ""
                if not pid:
                    pid = self._next_paper_id(payload)
                payload["paper_id"] = pid
                eid = pid
                if payload.get("exam_date") and C.is_iso_date(payload["exam_date"]) and isinstance(payload.get("six_dims"), dict):
                    import datetime as _dt
                    base_d = C.today_date(payload["exam_date"])
                    default_rc = (base_d + _dt.timedelta(days=7)).strftime("%Y-%m-%d")
                    for _dk, _dv in payload["six_dims"].items():
                        if isinstance(_dv, dict) and "recheck_date" not in _dv:
                            _dv["recheck_date"] = default_rc
                live_ep, _mep = WR.load_existing(self.ledger, "exam_paper", eid)
                if live_ep is not None:
                    why = u"考卷编号已入库，拒绝重复考卷：%s" % eid
                    au, ev = self._deny_real(actor_role, sid, cid, op, entity, eid, payload, live_ep,
                                             "P11", why, now)
                    return {"ok": False, "code": 1, "message": u"真实写入被拒绝：%s" % why,
                            "data": dict(base, total=1, allowed=0, written=0, denied=1, shadow_files=[],
                                         results=[{"index": 1, "allowed": False, "written": False,
                                                   "policy_ref": "P11", "reason": why, "op": op,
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
            if entity == "student_profile" and not eid:
                _pf, _ = WR.load_existing(self.ledger, "student_profile", None)
                eid = (_pf or {}).get("student_id") or self._identity_student_id()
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
            if isinstance(wr.get("changed_files"), list):
                changed_files = list(dict.fromkeys(wr["changed_files"]))
            else:
                changed_files = [wr.get("target_file")] if wr.get("target_file") else []
            if (wr.get("s7") or {}).get("ok") and WR.S7_NAME not in changed_files:
                changed_files.append(WR.S7_NAME)
            item = {"index": 1, "allowed": True, "written": True, "policy_ref": "OK",
                    "reason": "", "op": op, "entity": entity, "entity_id": eid,
                    "result_entity_id": wr.get("result_entity_id") or eid,
                    "dedup_hit": bool(wr.get("dedup_hit")),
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
    print(u"=== 网关 GW 自测（%s 影子模式 + P3/P4 白名单真实写入） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_gw_")
    bad = 0
    total = 11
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

        # 3 非白名单真实写入（AG-DAILY 改错题来源 source，非补填四字段且归建号窗）仍被 P10 拒绝
        gw_real = Gateway(ledger, mode="real")
        r3 = gw_real.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
            "payload": {"source": u"答疑"},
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

        # 8 P4.0 每日计划固化：网关自动 plan_id + 默认已发布 + _r3 落盘
        plan_sha_before = C.sha256_file(csvp)
        r9 = gw_real.submit("AG-DAILY", sess, [{
            "op": "create", "entity": "daily_plan",
            "payload": {"student_id": "EDU-a2b3c4d5", "plan_date": "2026-12-23",
                        "quota": 2, "backlog": 0, "overdue": 1, "backlog_mode": False,
                        "tasks": [{"slot": 1, "type": u"单题", "id": "RJ-1215-01",
                                   "subject": u"数学", "reason": u"到期复测", "minutes": 8}],
                        "budget": {"within_budget": True}, "tail": u"到期未复测 1｜积压 0",
                        "generated_by": u"每日计划.py R1"},
            "reason": u"自测每日计划固化"}])
        plan_p = os.path.join(ledger, "_r3", "daily_plan", "2026-12-23.json")
        plan_obj = C.read_json(plan_p, {}) or {}
        r9dup = gw_real.submit("AG-DAILY", sess, [{
            "op": "create", "entity": "daily_plan",
            "payload": {"student_id": "EDU-a2b3c4d5", "plan_date": "2026-12-23",
                        "quota": 0, "backlog": 0, "overdue": 0, "backlog_mode": False,
                        "tasks": [], "budget": {}, "tail": u"到期未复测 0｜积压 0",
                        "generated_by": u"每日计划.py R1"},
            "reason": u"自测重复固化"}])
        ok9 = (r9["ok"] and r9["data"]["written"] == 1
               and plan_obj.get("plan_id") == "DP-2026-12-23"
               and plan_obj.get("status") == u"已发布"
               and plan_obj.get("weekday") == u"周三"
               and (r9["data"]["results"][0].get("target_file") == "_r3/daily_plan/2026-12-23.json")
               and (not r9dup["ok"]) and r9dup["data"]["results"][0]["policy_ref"] == "P11"
               and C.sha256_file(csvp) == plan_sha_before
               and audit.verify_chain(ledger)["ok"])
        print(u"案例8 每日计划固化经 GW 落 _r3、重复固化被 P11 拒绝且 R2 CSV 未变：%s"
              % (u"过" if ok9 else u"不合格"))

        # P5 自测在独立干净台账 ledger_g 上运行，避免后续案例9故意篡改审计链污染判断
        ledger_g = os.path.join(tmp, u"ledger_p5_g")
        F.make_sample_ledger(ledger_g, today="2026-12-23")
        gw_g = Gateway(ledger_g, mode="real")
        s_qa = S.start_session(ledger_g, "AG-QA", today="2026-12-23")
        rg_ok = gw_g.submit("AG-QA", s_qa, [{"op": "create", "entity": "error_item", "payload": {
            "subject": "MAT", "source": u"答疑", "origin": u"GW自测 HL 错题",
            "q_grade": "Q4", "exam_nature": u"预测"}}])
        rid_g = (rg_ok["data"]["results"][0].get("result_entity_id") or "") if rg_ok.get("data") else ""
        rg_deny = gw_g.submit("AG-QA", s_qa, [{"op": "update", "entity": "error_item",
                                              "entity_id": rid_g, "payload": {"mastery_status": u"短期通过"}}])
        s_da = S.start_session(ledger_g, "AG-DAILY", today="2026-12-23")
        rg_claim = gw_g.submit("AG-DAILY", s_da, [{"op": "update", "entity": "handoff_ticket",
                                                  "entity_id": "T-0001", "payload": {"status": u"已认领"}}])
        ok10 = (rg_ok["ok"] and rid_g.startswith("HL-")
                and rg_deny["data"]["results"][0]["policy_ref"] == "P10"
                and rg_claim["ok"]
                and audit.verify_chain(ledger_g)["ok"])
        print(u"案例10 P5 网关窗2建 HL 错题/判掌握 P10 拒、窗3认领本窗交接单允许：%s" % (u"过" if ok10 else u"不合格"))

        s_wk = S.start_session(ledger_g, "AG-WEEKLY", today="2026-12-23")
        rw_ok = gw_g.submit("AG-WEEKLY", s_wk, [{"op": "update", "entity": "student_profile",
                                                "entity_id": "EDU-a2b3c4d5",
                                                "payload": {"stage_fields": {
                                                    "period_type": u"周检", "review_date": "2026-12-23",
                                                    "conclusion": u"GW自测周检结论"}}}])
        rw_deny = gw_g.submit("AG-WEEKLY", s_wk, [{"op": "update", "entity": "error_item",
                                                  "entity_id": "RJ-1215-01",
                                                  "payload": {"recheck_date": "2026-12-30"}}])
        ok11 = (rw_ok["ok"] and rw_deny["data"]["results"][0]["policy_ref"] in ("P10", "P12")
                and audit.verify_chain(ledger_g)["ok"])
        print(u"案例11 P5 网关窗4 real 阶段字段允许、直改复查日期被拒：%s" % (u"过" if ok11 else u"不合格"))
        # 9 篡改审计被链校验发现 + R2 CSV 保持案例4后的状态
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
        print(u"案例9 篡改审计可被哈希链发现且 R2 错题 CSV 未变：%s" % (u"过" if ok6 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6, ok7, ok8, ok9, ok10, ok11))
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
    title = (u"R3 网关 GW %s｜真实写入（P3/P4 白名单）" % VERSION if mode == "real"
             else u"R3 网关 GW %s｜影子模式" % VERSION)
    C.output_envelope(res, as_json=as_json, title=title)
    if not as_json:
        C.print_sediment_footer()
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())