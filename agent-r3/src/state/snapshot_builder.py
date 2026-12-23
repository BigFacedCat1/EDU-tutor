# -*- coding: utf-8 -*-
"""R3 状态库快照迁移器（VERSION R2）
只读 R2.9.39 包外台账（学生配置.json / 知识图谱.csv / 错题库-S.csv / 错题库-D.csv /
教材页码对照表.md / 跨窗转交单.md / _复测排期表.md / _实例身份卡.json），
生成 edu-state-model/v1 快照 JSON。

硬边界：
  · 只读 R2 文件，绝不改 R2 主数据；
  · 唯一写盘位置 = --out 指定的快照文件（默认 <台账>/_r3/snapshots/）；
  · 快照仅供状态库只读查询、影子对拍与后续迁移，不代表已接管写入。

用法：
  python agent-r3/src/state/snapshot_builder.py --ledger "<学情台账>" [--out "<快照.json>"]
  python agent-r3/src/state/snapshot_builder.py --ledger "<学情台账>" --today 2026-12-23 --dry-run --json
  python agent-r3/src/state/snapshot_builder.py --rules
  python agent-r3/src/state/snapshot_builder.py --selftest
退出码：0 成功｜2 参数/校验错｜3 台账读不到
"""
import os
import io
import re
import csv
import sys
import json
import tempfile
import shutil
import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
R3 = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
for _p in (HERE, SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import model as M  # noqa: E402

VERSION = "R3"
SCHEMA = "edu-state-model/v1"
ID_RE = re.compile(r"(HL|RJ|ZY|XK)-[0-9]{4}-[0-9]{2,3}")

RULES = [
    ("S01", "只读 R2 包外台账；只写 --out 指定快照；绝不改 R2 主数据"),
    ("S02", "学生档案来自 学生配置.json + _实例身份卡.json；缺配置用脱敏默认值并记 warning"),
    ("S03", "错题 17 列逐字校验表头：列名/列序不符即停读该文件并记 error，不猜列"),
    ("S04", "S 卷与 D 卷分表读入，book=S/D；两库不合并"),
    ("S05", "知识点 kp_id 按科目顺序生成 KP-<科目码>-<四位流水>；前置知识点按同科名称解析"),
    ("S06", "复测任务由错题复测日期 + 复测排期表派生；排期只决定 scheduled_date，不改 due_date"),
    ("S07", "跨窗转交单按 Markdown 表解析；窗口 N 映射到六个角色码"),
    ("S08", "快照生成后调用状态模型校验；校验 error 不等于快照不可用，但退出码为 2"),
    ("S09", "读取 <台账>/_r3/daily_plan/*.json 已固化每日计划进 daily_plan 实体；缺失或非法 JSON 只记 warning，不写 _r3"),
    ("S10", "学生档案 stage_fields/exam_fields 分别合并 _r3/s1_stage_fields.json 与 _r3/s1_exam_fields.json 的 current（不改 R2 学生配置.json）"),
    ("S11", "exam_paper 读取 S卷-学期/考卷题库.csv（严格 15 列模板表头）并合并 _r3/exam_paper/*.json 完整档案（同 paper_id 以 _r3 为准）"),
    ("S12", "exam_six_dim 读取 校考六维/*.csv（兼容 六维统计.py 列名），主键 paper_id+dimension 去重；维度不在六维枚举的行计入考卷 unattributed_loss"),
]

EXAM_PAPER_CSV_REL = u"S卷-学期/考卷题库.csv"
EXAM_PAPER_HEADER = [u"考卷编号", u"考试类型", u"科目", u"年级学期", u"学校/班级", u"考试日期",
                     u"考试范围/单元", u"考卷形式", u"数据可信度", u"出处来源", u"存档位置/附件",
                     u"关联错题数", u"录入时间", u"录入人", u"数据质量(Q1–Q4)"]
SIX_DIMS = (u"基础识记", u"术语辨析", u"概念理解", u"应用能力", u"答题规范", u"应试策略")
SIX_CSV_HEADER = [u"考卷编号", u"科目", u"维度", u"六维得分", u"满分", u"失分原因", u"训练动作",
                  u"复测日期", u"数据质量(Q档)", u"证据覆盖率", u"日期", u"最近复核日期"]

WINDOW_TO_AGENT = {
    "1": "AG-INDEX", "2": "AG-QA", "3": "AG-DAILY",
    "4": "AG-WEEKLY", "5": "AG-EXAM", "6": "AG-RULE",
}
AGENT_ALIASES = [
    (u"今日学习", "AG-INDEX"), (u"课堂答疑", "AG-QA"), (u"晚间日检", "AG-DAILY"),
    (u"周月检", "AG-WEEKLY"), (u"周·月检", "AG-WEEKLY"), (u"校考分析", "AG-EXAM"),
    (u"系统规则", "AG-RULE"), (u"大脸猫学习工具", "AG-RULE"),
]
ROUND_CODE = {"24h": "24H", "7天变式": "W7", "15–30天综合": "D30",
              "当堂确认": "CLS", "周检抽检": "WK", "月检抽检": "MK"}
ROUND_FROM_STATUS = {
    "": "24h", u"短期通过": "24h", u"当堂通过": "24h",
    u"24小时独立通过": "7天变式", u"7天变式通过": "15–30天综合",
}
EXIT_STATES = (u"7天变式通过", u"稳定", u"观察稳定", u"已退出")


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
        if a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


def _now():
    return C.now_str()


def _csv_rows(path, warnings, errors, label):
    txt = C.read_text(path)
    if not txt.strip():
        warnings.append(u"%s 不存在或为空：%s" % (label, os.path.basename(path)))
        return [], []
    reader = csv.reader(io.StringIO(txt))
    rows = list(reader)
    if not rows:
        return [], []
    return rows[0], rows[1:]


def _check_header(header, expected, errors, label):
    got = [(x or "").strip() for x in header]
    if got != expected:
        errors.append(u"%s 列名/列序不符：期望 %d 列，实际 %d 列；表头=%s" % (
            label, len(expected), len(got), u"｜".join(got)))
        return False
    return True


# ---------------- 学生档案 / 科目 ----------------

def build_subjects():
    out = []
    for code, name, major, order in C.SUBJECT_META:
        out.append({"subject_code": code, "name": name, "is_major": bool(major), "sort_order": order})
    return out


def build_student(ledger, today_s, warnings):
    card = C.read_json(os.path.join(ledger, u"_实例身份卡.json"), {}) or {}
    cfg = C.read_json(os.path.join(ledger, u"学生配置.json"), None)
    if cfg is None:
        warnings.append(u"学生配置.json 不存在或非法，学生档案按脱敏默认值生成")
        cfg = {}
    sid = card.get("instance_id") or "EDU-00000000"
    if not re.match(r"^EDU-[0-9a-f]{8}$", sid):
        warnings.append(u"实例 ID 不合格式（EDU-xxxxxxxx）：%s" % sid)
    subjects = cfg.get("subjects") or [u"语文", u"数学", u"英语", u"道法", u"历史", u"地理", u"生物"]
    codes = []
    for s in subjects:
        c = C.SUBJECT_CODES.get(s, s)
        if c not in codes:
            codes.append(c)
        if c not in C.SUBJECT_NAMES:
            warnings.append(u"未识别科目：%s" % s)
    weak = []
    for s in (cfg.get("weak_subjects") or []):
        c = C.SUBJECT_CODES.get(s, s)
        weak.append(c)
    prof = {
        "student_id": sid,
        "nickname": cfg.get("child_nickname") or u"孩子",
        "stage": cfg.get("stage") or u"初中",
        "grade": cfg.get("grade") or u"初一",
        "term": cfg.get("term") or u"上学期",
        "region": cfg.get("region") or "",
        "textbook_version": cfg.get("textbook_version") or "",
        "exam_mode": cfg.get("exam_mode") or u"中考",
        "subject_codes": codes,
        "weekly_available_hours": cfg.get("weekly_available_hours", 5),
        "homework_pressure": cfg.get("homework_pressure") or u"中",
        "base_level": cfg.get("base_level") or "",
        "target_level": cfg.get("target_level") or "",
        "weak_subjects": weak,
        "parent_support": cfg.get("parent_support") or "",
        "daily_fields": {},
        "stage_fields": {},
        "exam_fields": {},
        "updated_at": _now(),
    }
    stg = C.read_json(os.path.join(ledger, "_r3", "s1_stage_fields.json"), None)
    if isinstance(stg, dict) and isinstance(stg.get("current"), dict):
        prof["stage_fields"] = stg["current"]
    exf = C.read_json(os.path.join(ledger, "_r3", "s1_exam_fields.json"), None)
    if isinstance(exf, dict) and isinstance(exf.get("current"), dict):
        prof["exam_fields"] = exf["current"]
    return prof


# ---------------- 知识点 ----------------

def build_knowledge(ledger, warnings, errors):
    path = os.path.join(ledger, u"知识图谱.csv")
    header, rows = _csv_rows(path, warnings, errors, u"知识图谱")
    if not rows:
        return []
    expected = [u"科目", u"章节", u"知识点", u"前置知识点", u"常见错因", u"掌握状态", u"复测记录", u"最近复核日期", u"证据"]
    if not _check_header(header, expected, errors, u"知识图谱.csv"):
        return []
    idx = dict((h.strip(), i) for i, h in enumerate(header))
    out = []
    seq = {}
    name_map = {}
    for raw in rows:
        if not raw or not any((x or "").strip() for x in raw):
            continue
        cells = list(raw) + [""] * (len(header) - len(raw))
        sub_name = cells[idx[u"科目"]].strip()
        sub = C.SUBJECT_CODES.get(sub_name, sub_name)
        seq[sub] = seq.get(sub, 0) + 1
        kp_id = "KP-%s-%04d" % (sub, seq[sub])
        name = cells[idx[u"知识点"]].strip()
        causes = []
        for x in re.split(r"[、,，/;；\s]+", cells[idx[u"常见错因"]].strip()):
            if x and x not in causes:
                causes.append(x)
        rev = [x.strip() for x in re.split(r"[、,，;；\s]+", cells[idx[u"复测记录"]].strip()) if x.strip()]
        ev = [x.strip() for x in re.split(r"[、,，;；\s]+", cells[idx[u"证据"]].strip()) if x.strip()]
        item = {
            "kp_id": kp_id,
            "subject_code": sub,
            "chapter": cells[idx[u"章节"]].strip(),
            "name": name,
            "prerequisite_ids": [],
            "common_error_causes": causes,
            "mastery_status": cells[idx[u"掌握状态"]].strip() or u"未开始",
            "review_refs": rev,
            "last_reviewed_at": None,
            "evidence_refs": ev,
            "created_at": _now(),
            "updated_at": _now(),
        }
        d = C.parse_date(cells[idx[u"最近复核日期"]])
        item["last_reviewed_at"] = d.strftime("%Y-%m-%d") if d else None
        out.append(item)
        if name:
            name_map.setdefault((sub, name), kp_id)
    # 前置知识点按同科名称解析
    for raw, item in zip([r for r in rows if r and any((x or "").strip() for x in r)], out):
        cells = list(raw) + [""] * (len(header) - len(raw))
        txt = cells[idx[u"前置知识点"]].strip()
        if not txt or txt in (u"—", u"-", u"无"):
            continue
        for x in re.split(r"[、,，;；\s]+", txt):
            if not x:
                continue
            hit = name_map.get((item["subject_code"], x))
            if hit:
                item["prerequisite_ids"].append(hit)
            else:
                warnings.append(u"知识点 %s 的前置 %s 在本表找不到，未建立前置关系" % (item["kp_id"], x))
    return out


# ---------------- 错题 ----------------

def _derive_error_fields(item, today):
    st = (item.get("mastery_status") or "").strip()
    exited = st in EXIT_STATES or (u"已退出" in st)
    last = C.parse_date(item.get("last_action_at"))
    item["derived.is_backlog"] = bool((not exited) and st in ("", u"短期通过")
                                      and last and (today - last).days > 7)
    due = C.parse_date(item.get("recheck_date"))
    item["derived.is_overdue"] = bool((not exited) and due and due <= today)
    m = re.search(r"分流=([ABC])", item.get("deep_trace_tags") or "")
    item["derived.class_label"] = m.group(1) if m else None
    item["derived.kp_id"] = None


def build_errors(ledger, today, warnings, errors):
    out = []
    sources = [(os.path.join(ledger, u"S卷-学期", u"错题库-S.csv"), "S"),
               (os.path.join(ledger, u"D卷-假期", u"错题库-D.csv"), "D")]
    for path, book in sources:
        header, rows = _csv_rows(path, warnings, errors, u"错题库-%s" % book)
        if not rows:
            continue
        if not _check_header(header, C.FIELDS_17, errors, u"错题库-%s.csv" % book):
            continue
        for raw in rows:
            if not raw or not any((x or "").strip() for x in raw):
                continue
            cells = list(raw) + [""] * (len(C.FIELDS_17) - len(raw))
            item = {}
            for i, col in enumerate(C.FIELDS_17):
                fn = C.FIELD_MAP_17[col]
                v = (cells[i] or "").strip()
                if fn == "subject":
                    v = C.SUBJECT_CODES.get(v, v)
                item[fn] = v if v != "" else None
            item["book"] = book
            _derive_error_fields(item, today)
            out.append(item)
    # 知识点匹配（派生）
    kps = []
    for kp in build_knowledge(ledger, [], []):
        kps.append(kp)
    for it in out:
        blob = u" ".join([it.get("textbook_location") or "", it.get("origin") or "",
                          it.get("error_summary") or ""])
        sub = it.get("subject")
        for kp in kps:
            if kp["subject_code"] == sub and kp["name"] and kp["name"] in blob:
                it["derived.kp_id"] = kp["kp_id"]
                break
    return out


# ---------------- 复测排期与复测任务 ----------------

def _full_ids(text):
    return [m.group(0) for m in ID_RE.finditer(text or u"")]


def parse_schedule(ledger, warnings):
    path = os.path.join(ledger, u"_复测排期表.md")
    txt = C.read_text(path)
    scheduled = {}
    slot_of = {}
    executed = {}
    if not txt.strip():
        return scheduled, slot_of, executed
    for ln in txt.splitlines():
        s = ln.strip()
        if not (s.startswith(u"排期｜") or s.startswith(u"排期|")):
            if s.startswith(u"执行｜") or s.startswith(u"执行|"):
                parts = [x.strip() for x in re.split(r"[｜|]", s) if x.strip()]
                if len(parts) >= 2:
                    dt = parts[1][:10]
                    for x in parts[2:]:
                        if x.startswith(u"完成=") or x.startswith(u"完成："):
                            for rid in _full_ids(x):
                                executed[rid] = dt
            continue
        parts = [x.strip() for x in re.split(r"[｜|]", s) if x.strip()]
        if len(parts) < 2:
            continue
        dt = parts[1][:10]
        for p in parts[3:]:
            if "=" not in p:
                continue
            k, v = p.split("=", 1)
            k = k.strip()
            ids = _full_ids(v)
            for rid in ids:
                scheduled.setdefault(rid, dt)
                slot_of.setdefault(rid, k)
    return scheduled, slot_of, executed


def build_recheck_tasks(errors, ledger, today, warnings):
    scheduled, slot_of, executed = parse_schedule(ledger, warnings)
    out = []
    for e in errors:
        st = (e.get("mastery_status") or "").strip()
        if st in EXIT_STATES or (u"已退出" in st):
            continue
        due = C.parse_date(e.get("recheck_date"))
        if not due:
            continue
        rid = e.get("record_id")
        if not rid:
            continue
        slot_v = slot_of.get(rid)
        if slot_v in (u"周检", u"C周检", u"月检") and rid not in executed:
            rtype = u"月检抽检" if slot_v == u"月检" else u"周检抽检"
        else:
            rtype = ROUND_FROM_STATUS.get(st, "24h")
        code = ROUND_CODE.get(rtype, "24H")
        item = {
            "recheck_id": "RT-%s-%s" % (rid, code),
            "error_id": rid,
            "round_type": rtype,
            "due_date": due.strftime("%Y-%m-%d"),
            "scheduled_date": scheduled.get(rid),
            "slot_class": slot_of.get(rid) if slot_of.get(rid) in (
                u"保底", u"积压", u"超期", u"7天变式", u"B组", u"周检", u"月检", u"C周检") else None,
            "priority": None,
            "group_id": None,
            "state": u"已完成" if rid in executed else (u"已排" if rid in scheduled else u"待排"),
            "result": None,
            "prompt_count": None,
            "independent": None,
            "defer_history": [],
            "executed_in_session": None,
            "executed_at": executed.get(rid) + " 00:00:00" if rid in executed else None,
            "q_upgrade": None,
            "created_at": _now(),
            "updated_at": _now(),
        }
        out.append(item)
    return out


# ---------------- 教材册 ----------------

def _md_tables(txt):
    """返回 [{header:[], rows:[[...]]}]，只收 Markdown 管道表。"""
    tables = []
    cur = None
    for ln in txt.splitlines():
        s = ln.strip()
        if not s.startswith("|"):
            cur = None
            continue
        cells = [x.strip() for x in s.strip("|").split("|")]
        if all(re.match(r"^:?-{2,}:?$", x or "") for x in cells if x != ""):
            continue
        if cur is None:
            cur = {"header": cells, "rows": []}
            tables.append(cur)
        else:
            cur["rows"].append(cells)
    return tables


def build_textbooks(ledger, warnings):
    txt = C.read_text(os.path.join(ledger, u"教材", u"教材页码对照表.md"))
    if not txt.strip():
        warnings.append(u"教材页码对照表.md 不存在或为空")
        return []
    out = []
    seq = {}
    for tb in _md_tables(txt):
        head = tb["header"]
        if u"科目" not in head or u"册次" not in head:
            continue
        idx = dict((h, i) for i, h in enumerate(head))
        for raw in tb["rows"]:
            cells = list(raw) + [""] * (len(head) - len(raw))
            sub_name = cells[idx.get(u"科目", 0)].strip()
            if not sub_name or sub_name in (u"科目",):
                continue
            sub = C.SUBJECT_CODES.get(sub_name, sub_name)
            seq[sub] = seq.get(sub, 0) + 1
            tb_id = "TB-%s-%02d" % (sub, seq[sub])
            vol = cells[idx.get(u"册次", 1)].strip()
            version = cells[idx[u"版本"]].strip() if u"版本" in idx else ""
            item = {
                "tb_id": tb_id,
                "subject_code": sub,
                "volume": vol or u"上册",
                "version": version or u"待核",
                "edition": cells[idx[u"版次"]].strip() if u"版次" in idx else "",
                "print_run": cells[idx[u"印次"]].strip() if u"印次" in idx else "",
                "unit": cells[idx[u"单元"]].strip() if u"单元" in idx else "",
                "lesson": cells[idx[u"课"]].strip() if u"课" in idx else "",
                "start_page": cells[idx[u"起始页"]].strip() if u"起始页" in idx else "",
                "page_range": cells[idx[u"页码范围"]].strip() if u"页码范围" in idx else "",
                "four_photos_complete": C.mapping_tick(cells[idx[u"四张照齐"]].strip()) if u"四张照齐" in idx else False,
                "ebook_file": cells[idx[u"电子版文件"]].strip() if u"电子版文件" in idx else "",
                "confirmed_date": None,
                "body_page_shot": C.mapping_tick(cells[idx[u"是否已拍正文页"]].strip()) if u"是否已拍正文页" in idx else False,
                "progress": {},
            }
            d = C.parse_date(cells[idx[u"确认日期"]].strip()) if u"确认日期" in idx else None
            item["confirmed_date"] = d.strftime("%Y-%m-%d") if d else None
            out.append(item)
    return out


# ---------------- 考卷题库 / 校考六维 ----------------

def _to_float(v, default=0.0):
    try:
        return float(u"%s" % (v if v is not None else "").strip())
    except Exception:
        return default


def build_exam_six_dims(ledger, warnings, errors):
    """读取 校考六维/*.csv → exam_six_dim 列表（按 paper_id+dimension 去重，后者覆盖前者）与未归因汇总。"""
    six_dir = os.path.join(os.path.abspath(ledger), u"校考六维")
    by_key = {}
    unattributed = {}
    if not os.path.isdir(six_dir):
        return [], unattributed
    for fn in sorted(os.listdir(six_dir)):
        if not fn.endswith(".csv"):
            continue
        path = os.path.join(six_dir, fn)
        header, rows = _csv_rows(path, warnings, errors, u"校考六维/%s" % fn)
        if not rows:
            continue
        if not _check_header(header, SIX_CSV_HEADER, errors, u"校考六维/%s" % fn):
            continue
        idx = dict((h.strip(), i) for i, h in enumerate(header))
        for raw in rows:
            if not raw or not any((x or "").strip() for x in raw):
                continue
            cells = list(raw) + [""] * (len(header) - len(raw))
            get = lambda k: (cells[idx[k]] or "").strip() if k in idx else ""
            pid = get(u"考卷编号")
            dim = get(u"维度")
            if not pid or not dim:
                warnings.append(u"校考六维/%s 存在缺考卷编号或维度的行，已跳过" % fn)
                continue
            sc = _to_float(get(u"六维得分"))
            full = _to_float(get(u"满分"))
            if dim not in SIX_DIMS:
                unattributed[pid] = unattributed.get(pid, 0.0) + max(full - sc, 0.0)
                continue
            item = {
                "paper_id": pid,
                "dimension": dim,
                "score": sc,
                "full_score": full,
                "loss_score": max(full - sc, 0.0),
                "rank_in_paper": None,
                "error_count": None,
                "evidence_ref": get(u"证据覆盖率") or None,
                "mastery_signal": None,
                "created_at": _norm_datetime(get(u"日期")) or _now(),
                "subject": get(u"科目"),
                "q_grade": get(u"数据质量(Q档)") if get(u"数据质量(Q档)") in ("Q1", "Q2", "Q3", "Q4") else None,
                "exam_date": (get(u"日期") or get(u"复测日期"))[:10],
                "reason": get(u"失分原因"),
                "action": get(u"训练动作"),
            }
            by_key[(pid, dim)] = item
    out = sorted(by_key.values(), key=lambda x: (x["paper_id"], x["dimension"]))
    return out, unattributed


def build_exam_papers(ledger, warnings, errors, six_rows=None, unattributed=None):
    by_id = {}
    six_rows = six_rows or []
    unattributed = unattributed or {}
    path = os.path.join(os.path.abspath(ledger), *EXAM_PAPER_CSV_REL.split("/"))
    if os.path.isfile(path):
        header, rows = _csv_rows(path, warnings, errors, u"考卷题库")
        if rows and _check_header(header, EXAM_PAPER_HEADER, errors, u"考卷题库.csv"):
            idx = dict((h.strip(), i) for i, h in enumerate(header))
            for raw in rows:
                if not raw or not any((x or "").strip() for x in raw):
                    continue
                cells = list(raw) + [""] * (len(header) - len(raw))
                get = lambda k: (cells[idx[k]] or "").strip() if k in idx else ""
                pid = get(u"考卷编号")
                if not pid:
                    continue
                sub = C.SUBJECT_CODES.get(get(u"科目"), get(u"科目"))
                if sub not in C.SUBJECT_NAMES:
                    warnings.append(u"考卷 %s 科目未识别：%s" % (pid, get(u"科目")))
                d = C.parse_date(get(u"考试日期"))
                exam_date = d.strftime("%Y-%m-%d") if d else get(u"考试日期")[:10]
                nature = get(u"数据可信度")
                qg = get(u"数据质量(Q1–Q4)")
                cnt = 0
                try:
                    cnt = int(get(u"关联错题数") or "0")
                except Exception:
                    cnt = 0
                by_id[pid] = {
                    "paper_id": pid,
                    "subject_code": sub,
                    "exam_name": get(u"考试类型"),
                    "exam_date": exam_date,
                    "exam_type": get(u"考试类型"),
                    "full_score": 0,
                    "my_score": 0,
                    "class_rank": None,
                    "grade_rank": None,
                    "data_nature": nature if nature in (u"真", u"小测验", u"预测") else "",
                    "entered_by": get(u"录入人") or "AG-EXAM",
                    "source_file": get(u"存档位置/附件") or EXAM_PAPER_CSV_REL,
                    "created_at": _norm_datetime(get(u"录入时间")) or _now(),
                    "updated_at": _now(),
                    "q_grade": qg if qg in ("Q1", "Q2", "Q3", "Q4") else None,
                    "exam_scope": get(u"考试范围/单元"),
                    "paper_form": get(u"考卷形式"),
                    "school": get(u"学校/班级"),
                    "evidence_level": "",
                    "_linked_error_count": cnt,
                    "_term_label": get(u"年级学期"),
                }
    # 合并 _r3/exam_paper/*.json（完整字段优先）
    r3_dir = os.path.join(os.path.abspath(ledger), "_r3", "exam_paper")
    if os.path.isdir(r3_dir):
        for fn in sorted(os.listdir(r3_dir)):
            if not fn.endswith(".json"):
                continue
            obj = C.read_json(os.path.join(r3_dir, fn), None)
            if isinstance(obj, dict) and obj.get("paper_id"):
                pid = obj["paper_id"]
                merged = dict(by_id.get(pid) or {})
                for k, v in obj.items():
                    if not k.startswith("_"):
                        merged[k] = v
                merged.setdefault("created_at", _now())
                merged.setdefault("updated_at", _now())
                by_id[pid] = merged
    for pid, rec in by_id.items():
        p_six = [r for r in six_rows if r.get("paper_id") == pid]
        six_map = {}
        for r in p_six:
            six_map[r["dimension"]] = {
                "score": r["score"], "full_score": r["full_score"],
                "reason": r.get("reason") or "", "action": r.get("action") or "",
                "evidence": r.get("evidence_ref") or "",
            }
        if six_map:
            rec["six_dims"] = six_map
        if unattributed.get(pid):
            rec["unattributed_loss"] = round(unattributed[pid], 2)
        rec.setdefault("created_at", _now())
        rec.setdefault("updated_at", _now())
    return sorted(by_id.values(), key=lambda x: x["paper_id"])


# ---------------- 转交单 ----------------

def _map_agent(s):
    t = (s or "").strip()
    m = re.search(r"窗口\s*([1-6])", t)
    if m:
        return WINDOW_TO_AGENT[m.group(1)]
    for alias, code in AGENT_ALIASES:
        if alias in t:
            return code
    for code in WINDOW_TO_AGENT.values():
        if code == t:
            return code
    return "AG-INDEX"


def _norm_datetime(s):
    t = (s or "").strip()
    if not t or t in (u"—", u"-"):
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", t):
        return t + " 00:00:00"
    if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", t):
        return t + ":00"
    return t


def _infer_trigger(item):
    t = item or ""
    if u"补填" in t or u"落表" in t or u"线索" in t or u"半成品" in t:
        return u"B半成品交接"
    if u"复测排期" in t or u"教材变更" in t or u"规则变更" in t or u"新数据" in t:
        return u"C新数据待消费"
    if u"到期" in t or u"复查" in t:
        return u"D到期待执行"
    return u"A越界指路"


def build_handoffs(ledger, warnings):
    txt = C.read_text(os.path.join(ledger, u"_跨窗转交单.md"))
    if not txt.strip():
        warnings.append(u"_跨窗转交单.md 不存在或为空")
        return []
    out = []
    for tb in _md_tables(txt):
        head = tb["header"]
        if u"#" not in head or u"事项" not in head:
            continue
        idx = dict((h, i) for i, h in enumerate(head))
        settled = u"结案日期" in idx
        for raw in tb["rows"]:
            cells = list(raw) + [""] * (len(head) - len(raw))
            num = cells[idx[u"#"]].strip()
            if not num or not re.match(r"^\d+$", num):
                continue
            n = int(num)
            item = {
                "ticket_id": "T-%04d" % n,
                "created_at": _norm_datetime(cells[idx[u"时间"]]) if u"时间" in idx else _now(),
                "from_agent": _map_agent(cells[idx[u"从"]]) if u"从" in idx else "AG-INDEX",
                "to_agent": _map_agent(cells[idx[u"到"]]) if u"到" in idx else "AG-DAILY",
                "item": cells[idx[u"事项"]].strip(),
                "quote": cells[idx[u"原话摘要"]].strip() if u"原话摘要" in idx else "",
                "trigger_type": _infer_trigger(cells[idx[u"事项"]].strip()),
                "status": cells[idx[u"状态"]].strip() if u"状态" in idx else u"待认领",
                "deadline": cells[idx[u"期限"]].strip() if u"期限" in idx else None,
                "claimed_at": None,
                "closed_at": _norm_datetime(cells[idx[u"结案日期"]]) if settled and u"结案日期" in idx else None,
                "result": cells[idx[u"结果"]].strip() if u"结果" in idx else "",
                "dedupe_key": "%s|%s|%s|%s" % (
                    (cells[idx[u"时间"]].strip() if u"时间" in idx else "")[:10],
                    _map_agent(cells[idx[u"从"]] if u"从" in idx else ""),
                    _map_agent(cells[idx[u"到"]] if u"到" in idx else ""),
                    cells[idx[u"事项"]].strip() if u"事项" in idx else ""),
            }
            if item["status"] not in (u"待认领", u"已认领", u"已完成", u"已作废"):
                warnings.append(u"转交单 %s 状态非四态：%s" % (item["ticket_id"], item["status"]))
            if item["trigger_type"] == u"B半成品交接" or item["trigger_type"] == u"C新数据待消费":
                pass
            out.append(item)
    return out


def build_daily_plans(ledger, warnings):
    """读取 R3 运行态已固化每日计划（P4.0）；只读，不写 _r3。"""
    out = []
    root = os.path.join(os.path.abspath(ledger), "_r3", "daily_plan")
    if not os.path.isdir(root):
        return out
    for fn in sorted(os.listdir(root)):
        if not fn.endswith(".json"):
            continue
        path = os.path.join(root, fn)
        obj = C.read_json(path, None)
        if isinstance(obj, dict):
            out.append(obj)
        else:
            warnings.append(u"每日计划文件无法解析：_r3/daily_plan/%s" % fn)
    return out


# ---------------- 总装 ----------------

def build_snapshot(ledger, today=None, model=None):
    model = model or M.load_model()
    today_d = C.today_date(today) if today else C.today_date()
    warnings = []
    errors = []
    src_paths = [
        os.path.join(ledger, u"_实例身份卡.json"),
        os.path.join(ledger, u"学生配置.json"),
        os.path.join(ledger, u"知识图谱.csv"),
        os.path.join(ledger, u"S卷-学期", u"错题库-S.csv"),
        os.path.join(ledger, u"D卷-假期", u"错题库-D.csv"),
        os.path.join(ledger, u"教材", u"教材页码对照表.md"),
        os.path.join(ledger, u"_跨窗转交单.md"),
        os.path.join(ledger, u"_复测排期表.md"),
        os.path.join(ledger, u"_共享层变更日志.md"),
    ]
    student = build_student(ledger, today_d.strftime("%Y-%m-%d"), warnings)
    subjects = build_subjects()
    kps = build_knowledge(ledger, warnings, errors)
    errs = build_errors(ledger, today_d, warnings, errors)
    tasks = build_recheck_tasks(errs, ledger, today_d, warnings)
    books = build_textbooks(ledger, warnings)
    handoffs = build_handoffs(ledger, warnings)
    plans = build_daily_plans(ledger, warnings)
    six_rows, unattributed = build_exam_six_dims(ledger, warnings, errors)
    papers = build_exam_papers(ledger, warnings, errors, six_rows, unattributed)

    entities = {
        "student_profile": [student],
        "subject": subjects,
        "knowledge_point": kps,
        "error_item": errs,
        "deep_track": [],
        "recheck_task": tasks,
        "exam_paper": papers,
        "exam_six_dim": six_rows,
        "learning_session": [],
        "daily_plan": plans,
        "event_log": [],
        "audit_record": [],
        "textbook_volume": books,
        "handoff_ticket": handoffs,
    }
    snap = {
        "schema": SCHEMA,
        "generated_at": _now(),
        "generated_by": "agent-r3 snapshot_builder %s" % VERSION,
        "baseline": "R2.9.39",
        "ledger": os.path.abspath(ledger),
        "today": today_d.strftime("%Y-%m-%d"),
        "entities": entities,
        "meta": {
            "source_files": [fp for fp in (C.file_fingerprint(p) for p in src_paths) if fp],
            "warnings": warnings,
            "errors": errors,
            "notes": [
                u"exam_paper / exam_six_dim 自 P5 起从本地 S卷-学期/考卷题库.csv（合并 _r3/exam_paper）与 校考六维/*.csv 读入；deep_track 深度层在 R2 属飞书表3，本地快照留空",
                u"learning_session / event_log / audit_record 为 R3 运行态，快照暂不读；daily_plan 从 _r3/daily_plan 读入已固化计划",
                u"跨交单 trigger_type 无原字段时按事项关键词推断，仅作只读展示依据",
            ],
        },
    }
    validation = M.validate_snapshot(snap, model)
    snap["meta"]["validation"] = {
        "ok": validation["ok"],
        "error_count": len(validation["errors"]),
        "warning_count": len(validation["warnings"]),
        "errors": validation["errors"][:100],
        "warnings": validation["warnings"][:200],
    }
    snap["meta"]["counts"] = validation["counts"]
    snap["meta"]["errors"] = errors + validation["errors"][:100]
    snap["meta"]["warnings"] = warnings + validation["warnings"][:200]
    return snap


def run_selftest():
    print(u"=== 快照迁移器 自测（%s） ===" % VERSION)
    import fixtures as F
    tmp = tempfile.mkdtemp(prefix="edu_r3_snap_")
    bad = 0
    total = 4
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        before = dict((p, C.sha256_file(p)) for p in [
            os.path.join(ledger, u"S卷-学期", u"错题库-S.csv"),
            os.path.join(ledger, u"学生配置.json"),
        ])
        snap = build_snapshot(ledger, today="2026-12-23")
        cnt = snap["meta"]["counts"]
        ok1 = (cnt.get("student_profile") == 1 and cnt.get("subject") == 9
               and cnt.get("error_item") == 5 and cnt.get("knowledge_point") == 3
               and cnt.get("recheck_task") >= 4 and cnt.get("textbook_volume") == 2
               and cnt.get("handoff_ticket") == 1)
        print(u"案例1 五类实体数量正确（学生1/科目9/错题5/知识点3/任务≥4）：%s" % (u"过" if ok1 else u"不合格"))
        ok2 = snap["meta"]["validation"]["ok"] and not snap["meta"]["errors"]
        print(u"案例2 快照通过状态模型校验（0 error）：%s" % (u"过" if ok2 else u"不合格"))
        books = sorted([e["book"] for e in snap["entities"]["error_item"]])
        ok3 = (books.count("S") == 4 and books.count("D") == 1)
        print(u"案例3 S/D 两库分表读入且不合并：%s" % (u"过" if ok3 else u"不合格"))
        after = dict((p, C.sha256_file(p)) for p in before.keys())
        ok4 = (before == after)
        print(u"案例4 只读 R2 文件未改动（sha256 一致）：%s" % (u"过" if ok4 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 快照迁移器 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    ledger = arg("--ledger", u"")
    if not ledger or ledger is True or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    today = arg("--today", None)
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    out = arg("--out", None)
    dry = "--dry-run" in sys.argv
    as_json = "--json" in sys.argv
    snap = build_snapshot(ledger, today=today)
    if out and out is not True:
        out_path = os.path.abspath(out)
    else:
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        out_path = os.path.join(ledger, u"_r3", "snapshots", "STATE-v1-%s.json" % stamp)
    if not dry:
        C.write_json(out_path, snap)
    result = {
        "ok": snap["meta"]["validation"]["ok"],
        "code": 0 if snap["meta"]["validation"]["ok"] else 2,
        "message": u"快照%s：%s" % (u"已生成" if not dry else u"预演未写盘", out_path),
        "data": {
            "schema": snap["schema"],
            "today": snap["today"],
            "counts": snap["meta"]["counts"],
            "error_count": snap["meta"]["validation"]["error_count"],
            "warning_count": snap["meta"]["validation"]["warning_count"],
            "out": out_path,
            "dry_run": dry,
        },
    }
    C.output_envelope(result, as_json=as_json, title=u"R3 快照迁移器 %s" % VERSION)
    if not as_json:
        C.print_sediment_footer()
    return result["code"]


if __name__ == "__main__":
    sys.exit(main())