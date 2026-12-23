# -*- coding: utf-8 -*-
"""R3 学习会话（VERSION R1）
会话文件：_r3/sessions/<session_id>.json；索引：_r3/sessions.jsonl（追加，读时按 session_id 取最后一条）。
session_id 规则：LS-YYYYMMDD-<角色码>-<两位序号>。
"""
import os
import sys
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import model as M  # noqa: E402

VERSION = "R1"
SESSION_ROLES = ["AG-INDEX", "AG-QA", "AG-DAILY", "AG-WEEKLY", "AG-EXAM", "AG-RULE", "ORCH"]
WINDOW_OF = {"AG-INDEX": 1, "AG-QA": 2, "AG-DAILY": 3, "AG-WEEKLY": 4, "AG-EXAM": 5, "AG-RULE": 6}


def _today_str(today=None):
    if today:
        return C.today_date(today).strftime("%Y-%m-%d")
    return C.today_date().strftime("%Y-%m-%d")


def _student_id(ledger):
    card = C.read_json(os.path.join(ledger, u"_实例身份卡.json"), {}) or {}
    sid = card.get("instance_id") or "EDU-00000000"
    if not re.match(r"^EDU-[0-9a-f]{8}$", sid):
        sid = "EDU-00000000"
    return sid


def _next_seq(ledger, date_s, role):
    d = store.paths(ledger)["sessions"]
    prefix = "LS-%s-%s-" % (date_s.replace("-", ""), role)
    mx = 0
    if os.path.isdir(d):
        for fn in os.listdir(d):
            if fn.startswith(prefix) and fn.endswith(".json"):
                try:
                    mx = max(mx, int(fn[len(prefix):-5]))
                except Exception:
                    pass
    return mx + 1


def start_session(ledger, role, today=None, trigger=u"手动", shadow=True, window=None):
    if role not in SESSION_ROLES:
        raise ValueError(u"未登记会话角色：%s" % role)
    date_s = _today_str(today)
    p = store.ensure_runtime(ledger, "sessions")
    with store.FileLock(os.path.join(p["root"], "session")):
        seq = _next_seq(ledger, date_s, role)
        sid = "LS-%s-%s-%02d" % (date_s.replace("-", ""), role, seq)
        now = C.now_str()
        sess = {
            "session_id": sid,
            "student_id": _student_id(ledger),
            "agent_role": role,
            "window": window if window is not None else WINDOW_OF.get(role),
            "date": date_s,
            "started_at": now,
            "ended_at": None,
            "status": u"进行中",
            "trigger": trigger,
            "input_refs": [],
            "output_refs": [],
            "summary": "",
            "tokens_in": None,
            "tokens_out": None,
            "shadow": bool(shadow),
            "created_at": now,
            "updated_at": now,
        }
        store.atomic_write_json(os.path.join(p["sessions"], sid + ".json"), sess)
        store.append_jsonl(p["sessions_index"], sess)
    return sess


def update_session(ledger, session_id, **changes):
    p = store.ensure_runtime(ledger, "sessions")
    path = os.path.join(p["sessions"], session_id + ".json")
    sess = C.read_json(path, None)
    if not isinstance(sess, dict):
        raise RuntimeError(u"会话不存在：%s" % session_id)
    for k, v in changes.items():
        sess[k] = v
    sess["updated_at"] = C.now_str()
    # 会话结束只由本函数落盘（会话属运行态记录，不在 R2 数据面）
    store.atomic_write_json(path, sess)
    store.append_jsonl(p["sessions_index"], sess)
    return sess


def finish_session(ledger, session_id, summary="", output_refs=None, status=None):
    sess = get_session(ledger, session_id)
    if not sess:
        return None
    changes = {
        "summary": summary or "",
        "output_refs": list(output_refs or []),
        "status": status or (u"已中止" if sess.get("status") == u"已中止" else u"已完成"),
        "ended_at": C.now_str(),
    }
    return update_session(ledger, session_id, **changes)


def get_session(ledger, session_id):
    path = os.path.join(store.paths(ledger)["sessions"], session_id + ".json")
    s = C.read_json(path, None)
    return s if isinstance(s, dict) else None


def list_sessions(ledger, latest_only=True):
    rows = store.read_jsonl(store.paths(ledger)["sessions_index"])
    if not latest_only:
        return rows
    last = {}
    for r in rows:
        sid = r.get("session_id")
        if sid:
            last[sid] = r
    return [last[k] for k in sorted(last.keys())]


def next_session_id_example():
    return "LS-20261223-AG-DAILY-01"