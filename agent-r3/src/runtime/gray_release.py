# -*- coding: utf-8 -*-
"""R3 灰度发布状态门禁（VERSION R1 · 方案甲落地工具）

用途：在孩子的真实学习设备上按已拍板的「方案甲（2甲）」逐窗灰度切换 R2 / R3：
  1. r2_only   ：该窗口写入职责归 R2 独占；R3 只允许 shadow 只读观察。
  2. r3_shadow ：R2 仍独占写；R3 跑影子会话并当场做只读工具对拍，累积「合格影子日」。
  3. r3_real   ：该窗口写入职责归 R3（须满影子天数门槛 + 显式确认 R2 对应写入/旧定时已停用）。
  回滚（r3_real -> r2_only / r3_shadow）无条件立即放行（安全优先）。

边界铁律：
- 只读写 <台账>/_r3/ 下的灰度账本与流水（gray_release.json / gray_shadow_days.json / gray_events.jsonl）；
- 绝不直接写任何 R2 文件、不调用 R2 写盘脚本、不创建/修改/启停操作系统定时任务（只输出人工核对清单）；
- 启用灰度锁（enforce=true）后，orchestrator.run_session(mode="real") 在创建任何任务/会话前先查本锁：
  角色非 r3_real 一律拦截（code=3，零任务副作用）；shadow 永远放行；
- 权限定性：灰度锁是 R3 进程内的运行时强制（协作约定，非技术隔离）。

用法：
  python3 agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --init [--shadow-days 14] [--json]
  python3 agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --status [--json]
  python3 agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --run-shadow-day --role AG-QA [--today YYYY-MM-DD] [--json]
  python3 agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --set-mode --role AG-QA --to r3_real \
      --confirm-r2-disabled --r2-disabled-note "已停用R2窗2错题直写提示词与XX定时" [--today YYYY-MM-DD] [--json]
  python3 agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --set-mode --role AG-QA --to r2_only --r2-disabled-note "回滚R2" [--json]
  python3 agent-r3/src/runtime/gray_release.py --rules | --selftest

退出码：0 成功/对拍合格｜1 门禁拒绝/当日对拍不合格｜2 参数错误｜3 运行模式相关拒绝
"""
import os
import sys
import json
import shutil
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
TOOLS = os.path.join(SRC, "tools")
for _p in (SRC, STATE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import audit  # noqa: E402
import shadow as SH  # noqa: E402

VERSION = "R1"

MODE_R2 = "r2_only"
MODE_SH = "r3_shadow"
MODE_REAL = "r3_real"
ALL_MODES = (MODE_R2, MODE_SH, MODE_REAL)

ROLES = ("AG-INDEX", "AG-QA", "AG-DAILY", "AG-WEEKLY", "AG-EXAM", "AG-RULE")
WINDOW_OF = {"AG-INDEX": 1, "AG-QA": 2, "AG-DAILY": 3, "AG-WEEKLY": 4, "AG-EXAM": 5, "AG-RULE": 6}
WINDOW_NAME = {
    "AG-INDEX": u"窗口1 档案索引",
    "AG-QA": u"窗口2 课堂答疑",
    "AG-DAILY": u"窗口3 晚间日检",
    "AG-WEEKLY": u"窗口4 周·月检",
    "AG-EXAM": u"窗口5 校考分析",
    "AG-RULE": u"窗口6 系统规则",
}

# 方案甲默认参数（「1–2 周」：推荐 14 天，底线 7 天；最近一次合格影子日距今不超过 2 天防陈旧对拍）
DEFAULT_SHADOW_DAYS = 14
MIN_SHADOW_DAYS_FLOOR = 7
MAX_SHADOW_DAYS_CAP = 30
DEFAULT_MAX_STALENESS_DAYS = 2

# 方案甲初始模式：窗 2 / 窗 4 / 窗 5 进 r3_shadow 开始并行对拍；其余保持 r2_only（只读 shadow 仍随时可跑）
INIT_MODES = {
    "AG-INDEX": MODE_R2,
    "AG-QA": MODE_SH,
    "AG-DAILY": MODE_R2,
    "AG-WEEKLY": MODE_SH,
    "AG-EXAM": MODE_SH,
    "AG-RULE": MODE_R2,
}

R2_DISABLE_CHECKLISTS = {
    "AG-QA": [
        u"停用 R2 窗口2（课堂答疑）提示词/流程中「直接写 17 列错题 CSV、直接写错题起号」的写入步骤（或暂停使用该 R2 写入提示词）",
        u"停用一切会触发 R2 窗口2 自动建错题/写错题库的旧定时或自动任务（如存在）",
        u"无需停用 R2 窗口3：R3 窗2 写出的 B 类交接单与 R2 标准格式一致，窗3 若仍为 r2_only 由 R2 窗3 正常认领补填",
    ],
    "AG-WEEKLY": [
        u"停用 R2 窗口4（周·月检）提示词中「写 _复测排期表.md 排期行、写 S1 阶段/周检结论字段」的写入步骤",
        u"停用 R2 窗口4 排期/周盘点的旧定时或自动任务（切换后改由 R3 会话或手动触发）",
        u"无需停用 R2 窗口3 写执行行：R2 规则 40⑩ 本就规定窗4 写排期行、窗3 写执行行，两者分行追加不冲突",
    ],
    "AG-EXAM": [
        u"停用 R2 窗口5（校考分析）提示词中「写 S4 考卷题库.csv、校考六维 CSV、六维长期统计、家长报告、S1 校考字段」的写入步骤",
        u"核对没有给窗口5 配置任何固定定时任务（R2 与方案甲均规定窗口5 不设固定定时、只在校考时按需触发）",
        u"无需提前停用 R2 窗口3：窗5 新增校考错题的 C 类交接单仍可由当前窗3 负责方正常认领排日常复测",
    ],
    "AG-DAILY": [
        u"停用 R2 窗口3（晚间日检）提示词中「回写复测掌握状态/复测日期、补填四字段、认领与结案本窗转交单、固化每日计划」的全部写入步骤",
        u"逐条核对并停用五条旧定时任务中所有会触发 R2 窗口3 台账写入的任务（绝不可 R2 定时与 R3 real 同跑）",
        u"最高风险提醒：窗3 独占补填 error_cause/error_summary/mastery_status/recheck_date 四字段（R2 第29①条），切窗前务必双人核对 R2 已停写",
    ],
    "AG-INDEX": [
        u"停用 R2 窗口1（档案索引）提示词中「直接认领/结案窗口1 转交单、直写档案字段」的写入步骤",
        u"停用触发 R2 窗口1 台账写入的旧定时/自动任务（如存在）",
    ],
    "AG-RULE": [
        u"AG-RULE（窗口6 系统规则）按 R2 边界永不开放 R3 real，无 real 切换确认清单",
    ],
}

R2_RESTORE_HINTS = {
    "AG-QA": u"回滚后由 R2 窗口2 重新独占错题建档；如需继续原 R2 自动节奏，人工恢复此前停用的 R2 窗2 提示词写入段/旧定时",
    "AG-WEEKLY": u"回滚后由 R2 窗口4 重新独占排期与周检结论；按需人工恢复 R2 窗4 提示词写入段/旧定时",
    "AG-EXAM": u"回滚后由 R2 窗口5 重新独占校考分析写入；仍保持无固定定时、按需手动触发",
    "AG-DAILY": u"回滚后由 R2 窗口3 独占复测回写/四字段补填/交接单/每日计划；按需人工恢复 R2 窗3 提示词与旧定时",
    "AG-INDEX": u"回滚后由 R2 窗口1 独占窗口1 转交单与档案写入；按需恢复旧提示词/触发",
    "AG-RULE": u"窗口6 本就保持 R2 规则维护方式",
}

RULES = [
    ("G01", "灰度账本只写 <台账>/_r3/（gray_release.json、gray_shadow_days.json、gray_events.jsonl）；绝不写 R2 文件、不调 R2 写盘脚本、不增删改系统定时任务（只产人工核对清单）"),
    ("G02", "角色三态：r2_only（R2 独占写，R3 可 shadow）、r3_shadow（R2 仍独占写，R3 影子对拍）、r3_real（R3 接管写，须 R2 对应写入已人工停用）；未初始化或 enforce=false 时不启用灰度锁"),
    ("G03", "方案甲初始模板：AG-QA/AG-WEEKLY/AG-EXAM 初始 r3_shadow，AG-INDEX/AG-DAILY/AG-RULE 初始 r2_only；AG-RULE 永不开放 r3_real"),
    ("G04", "窗口5（AG-EXAM）永不设固定定时（fixed_schedule=True 一律拒 G04）；R3 其它窗口的定时也只生成说明，绝不替用户建系统定时"),
    ("G05", "切换流向：允许 r2_only↔r3_shadow、r3_shadow→r3_real、r3_real→r3_shadow；禁止 r2_only 直接跳 r3_real（跳过观察期）；r3_real→r2_only 回滚无条件立即放行"),
    ("G06", "进入 r3_real 影子天数门槛：该角色累计 ≥ min_shadow_days 个不同日期合格影子日（默认 14，可调但不得低于底线 7），且最近 1 个合格日距 today ≤ max_staleness_days（默认 2 天）"),
    ("G07", "合格影子日只能由 run_shadow_day 当场认证：跑完当日真实 shadow 会话且会话状态=已完成、r2_untouched=True，并在 R2 未变化的同一时点当场调 shadow.compare_shadow_tools 工具对拍 ok=True；不支持手工填数"),
    ("G08", "进入 r3_real 还须：审计链 audit.verify_chain ok=True；显式 confirm_r2_disabled=True 且 r2_disabled_note 非空（≥4字）；切换返回并留档 R2 停用核对清单"),
    ("G09", "启用灰度锁（enforce=true）后，orchestrator.run_session(mode='real') 在创建幂等任务/学习会话前强制查本锁：角色非 r3_real 返回 ok=False/code=3/gray_blocked=True 且零任务与 R2 写入；shadow 永远放行"),
    ("G10", "职责归属表 duty_board 按实时模式明确各项职责当前归 R2 还是 R3（特别列出四字段补填独占方、排期行与执行行分工、B/C 交接单认领方），消除切换过渡期歧义"),
    ("G11", "所有初始化、模式切换、影子日登记均在 store.FileLock 下原子更新 JSON 并向 _r3/gray_events.jsonl 追加审计流水（时间/动作/角色/前后态/操作人/说明），回滚同样留痕"),
    ("G12", "权限定性：灰度锁为 R3 进程内运行时强制（协作约定，非技术隔离）；外部绕过 orchestrator 直接跑 R2 脚本或手工改文件不在本锁拦截范围内"),
]


# ---------------- 基础读写与状态查询 ----------------

def _today_str(today=None):
    if today and C.is_iso_date(today):
        return today
    return C.today_date().strftime("%Y-%m-%d")


def _parse_d(s):
    return datetime.date(int(s[0:4]), int(s[5:7]), int(s[8:10]))


def state_path(ledger):
    return os.path.join(store.r3_root(ledger), "gray_release.json")


def days_path(ledger):
    return os.path.join(store.r3_root(ledger), "gray_shadow_days.json")


def events_path(ledger):
    return os.path.join(store.r3_root(ledger), "gray_events.jsonl")


def load_state(ledger):
    p = state_path(ledger)
    if not os.path.isfile(p):
        return None
    obj = C.read_json(p, None)
    return obj if isinstance(obj, dict) and obj.get("roles") else None


def is_enabled(ledger):
    st = load_state(ledger)
    return bool(st and st.get("enforce") is True)


def load_days(ledger):
    obj = C.read_json(days_path(ledger), None)
    return obj if isinstance(obj, dict) else {}


def _append_event(ledger, action, actor, detail):
    rec = {"ts": C.now_str(), "action": action, "actor": actor or u"家长"}
    if isinstance(detail, dict):
        rec.update(detail)
    store.append_jsonl(events_path(ledger), rec)
    return rec


def r2_disable_checklist(role):
    return list(R2_DISABLE_CHECKLISTS.get(role) or [])


def check_fixed_schedule(role, enabled=False):
    """窗口5 永不设固定定时（G04）。本函数只判规则，不触碰任何定时系统。"""
    if enabled and role == "AG-EXAM":
        return {"allowed": False, "rule_ref": "G04",
                "reason": u"G04：窗口5（AG-EXAM）按 R2 与方案甲永不设固定定时任务"}
    return {"allowed": True, "rule_ref": None, "reason": u"可（本工具仍只给建议不建系统定时）"}


def can_run_real(ledger, role):
    """供 orchestrator.run_session 在 real 模式下调用（纯读、无副作用）。"""
    st = load_state(ledger)
    if not st or st.get("enforce") is not True:
        return True, {"gray_lock": False, "role": role, "mode": None}
    rinfo = (st.get("roles") or {}).get(role) or {}
    m = rinfo.get("mode")
    ok = (m == MODE_REAL and role != "AG-RULE")
    return ok, {
        "gray_lock": True,
        "role": role,
        "mode": m,
        "window": WINDOW_OF.get(role),
        "reason": (u"灰度锁放行：%s 当前为 r3_real" % role) if ok else (
            u"灰度锁拦截（G09）：%s（%s）当前灰度模式为 %s（非 r3_real），拒绝 real 写入；"
            u"请先跑够影子对拍并通过 gray_release.py --set-mode 切换，或改用 --mode shadow" % (
                role, WINDOW_NAME.get(role, u""), m)),
    }


# ---------------- 职责归属表（G10） ----------------

def duty_board(ledger):
    st = load_state(ledger)
    roles_cfg = (st.get("roles") if st else {}) or {}

    def m_of(role):
        if st and isinstance(roles_cfg.get(role), dict):
            return roles_cfg[role].get("mode") or INIT_MODES.get(role, MODE_R2)
        return INIT_MODES.get(role, MODE_R2)

    def side(role, r2_label):
        m = m_of(role)
        if m == MODE_REAL and role != "AG-RULE":
            return u"R3（%s real）" % role
        if m == MODE_SH:
            return u"R2（%s；R3 %s 影子观察中）" % (r2_label, role)
        return u"R2（%s）" % r2_label

    rows = [
        {"duty": u"答疑新错题建档（HL 等）与 B 类线索交接",
         "owner_rule": u"窗口2 主责",
         "current_writer": side("AG-QA", u"窗口2 提示词"),
         "mode": m_of("AG-QA")},
        {"duty": u"周检/周盘点新增错题建档、S1 阶段结论与 _复测排期表.md「排期行」",
         "owner_rule": u"窗口4 主责（排期只追加不改旧行）",
         "current_writer": side("AG-WEEKLY", u"窗口4 提示词"),
         "mode": m_of("AG-WEEKLY")},
        {"duty": u"校考考卷/六维/S1 校考字段与校考错题建档",
         "owner_rule": u"窗口5 主责（按需手动触发，永不设固定定时）",
         "current_writer": side("AG-EXAM", u"窗口5 提示词"),
         "mode": m_of("AG-EXAM")},
        {"duty": u"错题四字段补填（error_cause/error_summary/mastery_status/recheck_date）",
         "owner_rule": u"R2 29① 窗口3 独占（四字段补填永远只有一个写入方）",
         "current_writer": side("AG-DAILY", u"窗口3 提示词"),
         "mode": m_of("AG-DAILY")},
        {"duty": u"发往窗口3 的 B/C 类交接单认领、结案与日常复测排期",
         "owner_rule": u"窗口3 接收（R2 第37条）",
         "current_writer": side("AG-DAILY", u"窗口3 提示词"),
         "mode": m_of("AG-DAILY")},
        {"duty": u"复测执行后 _复测排期表.md「执行行」追加与复测结果回写",
         "owner_rule": u"窗口3 执行后追加（与窗口4 排期行分行追加）",
         "current_writer": side("AG-DAILY", u"窗口3 提示词"),
         "mode": m_of("AG-DAILY")},
        {"duty": u"每日计划（daily_plan）固化",
         "owner_rule": u"窗口3 固化",
         "current_writer": side("AG-DAILY", u"窗口3 提示词"),
         "mode": m_of("AG-DAILY")},
        {"duty": u"发往窗口1 的交接单认领/结案",
         "owner_rule": u"窗口1 接收",
         "current_writer": side("AG-INDEX", u"窗口1 提示词"),
         "mode": m_of("AG-INDEX")},
        {"duty": u"系统规则/教材册次与技能契约配置变更",
         "owner_rule": u"窗口6/家长人工确认（AG-RULE 永不 real）",
         "current_writer": u"R2 / 家长（固定，不切 R3 real）",
         "mode": MODE_R2},
    ]
    summary = []
    qa_r3 = (m_of("AG-QA") == MODE_REAL)
    wk_r3 = (m_of("AG-WEEKLY") == MODE_REAL)
    ex_r3 = (m_of("AG-EXAM") == MODE_REAL)
    dy_r3 = (m_of("AG-DAILY") == MODE_REAL)
    dy_label = u"R3 窗口3（AG-DAILY）" if dy_r3 else u"R2 窗口3"
    summary.append(u"错题四字段补填独占方：%s（任何时候另一方都不得补填）" % dy_label)
    if qa_r3 and not dy_r3:
        summary.append(u"过渡分工：R3 窗2 建的 HL 错题自动出的 B 类交接单，由 R2 窗3 按原规则认领补填（格式兼容）")
    if wk_r3 and not dy_r3:
        summary.append(u"过渡分工：R3 窗4 只追加排期行；R2 窗3 继续按原节奏追加执行行并回写复测结果（互不冲突）")
    if ex_r3 and not dy_r3:
        summary.append(u"过渡分工：R3 窗5 校考产生的 C 类交接单，由 R2 窗3 认领做日常复测排期")
    return {"enforce": bool(st and st.get("enforce")), "rows": rows, "summary": summary,
            "note": u"同一写入职责同一时刻只归一边；灰度状态仅约束 R3 orchestrator（协作约定，非技术隔离）"}


# ---------------- 影子进度统计与切换门禁评估 ----------------

def _role_qualified_dates(ledger, role, days_obj=None):
    days_obj = days_obj if days_obj is not None else load_days(ledger)
    rmap = days_obj.get(role) or {}
    out = sorted([ds for ds, info in rmap.items()
                  if C.is_iso_date(ds) and isinstance(info, dict) and info.get("ok")])
    return out


def shadow_progress(ledger, role=None, today=None):
    st = load_state(ledger) or {}
    min_days = int(st.get("min_shadow_days") or DEFAULT_SHADOW_DAYS)
    max_stale = int(st.get("max_staleness_days") or DEFAULT_MAX_STALENESS_DAYS)
    tds = _today_str(today)
    roles = [role] if role else list(ROLES)
    out = {}
    days_obj = load_days(ledger)
    for r in roles:
        qdates = _role_qualified_dates(ledger, r, days_obj)
        latest = qdates[-1] if qdates else None
        gap = (_parse_d(tds) - _parse_d(latest)).days if latest else None
        fresh = (gap is not None and 0 <= gap <= max_stale)
        enough = (len(qdates) >= min_days)
        out[r] = {
            "mode": ((st.get("roles") or {}).get(r) or {}).get("mode") or INIT_MODES.get(r, MODE_R2),
            "qualified_days": len(qdates),
            "min_shadow_days": min_days,
            "dates": qdates,
            "latest_date": latest,
            "days_since_latest": gap,
            "max_staleness_days": max_stale,
            "fresh_ok": fresh,
            "enough_days": enough,
            "days_gate_ok": bool(enough and fresh),
        }
    return out


def evaluate_transition(ledger, role, target_mode, today=None,
                        confirm_r2_disabled=False, r2_disabled_note="", state=None):
    st = state if state is not None else load_state(ledger)
    checks = []
    checklist = r2_disable_checklist(role)

    def deny(rule, msg, **extra):
        d = {"allowed": False, "rule": rule, "reason": msg, "checks": checks, "checklist": checklist}
        d.update(extra)
        return d

    if role not in ROLES:
        return deny("G02", u"未登记角色：%s" % role)
    if target_mode not in ALL_MODES:
        return deny("G02", u"目标模式必须是 %s 之一，收到：%s" % (u"/".join(ALL_MODES), target_mode))
    if role == "AG-RULE" and target_mode == MODE_REAL:
        checks.append("AG-RULE 禁止 real")
        return deny("G03", u"G03：AG-RULE（窗口6 系统规则）永不开放 r3_real")

    cur = ((st or {}).get("roles") or {}).get(role, {}).get("mode")
    if not cur:
        cur = INIT_MODES.get(role, MODE_R2)

    # 回滚安全优先：r3_real -> r2_only 无条件立即放行
    if cur == MODE_REAL and target_mode == MODE_R2:
        return {"allowed": True, "rule": "G05", "from_mode": cur, "to_mode": target_mode,
                "rollback": True, "changed": True,
                "message": u"一键回滚至 R2：立即放行（安全优先）；%s" % R2_RESTORE_HINTS.get(role, u""),
                "restore_hint": R2_RESTORE_HINTS.get(role, u""), "checks": checks, "checklist": checklist}

    if cur == target_mode:
        return {"allowed": True, "rule": None, "from_mode": cur, "to_mode": target_mode,
                "rollback": False, "changed": False, "message": u"模式已是 %s，幂等无变更" % target_mode,
                "checks": checks, "checklist": checklist}

    allowed_edges = {
        (MODE_R2, MODE_SH),
        (MODE_SH, MODE_R2),
        (MODE_SH, MODE_REAL),
        (MODE_REAL, MODE_SH),
    }
    if (cur, target_mode) not in allowed_edges:
        if cur == MODE_R2 and target_mode == MODE_REAL:
            return deny("G05", u"G05：禁止从 r2_only 直接跳到 r3_real（须先进入 r3_shadow 完成影子观察期）")
        return deny("G05", u"G05：不允许的切换流向 %s -> %s" % (cur, target_mode))

    if target_mode != MODE_REAL:
        return {"allowed": True, "rule": "G05", "from_mode": cur, "to_mode": target_mode,
                "rollback": (target_mode == MODE_R2), "changed": True,
                "message": u"允许切换 %s -> %s（只读/影子边界内调整）" % (cur, target_mode),
                "restore_hint": R2_RESTORE_HINTS.get(role, u"") if target_mode == MODE_R2 else "",
                "checks": checks, "checklist": checklist}

    # 以下进入 r3_real 的严格门禁
    tds = _today_str(today)
    prog = shadow_progress(ledger, role, today=tds)[role]
    checks.append("影子合格天数 %d/%d，最近合格日=%s（间隔 %s 天）" % (
        prog["qualified_days"], prog["min_shadow_days"], prog["latest_date"], prog["days_since_latest"]))
    if not prog["enough_days"]:
        return deny("G06", u"G06：影子合格天数不足——%s 已有 %d 个不同日期合格影子日，需 ≥ %d 天（方案甲默认 14 天、底线 7 天）" % (
            role, prog["qualified_days"], prog["min_shadow_days"]), progress=prog)
    if not prog["fresh_ok"]:
        return deny("G06", u"G06：最近一次合格影子日（%s）距 %s 已超过 %d 天，对拍证据陈旧；请先重跑当日影子对拍" % (
            prog["latest_date"], tds, prog["max_staleness_days"]), progress=prog)

    chain = audit.verify_chain(ledger)
    checks.append("审计链 verify_chain ok=%s（checked=%s）" % (chain.get("ok"), chain.get("checked")))
    if not chain.get("ok"):
        return deny("G08", u"G08：审计哈希链异常，拒绝切 r3_real：%s" % (chain.get("errors") or [])[:3])

    note = (r2_disabled_note or u"").strip()
    if not confirm_r2_disabled or len(note) < 4:
        return deny("G08", u"G08：切 %s 到 r3_real 必须显式确认已停用 R2 对应写入与旧定时（--confirm-r2-disabled）并填写具体停用说明（--r2-disabled-note，至少4个字）。请逐项核对清单：" % role)
    checks.append("已确认停用 R2 写入：%s" % note)
    return {"allowed": True, "rule": "G06+G08", "from_mode": cur, "to_mode": target_mode,
            "rollback": False, "changed": True,
            "message": u"影子门禁与 R2 停用确认均已通过，允许切换 %s -> r3_real" % role,
            "restore_hint": "", "progress": prog, "r2_disabled_note": note,
            "checks": checks, "checklist": checklist}


# ---------------- 对外动作 ----------------

def init_gray(ledger, min_shadow_days=DEFAULT_SHADOW_DAYS, enforce=True, actor=u"家长", note=u"初始化方案甲灰度账本"):
    ledger = os.path.abspath(ledger)
    if not os.path.isdir(ledger):
        return {"ok": False, "code": 2, "message": u"台账目录不存在：%s" % ledger, "data": {}}
    try:
        msd = int(min_shadow_days)
    except Exception:
        return {"ok": False, "code": 2, "rule_ref": "G06", "message": u"shadow-days 必须是整数", "data": {}}
    if msd < MIN_SHADOW_DAYS_FLOOR or msd > MAX_SHADOW_DAYS_CAP:
        return {"ok": False, "code": 1, "rule_ref": "G06",
                "message": u"G06：min_shadow_days 须在 %d–%d 天之间（方案甲 1–2 周，推荐 14、底线 7）" % (MIN_SHADOW_DAYS_FLOOR, MAX_SHADOW_DAYS_CAP),
                "data": {}}
    fs = check_fixed_schedule("AG-EXAM", True)
    assert not fs["allowed"]  # 不变式自检：窗5固定定时永远被拒

    store.ensure_runtime(ledger)
    sp = state_path(ledger)
    with store.FileLock(sp):
        existing = load_state(ledger)
        if existing:
            return {"ok": True, "code": 0, "message": u"灰度账本已存在，幂等返回原状态（未重置各窗模式）",
                    "data": {"already_initialized": True, "state": existing,
                             "duty_board": duty_board(ledger)}}
        now = C.now_str()
        roles = {}
        for r in ROLES:
            roles[r] = {"mode": INIT_MODES[r], "window": WINDOW_OF[r], "updated_at": now, "by": actor}
        st = {
            "schema": "r3-gray-release/v1",
            "scheme": u"方案甲（2甲）",
            "version": 1,
            "enforce": bool(enforce),
            "min_shadow_days": msd,
            "max_staleness_days": DEFAULT_MAX_STALENESS_DAYS,
            "fixed_schedule_for_exam": False,
            "created_at": now,
            "updated_at": now,
            "roles": roles,
        }
        store.atomic_write_json(sp, st)
        _append_event(ledger, "init_gray", actor, {
            "scheme": u"方案甲", "min_shadow_days": msd, "enforce": bool(enforce), "note": note})

    return {"ok": True, "code": 0,
            "message": u"已初始化方案甲灰度账本（min_shadow_days=%d，enforce=%s）：窗2/4/5 进 r3_shadow，其余 r2_only；启用锁后未切 real 的窗会被拦截 real" % (
                msd, bool(enforce)),
            "data": {"already_initialized": False, "state": load_state(ledger),
                     "duty_board": duty_board(ledger)}}


def set_role_mode(ledger, role, target_mode, today=None, confirm_r2_disabled=False,
                  r2_disabled_note="", actor=u"家长", fixed_schedule=False):
    ledger = os.path.abspath(ledger)
    sp = state_path(ledger)
    if not os.path.isfile(sp):
        return {"ok": False, "code": 2, "rule_ref": "G02",
                "message": u"尚未初始化灰度账本，请先运行 gray_release.py --init", "data": {}}
    fs = check_fixed_schedule(role, fixed_schedule)
    if not fs["allowed"]:
        return {"ok": False, "code": 1, "rule_ref": fs["rule_ref"], "message": fs["reason"], "data": {}}

    with store.FileLock(sp):
        st = load_state(ledger)
        if not st:
            return {"ok": False, "code": 2, "rule_ref": "G02", "message": u"灰度账本损坏或缺失", "data": {}}
        ev = evaluate_transition(ledger, role, target_mode, today=today,
                                 confirm_r2_disabled=confirm_r2_disabled,
                                 r2_disabled_note=r2_disabled_note, state=st)
        if not ev["allowed"]:
            _append_event(ledger, "deny_transition", actor, {
                "role": role, "from_mode": ev.get("from_mode"), "to_mode": target_mode,
                "rule_ref": ev.get("rule"), "reason": ev.get("reason")})
            return {"ok": False, "code": 1, "rule_ref": ev.get("rule"),
                    "message": ev.get("reason"), "data": ev}

        cur = ev.get("from_mode")
        if ev.get("changed"):
            now = C.now_str()
            st["roles"][role] = {
                "mode": target_mode,
                "window": WINDOW_OF[role],
                "updated_at": now,
                "by": actor,
                "r2_disabled_note": (r2_disabled_note or u"").strip(),
            }
            st["updated_at"] = now
            store.atomic_write_json(sp, st)
            _append_event(ledger, "set_role_mode", actor, {
                "role": role, "window": WINDOW_OF[role], "from_mode": cur, "to_mode": target_mode,
                "rollback": bool(ev.get("rollback")), "rule_ref": ev.get("rule"),
                "r2_disabled_note": (r2_disabled_note or u"").strip(),
                "note": ev.get("message")})

    return {"ok": True, "code": 0, "message": ev.get("message"),
            "data": {"role": role, "from_mode": cur, "to_mode": target_mode,
                     "changed": bool(ev.get("changed")), "rollback": bool(ev.get("rollback")),
                     "restore_hint": ev.get("restore_hint") or (R2_RESTORE_HINTS[role] if target_mode == MODE_R2 else u""),
                     "checklist": r2_disable_checklist(role), "checks": ev.get("checks"),
                     "duty_board": duty_board(ledger)}}


def run_shadow_day(ledger, role, today=None, actor=u"家长"):
    """跑当日真实 shadow 会话 + 当场工具对拍，合格则登记为 1 个「合格影子日」（同日多次累计次数不重复计天数）。"""
    ledger = os.path.abspath(ledger)
    if role not in ROLES:
        return {"ok": False, "code": 2, "rule_ref": "G02", "message": u"未登记角色：%s" % role, "data": {}}
    tds = _today_str(today)
    if today and not C.is_iso_date(today):
        return {"ok": False, "code": 2, "message": u"--today 必须是 YYYY-MM-DD", "data": {}}

    # 延迟导入避免循环依赖（orchestrator 顶层 import gray_release）
    import orchestrator as O

    r2_before = store.r2_source_fingerprints(ledger)
    r = O.run_session(ledger, role, today=tds, mode="shadow", trigger=u"灰度影子对拍")
    r2_after = store.r2_source_fingerprints(ledger)
    data = r.get("data") or {}
    art_rel = data.get("artifact_dir") or ""
    adir = os.path.join(store.r3_root(ledger), *art_rel.split("/")) if art_rel else ""
    sess_obj = (data.get("session") or {})
    sid = sess_obj.get("session_id") or ""
    if not sess_obj and sid:
        sess_obj = C.read_json(os.path.join(store.paths(ledger)["sessions"], sid + ".json"), {}) or {}
    sess_status = sess_obj.get("status")
    if not sess_status and sid:
        sess_disk = C.read_json(os.path.join(store.paths(ledger)["sessions"], sid + ".json"), {}) or {}
        sess_status = sess_disk.get("status")
        sess_obj = sess_disk or sess_obj

    tc = {"ok": False, "compared": False, "reason": u"会话未生成产物目录"}
    has_snap = bool(adir and os.path.isfile(os.path.join(adir, "snapshot_summary.json")))
    has_prop = bool(adir and os.path.isfile(os.path.join(adir, "proposals_result.json")))
    if adir and os.path.isdir(adir):
        tc = SH.compare_shadow_tools(ledger, today=tds, group_dir=adir, role=role)

    r2_untouched_now = all(r2_before.get(k) == r2_after.get(k) for k in set(r2_before) | set(r2_after))
    qualified = bool(
        r.get("ok") and data.get("r2_untouched") and r2_untouched_now
        and sess_status == u"已完成" and has_snap and has_prop
        and tc.get("ok")
    )

    dp = days_path(ledger)
    store.ensure_runtime(ledger)
    with store.FileLock(dp):
        all_days = load_days(ledger)
        rmap = all_days.get(role) or {}
        prev = rmap.get(tds) or {}
        sids = list(prev.get("session_ids") or [])
        if sid and sid not in sids:
            sids.append(sid)
        qual_runs = int(prev.get("qualified_runs") or 0) + (1 if qualified else 0)
        rmap[tds] = {
            "ok": bool(qual_runs > 0),
            "date": tds,
            "last_checked_at": C.now_str(),
            "session_ids": sids,
            "attempts": int(prev.get("attempts") or 0) + 1,
            "qualified_runs": qual_runs,
            "last_result": {
                "qualified": qualified,
                "session_status": sess_status,
                "r2_untouched": bool(r2_untouched_now and data.get("r2_untouched")),
                "tools_compare_ok": bool(tc.get("ok")),
                "tools_compared": len(tc.get("tools") or {}),
                "tools_reason": tc.get("reason") or (u"" if tc.get("ok") else u"工具输出存在差异"),
            },
        }
        all_days[role] = rmap
        store.atomic_write_json(dp, all_days)
        _append_event(ledger, "shadow_day_check", actor, {
            "role": role, "date": tds, "qualified": qualified, "session_id": sid,
            "tools_compare_ok": bool(tc.get("ok")), "r2_untouched": bool(r2_untouched_now)})

    prog = shadow_progress(ledger, role, today=tds)[role]
    msg = (u"%s %s 影子对拍%s：会话=%s、R2未改=%s、工具对拍=%s；累计合格影子日 %d/%d" % (
        role, tds, u"合格" if qualified else u"未合格", sess_status or u"未知",
        u"是" if r2_untouched_now else u"否", u"一致" if tc.get("ok") else u"有差异",
        prog["qualified_days"], prog["min_shadow_days"]))
    return {"ok": qualified, "code": 0 if qualified else 1, "message": msg,
            "data": {"role": role, "date": tds, "qualified": qualified, "session_id": sid,
                     "artifact_dir": art_rel, "session_status": sess_status,
                     "r2_untouched": bool(r2_untouched_now and data.get("r2_untouched")),
                     "tools_compare": {"ok": tc.get("ok"), "compared": tc.get("compared"),
                                       "tools_count": len(tc.get("tools") or {}),
                                       "reason": tc.get("reason") or ""},
                     "progress": prog}}


def full_status(ledger, today=None):
    st = load_state(ledger)
    tds = _today_str(today)
    return {
        "enabled": bool(st and st.get("enforce")),
        "initialized": bool(st),
        "state": st,
        "shadow_progress": shadow_progress(ledger, today=tds),
        "duty_board": duty_board(ledger),
        "audit_chain_ok": bool(audit.verify_chain(ledger).get("ok")),
    }


# ---------------- 自测（skill-growth-standard 四件套：>=2 案例） ----------------

def run_selftest():
    import tempfile
    sys.path.insert(0, SRC)
    import fixtures
    bad = 0
    print(u"=== 灰度发布门禁 gray_release %s 自测（%d 条规则） ===" % (VERSION, len(RULES)))

    tmp = tempfile.mkdtemp(prefix="r3_gray_selftest_")
    try:
        # 案例1：初始化方案甲模板 + G01 不改 R2 + 幂等不重置 + G04/G03 红线
        led1 = os.path.join(tmp, "ledger1")
        fixtures.make_sample_ledger(led1, today="2026-12-23")
        fp0 = store.r2_source_fingerprints(led1)
        r1 = init_gray(led1, min_shadow_days=7)
        r1b = init_gray(led1, min_shadow_days=14)
        st1 = load_state(led1)
        modes1 = dict((k, v["mode"]) for k, v in st1["roles"].items())
        fp1 = store.r2_source_fingerprints(led1)
        qa_only_due = set_role_mode(led1, "AG-EXAM", MODE_REAL, fixed_schedule=True)
        arule_real = set_role_mode(led1, "AG-RULE", MODE_REAL)
        msd_bad = init_gray(led1, min_shadow_days=3)
        ok1 = (r1["ok"] and r1b["data"]["already_initialized"] and st1["min_shadow_days"] == 7
               and modes1["AG-QA"] == MODE_SH and modes1["AG-WEEKLY"] == MODE_SH
               and modes1["AG-EXAM"] == MODE_SH and modes1["AG-DAILY"] == MODE_R2
               and modes1["AG-RULE"] == MODE_R2 and st1["enforce"] is True
               and fp0 == fp1 and qa_only_due["rule_ref"] == "G04" and qa_only_due["ok"] is False
               and arule_real["ok"] is False and arule_real["rule_ref"] == "G03"
               and msd_bad["ok"] is False and msd_bad["rule_ref"] == "G06")
        print(u"案例1 方案甲初始模板/G01不改R2/幂等/窗5禁定时G04/AG-RULE禁real G03/天数下限：%s" % (u"过" if ok1 else u"不合格"))
        bad += 0 if ok1 else 1

        # 案例2：G09 灰度锁拦截 real（零任务副作用、R2 不变）与放行 shadow；未启用灰度锁不拦截
        led2 = os.path.join(tmp, "ledger2")
        fixtures.make_sample_ledger(led2, today="2026-12-23")
        import orchestrator as O
        # 未 init 灰度账本：旧行为兼容（不返回 gray_blocked）
        r_unmanaged = O.run_session(led2, "AG-QA", today="2026-12-23", mode="real",
                                    idem_key="real:unmanaged:1",
                                    actions=[{"op": "create", "entity": "error_item",
                                              "payload": {"subject": "MAT", "source": u"答疑", "origin": u"测试未启用灰度锁 1题"}}])
        unmanaged_compat = bool(r_unmanaged.get("ok") and not (r_unmanaged.get("data") or {}).get("gray_blocked"))

        led2b = os.path.join(tmp, "ledger2b")
        fixtures.make_sample_ledger(led2b, today="2026-12-23")
        init_gray(led2b, min_shadow_days=7, enforce=True)
        fp_b0 = store.r2_source_fingerprints(led2b)
        # 在 schedule.json 若不存在先记录内容
        sched_path = store.paths(led2b)["schedule"]
        sched_before = C.read_text(sched_path) if os.path.isfile(sched_path) else None
        r_block = O.run_session(led2b, "AG-QA", today="2026-12-23", mode="real",
                                idem_key="real:gray:block:1",
                                actions=[{"op": "create", "entity": "error_item",
                                          "payload": {"subject": "MAT", "source": u"答疑", "origin": u"应被灰度锁拦截 1题"}}])
        fp_b1 = store.r2_source_fingerprints(led2b)
        sched_after = C.read_text(sched_path) if os.path.isfile(sched_path) else None
        r_sh_ok = O.run_session(led2b, "AG-QA", today="2026-12-23", mode="shadow")
        ok2 = (unmanaged_compat and not r_block.get("ok") and r_block.get("code") == 3
               and (r_block.get("data") or {}).get("gray_blocked") is True
               and fp_b0 == fp_b1 and sched_before == sched_after and r_sh_ok.get("ok"))
        print(u"案例2 G09 灰度锁拦截 real（code=3/零副作用）与放行 shadow、未初始化兼容：%s" % (u"过" if ok2 else u"不合格"))
        bad += 0 if ok2 else 1

        # 案例3：G05 禁跳级 + G07 真实影子日累计 + G08 确认停用 + 切换后 real 放行 + 一键回滚
        led3 = os.path.join(tmp, "ledger3")
        fixtures.make_sample_ledger(led3, today="2026-12-23")
        init_gray(led3, min_shadow_days=7, enforce=True)
        # 直接从初始 r3_shadow 未满天数切 real -> G06
        ev_days_early = set_role_mode(led3, "AG-QA", MODE_REAL, today="2026-12-01",
                                      confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2写入")
        r2_only_to_real = evaluate_transition(led3, "AG-DAILY", MODE_REAL, today="2026-12-23")
        d0 = datetime.date(2026, 12, 1)
        run_days_ok = True
        for i in range(7):
            ds = (d0 + datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            # 先构造跳级测试（r3_real 用 AG-DAILY 测从 r2_only 跳级）
            rd = run_shadow_day(led3, "AG-QA", today=ds)
            run_days_ok = run_days_ok and rd.get("ok")
        # 同日重复跑不增加天数
        run_shadow_day(led3, "AG-QA", today="2026-12-07")
        cnt_after_dup = shadow_progress(led3, "AG-QA", today="2026-12-08")["AG-QA"]["qualified_days"]
        # 满 7 天但无确认 -> G08
        ev_no_confirm = set_role_mode(led3, "AG-QA", MODE_REAL, today="2026-12-08",
                                      confirm_r2_disabled=False, r2_disabled_note="")
        # 满 7 天带确认 -> 成功，AG-QA real 放行而 AG-WEEKLY 仍被锁
        ev_to_real = set_role_mode(led3, "AG-QA", MODE_REAL, today="2026-12-08",
                                   confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2错题直写提示词")
        r_qa_real = O.run_session(led3, "AG-QA", today="2026-12-08", mode="real",
                                  idem_key="real:gray:qa:1",
                                  actions=[{"op": "create", "entity": "error_item",
                                            "payload": {"subject": "MAT", "source": u"答疑", "origin": u"灰度切后真实建档 1题"}}])
        r_wk_block = O.run_session(led3, "AG-WEEKLY", today="2026-12-08", mode="real",
                                   idem_key="real:gray:wk:block",
                                   actions=[{"op": "update", "entity": "student_profile",
                                             "payload": {"stage_fields": {"conclusion": u"不应写入"}}}])
        # 一键回滚（不带 confirm、不查天数）-> 立即放行，再跑 real 立即被锁
        ev_rb = set_role_mode(led3, "AG-QA", MODE_R2, today="2026-12-08", r2_disabled_note=u"回滚R2")
        r_after_rb = O.run_session(led3, "AG-QA", today="2026-12-08", mode="real",
                                   idem_key="real:gray:qa:2",
                                   actions=[{"op": "create", "entity": "error_item",
                                             "payload": {"subject": "MAT", "source": u"答疑", "origin": u"回滚后不应写入 1题"}}])
        # 陈旧对拍测试：隔 5 天再切（> max_staleness_days=2）-> G06
        set_role_mode(led3, "AG-QA", MODE_SH, today="2026-12-08")
        ev_stale = set_role_mode(led3, "AG-QA", MODE_REAL, today="2026-12-15",
                                 confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2写入")
        evs_txt = C.read_text(events_path(led3))
        ok3 = (not ev_days_early["ok"] and ev_days_early["rule_ref"] == "G06"
               and not r2_only_to_real["allowed"] and r2_only_to_real["rule"] == "G05"
               and run_days_ok and cnt_after_dup == 7
               and not ev_no_confirm["ok"] and ev_no_confirm["rule_ref"] == "G08"
               and ev_to_real["ok"] and r_qa_real.get("ok") and r_qa_real["data"].get("r2_consistent")
               and not r_wk_block.get("ok") and (r_wk_block.get("data") or {}).get("gray_blocked")
               and ev_rb["ok"] and ev_rb["data"]["rollback"] and not r_after_rb.get("ok")
               and not ev_stale["ok"] and ev_stale["rule_ref"] == "G06"
               and "deny_transition" in evs_txt and "set_role_mode" in evs_txt)
        print(u"案例3 禁跳级G05/7日影子累计去重/确认门G08/切换后放行/一键回滚/陈旧证据拦截：%s" % (u"过" if ok3 else u"不合格"))
        bad += 0 if ok3 else 1

        # 案例4：G10 职责归属表随模式准确变化 + 审计链完整
        run_shadow_day(led3, "AG-QA", today="2026-12-08")
        set_role_mode(led3, "AG-QA", MODE_REAL, today="2026-12-08",
                      confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2错题写入段")
        db_qa_real_dy_r2 = duty_board(led3)
        ok4 = (any(u"R2 窗3" in s for s in db_qa_real_dy_r2["summary"])
               and audit.verify_chain(led3).get("ok")
               and db_qa_real_dy_r2["rows"][0]["mode"] == MODE_REAL)
        print(u"案例4 G10 职责归属表过渡分工提示准确与审计链完整：%s" % (u"过" if ok4 else u"不合格"))
        bad += 0 if ok4 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    total = 4
    print(u"--------------------------------------------")
    print(u"结论：%s（%d/%d）" % (u"全部通过" if bad == 0 else u"存在不合格", total - bad, total))
    print(u"--------------------------------------------")
    return 0 if bad == 0 else 1


def arg(name, default=None):
    if name not in sys.argv:
        return default
    i = sys.argv.index(name)
    if i + 1 >= len(sys.argv):
        return True
    return sys.argv[i + 1]


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 灰度发布状态门禁 gray_release %s · 规则（G01–G12） ===" % VERSION)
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
    if today and (today is True or not C.is_iso_date(today)):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    as_json = "--json" in sys.argv
    actor = arg("--actor", u"家长")
    if actor is True:
        actor = u"家长"
    title = u"R3 灰度发布门禁 %s（方案甲）" % VERSION

    if "--init" in sys.argv:
        sd = arg("--shadow-days", DEFAULT_SHADOW_DAYS)
        try:
            sd_i = int(sd)
        except Exception:
            print(u"--shadow-days 须为整数")
            return 2
        res = init_gray(ledger, min_shadow_days=sd_i, enforce=("--no-enforce" not in sys.argv),
                        actor=actor)
    elif "--run-shadow-day" in sys.argv:
        role = arg("--role", None)
        if not role or role is True:
            print(u"--run-shadow-day 需要 --role（如 AG-QA）")
            return 2
        res = run_shadow_day(ledger, role, today=today, actor=actor)
    elif "--progress" in sys.argv:
        role = arg("--role", None)
        role = None if (role is True or not role) else role
        res = {"ok": True, "code": 0, "message": u"影子对拍进度",
               "data": shadow_progress(ledger, role=role, today=today)}
    elif "--duty" in sys.argv:
        res = {"ok": True, "code": 0, "message": u"当前写入职责归属表", "data": duty_board(ledger)}
    elif "--set-mode" in sys.argv:
        role = arg("--role", None)
        to = arg("--to", None)
        if not role or role is True or not to or to is True:
            print(u"--set-mode 需要 --role 与 --to（r2_only / r3_shadow / r3_real）")
            return 2
        res = set_role_mode(ledger, role, to, today=today,
                            confirm_r2_disabled=("--confirm-r2-disabled" in sys.argv),
                            r2_disabled_note=arg("--r2-disabled-note", "") if isinstance(arg("--r2-disabled-note", ""), str) else "",
                            actor=actor)
    else:
        # --status / 默认
        res = {"ok": True, "code": 0, "message": u"灰度发布状态汇总", "data": full_status(ledger, today=today)}

    if as_json:
        C.output_envelope(res, as_json=True)
    else:
        C.print_growth_header(VERSION, title)
        C.output_envelope(res, as_json=False)
        C.print_sediment_footer()
    return int(res.get("code") or 0)


if __name__ == "__main__":
    sys.exit(main())
