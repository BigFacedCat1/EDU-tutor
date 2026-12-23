# -*- coding: utf-8 -*-
"""R3 事件日志与审计记录（VERSION R1）
- event_log：_r3/events/YYYY-MM.jsonl，append-only
- audit_record：_r3/audit/YYYY-MM.jsonl，append-only + sha256 哈希链
只追加，不改写；verify_chain() 可发现删除、改写或断链。
"""
import os
import sys
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import r3common as C  # noqa: E402
import store  # noqa: E402

VERSION = "R1"
GENESIS = "GENESIS"


def _sha256_text(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def _month_file(dirpath, now_str):
    ym = now_str[:7]
    return os.path.join(dirpath, "%s.jsonl" % ym)


def _next_seq(path, prefix):
    rows = store.read_jsonl(path)
    mx = 0
    for r in rows:
        for k in ("audit_id", "event_id"):
            v = r.get(k) or ""
            if v.startswith(prefix):
                try:
                    mx = max(mx, int(v.rsplit("-", 1)[1]))
                except Exception:
                    pass
    return mx + 1


def last_audit(ledger):
    d = store.paths(ledger)["audit"]
    if not os.path.isdir(d):
        return None
    files = sorted([fn for fn in os.listdir(d) if fn.endswith(".jsonl")])
    for fn in reversed(files):
        rows = store.read_jsonl(os.path.join(d, fn))
        if rows:
            return rows[-1]
    return None


def audit_hash(rec):
    body = dict((k, v) for k, v in rec.items() if k != "record_hash")
    return _sha256_text(store.canonical_json(body))


def append_audit(ledger, actor_role, action, entity_type, entity_id,
                 field_changes=None, allowed=True, reason="", policy_ref="",
                 session_id=None, correlation_id=None, actor_id="", ts=None):
    """追加一条审计记录并返回该记录（含 record_hash）。"""
    p = store.ensure_runtime(ledger, "audit")
    with store.FileLock(os.path.join(p["root"], "audit")):
        now = ts or C.now_str()
        path = _month_file(p["audit"], now)
        day = now[:10].replace("-", "")
        seq = _next_seq(path, "AU-%s-" % day)
        prev = last_audit(ledger)
        rec = {
            "audit_id": "AU-%s-%06d" % (day, seq),
            "ts": now,
            "actor_role": actor_role,
            "actor_id": actor_id or "",
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "field_changes": field_changes or [],
            "allowed": bool(allowed),
            "reason": reason or "",
            "policy_ref": policy_ref or "OK",
            "prev_hash": (prev or {}).get("record_hash") or GENESIS,
            "session_id": session_id,
            "correlation_id": correlation_id,
        }
        rec["record_hash"] = audit_hash(rec)
        store.append_jsonl(path, rec)
    return rec


def append_event(ledger, event_type, actor_role, entity_type, entity_id, action,
                 before=None, after=None, severity="info", session_id=None,
                 correlation_id=None, source="网关", payload=None, occurred_at=None):
    p = store.ensure_runtime(ledger, "events")
    with store.FileLock(os.path.join(p["root"], "event")):
        now = occurred_at or C.now_str()
        path = _month_file(p["events"], now)
        day = now[:10].replace("-", "")
        seq = _next_seq(path, "EV-%s-" % day)
        rec = {
            "event_id": "EV-%s-%06d" % (day, seq),
            "occurred_at": now,
            "event_type": event_type,
            "actor_role": actor_role,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "action": action,
            "before": before or {},
            "after": after or {},
            "severity": severity,
            "session_id": session_id,
            "correlation_id": correlation_id,
            "source": source,
            "payload": payload or {},
        }
        store.append_jsonl(path, rec)
    return rec


def verify_chain(ledger):
    """逐条验证审计哈希链。返回 {ok, checked, errors, head}。"""
    p = store.paths(ledger)
    d = p["audit"]
    errors = []
    checked = 0
    head = GENESIS
    if not os.path.isdir(d):
        return {"ok": True, "checked": 0, "errors": [], "head": GENESIS}
    files = sorted([fn for fn in os.listdir(d) if fn.endswith(".jsonl")])
    for fn in files:
        path = os.path.join(d, fn)
        rows = store.read_jsonl(path)
        # 原始行数用于发现坏行
        raw_lines = [ln for ln in C.read_text(path).splitlines() if ln.strip()]
        if len(raw_lines) != len(rows):
            errors.append(u"%s 含无法解析的行（%d 行原文 / %d 行有效）" % (fn, len(raw_lines), len(rows)))
        for i, r in enumerate(rows):
            checked += 1
            aid = r.get("audit_id") or ("?%d" % i)
            if r.get("prev_hash") != head:
                errors.append(u"%s:%s 前序哈希不一致（应为 %s，实际 %s）" % (fn, aid, head[:12], (r.get("prev_hash") or "")[:12]))
            calc = audit_hash(r)
            if calc != r.get("record_hash"):
                errors.append(u"%s:%s 记录哈希不匹配（内容被改）" % (fn, aid))
            head = r.get("record_hash") or head
    return {"ok": len(errors) == 0, "checked": checked, "errors": errors, "head": head}


def list_audit(ledger, limit=None):
    d = store.paths(ledger)["audit"]
    out = []
    if os.path.isdir(d):
        for fn in sorted([x for x in os.listdir(d) if x.endswith(".jsonl")]):
            out.extend(store.read_jsonl(os.path.join(d, fn)))
    if limit:
        out = out[-limit:]
    return out


def list_events(ledger, limit=None):
    d = store.paths(ledger)["events"]
    out = []
    if os.path.isdir(d):
        for fn in sorted([x for x in os.listdir(d) if x.endswith(".jsonl")]):
            out.extend(store.read_jsonl(os.path.join(d, fn)))
    if limit:
        out = out[-limit:]
    return out