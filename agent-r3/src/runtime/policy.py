# -*- coding: utf-8 -*-
"""R3 权限门（VERSION R4）
角色 × 实体 × 字段 的三层校验，规则号 P01–P12。
只做判断，不写文件。
"""
import sys
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import model as M  # noqa: E402

VERSION = "R4"

AGENTS = ["AG-INDEX", "AG-QA", "AG-DAILY", "AG-WEEKLY", "AG-EXAM", "AG-RULE"]
RULES = [
    ("P01", "角色必须在契约 enums.roles 内，未登记角色一律拒绝"),
    ("P02", "实体必须在契约 entities 内，未知实体拒绝"),
    ("P03", "角色必须在实体 write_roles 内；只读角色（STUDENT）不可写"),
    ("P04", "派生字段（derived.*）任何角色不可写"),
    ("P05", "字段级属主：字段 writers 列表（若有）或 owner 必须包含执行角色"),
    ("P06", "追加型实体（event_log / audit_record）只允许 append，不允许 create/update"),
    ("P07", "student_profile.student_id 首次生成后不可改"),
    ("P08", "handoff_ticket：建单 from_agent 必须是本角色；认领/结案仅接收方或 AG-INDEX/PARENT；状态迁移须符合状态机"),
    ("P09", "写入值必须符合契约：create 缺必填拒绝；枚举越界拒绝；编号 pattern 不符拒绝"),
    ("P10", "运行模式门：shadow 全部走影子；real 仅允许 P3/P3.1 白名单（AG-DAILY error_item 复测更新；AG-INDEX handoff_ticket 建单/认领/结案），其余真实写入一律拒绝"),
    ("P11", "真实写入必须先实时读取 R2 现网记录：更新找不到记录拒绝、转交单建单号不可指定（由网关分配）"),
    ("P12", "真实写入业务校验：复测掌握状态须符合状态机、日期为 ISO；AG-INDEX 仅处理本窗转交单（建单 from=AG-INDEX 且 status=待认领；更新仅 to=AG-INDEX、状态须变化、已完成须有 result）"),
]

WRITE_OPS = ("create", "update", "append", "transition")

# P3/P3.1 真实写入白名单：角色×实体×操作×字段，其余一律 P10
REAL_ALLOW = {
    ("AG-DAILY", "error_item"): {
        "ops": ("update",),
        "fields": ("mastery_status", "recheck_date", "last_action_at"),
    },
    ("AG-INDEX", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": ("ticket_id", "created_at", "from_agent", "to_agent", "item", "quote",
                   "trigger_type", "status", "deadline", "dedupe_key",
                   "claimed_at", "closed_at", "result"),
    },
}


def _valid_dt(v):
    import re
    if not isinstance(v, str):
        return False
    t = v.strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?$", t):
        return False
    return C.is_iso_date(t[:10])


def _result(allowed, policy_ref, reason=""):
    return {"allowed": bool(allowed), "policy_ref": policy_ref, "reason": reason}


def role_valid(role, model):
    return role in ((model.get("enums") or {}).get("roles") or [])


def entity_def(entity, model):
    return (model.get("entities") or {}).get(entity)


def field_def(entity, field, model):
    return M.field_meta(model, entity, field)


def field_writers(entity, field, model):
    """字段可写角色集合：优先 writers 列表，其次 [owner]。derived 字段返回空。"""
    f = field_def(entity, field, model)
    if not f:
        return set()
    if f.get("derived"):
        return set()
    w = f.get("writers")
    if isinstance(w, list) and w:
        return set(w)
    own = f.get("owner")
    return set([own]) if own else set()


def _state_transition_allowed(model, entity, field, old_val, new_val):
    sm = ((model.get("state_machines") or {}).get("%s.%s" % (entity, field)) or {})
    if not sm:
        return True, ""
    states = sm.get("states") or []
    if new_val not in states:
        return False, u"目标状态不在状态机内：%s" % new_val
    if old_val is None:
        # 新建记录：允许初始态或任意合法态
        return True, ""
    if old_val == new_val:
        return True, ""
    for t in sm.get("transitions") or []:
        frm = t.get("from")
        to = t.get("to")
        if to == new_val and (frm == old_val or frm == "*"):
            return True, ""
    return False, u"不允许的状态迁移：%s → %s" % (old_val, new_val)


def check_operation(actor_role, entity, op, payload, existing=None, model=None, mode="shadow"):
    """校验一次写操作。

    actor_role: 执行角色（如 AG-DAILY）
    entity: 实体名
    op: create | update | append | transition
    payload: 本次要写的字段字典
    existing: 现网/快照中的原记录（update/transition 时用于对比）
    """
    model = model or M.load_model()
    existing = existing or {}
    payload = payload or {}
    if op not in WRITE_OPS:
        return _result(False, "P00", u"不支持的操作：%s" % op)
    if mode not in ("shadow", "real"):
        return _result(False, "P10", u"未知运行模式：%s（只支持 shadow / real）" % mode)
    if mode == "real":
        spec = REAL_ALLOW.get((actor_role, entity))
        if not spec or op not in spec["ops"]:
            return _result(False, "P10", u"P3 真实写入白名单不允许：%s 对 %s 执行 %s" % (
                actor_role, entity, op))
        for fn in payload.keys():
            if fn not in spec["fields"]:
                return _result(False, "P10", u"P3 真实写入不允许字段：%s.%s" % (entity, fn))
    if not role_valid(actor_role, model):
        return _result(False, "P01", u"未登记角色：%s" % actor_role)
    ent = entity_def(entity, model)
    if not ent:
        return _result(False, "P02", u"未知实体：%s" % entity)
    if actor_role not in (ent.get("write_roles") or []):
        return _result(False, "P03", u"角色 %s 不在 %s 的 write_roles 内" % (actor_role, entity))
    if ent.get("append_only") and op != "append":
        return _result(False, "P06", u"%s 为追加型实体，只允许 append" % entity)
    if not payload:
        return _result(False, "P09", u"payload 为空，没有可写字段")

    # P07 主键不可变（先于字段属主判定：改主键本身就是 P07）
    if entity == "student_profile" and existing.get("student_id") and "student_id" in payload:
        if payload["student_id"] != existing["student_id"]:
            return _result(False, "P07", u"student_id 不可修改")

    # 字段级属主 + 派生字段
    for fn in payload.keys():
        f = field_def(entity, fn, model)
        if f is None:
            return _result(False, "P09", u"%s 无此字段：%s" % (entity, fn))
        if f.get("derived") or fn.startswith("derived."):
            return _result(False, "P04", u"派生字段不可写：%s.%s" % (entity, fn))
        writers = field_writers(entity, fn, model)
        if actor_role not in writers:
            return _result(False, "P05", u"%s.%s 属主为 %s，%s 无权写" % (
                entity, fn, "/".join(sorted(writers)) or "（无）", actor_role))

    # P09 值校验（枚举、pattern、create 必填）——先于业务规则，保证非法值报 P09
    for fn, v in payload.items():
        f = field_def(entity, fn, model)
        if f is None or v is None or (isinstance(v, str) and v.strip() == ""):
            continue
        ev = f.get("enum")
        if ev is not None:
            vals = ev if isinstance(ev, list) else ((model.get("enums") or {}).get(ev) or [])
            if f.get("type") == "enum[]":
                if not isinstance(v, list) or any(x not in vals for x in v):
                    return _result(False, "P09", u"%s.%s 枚举值不合法：%s" % (entity, fn, v))
            elif v not in vals:
                return _result(False, "P09", u"%s.%s 枚举值不合法：%s" % (entity, fn, v))
        pat = f.get("pattern")
        if pat and isinstance(v, str):
            import re
            if not re.match(pat, v):
                return _result(False, "P09", u"%s.%s 编号格式不符：%s" % (entity, fn, v))
    if op == "create":
        for f in (ent.get("fields") or []):
            if f.get("derived"):
                continue
            fn = f.get("name")
            # 只归 GW 写的系统时间戳由网关自动补，不要求提案方提供
            if field_writers(entity, fn, model) <= set(["GW"]):
                continue
            if f.get("required") and (fn not in payload or payload.get(fn) in (None, "")):
                return _result(False, "P09", u"create 缺少必填字段：%s.%s" % (entity, fn))

    # P08 转交单业务约束（状态机与接收方）
    if entity == "handoff_ticket":
        if op == "create":
            fa = payload.get("from_agent")
            if fa and fa != actor_role and actor_role not in ("AG-INDEX", "PARENT"):
                return _result(False, "P08", u"建单 from_agent 必须是本角色或 AG-INDEX")
        if "status" in payload and existing:
            old_st = existing.get("status")
            new_st = payload.get("status")
            if new_st != old_st:
                if new_st == u"已认领":
                    to = existing.get("to_agent")
                    if actor_role not in (to, "AG-INDEX"):
                        return _result(False, "P08", u"只有接收方 %s 或 AG-INDEX 可认领" % to)
                elif new_st == u"已完成":
                    to = existing.get("to_agent")
                    if actor_role not in (to, "AG-INDEX"):
                        return _result(False, "P08", u"只有接收方 %s 或 AG-INDEX 可结案" % to)
                elif new_st == u"已作废":
                    if actor_role not in ("AG-INDEX", "PARENT"):
                        return _result(False, "P08", u"只有 AG-INDEX 或 PARENT 可作废")
                ok, why = _state_transition_allowed(model, entity, "status", old_st, new_st)
                if not ok:
                    return _result(False, "P08", why)
    # P12 真实写入业务校验
    if mode == "real":
        if entity == "error_item":
            if "mastery_status" not in payload:
                return _result(False, "P12", u"复测结果回写必须包含 mastery_status")
            ok, why = _state_transition_allowed(model, "error_item", "mastery_status",
                                                existing.get("mastery_status"),
                                                payload.get("mastery_status"))
            if not ok:
                return _result(False, "P12", why)
            for fn in ("recheck_date", "last_action_at"):
                if fn in payload and not C.is_iso_date(payload.get(fn)):
                    return _result(False, "P12", u"%s 必须是 YYYY-MM-DD：%s" % (fn, payload.get(fn)))
        elif entity == "handoff_ticket":
            if op == "create":
                if payload.get("from_agent") != "AG-INDEX":
                    return _result(False, "P12", u"AG-INDEX 真实建单 from_agent 必须是 AG-INDEX")
                to = payload.get("to_agent")
                if to == "AG-INDEX" or to not in AGENTS:
                    return _result(False, "P12", u"AG-INDEX 真实建单接收方不合法：%s" % to)
                if payload.get("status") != u"待认领":
                    return _result(False, "P12", u"AG-INDEX 新建转交单状态必须为待认领")
                item = (payload.get("item") or "").strip()
                if not item or len(item) > 20:
                    return _result(False, "P12", u"转交单事项必填且不超过 20 字")
                quote = (payload.get("quote") or "").strip()
                if len(quote) > 30:
                    return _result(False, "P12", u"转交单原话摘要不超过 30 字")
                if not _valid_dt(payload.get("created_at")):
                    return _result(False, "P12", u"created_at 不是合法日期时间：%s" % (payload.get("created_at"),))
                if not (payload.get("dedupe_key") or "").strip():
                    return _result(False, "P12", u"转交单缺少 dedupe_key")
                return _result(True, "OK", "")
            if existing.get("to_agent") != "AG-INDEX":
                return _result(False, "P12", u"AG-INDEX 真实写入仅限转给 AG-INDEX 的转交单（到=%s）"
                               % existing.get("to_agent"))
            if payload.get("status") == existing.get("status"):
                return _result(False, "P12", u"转交单状态未变化：%s" % payload.get("status"))
            for fn in ("claimed_at", "closed_at"):
                if fn in payload and not _valid_dt(payload.get(fn)):
                    return _result(False, "P12", u"%s 不是合法日期时间：%s" % (fn, payload.get(fn)))
            if payload.get("status") == u"已完成":
                res = payload.get("result") if payload.get("result") is not None else existing.get("result")
                if not (res or "").strip():
                    return _result(False, "P12", u"转交单结案必须填写 result")
    return _result(True, "OK", "")


def describe_role(role, model):
    """返回角色的可写实体与字段摘要（只读展示用）。"""
    out = {}
    for ename, ent in (model.get("entities") or {}).items():
        if role in (ent.get("write_roles") or []):
            fields = []
            for f in ent.get("fields") or []:
                if f.get("derived"):
                    continue
                if role in field_writers(ename, f.get("name"), model):
                    fields.append(f.get("name"))
            out[ename] = fields
    return out