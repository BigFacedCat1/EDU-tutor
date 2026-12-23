# -*- coding: utf-8 -*-
"""R3 权限门（VERSION R6）
角色 × 实体 × 字段 的三层校验，规则号 P01–P12。
P5：开放 AG-QA / AG-WEEKLY / AG-EXAM 按 R2 属主收敛后的真实写入，支持 create/update 分字段白名单。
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

VERSION = "R6"

AGENTS = ["AG-INDEX", "AG-QA", "AG-DAILY", "AG-WEEKLY", "AG-EXAM", "AG-RULE"]
RULES = [
    ("P01", "角色必须在契约 enums.roles 内，未登记角色一律拒绝"),
    ("P02", "实体必须在契约 entities 内，未知实体拒绝"),
    ("P03", "角色必须在实体 write_roles 内；只读角色（STUDENT）不可写"),
    ("P04", "派生字段（derived.*）任何角色不可写"),
    ("P05", "字段级属主：字段 writers 列表（若有）或 owner 必须包含执行角色；update 不得改主键值"),
    ("P06", "追加型实体（event_log / audit_record）只允许 append，不允许 create/update"),
    ("P07", "student_profile.student_id 首次生成后不可改"),
    ("P08", "handoff_ticket：建单 from_agent 必须是本角色；认领/结案限接收方（P08 保留 AG-INDEX 影子兜底），作废限接收方/AG-INDEX/PARENT；状态迁移须符合状态机"),
    ("P09", "写入值必须符合契约：create 缺必填拒绝；枚举越界拒绝；编号 pattern 不符拒绝"),
    ("P10", "运行模式门：shadow 全部走影子；real 仅允许 REAL_ALLOW 白名单（AG-DAILY 复测回写/独占补填四字段/本窗转交单/每日计划、AG-INDEX 原有转交单范围 + P5 三窗：AG-QA 错题新增/进度线索会话/转交单；AG-WEEKLY 阶段字段/行回退/ZY错题/周排期/转交单；AG-EXAM 考卷六维/XK错题/Q档改判/转交单；AG-RULE 未开放）"),
    ("P11", "真实写入必须先实时读取现网记录：更新找不到记录拒绝；转交单号/错题号/考卷号/排期号由网关分配（客户端自报被覆盖）；同日期每日计划或排期重复拒绝"),
    ("P12", "真实写入业务校验（按R2收敛）：窗3独占补填四字段（错因/摘要非空长度校验；空掌握首填限起点档禁跳级，非空走状态机；接收本窗交接单认领/结案）；窗2新增错题 source=答疑、补填四字段禁写、deep_trace_tags 带 补填=待窗3；进度线索带 progress_clue 六要素且证据档 A/B（C 档不落 S7 须挂转交单/拒写）；窗4 行回退仅限巩固池回退边且不写 recheck_date/错因、stage_fields 含周期/日期/结论、周排期名额≤4；窗5 考卷 Q1 必须 data_nature=真且正式校考类型、Q4 禁止 six_dims、错题 source=校 且带 复测排期=待窗3、Q档改判写改判依据；转交单仅限 to_agent==actor_role 本人认领/结案、建单 from_agent==本角色"),
]

WRITE_OPS = ("create", "update", "append", "transition")

# 真实写入白名单：spec["fields"] 为 create/update 并集；可另给 create_fields / update_fields 细分操作。
TICKET_FIELDS = ("ticket_id", "created_at", "from_agent", "to_agent", "item", "quote",
                 "trigger_type", "status", "deadline", "dedupe_key",
                 "claimed_at", "closed_at", "result")
# S2 新增行字段（补填四字段 error_cause/error_summary/mastery_status/recheck_date 一律不在内）
NEW_ERROR_FIELDS = ("record_id", "subject", "dimension", "source", "origin",
                    "deep_trace_tags", "q_grade", "exam_nature", "entered_at")

REAL_ALLOW = {
    ("AG-DAILY", "error_item"): {
        "ops": ("update",),
        "fields": ("mastery_status", "error_cause", "error_summary", "recheck_date", "last_action_at"),
    },
    ("AG-DAILY", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": ("ticket_id", "created_at", "from_agent", "to_agent", "item", "quote",
                   "trigger_type", "status", "deadline", "dedupe_key",
                   "claimed_at", "closed_at", "result"),
    },
    ("AG-INDEX", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": TICKET_FIELDS,
    },
    ("AG-DAILY", "daily_plan"): {
        "ops": ("create", "update"),
        "fields": ("plan_id", "student_id", "plan_date", "weekday", "quota",
                   "backlog", "overdue", "backlog_mode", "tasks", "budget",
                   "tail", "generated_by", "generated_at", "status"),
    },
    # ---- P5：AG-QA（窗口 2 课堂答疑）----
    ("AG-QA", "error_item"): {
        "ops": ("create",),
        "fields": NEW_ERROR_FIELDS,
    },
    ("AG-QA", "learning_session"): {
        "ops": ("create",),
        "fields": ("session_id", "student_id", "agent_role", "window", "date",
                   "started_at", "ended_at", "status", "trigger", "input_refs",
                   "output_refs", "summary", "shadow", "progress_clue"),
    },
    ("AG-QA", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": TICKET_FIELDS,
    },
    # ---- P5：AG-WEEKLY（窗口 4 周月检）----
    ("AG-WEEKLY", "student_profile"): {
        "ops": ("update",),
        "fields": ("stage_fields",),
    },
    ("AG-WEEKLY", "error_item"): {
        "ops": ("create", "update"),
        "create_fields": NEW_ERROR_FIELDS,
        "update_fields": ("mastery_status", "last_action_at", "deep_trace_tags"),
        "fields": tuple(dict.fromkeys(NEW_ERROR_FIELDS + ("mastery_status", "last_action_at"))),
    },
    ("AG-WEEKLY", "recheck_task"): {
        "ops": ("create",),
        "fields": ("recheck_id", "error_id", "error_ids", "round_type", "due_date",
                   "scheduled_date", "slot_class", "state", "quota"),
    },
    ("AG-WEEKLY", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": TICKET_FIELDS,
    },
    # ---- P5：AG-EXAM（窗口 5 校考分析）----
    ("AG-EXAM", "exam_paper"): {
        "ops": ("create",),
        "fields": ("paper_id", "subject_code", "exam_name", "exam_date", "exam_type",
                   "full_score", "my_score", "class_rank", "grade_rank", "data_nature",
                   "source_file", "q_grade", "exam_scope", "paper_form",
                   "evidence_level", "school", "unattributed_loss", "six_dims"),
    },
    ("AG-EXAM", "error_item"): {
        "ops": ("create", "update"),
        "create_fields": NEW_ERROR_FIELDS,
        "update_fields": ("q_grade", "exam_nature", "deep_trace_tags", "last_action_at"),
        "fields": tuple(dict.fromkeys(NEW_ERROR_FIELDS + ("last_action_at",))),
    },
    ("AG-EXAM", "handoff_ticket"): {
        "ops": ("create", "update"),
        "fields": TICKET_FIELDS,
    },
}

# 窗口 4 行状态回退允许的四条迁移边（R2 第 40 条出口闸：巩固池答错回退一级并标复出）
WEEKLY_ROLLBACK_EDGES = (
    (u"7天变式通过", u"24小时独立通过"),
    (u"15—30天综合复测", u"7天变式通过"),
    (u"稳定", u"7天变式通过"),
    (u"观察稳定", u"7天变式通过"),
)
# 按 R2：窗4 除巩固池回退（打「复出」）外，可标记巩固观察阶段（稳定/观察稳定）与退出归档；
# 日常掌握阶梯晋级（短期/当堂/24h/7天变式）一律归窗口3，AG-WEEKLY 禁止。
WEEKLY_STAGE_EXTRA_EDGES = (
    (u"7天变式通过", u"稳定"),
    (u"稳定", u"观察稳定"),
    ("*", u"已退出"),
)
Q_INIT_MAP = {u"": u"", u"真": u"Q1", u"小测验": u"Q3", u"预测": u"Q4"}
FORMAL_EXAM_TYPES = (u"校考月考", u"校考期中", u"校考期末", u"月考", u"期中", u"期末", u"校考")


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


def _state_transition_allowed(model, entity, field, old_val, new_val, actor_role=None):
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
            by = t.get("by")
            if actor_role and isinstance(by, list) and by and actor_role not in by:
                return False, u"角色 %s 无权执行状态迁移：%s → %s" % (
                    actor_role, old_val, new_val)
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
            return _result(False, "P10", u"真实写入白名单不允许：%s 对 %s 执行 %s" % (
                actor_role, entity, op))
        allowed_fields = spec["fields"]
        if op == "create" and spec.get("create_fields") is not None:
            allowed_fields = spec["create_fields"]
        elif op == "update" and spec.get("update_fields") is not None:
            allowed_fields = spec["update_fields"]
        for fn in payload.keys():
            if fn not in allowed_fields:
                return _result(False, "P10", u"真实写入不允许字段：%s.%s（%s）" % (
                    entity, fn, actor_role))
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
    if op in ("update", "transition") and entity != "student_profile":
        pk_name = ent.get("primary_key") if isinstance(ent.get("primary_key"), str) else None
        if pk_name and pk_name in payload and existing.get(pk_name) is not None:
            if payload[pk_name] != existing[pk_name]:
                return _result(False, "P05", u"主键不可修改：%s（%s → %s）" % (
                    pk_name, existing[pk_name], payload[pk_name]))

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
                    if actor_role not in (to, "AG-INDEX", "PARENT"):
                        return _result(False, "P08", u"只有接收方 %s、AG-INDEX 或 PARENT 可作废" % to)
                ok, why = _state_transition_allowed(model, entity, "status", old_st, new_st)
                if not ok:
                    return _result(False, "P08", why)
    # P12 真实写入业务校验
    if mode == "real":
        if entity == "error_item":
            if actor_role == "AG-DAILY":
                # SKILL 29① 补填四字段（error_cause/error_summary/mastery_status/recheck_date）归窗口3独占：
                # 既支持 P3 复测结果回写（带 mastery_status），也支持 B 类交接单补填错因/摘要（可单独或连同掌握状态）
                bu_fields = ("mastery_status", "error_cause", "error_summary", "recheck_date")
                if not any(k in payload for k in bu_fields):
                    return _result(False, "P12", u"错题回写/补填须至少包含补填四字段之一（mastery_status/error_cause/error_summary/recheck_date）")
                if "error_cause" in payload:
                    ec = payload.get("error_cause")
                    if not isinstance(ec, str) or not ec.strip() or len(ec.strip()) > 30:
                        return _result(False, "P12", u"error_cause 须为 1–30 字非空错因分类")
                if "error_summary" in payload:
                    es = payload.get("error_summary")
                    if not isinstance(es, str) or not es.strip() or len(es.strip()) > 120:
                        return _result(False, "P12", u"error_summary 须为 1–120 字非空错因摘要")
                if "mastery_status" in payload:
                    old_st = existing.get("mastery_status")
                    new_st = payload.get("mastery_status")
                    if old_st in (None, ""):
                        # 窗2/4/5 登记行初始掌握状态为空：窗口3首次补填仅限起点档，禁止直接跳高级态
                        if new_st not in (u"未开始", u"短期通过", u"当堂通过"):
                            return _result(False, "P12", u"空掌握状态首次补填仅限 未开始/短期通过/当堂通过（不得跳级）：%s→%s" % (old_st, new_st))
                    else:
                        ok, why = _state_transition_allowed(model, "error_item", "mastery_status",
                                                            old_st, new_st, actor_role=actor_role)
                        if not ok:
                            return _result(False, "P12", why)
                for fn in ("recheck_date", "last_action_at"):
                    if fn in payload and not C.is_iso_date(payload.get(fn)):
                        return _result(False, "P12", u"%s 必须是 YYYY-MM-DD：%s" % (fn, payload.get(fn)))
            elif op == "create":
                # 窗口 2 / 4 / 5 新增错题：只能写新增字段，补填四件套强制留空（R2 第29/30条）
                want_source = {"AG-QA": (u"答疑",), "AG-WEEKLY": (u"周检", u"月检"),
                               "AG-EXAM": (u"校",)}.get(actor_role, ())
                if payload.get("source") not in want_source:
                    return _result(False, "P12", u"%s 登记错题 source 必须为 %s（当前=%s）" % (
                        actor_role, "/".join(want_source), payload.get("source")))
                want_pre = {u"AG-QA": u"HL-", u"AG-WEEKLY": u"ZY-", u"AG-EXAM": u"XK-"}.get(actor_role)
                if want_pre and payload.get("record_id") and not str(payload["record_id"]).startswith(want_pre):
                    return _result(False, "P12", u"%s 起号前缀必须为 %s（当前 record_id=%s）" % (
                        actor_role, want_pre, payload["record_id"]))
                for fn in ("mastery_status", "error_cause", "error_summary", "recheck_date"):
                    if payload.get(fn) not in (None, ""):
                        return _result(False, "P12", u"补填字段 %s 归窗口3独占，登记时必须留空" % fn)
                tags = payload.get("deep_trace_tags") or ""
                if actor_role in ("AG-QA", "AG-WEEKLY") and u"补填=待窗3" not in tags:
                    return _result(False, "P12", u"新增行 deep_trace_tags 必须包含 补填=待窗3")
                if actor_role == "AG-EXAM" and u"复测排期=待窗3" not in tags:
                    return _result(False, "P12", u"校考错题入库 deep_trace_tags 必须包含 复测排期=待窗3")
                if not (payload.get("origin") or "").strip():
                    return _result(False, "P12", u"具体出处 origin 必填")
                if not C.is_iso_date((payload.get("entered_at") or "")[:10]):
                    return _result(False, "P12", u"entered_at 日期部分须为 ISO YYYY-MM-DD")
                nat = payload.get("exam_nature")
                nat_v = nat if nat is not None else ""
                if nat_v not in Q_INIT_MAP:
                    return _result(False, "P12", u"exam_nature 只认 真/小测验/预测 或留空：%s" % (nat,))
                qg = payload.get("q_grade") or ""
                if actor_role in ("AG-QA", "AG-WEEKLY"):
                    if nat_v == u"真" or qg in ("Q1", "Q2"):
                        return _result(False, "P12", u"非校考窗不得登记 Q1/Q2（Q1 只校考真题，Q2 归窗口5判定）")
                    if qg != Q_INIT_MAP.get(nat_v, ""):
                        return _result(False, "P12", u"Q 档初始映射不符：%s 应映射 %s，实得 %s" % (
                            nat_v or u"空", Q_INIT_MAP.get(nat_v, "") or u"空", qg or u"空"))
                else:
                    if qg == "Q1" and nat_v != u"真":
                        return _result(False, "P12", u"Q1 只校考真题（data_nature 必须为真）")
                    if qg and qg not in ("Q1", "Q2", "Q3", "Q4"):
                        return _result(False, "P12", u"考卷错题 Q 档不合法：%s" % qg)
            elif actor_role == "AG-WEEKLY":
                # 窗口 4 行状态回退：只允许巩固池回退一级，绝不改错因/复查日期
                for fn in ("recheck_date", "error_cause", "error_summary"):
                    if fn in payload:
                        return _result(False, "P12", u"窗口4回退不得修改 %s（复查日期与补填归窗口3）" % fn)
                new_st = payload.get("mastery_status")
                old_st = existing.get("mastery_status")
                _extra_ok = any((of == "*" or of == old_st) and tf == new_st for of, tf in WEEKLY_STAGE_EXTRA_EDGES)
                if not new_st or ((old_st, new_st) not in WEEKLY_ROLLBACK_EDGES and not _extra_ok):
                    return _result(False, "P12", u"窗口4仅允许巩固池回退（4 条复出边）或巩固观察阶段标记（稳定/观察稳定/已退出），不允许改日常掌握阶梯晋级：%s→%s" % (old_st, new_st))
            elif actor_role == "AG-EXAM":
                # 窗口 5 Q 档 / 考试性质改判
                if "q_grade" not in payload and "exam_nature" not in payload:
                    return _result(False, "P12", u"Q档/考试性质改判至少须给 q_grade 或 exam_nature")
                if "q_grade" in payload and payload.get("q_grade") not in ("Q1", "Q2", "Q3", "Q4"):
                    return _result(False, "P12", u"q_grade 只认 Q1–Q4：%s" % payload.get("q_grade"))
                if "exam_nature" in payload and payload.get("exam_nature") not in (u"", None, u"真", u"小测验", u"预测"):
                    return _result(False, "P12", u"exam_nature 只认真/小测验/预测 或留空")
                eff_nature = payload.get("exam_nature") if "exam_nature" in payload else existing.get("exam_nature")
                if payload.get("q_grade") == "Q1" and eff_nature != u"真":
                    return _result(False, "P12", u"判为 Q1 时考试性质必须为「真」")
        elif entity == "handoff_ticket":
            if op == "create":
                if payload.get("from_agent") != actor_role:
                    return _result(False, "P12", u"真实建单 from_agent 必须是本角色（%s）" % actor_role)
                to = payload.get("to_agent")
                if to == actor_role or to not in AGENTS:
                    return _result(False, "P12", u"转交单接收方不合法或挂回自己：%s" % to)
                if payload.get("status") != u"待认领":
                    return _result(False, "P12", u"新建转交单状态必须为待认领")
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
            if existing.get("to_agent") != actor_role:
                return _result(False, "P12", u"真实写入仅限处理发往本角色（%s）的转交单，不得替别窗结案（当前到=%s）"
                               % (actor_role, existing.get("to_agent")))
            if payload.get("status") == existing.get("status"):
                return _result(False, "P12", u"转交单状态未变化：%s" % payload.get("status"))
            for fn in ("claimed_at", "closed_at"):
                if fn in payload and not _valid_dt(payload.get(fn)):
                    return _result(False, "P12", u"%s 不是合法日期时间：%s" % (fn, payload.get(fn)))
            if payload.get("status") == u"已完成":
                res = payload.get("result") if payload.get("result") is not None else existing.get("result")
                if not (res or "").strip():
                    return _result(False, "P12", u"转交单结案必须填写 result")
        elif entity == "daily_plan":
            if actor_role != "AG-DAILY":
                return _result(False, "P12", u"daily_plan 真实写入仅支持窗口3固化")
            if op == "create":
                pd = payload.get("plan_date")
                if not C.is_iso_date(pd):
                    return _result(False, "P12", u"plan_date 须为 YYYY-MM-DD")
                if payload.get("plan_id") != "DP-" + pd:
                    return _result(False, "P12", u"plan_id 必须与 plan_date 对应（DP-YYYY-MM-DD）")
                quota = payload.get("quota")
                if isinstance(quota, bool) or not isinstance(quota, int) or not (0 <= quota <= 4):
                    return _result(False, "P12", u"每日名额 quota 必须是 0–4 整数")
                tasks = payload.get("tasks")
                if not isinstance(tasks, list):
                    return _result(False, "P12", u"tasks 必须是列表")
                if len(tasks) > quota:
                    return _result(False, "P12", u"任务数 %d 超过名额 quota %d" % (len(tasks), quota))
                slots = []
                for tk in tasks:
                    if not isinstance(tk, dict) or isinstance(tk.get("slot"), bool) or not isinstance(tk.get("slot"), int) or tk.get("slot") < 1:
                        return _result(False, "P12", u"任务项 slot 必须是 >=1 的整数槽位序号")
                    slots.append(tk["slot"])
                    if not str(tk.get("id") or "").strip() or not str(tk.get("type") or "").strip():
                        return _result(False, "P12", u"任务项 id/type 不得为空")
                if sorted(slots) != list(range(1, len(tasks) + 1)):
                    return _result(False, "P12", u"任务 slot 必须从 1 起连续不跳号：%s" % slots)
                if not str(payload.get("tail") or "").strip():
                    return _result(False, "P12", u"每日计划尾行 tail 不得为空（承接未完与明日提示）")
            elif op == "update":
                extra = set(payload.keys()) - {"status"}
                if extra:
                    return _result(False, "P12", u"daily_plan update 仅允许改 status，不允许字段：%s" % sorted(extra))
                st_new = payload.get("status")
                st_old = (existing or {}).get("status")
                allow_map = {u"草稿": (u"草稿", u"已发布", u"已作废"),
                             u"已发布": (u"已发布", u"已执行", u"已完成", u"已作废"),
                             u"已执行": (u"已执行", u"已完成"), u"已完成": (u"已完成",)}
                if st_old in allow_map and st_new not in allow_map[st_old]:
                    return _result(False, "P12", u"daily_plan status 不允许从 %s 迁移到 %s" % (st_old, st_new))
        elif entity == "student_profile":
            if actor_role != "AG-WEEKLY" or op != "update":
                return _result(False, "P12", u"student_profile 阶段字段仅窗口4可更新")
            sf = payload.get("stage_fields")
            if not isinstance(sf, dict) or not sf:
                return _result(False, "P12", u"stage_fields 必须是非空对象")
            allowed_keys = {u"period_type", u"review_date", u"conclusion", u"completion_rate",
                            u"weak_dims", u"next_focus", u"digest", u"backlog_action"}
            extra = set(sf.keys()) - allowed_keys
            if extra:
                return _result(False, "P12", u"stage_fields 含不允许键：%s" % sorted(extra))
            if sf.get("period_type") not in (u"周检", u"月检"):
                return _result(False, "P12", u"period_type 只认 周检 / 月检")
            if not C.is_iso_date(sf.get("review_date")):
                return _result(False, "P12", u"stage_fields.review_date 须为 YYYY-MM-DD")
            concl = sf.get("conclusion")
            if not isinstance(concl, str) or not concl.strip() or len(concl) > 200:
                return _result(False, "P12", u"conclusion 须为 1–200 字结论")
            if "weak_dims" in sf and sf["weak_dims"] is not None:
                six = (model.get("enums") or {}).get("dimension") or []
                if not isinstance(sf["weak_dims"], list) or any(x not in six for x in sf["weak_dims"]):
                    return _result(False, "P12", u"weak_dims 元素必须在六维枚举内")
            if "digest" in sf and sf["digest"] is not None:
                dg = sf["digest"]
                if not isinstance(dg, dict):
                    return _result(False, "P12", u"digest 必须是对象（周盘点六数）")
                keys6 = (u"new_count", u"tested", u"passed", u"due_untested", u"unowned", u"backlog")
                for k in keys6:
                    v = dg.get(k)
                    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                        return _result(False, "P12", u"周盘点六数 %s 必须是非负整数" % k)
                if dg["passed"] > dg["tested"]:
                    return _result(False, "P12", u"周盘点 passed 不得大于 tested")
        elif entity == "recheck_task":
            if actor_role != "AG-WEEKLY" or op != "create":
                return _result(False, "P12", u"recheck_task 真实写入当前仅支持窗口4周排期新增")
            if not C.is_iso_date(payload.get("scheduled_date")):
                return _result(False, "P12", u"scheduled_date 须为 YYYY-MM-DD")
            if not C.is_iso_date(payload.get("due_date")):
                return _result(False, "P12", u"due_date 须为 YYYY-MM-DD")
            if payload.get("round_type") not in (u"周检抽检", u"月检抽检"):
                return _result(False, "P12", u"窗口4排期 round_type 须为 周检抽检 或 月检抽检")
            if payload.get("state") != u"已排":
                return _result(False, "P12", u"窗口4周排期创建状态须为 已排")
            quota = payload.get("quota")
            if isinstance(quota, bool) or not isinstance(quota, int) or not (1 <= quota <= 4):
                return _result(False, "P12", u"排期名额 quota 必须是 1–4 整数（封顶4）")
            ids = payload.get("error_ids")
            if not isinstance(ids, list) or not ids:
                return _result(False, "P12", u"error_ids 须为非空错题编号列表")
            import re as _re
            for rid in ids:
                if not isinstance(rid, str) or not _re.match(r"^(HL|RJ|ZY|XK)-[0-9]{4}-[0-9]{2,3}$", rid):
                    return _result(False, "P12", u"error_ids 含非法错题编号：%s" % rid)
            if len(ids) > quota:
                return _result(False, "P12", u"排期错题数 %d 超过名额 %d" % (len(ids), quota))
            slot_c = payload.get("slot_class")
            if slot_c not in (u"周检", u"C周检", u"保底", u"积压"):
                return _result(False, "P12", u"窗口4排期 slot_class 须为 C周检/周检/保底/积压（按 R2 排期表模板槽位）")
            if slot_c in (u"周检", u"C周检") and payload.get("round_type") != u"周检抽检":
                return _result(False, "P12", u"slot_class 为 C周检/周检 时 round_type 须为 周检抽检")

        elif entity == "learning_session":
            if actor_role != "AG-QA" or op != "create":
                return _result(False, "P12", u"learning_session 真实写入仅支持窗口2答疑进度线索")
            if payload.get("agent_role") != "AG-QA":
                return _result(False, "P12", u"learning_session.agent_role 必须为 AG-QA")
            if payload.get("status") not in (u"已完成", u"进行中"):
                return _result(False, "P12", u"答疑会话 status 须为 已完成 或 进行中")
            if not C.is_iso_date(payload.get("date")):
                return _result(False, "P12", u"learning_session.date 须为 YYYY-MM-DD")
            if not _valid_dt(payload.get("started_at")):
                return _result(False, "P12", u"started_at 不是合法日期时间")
            pc = payload.get("progress_clue")
            if not isinstance(pc, dict):
                return _result(False, "P12", u"缺少 progress_clue 对象（进度线索必填要素）")
            extra_pc = set(pc.keys()) - {u"subject", u"volume", u"unit", u"lesson",
                                        u"grade", u"basis", u"clue_no", u"note"}
            if extra_pc:
                return _result(False, "P12", u"progress_clue 含未知键：%s" % sorted(extra_pc))
            for k in (u"subject", u"volume", u"unit", u"lesson"):
                if not isinstance(pc.get(k), str) or not pc[k].strip() or len(pc[k]) > 30:
                    return _result(False, "P12", u"progress_clue.%s 必填且不超过 30 字（册/单元/课不许猜，缺就留问家长）" % k)
            grade = pc.get("grade")
            if grade == u"C":
                return _result(False, "P12", u"C 档（仅凭口述猜册课）按 R2 第36条不写进度线索，须补拍册课或改登记待定")
            if grade not in (u"A", u"B"):
                return _result(False, "P12", u"progress_clue.grade 只认 A / B（C 档不落 S7）")
            if not isinstance(pc.get("basis"), str) or not pc["basis"].strip() or len(pc["basis"]) > 80:
                return _result(False, "P12", u"progress_clue.basis（依据）必填且不超过 80 字")
            if pc.get("clue_no") is not None and not _valid_clue_no(pc.get("clue_no")):
                return _result(False, "P12", u"clue_no 格式应为 #L<MMDD>-<序号>：%s" % pc.get("clue_no"))
        elif entity == "exam_paper":
            if actor_role != "AG-EXAM" or op != "create":
                return _result(False, "P12", u"exam_paper 真实写入仅支持窗口5新增入库")
            if not C.is_iso_date(payload.get("exam_date")):
                return _result(False, "P12", u"exam_date 须为 ISO YYYY-MM-DD：%s" % payload.get("exam_date"))
            fs, ms = payload.get("full_score"), payload.get("my_score")
            for nm, v in ((u"full_score", fs), (u"my_score", ms)):
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    return _result(False, "P12", u"%s 必须是数字" % nm)
            if fs <= 0 or ms < 0 or ms > fs:
                return _result(False, "P12", u"分数须满足 0 <= my_score <= full_score 且 full_score > 0")
            qg = payload.get("q_grade")
            if qg not in ("Q1", "Q2", "Q3", "Q4"):
                return _result(False, "P12", u"考卷入库存质量 q_grade 必填且为 Q1–Q4：%s" % qg)
            if payload.get("data_nature") not in (u"真", u"小测验", u"预测"):
                return _result(False, "P12", u"data_nature 考试性质必填（真/小测验/预测）")
            if qg == "Q1":
                if payload.get("data_nature") != u"真":
                    return _result(False, "P12", u"Q1 只认正式校考真题：data_nature 必须为「真」（R2 第7条）")
                if payload.get("exam_type") not in FORMAL_EXAM_TYPES:
                    return _result(False, "P12", u"Q1 考试类型须为正式校考（月考/期中/期末/校考类），当前=%s" % payload.get("exam_type"))
            six = payload.get("six_dims") or {}
            if qg == "Q4" and six:
                return _result(False, "P12", u"Q4 数据不完整考卷只记总分，不算六维（six_dims 须为空，R2 第7条）")
            ul = payload.get("unattributed_loss")
            if ul is not None and (isinstance(ul, bool) or not isinstance(ul, (int, float)) or ul < 0):
                return _result(False, "P12", u"unattributed_loss 须为非负数字")
            if six:
                six_enum = (model.get("enums") or {}).get("dimension") or []
                if not isinstance(six, dict):
                    return _result(False, "P12", u"six_dims 必须是 {维度: {score, full_score, ...}} 对象")
                bad_dims = set(six.keys()) - set(six_enum)
                if bad_dims:
                    return _result(False, "P12", u"six_dims 含非六维键：%s" % sorted(bad_dims))
                sum_full = 0.0
                for dim, sv in six.items():
                    if not isinstance(sv, dict):
                        return _result(False, "P12", u"six_dims[%s] 须为对象" % dim)
                    sc, df = sv.get("score"), sv.get("full_score")
                    for lbl, vv in (("score", sc), ("full_score", df)):
                        if isinstance(vv, bool) or not isinstance(vv, (int, float)):
                            return _result(False, "P12", u"six_dims[%s].%s 必须显式给数字（不猜分值）" % (dim, lbl))
                    if df <= 0 or sc < 0 or sc > df:
                        return _result(False, "P12", u"six_dims[%s] 须满足 0 <= score <= full_score 且 full_score > 0" % dim)
                    sum_full += float(df)
                missing_dims = set(six_enum) - set(six.keys())
                if missing_dims:
                    return _result(False, "P12", u"计算六维须固定六行齐全（缺：%s）；不满足条件则不计算六维并将 six_dims 留空" % sorted(missing_dims))
                for dim, sv in six.items():
                    if not isinstance(sv.get("reason"), str) or not sv["reason"].strip():
                        return _result(False, "P12", u"six_dims[%s].reason（失分原因）必填非空（R2 exam_six_dim required_five）" % dim)
                    if not isinstance(sv.get("action"), str) or not sv["action"].strip():
                        return _result(False, "P12", u"six_dims[%s].action（训练动作）必填非空（R2 exam_six_dim required_five）" % dim)
                    if not C.is_iso_date(sv.get("recheck_date")):
                        return _result(False, "P12", u"six_dims[%s].recheck_date（复测日期）须为 YYYY-MM-DD（R2 required_five）" % dim)
                if payload.get("data_nature") != u"真":
                    return _result(False, "P12", u"按 R2 第9条仅正式完整试卷/月检真题计算六维（data_nature 须为「真」，小测验/预测不算六维）")
                full_paper = payload.get("exam_type") in FORMAL_EXAM_TYPES or payload.get("paper_form") in (u"完整试卷", u"整卷")
                if not full_paper:
                    return _result(False, "P12", u"按 R2 第9条只在完整试卷与月检计算六维（exam_type 非月考/校考类且 paper_form 非完整试卷）")
                if sum_full < float(fs) * 0.30 - 1e-6:
                    return _result(False, "P12", u"按 R2 第9条六维分值合计须不少于总分 30%（当前合计 %.1f / 总分 %.1f）" % (sum_full, float(fs)))
                if sum_full + float(ul or 0) > float(fs) + 0.01:
                    return _result(False, "P12", u"六维分值合计（%.1f）+ 未归因分值池（%.1f）不能超过试卷总分（%.1f）" % (
                        sum_full, float(ul or 0), float(fs)))
    return _result(True, "OK", "")


def _valid_clue_no(v):
    import re
    return isinstance(v, str) and bool(re.match(r"^#L[0-9]{4}-[0-9]+$", v.strip()))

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


def run_selftest():
    """policy 权限门内嵌自测（纯函数，不接触任何台账文件）。"""
    import model as _m
    m = _m.load_model()
    cases = []
    p1 = check_operation("AG-QA", "error_item", "create", {
        "record_id": "HL-1223-01", "subject": "MAT", "source": u"答疑",
        "origin": u"P1", "deep_trace_tags": u"补填=待窗3", "entered_at": "2026-12-23",
        "q_grade": "Q4", "exam_nature": u"预测"}, {}, m, mode="real")
    cases.append((u"窗2合规新增错题允许", p1["allowed"]))
    p2 = check_operation("AG-QA", "error_item", "update", {"mastery_status": u"短期通过"},
                         {"record_id": "HL-1222-01", "mastery_status": ""}, m, mode="real")
    cases.append((u"窗2判掌握被P10拒绝", (not p2["allowed"]) and p2["policy_ref"] == "P10"))
    p3 = check_operation("AG-WEEKLY", "error_item", "update", {"mastery_status": u"24小时独立通过"},
                         {"record_id": "ZY-1212-01", "mastery_status": u"7天变式通过"}, m, mode="real")
    cases.append((u"窗4巩固池回退允许", p3["allowed"]))
    p4 = check_operation("AG-WEEKLY", "error_item", "update", {"mastery_status": u"24小时独立通过"},
                         {"record_id": "RJ-1212-01", "mastery_status": u"短期通过"}, m, mode="real")
    cases.append((u"窗4日常晋级被拒", (not p4["allowed"]) and p4["policy_ref"] == "P12"))
    p5 = check_operation("AG-EXAM", "exam_paper", "create", {
        "paper_id": u"KJ-2026秋-数学-月考-001", "subject_code": "MAT", "exam_name": u"月考",
        "exam_date": "2026-12-20", "exam_type": u"月考", "full_score": 100, "my_score": 80,
        "q_grade": "Q4", "data_nature": u"预测", "six_dims": {}}, {}, m, mode="real")
    cases.append((u"窗5非正式Q4只记总分允许", p5["allowed"]))
    p6 = check_operation("AG-RULE", "error_item", "create", {
        "record_id": "RJ-1223-01", "subject": "MAT", "source": u"日检",
        "origin": u"P6", "entered_at": "2026-12-23"}, {}, m, mode="real")
    cases.append((u"窗6不开教学台账real写入", not p6["allowed"]))
    p7 = check_operation("AG-DAILY", "error_item", "update", {
        "error_cause": u"概念混淆", "error_summary": u"移项未变号", "mastery_status": u"短期通过"},
        {"record_id": "HL-1223-01", "mastery_status": "", "error_cause": ""}, m, mode="real")
    cases.append((u"窗3接收交接单补填错因摘要与首填掌握允许", p7["allowed"]))
    p8 = check_operation("AG-DAILY", "error_item", "update", {
        "error_cause": u"概念混淆", "mastery_status": u"稳定"},
        {"record_id": "HL-1223-01", "mastery_status": ""}, m, mode="real")
    cases.append((u"窗3空掌握首次补填直接跳稳定被拒", (not p8["allowed"]) and p8["policy_ref"] == "P12"))
    print(u"=== 权限门 policy 自测（%s） ===" % VERSION)
    bad = 0
    for i, (name, ok) in enumerate(cases, 1):
        print(u"案例%d %s：%s" % (i, name, u"过" if ok else u"不合格"))
        if not ok:
            bad += 1
    print(u"-" * 40)
    print(u"结论：%s" % (u"全部通过（%d/%d）" % (len(cases), len(cases)) if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 1


def main():
    import sys
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 权限门 policy %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    print(u"用法：policy.py [--rules | --selftest]")
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main())
