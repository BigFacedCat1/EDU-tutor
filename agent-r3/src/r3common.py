# -*- coding: utf-8 -*-
"""R3 智能体线公共工具（VERSION R1）
只依赖 Python 标准库（3.8+）。不写任何 R2 主数据文件。
"""
import io
import os
import sys
import json
import hashlib
import datetime

VERSION = "R1"
TZ_OFFSET = "+08:00"

SUBJECT_CODES = {
    u"语文": "CHN",
    u"数学": "MAT",
    u"英语": "ENG",
    u"道法": "POL",
    u"历史": "HIS",
    u"地理": "GEO",
    u"生物": "BIO",
    u"物理": "PHY",
    u"化学": "CHE",
}
SUBJECT_NAMES = dict((v, k) for k, v in SUBJECT_CODES.items())
SUBJECT_META = [
    ("CHN", u"语文", True, 1),
    ("MAT", u"数学", True, 2),
    ("ENG", u"英语", True, 3),
    ("POL", u"道法", False, 4),
    ("HIS", u"历史", False, 5),
    ("GEO", u"地理", False, 6),
    ("BIO", u"生物", False, 7),
    ("PHY", u"物理", True, 8),
    ("CHE", u"化学", True, 9),
]
WEEKDAY_CN = [u"周一", u"周二", u"周三", u"周四", u"周五", u"周六", u"周日"]

FIELDS_17 = [
    u"记录编号", u"科目", u"维度", u"来源", u"具体出处", u"教材定位", u"页码",
    u"教材锚点", u"错因类别", u"错因摘要", u"掌握状态", u"关联深度追踪",
    u"数据状态(Q档)", u"数据可信度(考试性质)", u"录入时间", u"复测日期", u"最后动作日期",
]

FIELD_MAP_17 = {
    u"记录编号": "record_id",
    u"科目": "subject",
    u"维度": "dimension",
    u"来源": "source",
    u"具体出处": "origin",
    u"教材定位": "textbook_location",
    u"页码": "page",
    u"教材锚点": "textbook_anchor",
    u"错因类别": "error_cause",
    u"错因摘要": "error_summary",
    u"掌握状态": "mastery_status",
    u"关联深度追踪": "deep_trace_tags",
    u"数据状态(Q档)": "q_grade",
    u"数据可信度(考试性质)": "exam_nature",
    u"录入时间": "entered_at",
    u"复测日期": "recheck_date",
    u"最后动作日期": "last_action_at",
}


def setup_stdio():
    for s in ("stdout", "stderr"):
        try:
            getattr(sys, s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_date(s=None):
    if not s:
        return datetime.date.today()
    t = (s or "").strip()[:10].replace("/", "-").replace(".", "-")
    return datetime.datetime.strptime(t, "%Y-%m-%d").date()


def parse_date(s):
    t = (s or "").strip()
    if not t or t in (u"待定", u"—", u"-", u"无"):
        return None
    t = t.replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.datetime.strptime(t[:len("2026-12-23")] if len(t) >= 10 else t, "%Y-%m-%d").date()
        except Exception:
            continue
    return None


def is_iso_date(s):
    t = (s or "").strip()
    if len(t) != 10:
        return False
    try:
        datetime.datetime.strptime(t, "%Y-%m-%d")
        return True
    except Exception:
        return False


def read_text(path):
    if not os.path.exists(path):
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except Exception:
            return ""
    return ""


def read_json(path, default=None):
    txt = read_text(path)
    if not txt.strip():
        return default
    try:
        return json.loads(txt)
    except Exception:
        return default


def write_json(path, obj):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return ""


def sha12_file(path):
    return sha256_file(path)[:12]


def file_fingerprint(path):
    if not os.path.isfile(path):
        return None
    st = os.stat(path)
    return {
        "path": path,
        "size": st.st_size,
        "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "sha256": sha256_file(path),
    }


def repo_root_from(here_file):
    # agent-r3/src/r3common.py -> repo root
    return os.path.abspath(os.path.join(os.path.dirname(here_file), os.pardir, os.pardir))


def output_envelope(result, as_json=False, title=None):
    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if title:
        print(u"=== %s ===" % title)
    print(u"ok: %s｜code: %s" % (result.get("ok"), result.get("code")))
    msg = result.get("message") or ""
    if msg:
        print(msg)
    data = result.get("data")
    if isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                print(u"%s: %s" % (k, json.dumps(v, ensure_ascii=False)[:2000]))
            else:
                print(u"%s: %s" % (k, v))
    elif data is not None:
        print(u"data: %s" % str(data)[:2000])


def print_growth_header(rules_version, title):
    print(u"=== %s｜规则版本 %s｜%s ===" % (title, rules_version, now_str()))


def print_sediment_footer():
    print(u"-" * 48)
    print(u"本次沉淀（空模板，有则填，无则留空）：")
    print(u"1. 是什么：")
    print(u"2. 哪份台账/文件：")
    print(u"3. 够不够转正：")


def mapping_tick(v):
    t = (u"%s" % (v if v is not None else u"")).strip().lower()
    return t in (u"是", u"true", u"1", u"y", u"yes", u"有", u"齐", u"齐（4/4）", u"4/4")


def first_not_empty(*vals):
    for v in vals:
        if v is not None and (u"%s" % v).strip() != u"":
            return v
    return ""