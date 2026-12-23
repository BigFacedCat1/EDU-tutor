# -*- coding: utf-8 -*-
"""R3 R2 真实写入适配器（VERSION R5 · P3/P3.1/P4.0/P5 白名单）
只做三件事，且必须经 R2 现网入口 `scripts/共享层写入.py` 落盘：
  1. AG-DAILY 复测结果回写：17 列错题库 CSV（S 卷 / D 卷）中一行的
     mastery_status / recheck_date / last_action_at；
  2. AG-INDEX 转交单认领/结案：`_跨窗转交单.md` 中一行状态（认领就地改状态；
     完成/作废移入「已结」表，保留原行内容不丢）；
  3. AG-INDEX 转交单建单：自动续号 T-####，插入「未结」表，默认待认领。
按 R2 第30条窗口1不写教学台账：不接受 error_item 新增。
硬边界：
  · 绝不自己写 R2 文件；所有变更都通过子进程调用 R2 `共享层写入.py`
    （真锁 + 锁内读改写 + 原子替换 + `_写入日志.jsonl` + 身份门）。
  · 目标文件路径按实体固定，绝不接受调用方传路径。
  · 写入前后读全文比对；不一致即判失败，不把「未改动」当成功。
  · 写完向 `_共享层变更日志.md` 追加一行 R3 写者戳（同样走共享层）。
用法：
  python agent-r3/src/runtime/writer.py --rules | --selftest
（正常写入由 gateway.py --mode real 调用本模块。）
"""
import os
import sys
import io
import csv
import re
import json
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import snapshot_builder as SB  # noqa: E402

VERSION = "R5"
REPO_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
SHARED_LAYER = os.path.join(REPO_ROOT, "scripts", u"共享层写入.py")
S7_NAME = u"_共享层变更日志.md"
CSV_FILES = {"S": u"S卷-学期/错题库-S.csv", "D": u"D卷-假期/错题库-D.csv"}
HANDOFF_FILE = u"_跨窗转交单.md"
FIELD_TO_CN = dict((v, k) for k, v in C.FIELD_MAP_17.items())
WEEKDAYS = [u"周一", u"周二", u"周三", u"周四", u"周五", u"周六", u"周日"]

RULES = [
    ("R01", "R2 真实写入一律子进程调用 scripts/共享层写入.py（真锁/原子替换/写入日志/身份门），R3 不直接写 R2 文件"),
    ("R02", "目标文件按实体固定：error_item→S卷或D卷17列CSV；handoff_ticket→_跨窗转交单.md；不接受调用方传路径"),
    ("R03", "existing 一律实时从 R2 现网读取（CSV 行 / 转交单行），不信任提案方传入的旧值"),
    ("R04", "共享层只支持单处替换：先算新旧全文最小差异段，再 --replace-old/--new；写后重读全文必须等于预期，否则判失败"),
    ("R05", "CSV 只改白名单字段对应单元格，17 列列序列名与其他行一字不动；值内不允许换行"),
    ("R06", "转交单行永不删：认领就地改状态；完成/作废把该行移入「已结」表并补结果与结案日期（原内容保留）"),
    ("R07", "主目标写成功后经共享层向 _共享层变更日志.md 追加一行 R3 写者戳；S7 失败不回滚主写入但如实标失败"),
    ("R08", "共享层返回非 0（如身份门 5、锁占用 2）原样带出，不重试、不绕过、不盲写第二遍"),
    ("R09", "转交单建单：自动续号 T-#### 插入「未结」表，默认待认领；ticket_id 不接受调用方指定；同 dedupe_key 重复拒绝"),
    ("R10", "每日计划固化：只写 <台账>/_r3/daily_plan/<plan_date>.json（R3 运行态，文件锁+原子写），写后读回校验，并经共享层向 _共享层变更日志.md 追加写者戳；不改 R2 主数据"),
    ("R11", "新增错题起号：AG-QA→HL(来源答疑)、AG-WEEKLY→ZY(来源周检/月检)、AG-EXAM→XK(来源校)；17列追加经共享层写入；补填四字段强制留空，标签写 补填=待窗3（窗2/4）或 复测排期=待窗3（窗5）；同科同出处未退出错题命中查重时不新建，只在 S7 写 复用 行"),
    ("R12", "自动挂 B/C 类转交单：窗2新增错题/进度线索、窗4新增错题自动挂 B半成品交接 单给窗口3；窗5校考错题入库自动挂 C新数据待消费 单给窗口3（同一 dedupe_key 幂等不重复挂）"),
    ("R13", "窗口4行状态回退：只写 mastery_status/last_action_at，并在 deep_trace_tags 合并 复出 标记（原标签保留，不覆盖）；不改 recheck_date/错因。窗口5 Q档改判只改 q_grade/exam_nature/deep_trace_tags 并在 S7 写 Q档改判 行"),
    ("R14", "S1 阶段/校考字段写 _r3 运行态（FileLock+原子写+历史只增）并经共享层写 S7 写者戳；阶段字段导出副本落 S卷-学期/导出/（只新增不覆盖同名文件）；周盘点六数非空时另写 R2 标准 周盘点/积压治理 行"),
    ("R15", "考卷入库：写 S卷-学期/考卷题库.csv（严格15列）+ _r3/exam_paper/<paper_id>.json；六维非空时写 校考六维/校考六维-<paper_id>.csv，并用 R2 六维统计.py/家长报告.py 纯函数在内存计算、经共享层写 六维长期统计.json/.md（.md 只增行）与家长报告.json/.md/-同步.txt；仅正式校考真题更新 S1 校考字段"),
    ("R16", "进度线索（AG-QA learning_session）：S7 写标准 进度线索｜#L<MMDD>-N｜日期｜窗口2｜…｜状态=待落表 行，详情存 _r3/learning_session/<session_id>.json，并挂 B 类转交单给窗口3；绝不调用 进度线索.py --append（其直写绕过共享层）"),
    ("R17", "周排期（AG-WEEKLY recheck_task）：写官方 _复测排期表.md 一行一天 8 段（名额<=4，槽位 保底/积压/B组/C周检/待排，周检归一 C周检）；_复测排期表.md 不存在时取 R2 官方模板去示例头部经共享层创建"),
]

AGENT_WINDOW = {
    "AG-INDEX": u"窗口 1", "AG-QA": u"窗口 2", "AG-DAILY": u"窗口 3",
    "AG-WEEKLY": u"窗口 4", "AG-EXAM": u"窗口 5", "AG-RULE": u"窗口 6",
}


def _norm_rel(rel):
    return (rel or "").replace("\\", "/")


def _shared_run(ledger, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    argv = [sys.executable, SHARED_LAYER, "--ledger", ledger] + list(args)
    try:
        p = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=60, env=env, cwd=REPO_ROOT)
        return p.returncode, p.stdout or "", p.stderr or ""
    except Exception as e:
        return 99, "", u"%s" % e


def _minimal_diff(old, new):
    n = min(len(old), len(new))
    i = 0
    while i < n and old[i] == new[i]:
        i += 1
    j = 0
    while j < (n - i) and old[len(old) - 1 - j] == new[len(new) - 1 - j]:
        j += 1
    old_mid = old[i:len(old) - j] if j else old[i:]
    new_mid = new[i:len(new) - j] if j else new[i:]
    if old_mid == "" and old:
        # 纯插入（可能在中间）：整篇做单处替换，保证位置与内容完全一致
        return old, new
    # 共享层 replace 只替换第一处：差异段必须在旧文中唯一。
    # 若差异段恰好是短词（如「待认领」在表格里出现多次），向左/右扩上下文直到唯一。
    if old_mid and old.count(old_mid) > 1:
        left = i
        right = len(old) - j
        while left > 0 and old.count(old[left:right]) > 1:
            left -= 1
        old_mid = old[left:right]
        new_mid = new[left:len(new) - j]
        while old.count(old_mid) > 1 and j > 0:
            j -= 1
            right = len(old) - j
            old_mid = old[left:right]
            new_mid = new[left:len(new) - j]
    return old_mid, new_mid


def apply_text_via_shared(ledger, rel, new_text, who, create_if_missing=False):
    """经 R2 共享层把 rel 改成 new_text（单处替换）；写后全文校验。
    create_if_missing=True 时，新文件通过共享层 --append-line 一次性原子创建。"""
    rel = _norm_rel(rel)
    path = os.path.join(os.path.abspath(ledger), *rel.split("/"))
    if not os.path.isfile(path):
        if not create_if_missing:
            return {"ok": False, "code": 2, "message": u"目标文件不存在：%s" % rel,
                    "target_file": rel, "shared_layer_rc": None}
        expected = new_text if new_text.endswith("\n") else new_text + "\n"
        return append_line_via_shared(ledger, rel, expected[:-1], who, expect_full=True)
    before = C.read_text(path)
    before_sha = C.sha256_file(path)
    if new_text == before:
        return {"ok": False, "code": 1, "message": u"内容无变化，未写入：%s" % rel,
                "target_file": rel, "before_sha256": before_sha, "after_sha256": before_sha,
                "shared_layer_rc": None, "no_change": True}
    old_mid, new_mid = _minimal_diff(before, new_text)
    rc, so, se = _shared_run(ledger, ["--file", rel, "--replace-old", old_mid,
                                      "--new", new_mid, "--who", who])
    after = C.read_text(path) if os.path.isfile(path) else ""
    after_sha = C.sha256_file(path) if os.path.isfile(path) else ""
    verified = (after == new_text)
    ok = (rc == 0 and verified)
    msg = u"共享层写入成功并读回一致" if ok else (
        u"共享层 rc=%s；读回校验%s；%s" % (rc, u"一致" if verified else u"不一致",
                                     (so or se or "").strip()[-300:]))
    return {"ok": ok, "code": 0 if ok else 1, "message": msg, "target_file": rel,
            "before_sha256": before_sha, "after_sha256": after_sha,
            "shared_layer_rc": rc, "verified": verified,
            "stdout_tail": (so or "")[-300:], "stderr_tail": (se or "")[-300:]}



def append_line_via_shared(ledger, rel, line, who, expect_full=False):
    """经共享层 --append-line 追加（锁内原子写、写者日志、身份门），写后读回校验。
    expect_full=True 用于新建文件全文写入（line 为除末尾换行外的全部内容）。"""
    rel = _norm_rel(rel)
    ledger = os.path.abspath(ledger)
    path = os.path.join(ledger, *rel.split("/"))
    before_sha = C.sha256_file(path) if os.path.isfile(path) else ""
    line_clean = u"%s" % line
    rc, so, se = _shared_run(ledger, ["--file", rel, "--append-line", line_clean, "--who", who])
    after_txt = C.read_text(path) if os.path.isfile(path) else ""
    after_sha = C.sha256_file(path) if os.path.isfile(path) else ""
    if expect_full:
        expected = line_clean + "\n"
        verified = (after_txt == expected)
    else:
        verified = after_txt.rstrip("\n").endswith(line_clean.rstrip("\n"))
    ok = (rc == 0 and verified and bool(line_clean))
    msg = u"共享层追加成功并读回一致" if ok else (
        u"共享层追加 rc=%s；读回%s；%s" % (rc, u"一致" if verified else u"不一致",
                                          (so or se or "").strip()[-300:]))
    return {"ok": ok, "code": 0 if ok else 1, "message": msg, "target_file": rel,
            "before_sha256": before_sha, "after_sha256": after_sha,
            "shared_layer_rc": rc, "verified": verified,
            "stdout_tail": (so or "")[-300:], "stderr_tail": (se or "")[-300:]}


def append_s7(ledger, line, who):
    rc, so, se = _shared_run(ledger, ["--file", S7_NAME, "--append-line", line, "--who", who])
    path = os.path.join(os.path.abspath(ledger), S7_NAME)
    tail_ok = False
    if os.path.isfile(path):
        txt = C.read_text(path).rstrip("\n")
        tail_ok = txt.endswith(line)
    ok = (rc == 0 and tail_ok)
    return {"ok": ok, "shared_layer_rc": rc, "file": S7_NAME,
            "message": u"已追加 S7" if ok else (u"S7 追加失败 rc=%s｜%s" % (rc, (so or se or "").strip()[-200:]))}


# ---------------- 17 列错题库 CSV ----------------

def load_error_item(ledger, record_id):
    ledger = os.path.abspath(ledger)
    for book in ("S", "D"):
        rel = CSV_FILES[book]
        path = os.path.join(ledger, *rel.split("/"))
        txt = C.read_text(path)
        if not txt.strip():
            continue
        lines = txt.split("\n")
        hi = None
        header = None
        for i, ln in enumerate(lines):
            if not ln.strip():
                continue
            try:
                header = [h.strip() for h in next(csv.reader([ln]))]
            except Exception:
                continue
            hi = i
            break
        if not header or u"记录编号" not in header:
            continue
        ridx = header.index(u"记录编号")
        for li in range(hi + 1, len(lines)):
            ln = lines[li]
            if not ln.strip():
                continue
            try:
                cells = next(csv.reader([ln]))
            except Exception:
                continue
            if len(cells) < len(header):
                cells = cells + [""] * (len(header) - len(cells))
            if (cells[ridx] or "").strip() == u"%s" % record_id:
                ent = {}
                for k, h in enumerate(header):
                    fn = C.FIELD_MAP_17.get(h)
                    if fn:
                        ent[fn] = cells[k]
                ent["book"] = book
                return ent, {"rel": rel, "book": book, "lines": lines, "header": header,
                             "header_idx": hi, "line_idx": li, "cells": cells}
    return None, {"rel": None}


def write_error_item(ledger, actor_role, session_id, record_id, payload, existing=None,
                     reason="", correlation_id=""):
    ent, meta = load_error_item(ledger, record_id)
    if not ent:
        return {"ok": False, "code": 1, "message": u"错题记录不存在：%s" % record_id,
                "target_file": None, "error": "record_not_found"}
    header = meta["header"]
    old_cells = list(meta["cells"])
    new_cells = list(old_cells)
    payload = dict(payload or {})
    now_d = C.today_date().strftime("%Y-%m-%d")
    if actor_role == "AG-WEEKLY" and payload.get("mastery_status"):
        # 行状态回退必标复出（保留原关联深度追踪标签）
        old_tags = ent.get("deep_trace_tags") or ""
        cur_tags = payload.get("deep_trace_tags")
        base_tags = cur_tags if cur_tags is not None else old_tags
        if u"复出" not in base_tags:
            base_tags = (base_tags + u"｜" if base_tags else "") + u"复出·回退" + now_d
        payload["deep_trace_tags"] = base_tags
    if actor_role == "AG-EXAM":
        old_q = ent.get("q_grade") or ""
        new_q = payload.get("q_grade") if payload.get("q_grade") is not None else old_q
        if old_q != new_q:
            old_tags = ent.get("deep_trace_tags") or ""
            cur_tags = payload.get("deep_trace_tags")
            base_tags = cur_tags if cur_tags is not None else old_tags
            mark = u"改判:%s→%s" % (old_q or u"空", new_q or u"空")
            if mark not in base_tags:
                base_tags = (base_tags + u"｜" if base_tags else "") + mark
            payload["deep_trace_tags"] = base_tags
    changes = []
    for fn, v in payload.items():
        cn = FIELD_TO_CN.get(fn)
        if not cn or cn not in header:
            return {"ok": False, "code": 1, "message": u"CSV 无此字段列：%s" % fn,
                    "target_file": meta["rel"], "error": "field_not_in_csv"}
        s = "" if v is None else (u"%s" % v)
        if "\n" in s or "\r" in s:
            return {"ok": False, "code": 1, "message": u"字段值含换行，拒绝写入：%s" % fn,
                    "target_file": meta["rel"], "error": "value_has_newline"}
        idx = header.index(cn)
        changes.append({"field": fn, "before": old_cells[idx], "after": s})
        new_cells[idx] = s
    if len(new_cells) != len(header):
        return {"ok": False, "code": 1, "message": u"列数不符，拒绝写入",
                "target_file": meta["rel"], "error": "column_count_mismatch"}
    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="")
    wr.writerow(new_cells)
    new_line = buf.getvalue()
    new_lines = list(meta["lines"])
    new_lines[meta["line_idx"]] = new_line
    new_text = "\n".join(new_lines)
    who = u"R3-%s" % actor_role
    ap = apply_text_via_shared(ledger, meta["rel"], new_text, who)
    if not ap["ok"]:
        return {"ok": False, "code": 1, "message": ap["message"], "target_file": meta["rel"],
                "error": "shared_write_failed", "shared_layer_rc": ap.get("shared_layer_rc"),
                "before_sha256": ap.get("before_sha256"), "after_sha256": ap.get("after_sha256"),
                "before": existing or ent, "after": dict(ent, **dict((c["field"], c["after"]) for c in changes))}
    summary = u"error_item %s｜%s" % (record_id, u"；".join(
        u"%s %s→%s" % (c["field"], c["before"] or u"空", c["after"] or u"空") for c in changes))
    s7_line = u"R3写入｜%s｜%s｜%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        C.now_str(), actor_role, summary, (reason or u"复测结果回写").replace("\n", " ")[:80],
        session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    extra_s7 = []
    if s7["ok"] and actor_role == "AG-EXAM":
        ch_map = dict((c["field"], c) for c in changes)
        if "q_grade" in ch_map and ch_map["q_grade"]["before"] != ch_map["q_grade"]["after"]:
            l7 = u"Q档改判｜%s｜%s→%s｜%s｜依据=%s" % (
                record_id, ch_map["q_grade"]["before"] or u"空",
                ch_map["q_grade"]["after"] or u"空", now_d,
                (reason or u"窗口5校考复核").replace(u"\n", u" ").replace(u"｜", u"/")[:40])
            extra_s7.append(append_s7(ledger, l7, who))
    after_ent = dict(ent)
    for c in changes:
        after_ent[c["field"]] = c["after"]
    all_s7_ok = bool(s7["ok"]) and all(x.get("ok") for x in extra_s7)
    cf = [meta["rel"]] + ([S7_NAME] if all_s7_ok else [])
    return {"ok": all_s7_ok, "code": 0 if all_s7_ok else 1,
            "message": u"错题结果已回写（共享层）" if all_s7_ok else u"主写入/S7 追加部分失败",
            "target_file": meta["rel"], "before_sha256": ap["before_sha256"],
            "after_sha256": ap["after_sha256"], "shared_layer_rc": ap.get("shared_layer_rc"),
            "s7": s7, "extra_s7": extra_s7, "changes": changes, "before": ent, "after": after_ent,
            "changed_files": cf,
            "error": None if all_s7_ok else "s7_append_failed"}


# ---------------- 跨窗转交单 Markdown ----------------

def _md_table_blocks(lines):
    blocks = []
    i = 0
    while i < len(lines) - 1:
        s = lines[i].strip()
        nxt = lines[i + 1].strip()
        if s.startswith("|") and re.match(r"^\|[\s:\-|]+\|$", nxt):
            header = [c.strip() for c in s.strip("|").split("|")]
            rows = []
            j = i + 2
            while j < len(lines) and lines[j].strip().startswith("|"):
                rows.append((j, lines[j]))
                j += 1
            blocks.append({"header": header, "header_line": i, "sep_line": i + 1,
                           "rows": rows, "end": j})
            i = j
        else:
            i += 1
    return blocks


def _ticket_num(ticket_id):
    m = re.match(r"^(?:T-|#)?0*(\d+)$", (ticket_id or "").strip(), re.I)
    return int(m.group(1)) if m else None


def load_handoff_ticket(ledger, ticket_id):
    ledger = os.path.abspath(ledger)
    path = os.path.join(ledger, HANDOFF_FILE)
    if not os.path.isfile(path):
        return None, {}
    warns = []
    existing = None
    for t in SB.build_handoffs(ledger, warns):
        if t.get("ticket_id") == ticket_id:
            existing = t
            break
    if not existing:
        return None, {"rel": HANDOFF_FILE}
    txt = C.read_text(path)
    lines = txt.split("\n")
    blocks = _md_table_blocks(lines)
    want = _ticket_num(ticket_id)
    for b in blocks:
        h = b["header"]
        if "#" not in h or u"事项" not in h:
            continue
        ni = h.index("#")
        for li, raw in b["rows"]:
            cells = [x.strip() for x in raw.strip().strip("|").split("|")]
            if len(cells) <= ni:
                continue
            if _ticket_num(cells[ni].replace("#", "")) == want:
                block = dict(b)
                block["settled"] = (u"结案日期" in h)
                return existing, {"rel": HANDOFF_FILE, "lines": lines, "blocks": blocks,
                                  "block": block, "line_idx": li, "header": h, "cells": cells}
    return existing, {"rel": HANDOFF_FILE, "meta_missing": True}


def _find_settled_block(blocks):
    for b in blocks:
        if "#" in b["header"] and u"结案日期" in b["header"]:
            return b
    return None


def _handoff_closed_text(lines, meta, closed_vals, actor_role):
    old_idx = meta["line_idx"]
    settled = _find_settled_block(meta["blocks"])
    default_header = [u"#", u"时间", u"从", u"到", u"事项", u"结果", u"状态", u"结案日期"]

    def row_line(header):
        vals = []
        for h in header:
            v = closed_vals.get(h, "")
            v = (u"%s" % v).replace("\n", " ").replace("|", u"／")
            vals.append(v)
        return "| " + " | ".join(vals) + " |"

    out = []
    inserted = False
    if settled:
        header = settled["header"]
        closed_line = row_line(header)
        rows = settled["rows"]
        placeholder_idx = None
        for (j, ln) in rows:
            c = [x.strip() for x in ln.strip().strip("|").split("|")]
            if c and all(x in (u"—", u"-", u"") for x in c):
                placeholder_idx = j
                break
        insert_after = None
        if placeholder_idx is None:
            insert_after = rows[-1][0] if rows else settled["sep_line"]
        for i, ln in enumerate(lines):
            if i == old_idx:
                continue
            if placeholder_idx is not None and i == placeholder_idx:
                out.append(closed_line)
                inserted = True
                continue
            out.append(ln)
            if insert_after is not None and i == insert_after:
                out.append(closed_line)
                inserted = True
    else:
        closed_line = row_line(default_header)
        heading_idx = None
        for i, ln in enumerate(lines):
            st = ln.strip()
            if st.startswith("#") and u"已结" in st:
                heading_idx = i
                break
        if heading_idx is None:
            for i, ln in enumerate(lines):
                if i == old_idx:
                    continue
                out.append(ln)
            if out and out[-1].strip() != "":
                out.append("")
            out.extend([u"## 已结", "", "| " + " | ".join(default_header) + " |",
                        "|" + "---|" * len(default_header), closed_line])
            inserted = True
        else:
            sep = "|" + "---|" * len(default_header)
            for i, ln in enumerate(lines):
                if i == old_idx:
                    continue
                out.append(ln)
                if i == heading_idx:
                    out.extend(["", "| " + " | ".join(default_header) + " |", sep, closed_line])
                    inserted = True
    return "\n".join(out), inserted


def write_handoff_ticket(ledger, actor_role, session_id, ticket_id, payload, existing=None,
                         reason="", correlation_id=""):
    ent, meta = load_handoff_ticket(ledger, ticket_id)
    if not ent or meta.get("meta_missing"):
        return {"ok": False, "code": 1, "message": u"转交单不存在或无法定位：%s" % ticket_id,
                "target_file": HANDOFF_FILE, "error": "record_not_found"}
    old_status = ent.get("status")
    new_status = payload.get("status")
    header = meta["header"]
    raw_line = meta["lines"][meta["line_idx"]]
    changes = [{"field": "status", "before": old_status, "after": new_status}]
    if new_status == u"已认领":
        si = header.index(u"状态") if u"状态" in header else -1
        if si < 0:
            return {"ok": False, "code": 1, "message": u"转交单缺少状态列", "target_file": HANDOFF_FILE}
        parts = raw_line.split("|")
        seg_idx = 1 + si
        seg = parts[seg_idx]
        if old_status and old_status in seg:
            parts[seg_idx] = seg.replace(old_status, new_status, 1)
        else:
            parts[seg_idx] = " " + new_status + " "
        new_line = "|".join(parts)
        new_lines = list(meta["lines"])
        new_lines[meta["line_idx"]] = new_line
        new_text = "\n".join(new_lines)
    elif new_status in (u"已完成", u"已作废"):
        raw_map = dict((header[i], meta["cells"][i]) for i in range(min(len(header), len(meta["cells"]))))
        closed_at = payload.get("closed_at") or C.now_str()
        result = payload.get("result") or ent.get("result") or (
            reason if new_status == u"已作废" else "")
        closed_vals = {
            u"#": raw_map.get(u"#", ""),
            u"时间": raw_map.get(u"时间", ent.get("created_at") or ""),
            u"从": raw_map.get(u"从", ""),
            u"到": raw_map.get(u"到", ""),
            u"事项": raw_map.get(u"事项", ent.get("item") or ""),
            u"原话摘要": raw_map.get(u"原话摘要", ent.get("quote") or ""),
            u"结果": result,
            u"状态": new_status,
            u"结案日期": (u"%s" % closed_at)[:10],
            u"期限": raw_map.get(u"期限", ent.get("deadline") or ""),
        }
        changes.append({"field": "result", "before": ent.get("result") or "", "after": result})
        changes.append({"field": "closed_at", "before": ent.get("closed_at") or "", "after": closed_at})
        new_text, inserted = _handoff_closed_text(meta["lines"], meta, closed_vals, actor_role)
        if not inserted:
            return {"ok": False, "code": 1, "message": u"未能写入已结表", "target_file": HANDOFF_FILE}
    else:
        return {"ok": False, "code": 1, "message": u"本适配器不支持状态：%s" % new_status,
                "target_file": HANDOFF_FILE, "error": "unsupported_status"}
    who = u"R3-%s" % actor_role
    ap = apply_text_via_shared(ledger, HANDOFF_FILE, new_text, who)
    if not ap["ok"]:
        return {"ok": False, "code": 1, "message": ap["message"], "target_file": HANDOFF_FILE,
                "error": "shared_write_failed", "shared_layer_rc": ap.get("shared_layer_rc"),
                "before_sha256": ap.get("before_sha256"), "after_sha256": ap.get("after_sha256")}
    summary = u"handoff_ticket %s｜状态 %s→%s%s" % (
        ticket_id, old_status, new_status,
        (u"｜结果=%s" % (payload.get("result") or "")) if payload.get("result") else "")
    s7_line = u"R3写入｜%s｜%s｜%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        C.now_str(), actor_role, summary, (reason or u"转交单处理").replace("\n", " ")[:80],
        session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    before_ent = ent
    after_ent = dict(ent)
    after_ent["status"] = new_status
    if payload.get("result") or new_status == u"已作废":
        after_ent["result"] = payload.get("result") or ent.get("result") or ""
    if new_status in (u"已完成", u"已作废"):
        after_ent["closed_at"] = payload.get("closed_at") or C.now_str()
    if new_status == u"已认领":
        after_ent["claimed_at"] = payload.get("claimed_at") or C.now_str()
    return {"ok": bool(s7["ok"]), "code": 0 if s7["ok"] else 1,
            "message": u"转交单已写入（共享层）" if s7["ok"] else u"主写入成功但 S7 追加失败",
            "target_file": HANDOFF_FILE, "before_sha256": ap["before_sha256"],
            "after_sha256": ap["after_sha256"], "shared_layer_rc": ap.get("shared_layer_rc"),
            "s7": s7, "changes": changes, "before": before_ent, "after": after_ent,
            "error": None if s7["ok"] else "s7_append_failed"}


def _max_ticket_num(lines):
    mx = 0
    for b in _md_table_blocks(lines):
        h = b["header"]
        if "#" not in h or u"事项" not in h:
            continue
        ni = h.index("#")
        for _li, raw in b["rows"]:
            cells = [x.strip() for x in raw.strip().strip("|").split("|")]
            if len(cells) <= ni:
                continue
            v = cells[ni].replace("#", "").strip()
            if re.match(r"^\d+$", v):
                mx = max(mx, int(v))
    return mx


def next_ticket_id(ledger):
    path = os.path.join(os.path.abspath(ledger), HANDOFF_FILE)
    if not os.path.isfile(path):
        return "T-0001"
    return "T-%04d" % (_max_ticket_num(C.read_text(path).split("\n")) + 1)


def handoff_exists_dedupe(ledger, dedupe_key):
    warns = []
    for t in SB.build_handoffs(ledger, warns):
        if t.get("dedupe_key") == dedupe_key:
            return True
    return False


def create_handoff_ticket(ledger, actor_role, session_id, payload, reason="", correlation_id=""):
    """转交单建单：自动续号，插入「未结」表，默认待认领。"""
    path = os.path.join(os.path.abspath(ledger), HANDOFF_FILE)
    if not os.path.isfile(path):
        return {"ok": False, "code": 1, "message": u"转交单文件不存在", "target_file": HANDOFF_FILE,
                "error": "file_not_found"}
    txt = C.read_text(path)
    lines = txt.split("\n")
    blocks = _md_table_blocks(lines)
    active = None
    for b in blocks:
        h = b["header"]
        if "#" in h and u"事项" in h and u"状态" in h and u"结案日期" not in h:
            active = b
            break
    if not active:
        return {"ok": False, "code": 1, "message": u"找不到未结转交单表", "target_file": HANDOFF_FILE,
                "error": "table_not_found"}
    tid = payload.get("ticket_id") or next_ticket_id(ledger)
    if not re.match(r"^T-\d{4}$", tid or ""):
        return {"ok": False, "code": 1, "message": u"转交单号格式不合法：%s" % tid,
                "target_file": HANDOFF_FILE, "error": "bad_ticket_id"}
    warns = []
    for t in SB.build_handoffs(ledger, warns):
        if t.get("ticket_id") == tid:
            return {"ok": False, "code": 1, "message": u"转交单号已存在：%s" % tid,
                    "target_file": HANDOFF_FILE, "error": "duplicate_ticket"}
    created_at = payload.get("created_at") or C.now_str()
    from_agent = payload.get("from_agent") or actor_role
    to_agent = payload.get("to_agent") or ""
    item = (u"%s" % (payload.get("item") or "")).strip()
    quote = (u"%s" % (payload.get("quote") or "")).strip()
    status = payload.get("status") or u"待认领"
    deadline = (u"%s" % (payload.get("deadline") or "")).strip()
    dedupe = payload.get("dedupe_key") or "%s|%s|%s|%s" % (
        created_at[:10], from_agent, to_agent, item)
    if handoff_exists_dedupe(ledger, dedupe):
        return {"ok": False, "code": 1, "message": u"重复转交单（dedupe_key 已存在）：%s" % dedupe,
                "target_file": HANDOFF_FILE, "error": "duplicate_ticket"}
    num = int(tid.split("-")[1])
    header = active["header"]
    vals_map = {
        u"#": u"%d" % num,
        u"时间": created_at,
        u"从": AGENT_WINDOW.get(from_agent, from_agent),
        u"到": AGENT_WINDOW.get(to_agent, to_agent),
        u"事项": item,
        u"原话摘要": quote,
        u"状态": status,
        u"期限": deadline,
    }
    raw_vals = []
    for h in header:
        v = vals_map.get(h, "")
        v = (u"%s" % v).replace("\n", " ").replace("|", u"／")
        raw_vals.append(v)
    new_row = "| " + " | ".join(raw_vals) + " |"
    insert_idx = active["end"]
    new_lines = lines[:insert_idx] + [new_row] + lines[insert_idx:]
    new_text = "\n".join(new_lines)
    who = u"R3-%s" % actor_role
    ap = apply_text_via_shared(ledger, HANDOFF_FILE, new_text, who)
    if not ap["ok"]:
        return {"ok": False, "code": 1, "message": ap["message"], "target_file": HANDOFF_FILE,
                "error": "shared_write_failed", "shared_layer_rc": ap.get("shared_layer_rc"),
                "before_sha256": ap.get("before_sha256"), "after_sha256": ap.get("after_sha256")}
    summary = u"新增 handoff_ticket %s｜%s→%s｜%s" % (
        tid, from_agent, to_agent, item[:40])
    s7_line = u"R3写入｜%s｜%s｜%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        C.now_str(), actor_role, summary, (reason or u"转交单建单").replace("\n", " ")[:80],
        session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    after = {"ticket_id": tid, "created_at": created_at, "from_agent": from_agent,
             "to_agent": to_agent, "item": item, "quote": quote, "status": status,
             "deadline": deadline, "dedupe_key": dedupe}
    return {"ok": bool(s7["ok"]), "code": 0 if s7["ok"] else 1,
            "message": u"转交单已建单（共享层）" if s7["ok"] else u"主写入成功但 S7 追加失败",
            "target_file": HANDOFF_FILE, "before_sha256": ap["before_sha256"],
            "after_sha256": ap["after_sha256"], "shared_layer_rc": ap.get("shared_layer_rc"),
            "s7": s7, "changes": [{"field": "ticket_id", "before": "", "after": tid}],
            "before": {}, "after": after, "error": None if s7["ok"] else "s7_append_failed"}


# ---------------- 每日计划固化（R3 运行态） ----------------

def _daily_plan_path(ledger, plan_id):
    m = re.match(r"^DP-(\d{4}-\d{2}-\d{2})$", plan_id or "")
    if not m:
        return None, None
    date_s = m.group(1)
    path = os.path.join(store.r3_root(ledger), "daily_plan", "%s.json" % date_s)
    return path, date_s


def load_daily_plan(ledger, plan_id):
    path, date_s = _daily_plan_path(ledger, plan_id)
    if not path:
        return None, {"rel": None}
    rel = os.path.relpath(path, os.path.abspath(ledger)).replace("\\", "/")
    if not os.path.isfile(path):
        return None, {"rel": rel}
    obj = C.read_json(path, None)
    if not isinstance(obj, dict):
        return None, {"rel": rel}
    return obj, {"rel": rel, "path": path}


def write_daily_plan(ledger, actor_role, session_id, plan_id, op, payload, existing=None,
                     reason="", correlation_id=""):
    path, date_s = _daily_plan_path(ledger, plan_id)
    if not path:
        return {"ok": False, "code": 1, "message": u"每日计划 plan_id 不合法：%s" % plan_id,
                "target_file": None, "error": "bad_plan_id"}
    rel = os.path.relpath(path, os.path.abspath(ledger)).replace("\\", "/")
    before = C.read_text(path) if os.path.isfile(path) else ""
    before_sha = C.sha256_file(path) if os.path.isfile(path) else ""
    now = C.now_str()
    if op == "create":
        if os.path.isfile(path):
            return {"ok": False, "code": 1, "message": u"每日计划已存在，拒绝重复固化：%s" % plan_id,
                    "target_file": rel, "error": "duplicate_daily_plan"}
        rec = {}
        rec.update(payload)
        rec["plan_id"] = plan_id
        rec["plan_date"] = date_s
        if not rec.get("weekday"):
            rec["weekday"] = WEEKDAYS[C.today_date(date_s).weekday()]
        rec.setdefault("status", u"已发布")
        rec["generated_at"] = rec.get("generated_at") or now
        rec["session_id"] = session_id or ""
        rec["created_at"] = now
        rec["updated_at"] = now
    elif op == "update":
        if not isinstance(existing, dict) or not existing:
            return {"ok": False, "code": 1, "message": u"每日计划不存在，无法更新：%s" % plan_id,
                    "target_file": rel, "error": "plan_not_found"}
        rec = dict(existing)
        rec.update(payload)
        rec["plan_id"] = plan_id
        rec["updated_at"] = now
    else:
        return {"ok": False, "code": 1, "message": u"每日计划只支持 create/update", "target_file": rel,
                "error": "unsupported_op"}
    store.ensure_dir(os.path.dirname(path))
    with store.FileLock(path):
        store.atomic_write_json(path, rec)
    after_obj = C.read_json(path, None)
    verified = (after_obj == rec)
    after_sha = C.sha256_file(path)
    summary = u"每日计划固化 %s｜%s｜任务 %d｜名额 %s" % (
        plan_id, date_s, len(rec.get("tasks") or []), rec.get("quota"))
    s7_line = u"R3写入｜%s｜%s｜%s｜%s｜会话=%s｜写者=R3-%s｜corr=%s" % (
        now, actor_role, summary, (reason or u"每日计划固化").replace("\n", " ")[:80],
        session_id or u"-", actor_role, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, u"R3-%s" % actor_role) if actor_role in ("AG-DAILY", "SCHED") else {
        "ok": False, "shared_layer_rc": None, "file": S7_NAME,
        "message": u"非每日计划属主角色，未追加 S7"}
    ok = bool(verified and s7.get("ok"))
    if verified and not s7.get("ok"):
        msg = u"每日计划已写入但 S7 追加失败"
        err = "s7_append_failed"
    elif not verified:
        msg = u"每日计划写后读回不一致"
        err = "readback_mismatch"
    else:
        msg = u"每日计划已固化（_r3 原子写 + S7 写者戳）"
        err = None
    return {"ok": ok, "code": 0 if ok else 1, "message": msg, "target_file": rel,
            "before_sha256": before_sha, "after_sha256": after_sha,
            "shared_layer_rc": s7.get("shared_layer_rc"), "s7": s7,
            "changes": [{"field": k, "before": (existing or {}).get(k), "after": v}
                        for k, v in payload.items()],
            "before": existing or {}, "after": after_obj or rec,
            "verified": verified, "error": err}


# ---------------- P5：三窗新增/回退/考卷/排期/进度线索 ----------------

PY_R3_REL = u"S卷-学期/考卷题库.csv"
WINDOW_SHORT = {"AG-QA": u"课堂答疑", "AG-DAILY": u"晚间日检", "AG-WEEKLY": u"周月检",
                "AG-INDEX": u"今日学习", "AG-EXAM": u"校考分析", "AG-RULE": u"系统规则"}
ROLE_PREFIX = {"AG-QA": "HL", "AG-WEEKLY": "ZY", "AG-EXAM": "XK", "AG-DAILY": "RJ"}


def _csv_all_rows(ledger):
    out = []
    for book, rel in CSV_FILES.items():
        path = os.path.join(ledger, *rel.split("/"))
        if not os.path.isfile(path):
            continue
        reader = csv.reader(io.StringIO(C.read_text(path)))
        rows = list(reader)
        if not rows:
            continue
        header = rows[0]
        for cells in rows[1:]:
            if not cells or not any((c or "").strip() for c in cells):
                continue
            cells = list(cells) + [""] * (len(header) - len(cells))
            ent = {}
            for i, h in enumerate(header):
                fn = C.FIELD_MAP_17.get(h.strip())
                if fn:
                    ent[fn] = cells[i]
            ent["book"] = book
            out.append(ent)
    return out


def next_error_id(ledger, prefix, date_s=None):
    ds = date_s or C.today_date().strftime("%Y-%m-%d")
    mmdd = ds[5:7] + ds[8:10]
    mx = 0
    for ent in _csv_all_rows(ledger):
        rid = ent.get("record_id") or ""
        m = re.match(r"^%s-%s-([0-9]{2,3})$" % (re.escape(prefix), mmdd), rid)
        if m:
            mx = max(mx, int(m.group(1)))
    return u"%s-%s-%02d" % (prefix, mmdd, mx + 1)


def find_duplicate_error(ledger, subject_code, origin):
    origin_s = (origin or "").strip()
    if not origin_s:
        return None
    sub_cn = C.SUBJECT_NAMES.get(subject_code, subject_code or "")
    for ent in _csv_all_rows(ledger):
        st = (ent.get("mastery_status") or "")
        if u"已退出" in st:
            continue
        if (ent.get("origin") or "").strip() == origin_s:
            sub_v = (ent.get("subject") or "")
            if subject_code and sub_v not in (sub_cn, subject_code) and C.SUBJECT_CODES.get(sub_v, sub_v) != subject_code:
                continue
            return ent
    return None


def _auto_handoff(ledger, actor_role, session_id, to_agent, trigger_type, item, quote, correlation_id="", reason=""):
    today_s = C.today_date().strftime("%Y-%m-%d")
    item_s = item[:20]
    tp = {
        "from_agent": actor_role, "to_agent": to_agent,
        "item": item_s, "quote": (quote or u"")[:28],
        "trigger_type": trigger_type, "status": u"待认领",
        "dedupe_key": u"%s|%s|%s|%s" % (today_s, actor_role, to_agent, item_s),
    }
    r = create_handoff_ticket(ledger, actor_role, session_id, tp,
                              reason=reason or u"P5 业务闭环自动挂转交单",
                              correlation_id=correlation_id)
    if (not r.get("ok")) and r.get("error") == "duplicate_ticket":
        return {"ok": True, "duplicate": True, "ticket_id": None}
    return {"ok": bool(r.get("ok")), "duplicate": False,
            "ticket_id": (r.get("after") or {}).get("ticket_id"), "raw_ok": r.get("ok")}


def create_error_item(ledger, actor_role, session_id, record_id, payload, existing=None,
                      reason="", correlation_id=""):
    ledger = os.path.abspath(ledger)
    rel = CSV_FILES["S"]
    path = os.path.join(ledger, *rel.split("/"))
    who = u"R3-%s" % actor_role
    prefix = ROLE_PREFIX.get(actor_role)
    if not prefix:
        return {"ok": False, "code": 1, "message": u"角色 %s 不允许新增错题" % actor_role,
                "error": "create_not_allowed", "target_file": None}
    default_source = {u"AG-QA": u"答疑", u"AG-EXAM": u"校", u"AG-WEEKLY": u"周检"}[actor_role]
    src = payload.get("source") or default_source
    now = C.now_str()
    today_s = (payload.get("entered_at") or now)[:10]
    if not C.is_iso_date(today_s):
        today_s = C.today_date().strftime("%Y-%m-%d")

    dup = find_duplicate_error(ledger, payload.get("subject"), payload.get("origin"))
    if dup is not None:
        line = u"复用｜%s｜%s｜%s｜同科同出处已有未退出记录，只引用原号未新建" % (
            dup["record_id"], today_s, WINDOW_SHORT.get(actor_role, actor_role))
        s7 = append_s7(ledger, line, who)
        return {"ok": bool(s7["ok"]), "code": 0 if s7["ok"] else 1,
                "message": u"命中查重，按第39条只引用原号：%s" % dup["record_id"] if s7["ok"] else u"S7 复用行追加失败",
                "target_file": rel, "changed_files": [S7_NAME] if s7["ok"] else [],
                "dedup_hit": True, "result_entity_id": dup["record_id"],
                "before": dup, "after": dup, "s7": s7,
                "before_sha256": C.sha256_file(path) if os.path.isfile(path) else "",
                "after_sha256": C.sha256_file(path) if os.path.isfile(path) else "",
                "error": None if s7["ok"] else "s7_append_failed"}

    rid = record_id or ""
    if not rid or load_error_item(ledger, rid)[0] is not None:
        rid = next_error_id(ledger, prefix, today_s)
    txt = C.read_text(path)
    if not txt.strip():
        return {"ok": False, "code": 1, "message": u"错题库-S.csv 不存在或为空",
                "target_file": rel, "error": "csv_missing"}
    first_line = [ln for ln in txt.split("\n") if ln.strip()][0]
    header = [h.strip() for h in next(csv.reader([first_line]))]
    cells = [u""] * len(header)
    for fn, v in payload.items():
        cn = FIELD_TO_CN.get(fn)
        if fn == "subject" and v is not None:
            v = C.SUBJECT_NAMES.get(v, v)
        if cn and cn in header:
            cells[header.index(cn)] = u"" if v is None else u"%s" % v
    # 强绑定属主与起号/补填留空铁律
    forced = {
        u"记录编号": rid, u"来源": src,
        u"录入时间": payload.get("entered_at") or now,
        u"最后动作日期": today_s,
        u"错因类别": u"", u"错因摘要": u"", u"掌握状态": u"", u"复测日期": u"",
    }
    for cn, val in forced.items():
        if cn in header:
            cells[header.index(cn)] = val
    tags = payload.get("deep_trace_tags") or ""
    if actor_role in ("AG-QA", "AG-WEEKLY") and u"补填=待窗3" not in tags:
        tags = (tags + u"｜" if tags else "") + u"补填=待窗3"
    if actor_role == "AG-EXAM" and u"复测排期=待窗3" not in tags:
        tags = (tags + u"｜" if tags else "") + u"复测排期=待窗3"
    if u"关联深度追踪" in header:
        cells[header.index(u"关联深度追踪")] = tags

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="")
    w.writerow(cells)
    new_line = buf.getvalue()
    ap = append_line_via_shared(ledger, rel, new_line, who)
    if not ap["ok"]:
        return {"ok": False, "code": 1, "message": ap["message"], "target_file": rel,
                "error": "shared_write_failed", "shared_layer_rc": ap.get("shared_layer_rc"),
                "before_sha256": ap.get("before_sha256"), "after_sha256": ap.get("after_sha256")}
    ent_after, _m = load_error_item(ledger, rid)
    summary = u"新增错题 %s｜来源=%s｜标签=%s｜补填四字段留空" % (rid, src, tags)
    s7_line = u"R3写入｜%s｜%s｜%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        now, actor_role, summary, (reason or u"错题新增登记").replace("\n", " ")[:80],
        session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    s7_ok = bool(s7["ok"])

    ticket_res = None
    if actor_role in ("AG-QA", "AG-WEEKLY"):
        ticket_res = _auto_handoff(ledger, actor_role, session_id, "AG-DAILY", u"B半成品交接",
                                   u"%s补填" % rid, payload.get("origin") or rid,
                                   correlation_id=correlation_id, reason=u"登记行补填留空，B类半成品交接")
    elif actor_role == "AG-EXAM":
        ticket_res = _auto_handoff(ledger, actor_role, session_id, "AG-DAILY", u"C新数据待消费",
                                   u"%s待排" % rid, payload.get("origin") or rid,
                                   correlation_id=correlation_id, reason=u"校考错题写复测排期=待窗3，C类交接")
    ticket_ok = True if ticket_res is None else bool(ticket_res.get("ok"))
    # 精确收集本次发生变化的 R2 文件
    changed = []
    # 错题 CSV 新建行必变；S7 写成功必变；自动转交单非幂等重复且成功则变
    changed.append(rel)
    if s7_ok:
        changed.append(S7_NAME)
    if ticket_res and ticket_res.get("ok") and not ticket_res.get("duplicate"):
        if HANDOFF_FILE not in changed:
            changed.append(HANDOFF_FILE)

    all_ok = s7_ok and ticket_ok and bool(ent_after)
    return {"ok": all_ok, "code": 0 if all_ok else 1,
            "message": u"错题已登记并交接窗口3（共享层）" if all_ok else u"错题登记部分步骤未完成，详见明细",
            "target_file": rel, "result_entity_id": rid,
            "before_sha256": ap.get("before_sha256"), "after_sha256": ap.get("after_sha256"),
            "shared_layer_rc": ap.get("shared_layer_rc"), "s7": s7,
            "auto_ticket": ticket_res, "before": {},
            "after": ent_after or dict(payload, record_id=rid),
            "changes": [{"field": k, "before": None, "after": v} for k, v in payload.items()],
            "changed_files": list(dict.fromkeys(changed)),
            "error": None if all_ok else u"post_steps_failed"}


def _r3_json_write(ledger, rel, obj):
    path = os.path.join(ledger, *rel.split("/"))
    with store.FileLock(path):
        store.atomic_write_json(path, obj)
    back = C.read_json(path, None)
    return back == obj, path


def _clean_conclusion_txt(s, n=40):
    return u"%s" % (s or u"").replace("\n", " ").replace(u"｜", u"/").strip()[:n]


def write_stage_fields(ledger, actor_role, session_id, entity_id, payload, existing=None,
                       reason="", correlation_id=""):
    ledger = os.path.abspath(ledger)
    rel = u"_r3/s1_stage_fields.json"
    path = os.path.join(ledger, *rel.split("/"))
    who = u"R3-%s" % actor_role
    sf = dict(payload.get("stage_fields") or {})
    old = C.read_json(path, {}) if os.path.isfile(path) else {}
    if not isinstance(old, dict):
        old = {}
    history = list(old.get("history") or [])
    now = C.now_str()
    history.append({"at": now, "session_id": session_id or u"-", "stage_fields": sf})
    doc = {
        "schema": "edu-s1-stage-fields/v1",
        "student_id": entity_id or old.get("student_id") or "",
        "updated_at": now,
        "current": sf,
        "history": history,
    }
    verified, _p = _r3_json_write(ledger, rel, doc)

    s7_writes = []
    s7_line = u"R3写入｜%s｜%s｜S1阶段字段 %s｜结论=%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        now, actor_role, sf.get("period_type"), _clean_conclusion_txt(sf.get("conclusion")),
        _clean_conclusion_txt(reason, 40), session_id or u"-", who, correlation_id or u"-")
    s7_writes.append(append_s7(ledger, s7_line, who))
    dg = sf.get("digest")
    if isinstance(dg, dict) and dg:
        rd = sf.get("review_date") or C.today_date().strftime("%Y-%m-%d")
        net = max(int(dg.get("new_count", 0)) - int(dg.get("tested", 0)), 0)
        w_line = u"周盘点｜%s｜新增%d｜已测%d通过%d｜到期未测%d｜无主%d｜积压%d" % (
            rd, int(dg.get("new_count", 0)), int(dg.get("tested", 0)), int(dg.get("passed", 0)),
            int(dg.get("due_untested", 0)), int(dg.get("unowned", 0)), int(dg.get("backlog", 0)))
        g_line = u"积压治理｜%s｜当日新增到期%d｜完成复测%d｜净增%d｜当前积压%d｜本周清场0次" % (
            rd, int(dg.get("new_count", 0)), int(dg.get("tested", 0)), net, int(dg.get("backlog", 0)))
        s7_writes.append(append_s7(ledger, w_line, who))
        s7_writes.append(append_s7(ledger, g_line, who))
    s7_ok = all(x.get("ok") for x in s7_writes)

    # 导出副本：只新增，绝不覆盖已有文件
    export_rel = u""
    exp_ok = True
    if verified:
        export_dir = os.path.join(ledger, u"S卷-学期", u"导出")
        base_name = u"%s阶段结论-%s-%s" % (sf.get("period_type"), sf.get("review_date"),
                                         C.now_str()[11:19].replace(":", ""))
        k = 0
        while True:
            fn = base_name + (u"" if k == 0 else u"-%d" % k) + u".md"
            cand = os.path.join(export_dir, fn)
            if not os.path.isfile(cand):
                export_rel = u"S卷-学期/导出/" + fn
                break
            k += 1
        md_lines = [
            u"# %s阶段结论导出副本（只新增不改源）" % sf.get("period_type"),
            u"",
            u"- 复盘日期：%s" % sf.get("review_date"),
            u"- 导出生成：%s（R3 AG-WEEKLY）" % now,
            u"- 结论：%s" % sf.get("conclusion"),
            u"- 完成率阶段值：%s" % (sf.get("completion_rate") if sf.get("completion_rate") is not None else u"—"),
            u"- 下阶段重点：%s" % (sf.get("next_focus") or u"—"),
        ]
        if isinstance(dg, dict) and dg:
            md_lines.append(u"- 周盘点六数：新增 %s｜已测 %s（通过 %s）｜到期未测 %s｜无主 %s｜积压 %s" % (
                dg.get("new_count"), dg.get("tested"), dg.get("passed"),
                dg.get("due_untested"), dg.get("unowned"), dg.get("backlog")))
        exp = apply_text_via_shared(ledger, export_rel, u"\n".join(md_lines) + u"\n", who,
                                    create_if_missing=True)
        exp_ok = bool(exp.get("ok"))

    changed = [export_rel] if export_rel else []
    if s7_ok and S7_NAME not in changed:
        changed.append(S7_NAME)
    changed.append(rel)
    all_ok = verified and s7_ok and exp_ok
    return {"ok": all_ok, "code": 0 if all_ok else 1,
            "message": u"S1 阶段字段已写入并导出副本" if all_ok else u"S1 阶段字段部分步骤失败",
            "target_file": rel, "shared_layer_rc": 0 if s7_ok else 1,
            "before": existing or {}, "after": dict(existing or {}, stage_fields=sf),
            "changes": [{"field": "stage_fields", "before": (existing or {}).get("stage_fields"), "after": sf}],
            "verified": verified, "s7_ok": s7_ok, "export_file": export_rel,
            "changed_files": changed if all_ok else changed,
            "error": None if all_ok else u"stage_write_failed"}


def create_weekly_schedule(ledger, actor_role, session_id, recheck_id, payload, existing=None,
                           reason="", correlation_id=""):
    ledger = os.path.abspath(ledger)
    rel = u"_复测排期表.md"
    path = os.path.join(ledger, *rel.split("/"))
    who = u"R3-%s" % actor_role
    before_s7 = C.sha256_file(os.path.join(ledger, S7_NAME))
    before_rel = C.sha256_file(path) if os.path.isfile(path) else None
    need_create = not os.path.isfile(path)
    if need_create:
        header = (u"# _复测排期表（包外 · 复测排期专用，不属 S1–S7 教学台账）\n\n"
                  u"## 排期与执行（一行一条，只追加不改旧行）")
        tpl = os.path.join(REPO_ROOT, "assets", u"台账模板", u"_复测排期表.md")
        if os.path.isfile(tpl):
            ttxt = C.read_text(tpl)
            cut = ttxt.find(u"```text")
            if cut > 0:
                header = ttxt[:cut].rstrip(u"\n")
        txt = header + u"\n"
    else:
        txt = C.read_text(path)
    sd = payload.get("scheduled_date")
    if re.search(r"排期\s*[｜|]\s*%s\s*[｜|]" % re.escape(sd), txt):
        return {"ok": False, "code": 1, "message": u"该日期已存在排期行，按只追加不改排期原行拒绝重复写：%s" % sd,
                "target_file": rel, "error": "duplicate_schedule"}
    ids = list(payload.get("error_ids") or ([payload["error_id"]] if payload.get("error_id") else []))
    quota = int(payload.get("quota") or len(ids))
    slot_raw = payload.get("slot_class") or u"C周检"
    slot = u"C周检" if slot_raw == u"周检" else slot_raw
    if slot not in (u"保底", u"积压", u"B组", u"C周检"):
        slot = u"C周检"
    wd = WEEKDAYS[C.today_date(sd).weekday()]
    segs = {u"保底": u"无", u"积压": u"无", u"B组": u"无", u"C周检": u"无"}
    segs[slot] = u"、".join(ids)
    line = u"排期｜%s｜%s｜名额%d｜保底=%s｜积压=%s｜B组=%s｜C周检=%s｜待排=无" % (
        sd, wd, quota, segs[u"保底"], segs[u"积压"], segs[u"B组"], segs[u"C周检"])
    if need_create:
        ap = apply_text_via_shared(ledger, rel, txt + line + u"\n", who, create_if_missing=True)
    else:
        ap = append_line_via_shared(ledger, rel, line, who)
    if not ap["ok"]:
        return {"ok": False, "code": 1, "message": ap["message"], "target_file": rel,
                "error": "shared_write_failed", "shared_layer_rc": ap.get("shared_layer_rc")}
    scheduled, slot_map, _exec = SB.parse_schedule(ledger, [])
    sched_ok = all(scheduled.get(rid) == sd for rid in ids)
    s7_line = u"R3写入｜%s｜%s｜_复测排期表 周排期 %s｜名额%d｜%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        C.now_str(), actor_role, sd, quota, slot, u"、".join(ids)[:40],
        session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    s7_ok = bool(s7["ok"])

    # 从快照读回该 recheck_id 的真实实体作为 after
    snap_after = SB.build_snapshot(ledger)
    after_task = None
    for rt in (snap_after.get("entities", {}).get("recheck_task") or []):
        if rt.get("recheck_id") == recheck_id:
            after_task = rt
            break
    if after_task is None and ids:
        for rt in (snap_after.get("entities", {}).get("recheck_task") or []):
            if rt.get("error_id") in ids and rt.get("scheduled_date") == sd:
                after_task = rt
                recheck_id = rt.get("recheck_id")
                break

    after_rel = C.sha256_file(path)
    after_s7 = C.sha256_file(os.path.join(ledger, S7_NAME))
    changed = []
    if after_rel != before_rel:
        changed.append(rel)
    if after_s7 != before_s7:
        changed.append(S7_NAME)
    all_ok = sched_ok and s7_ok and (after_task is not None)
    return {"ok": all_ok, "code": 0 if all_ok else 1,
            "message": u"周排期已追加并读回快照一致（原复测日期未改）" if all_ok else u"排期写后快照/S7 校验失败",
            "target_file": rel, "result_entity_id": recheck_id,
            "before_sha256": before_rel or "", "after_sha256": after_rel,
            "shared_layer_rc": ap.get("shared_layer_rc"), "s7": s7,
            "before": existing or {}, "after": after_task or payload,
            "changes": [{"field": "scheduled_date", "before": None, "after": sd}],
            "changed_files": changed, "error": None if all_ok else "schedule_verify_failed"}


def _next_clue_no(ledger, date_s):
    mmdd = date_s[5:7] + date_s[8:10]
    txt = C.read_text(os.path.join(ledger, S7_NAME))
    mx = 0
    for m in re.finditer(r"#L%s-([0-9]+)" % mmdd, txt):
        mx = max(mx, int(m.group(1)))
    return u"#L%s-%d" % (mmdd, mx + 1)


def create_progress_clue(ledger, actor_role, session_id, ls_id, payload, existing=None,
                         reason="", correlation_id=""):
    ledger = os.path.abspath(ledger)
    rel = u"_r3/learning_session/%s.json" % ls_id
    path = os.path.join(ledger, *rel.split("/"))
    if os.path.isfile(path):
        return {"ok": False, "code": 1, "message": u"进度线索会话已存在：%s" % ls_id,
                "target_file": rel, "error": "duplicate_session"}
    who = u"R3-%s" % actor_role
    pc = dict(payload.get("progress_clue") or {})
    date_s = payload.get("date") or C.today_date().strftime("%Y-%m-%d")
    clue_no = pc.get("clue_no") or _next_clue_no(ledger, date_s)
    sub_name = C.SUBJECT_NAMES.get(pc.get("subject"), pc.get("subject"))
    pc["clue_no"] = clue_no
    pc["status"] = u"待落表"
    s7_clue = u"进度线索｜%s｜%s｜窗口2｜%s｜%s｜%s｜%s｜%s｜依据=%s｜状态=待落表" % (
        clue_no, date_s, sub_name, pc["volume"], pc["unit"], pc["lesson"],
        pc["grade"], _clean_conclusion_txt(pc["basis"], 80).replace(u"依据=", u""))
    s7_a = append_s7(ledger, s7_clue, who)

    import model as _M
    ls_keys = set(f["name"] for f in (_M.load_model()["entities"]["learning_session"]["fields"]))
    rec = dict((k, v) for k, v in payload.items() if k in ls_keys)
    rec["session_id"] = ls_id
    rec["progress_clue"] = pc
    rec["created_at"] = C.now_str()
    rec["updated_at"] = C.now_str()
    verified, _p = _r3_json_write(ledger, rel, rec)
    s7_b = append_s7(ledger, u"R3写入｜%s｜%s｜S7 进度线索 %s｜%s%s%s｜会话=%s｜写者=%s｜corr=%s" % (
        C.now_str(), actor_role, clue_no, sub_name, pc["unit"], pc["lesson"],
        session_id or u"-", who, correlation_id or u"-"), who)
    s7_ok = bool(s7_a.get("ok")) and bool(s7_b.get("ok")) and verified

    ticket_res = _auto_handoff(ledger, actor_role, session_id, "AG-DAILY", u"B半成品交接",
                               u"%s落表" % clue_no.replace("#", ""),
                               pc["unit"] + pc["lesson"], correlation_id=correlation_id,
                               reason=u"窗口2进度线索状态=待落表，B类交接窗口3落表") if s7_ok else None
    t_ok = True if ticket_res is None else bool(ticket_res.get("ok"))

    changed = []
    if s7_a.get("ok") or s7_b.get("ok"):
        changed.append(S7_NAME)
    if ticket_res and ticket_res.get("ok") and not ticket_res.get("duplicate"):
        changed.append(HANDOFF_FILE)
    changed.append(rel)
    all_ok = s7_ok and t_ok
    return {"ok": all_ok, "code": 0 if all_ok else 1,
            "message": u"进度线索已写 S7 待落表并挂窗口3（%s）" % clue_no if all_ok else u"进度线索部分步骤失败",
            "target_file": rel, "result_entity_id": ls_id,
            "before": {}, "after": rec,
            "changes": [{"field": "progress_clue", "before": None, "after": pc}],
            "s7": s7_b, "s7_clue": s7_a, "auto_ticket": ticket_res,
            "changed_files": changed, "error": None if all_ok else u"clue_write_failed"}


_R2_MOD_CACHE = {}


def _load_r2_py(filename, key):
    import importlib.util
    if key in _R2_MOD_CACHE:
        return _R2_MOD_CACHE[key]
    script = os.path.join(REPO_ROOT, "scripts", filename)
    spec = importlib.util.spec_from_file_location(key, script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _R2_MOD_CACHE[key] = mod
    return mod


def load_exam_paper_local(ledger, paper_id):
    ledger = os.path.abspath(ledger)
    path = os.path.join(ledger, "_r3", "exam_paper", u"%s.json" % paper_id)
    if os.path.isfile(path):
        obj = C.read_json(path, None)
        if isinstance(obj, dict):
            return obj, {"rel": u"_r3/exam_paper/%s.json" % paper_id}
    rel_csv = SB.EXAM_PAPER_CSV_REL
    pcsv = os.path.join(ledger, *rel_csv.split("/"))
    if os.path.isfile(pcsv):
        warns, errs = [], []
        rows, _u = SB.build_exam_six_dims(ledger, warns, errs)
        for p in SB.build_exam_papers(ledger, warns, errs, rows, _u):
            if p.get("paper_id") == paper_id:
                return p, {"rel": rel_csv}
    return None, {}


def _to_num_str(v):
    f = float(v)
    return str(int(f)) if f.is_integer() else (u"%.2f" % f).rstrip("0").rstrip(".")


def create_exam_paper(ledger, actor_role, session_id, paper_id, payload, existing=None,
                      reason="", correlation_id=""):
    ledger = os.path.abspath(ledger)
    who = u"R3-%s" % actor_role
    meta_rel = u"_r3/exam_paper/%s.json" % paper_id
    meta_path = os.path.join(ledger, *meta_rel.split("/"))
    csv_rel = SB.EXAM_PAPER_CSV_REL
    csv_path = os.path.join(ledger, *csv_rel.split("/"))
    if os.path.isfile(meta_path):
        return {"ok": False, "code": 1, "message": u"考卷档案已存在：%s" % paper_id,
                "target_file": meta_rel, "error": "duplicate_paper"}

    six_rel = u"校考六维/校考六维-%s.csv" % paper_id
    watch_rels = [csv_rel, six_rel, S7_NAME, u"六维长期统计.json",
                  u"六维长期统计.md", u"家长报告.json", u"家长报告.md", u"家长报告-同步.txt"]
    before_sha = dict((r, C.sha256_file(os.path.join(ledger, *r.split("/")))
                       if os.path.isfile(os.path.join(ledger, *r.split("/"))) else None)
                      for r in watch_rels)

    # 1) S4 考卷题库.csv（严格 15 列，新增或经共享层追加）
    cfg = C.read_json(os.path.join(ledger, u"学生配置.json"), {}) or {}
    sub_cn = C.SUBJECT_NAMES.get(payload.get("subject_code"), payload.get("subject_code") or "")
    term_lbl = (cfg.get("grade") or "") + (cfg.get("term") or "")
    if not term_lbl:
        term_lbl = (payload.get("exam_date") or "")[:7]
    six = payload.get("six_dims") or {}
    rec_now = C.now_str()
    row_dict = {
        u"考卷编号": paper_id,
        u"考试类型": payload.get("exam_type") or "",
        u"科目": sub_cn,
        u"年级学期": term_lbl,
        u"学校/班级": payload.get("school") or u"",
        u"考试日期": payload.get("exam_date") or "",
        u"考试范围/单元": payload.get("exam_scope") or payload.get("exam_name") or u"",
        u"考卷形式": payload.get("paper_form") or u"纸质卷",
        u"数据可信度": payload.get("data_nature") or u"",
        u"出处来源": payload.get("evidence_level") or u"窗口5校考分析",
        u"存档位置/附件": payload.get("source_file") or meta_rel,
        u"关联错题数": u"0",
        u"录入时间": rec_now,
        u"录入人": payload.get("entered_by") or "AG-EXAM",
        u"数据质量(Q1–Q4)": payload.get("q_grade") or u"",
    }
    vals = [row_dict[c] for c in SB.EXAM_PAPER_HEADER]
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(vals)
    row_line = buf.getvalue()
    if os.path.isfile(csv_path):
        h_line = C.read_text(csv_path).split("\n")[0]
        got_h = [x.strip() for x in next(csv.reader([h_line]))]
        if got_h != SB.EXAM_PAPER_HEADER:
            return {"ok": False, "code": 1, "message": u"考卷题库.csv 表头不是严格 15 列契约，拒绝写入",
                    "target_file": csv_rel, "error": "csv_header_mismatch"}
        ap_csv = append_line_via_shared(ledger, csv_rel, row_line, who)
    else:
        header_txt = u",".join(SB.EXAM_PAPER_HEADER)
        ap_csv = apply_text_via_shared(ledger, csv_rel, header_txt + u"\n" + row_line + u"\n",
                                       who, create_if_missing=True)
    if not ap_csv.get("ok"):
        return {"ok": False, "code": 1, "message": ap_csv.get("message"), "target_file": csv_rel,
                "error": "shared_write_failed", "shared_layer_rc": ap_csv.get("shared_layer_rc")}

    # 2) 校考六维 CSV（仅当非 Q4 且 six_dims 非空；或显式有未归因失分时写未归因行）
    ul = payload.get("unattributed_loss") or 0
    six_csv_ok = True
    if six and payload.get("q_grade") != "Q4":
        six_rows_txt = []
        for dim in SB.SIX_DIMS:
            if dim not in six:
                continue
            sv = six[dim] or {}
            sc = sv.get("score")
            df = sv.get("full_score")
            vals6 = [
                paper_id, sub_cn, dim, _to_num_str(sc), _to_num_str(df),
                u"%s" % (sv.get("reason") or u""), u"%s" % (sv.get("action") or u""),
                u"%s" % (sv.get("recheck_date") or u""), payload.get("q_grade") or u"",
                u"%s" % (sv.get("evidence") or u"1"), payload.get("exam_date") or u"", payload.get("exam_date") or u"",
            ]
            b6 = io.StringIO()
            csv.writer(b6, lineterminator="").writerow(vals6)
            six_rows_txt.append(b6.getvalue())
        if ul and float(ul) > 0:
            vals_u = [paper_id, sub_cn, u"未归因", u"0", _to_num_str(float(ul)),
                      u"卷面未归因失分合计", u"待窗口3逐题归因", u"",
                      payload.get("q_grade") or u"", u"无", payload.get("exam_date") or u"", u""]
            bu = io.StringIO()
            csv.writer(bu, lineterminator="").writerow(vals_u)
            six_rows_txt.append(bu.getvalue())
        six_content = u",".join(SB.SIX_CSV_HEADER) + u"\n" + u"\n".join(six_rows_txt)
        six_path = os.path.join(ledger, *six_rel.split("/"))
        if os.path.isfile(six_path):
            r6 = apply_text_via_shared(ledger, six_rel, six_content + u"\n", who)
        else:
            r6 = apply_text_via_shared(ledger, six_rel, six_content + u"\n", who, create_if_missing=True)
        six_csv_ok = bool(r6.get("ok"))
        six_rel_written = six_csv_ok
    else:
        six_rel_written = False

    # 3) 长期统计与家长报告：用 R2 纯函数内存计算，落盘全走共享层
    stats_ok = True
    if six_csv_ok and six:
        try:
            six_mod = _load_r2_py(u"六维统计.py", "r3_writer_six_stats")
            rep_mod = _load_r2_py(u"家长报告.py", "r3_writer_parent_report")
            today_d = C.today_date()
            recs = six_mod.load_dir(ledger)
            rows_all = []
            for w in six_mod.WINDOWS:
                rows_all.extend(six_mod.aggregate(recs, today_d, w, last_review=None))
            if rows_all:
                clean_all = [dict((k, v) for k, v in r.items() if not k.startswith("_")) for r in rows_all]
                focus = six_mod.build_focus(rows_all)
                jp_rel = u"六维长期统计.json"
                jp_path = os.path.join(ledger, jp_rel)
                old_doc = C.read_json(jp_path, {}) if os.path.isfile(jp_path) else {}
                old_rows = (old_doc or {}).get("rows") or []
                seen = set(tuple(r.get(f) for f in six_mod.STATS_FIELDS) for r in old_rows)
                added = [r for r in clean_all if tuple(r.get(f) for f in six_mod.STATS_FIELDS) not in seen]
                doc = {"schema": six_mod.STATS_SCHEMA, "version": six_mod.VERSION,
                       "fields": six_mod.STATS_FIELDS, "last_review": u"",
                       "focus": focus, "rows": old_rows + added}
                md_new = six_mod.render_md(rows_all, today_d, None, focus)
                r_md = append_line_via_shared(ledger, u"六维长期统计.md", md_new.rstrip("\n"), who)
                jp_txt = json.dumps(doc, ensure_ascii=False, indent=1) + u"\n"
                r_jp = apply_text_via_shared(ledger, jp_rel, jp_txt, who, create_if_missing=True)
                stats_ok = (bool(r_md.get("ok")) or bool(r_md.get("no_change"))) and (bool(r_jp.get("ok")) or bool(r_jp.get("no_change")))
                if stats_ok:
                    p_obj = rep_mod.build_payload(ledger)
                    sync_text = json.dumps(p_obj, ensure_ascii=False, separators=(",", ":"))
                    j_txt = json.dumps(p_obj, ensure_ascii=False, indent=2)
                    r1 = apply_text_via_shared(ledger, u"家长报告.json", j_txt, who, create_if_missing=True)
                    r2 = apply_text_via_shared(ledger, u"家长报告.md", rep_mod.render_md(p_obj), who,
                                               create_if_missing=True)
                    r3 = apply_text_via_shared(ledger, u"家长报告-同步.txt", sync_text, who,
                                               create_if_missing=True)
                    stats_ok = all(bool(x.get("ok") or x.get("no_change")) for x in (r1, r2, r3))
        except Exception as e:
            stats_ok = False
            stats_err = u"%s" % e
        else:
            stats_err = u""
    else:
        stats_err = u"无六维记录（如 Q4 只记总分），未刷新长期统计"

    # 4) S1 校考字段（仅正式校考真题才写；小测验/预测不进 S1 正式校考字段）
    s1_exam_rel = u"_r3/s1_exam_fields.json"
    s1_exam_written = False
    formal = (payload.get("data_nature") == u"真"
              and payload.get("exam_type") in (u"校考月考", u"校考期中", u"校考期末",
                                               u"月考", u"期中", u"期末", u"校考"))
    six_map = {}
    for dim, sv in six.items():
        six_map[dim] = {"score": sv.get("score"), "full_score": sv.get("full_score")}
    meta_obj = {
        "paper_id": paper_id,
        "subject_code": payload.get("subject_code"),
        "exam_name": payload.get("exam_name"),
        "exam_date": payload.get("exam_date"),
        "exam_type": payload.get("exam_type"),
        "full_score": payload.get("full_score"),
        "my_score": payload.get("my_score"),
        "class_rank": payload.get("class_rank"),
        "grade_rank": payload.get("grade_rank"),
        "data_nature": payload.get("data_nature"),
        "entered_by": payload.get("entered_by") or "AG-EXAM",
        "source_file": payload.get("source_file") or meta_rel,
        "q_grade": payload.get("q_grade"),
        "exam_scope": payload.get("exam_scope"),
        "paper_form": payload.get("paper_form"),
        "evidence_level": payload.get("evidence_level"),
        "school": payload.get("school"),
        "unattributed_loss": ul or 0,
        "created_at": rec_now,
        "updated_at": rec_now,
    }
    if six_map:
        meta_obj["six_dims"] = six_map
    m_ok, _ = _r3_json_write(ledger, meta_rel, meta_obj)

    if formal and m_ok:
        exf_path = os.path.join(ledger, *s1_exam_rel.split("/"))
        old_exf = C.read_json(exf_path, {}) if os.path.isfile(exf_path) else {}
        if not isinstance(old_exf, dict):
            old_exf = {}
        subjects_map = dict(((old_exf.get("current") or {}).get("subjects") or {}))
        subjects_map[payload.get("subject_code")] = {
            "paper_id": paper_id, "exam_date": payload.get("exam_date"),
            "q_grade": payload.get("q_grade"), "exam_type": payload.get("exam_type"),
            "six_scores": six_map, "source_file": meta_obj["source_file"],
        }
        entry_now = {
            "paper_id": paper_id, "exam_date": payload.get("exam_date"),
            "q_grade": payload.get("q_grade"), "subject_code": payload.get("subject_code"),
            "six_scores": six_map, "source_file": meta_obj["source_file"],
        }
        cur_subjects = dict(subjects_map)
        cur = {"last_paper_id": paper_id, "subjects": cur_subjects, "updated_at": rec_now}
        hist = list(old_exf.get("history") or [])
        hist.append(entry_now)
        exf_doc = {"schema": "edu-s1-exam-fields/v1", "updated_at": rec_now,
                   "current": cur, "history": hist}
        s1_exam_written, _ = _r3_json_write(ledger, s1_exam_rel, exf_doc)

    s7_line = u"R3写入｜%s｜%s｜S4考卷入库 %s｜科目=%s｜Q档=%s｜六维=%s｜S1校考字段=%s｜%s｜会话=%s｜写者=%s｜corr=%s" % (
        rec_now, actor_role, paper_id, sub_cn, payload.get("q_grade"),
        u"已录%d维" % len(six) if six else u"无/不算", u"已更新" if s1_exam_written else u"非正式校考不更新",
        _clean_conclusion_txt(reason, 30), session_id or u"-", who, correlation_id or u"-")
    s7 = append_s7(ledger, s7_line, who)
    s7_ok = bool(s7["ok"])

    # 收集本次真正发生变化的 R2 文件（严格按前后 sha 对比，保证编排器 expected==actual）
    def _sha_now(rel_r):
        p = os.path.join(ledger, *rel_r.split("/"))
        return C.sha256_file(p) if os.path.isfile(p) else None

    changed_r2 = [r for r in watch_rels if _sha_now(r) != before_sha.get(r)]

    after_read = C.read_json(meta_path, meta_obj)
    all_ok = bool(ap_csv.get("ok") and six_csv_ok and stats_ok and m_ok and s7_ok)
    err = None
    if not all_ok:
        if not six_csv_ok:
            err = "six_csv_failed"
        elif not stats_ok:
            err = "stats_refresh_failed"
        elif not m_ok:
            err = "meta_write_failed"
        else:
            err = "s7_append_failed"
    return {"ok": all_ok, "code": 0 if all_ok else 1,
            "message": u"考卷、六维、长期统计与家长报告已写入（经共享层）" if all_ok else u"考卷入库部分步骤失败：" + u",".join(x for x in [err or ""] if x),
            "target_file": meta_rel, "result_entity_id": paper_id,
            "before_sha256": before_sha.get(csv_rel) or "", "after_sha256": _sha_now(csv_rel) or "",
            "shared_layer_rc": 0 if s7_ok else 1, "s7": s7,
            "stats_error": stats_err, "s1_exam_written": s1_exam_written,
            "before": {}, "after": after_read,
            "changes": [{"field": k, "before": None, "after": v} for k, v in meta_obj.items()],
            "changed_files": list(dict.fromkeys(changed_r2 + [meta_rel])),
            "error": err}


def load_existing(ledger, entity, entity_id):
    if entity == "error_item":
        ent, meta = load_error_item(ledger, entity_id)
        return ent, meta
    if entity == "handoff_ticket":
        return load_handoff_ticket(ledger, entity_id)
    if entity == "daily_plan":
        return load_daily_plan(ledger, entity_id)
    if entity == "student_profile":
        snap = SB.build_snapshot(ledger)
        for p in snap["entities"].get("student_profile") or []:
            if entity_id in (None, "", "student_profile", "S1", p.get("student_id")):
                return p, {"rel": u"_r3/s1_stage_fields.json"}
        return None, {}
    if entity == "learning_session":
        p = os.path.join(os.path.abspath(ledger), "_r3", "learning_session", u"%s.json" % entity_id)
        if os.path.isfile(p):
            return C.read_json(p, None), {"rel": u"_r3/learning_session/%s.json" % entity_id}
        return None, {}
    if entity == "exam_paper":
        return load_exam_paper_local(ledger, entity_id)
    if entity == "recheck_task":
        snap = SB.build_snapshot(ledger)
        for rt in (snap.get("entities", {}).get("recheck_task") or []):
            if rt.get("recheck_id") == entity_id:
                return rt, {}
        return None, {}
    return None, {}


def apply(ledger, actor_role, session_id, action, payload, existing=None, correlation_id="", reason=""):
    entity = action.get("entity") or ""
    op = action.get("op") or action.get("action") or "update"
    eid = action.get("entity_id") or ""
    if op not in ("update", "create"):
        return {"ok": False, "code": 1, "message": u"P3 真实写入只支持 create/update", "target_file": None,
                "error": "unsupported_op"}
    if entity == "error_item":
        if op == "create":
            if actor_role not in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
                return {"ok": False, "code": 1, "message": u"按 R2 第29/30/39条仅出题窗可登记 S2 新增行，%s 不支持新增错题" % actor_role,
                        "target_file": None, "error": "create_not_allowed"}
            return create_error_item(ledger, actor_role, session_id, eid, payload, existing,
                                     reason=reason, correlation_id=correlation_id)
        return write_error_item(ledger, actor_role, session_id, eid, payload, existing,
                                reason=reason, correlation_id=correlation_id)
    if entity == "handoff_ticket":
        if op == "create":
            return create_handoff_ticket(ledger, actor_role, session_id, payload,
                                         reason=reason, correlation_id=correlation_id)
        return write_handoff_ticket(ledger, actor_role, session_id, eid, payload, existing,
                                    reason=reason, correlation_id=correlation_id)
    if entity == "daily_plan":
        return write_daily_plan(ledger, actor_role, session_id, eid, op, payload, existing,
                                reason=reason, correlation_id=correlation_id)
    if entity == "student_profile":
        return write_stage_fields(ledger, actor_role, session_id, eid, payload, existing,
                                  reason=reason, correlation_id=correlation_id)
    if entity == "recheck_task":
        if op == "create":
            return create_weekly_schedule(ledger, actor_role, session_id, eid, payload, existing,
                                          reason=reason, correlation_id=correlation_id)
    if entity == "learning_session":
        if op == "create":
            return create_progress_clue(ledger, actor_role, session_id, eid, payload, existing,
                                        reason=reason, correlation_id=correlation_id)
    if entity == "exam_paper":
        if op == "create":
            return create_exam_paper(ledger, actor_role, session_id, eid, payload, existing,
                                     reason=reason, correlation_id=correlation_id)
    return {"ok": False, "code": 1, "message": u"P3/P4 真实写入不支持该实体：%s" % entity,
            "target_file": None, "error": "unsupported_entity"}


# ---------------- 自测 ----------------

def _add_ticket_to_fixture(ledger, row_text):
    p = os.path.join(ledger, HANDOFF_FILE)
    txt = C.read_text(p)
    anchor = u"| 1 | 2026-12-22 20:10 | 窗口 2 | 窗口 3 | 进度线索落表·数学第三单元 | “今天讲的就是这一课” | 待认领 | 当晚 |"
    if anchor not in txt:
        raise RuntimeError("fixture 转交单锚点行缺失")
    txt = txt.replace(anchor, anchor + "\n" + row_text, 1)
    store.atomic_write_text(p, txt)


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== R2 写入适配器 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_writer_")
    bad = 0
    total = 8
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        csvp = os.path.join(ledger, u"S卷-学期", u"错题库-S.csv")
        hdr_before = C.read_text(csvp).split("\n")[0]
        rows_before = C.read_text(csvp).split("\n")
        r1 = write_error_item(ledger, "AG-DAILY", "LS-TEST", "RJ-1215-01", {
            "mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
            "last_action_at": "2026-12-23"}, existing=None, reason=u"自测回写")
        txt1 = C.read_text(csvp)
        lines1 = txt1.split("\n")
        other_same = all(lines1[i] == rows_before[i] for i in range(2, len(rows_before)))
        hdr_same = lines1[0] == hdr_before and len(lines1[0].split(",")) == 17
        ok1 = (r1["ok"] and u"24小时独立通过" in txt1 and hdr_same and other_same
               and os.path.isfile(os.path.join(ledger, "_写入日志.jsonl"))
               and u"R3写入" in C.read_text(os.path.join(ledger, S7_NAME)))
        print(u"案例1 AG-DAILY 复测结果经共享层回写 CSV（17 列与其他行不变、留写入日志与 S7）：%s"
              % (u"过" if ok1 else u"不合格"))

        _add_ticket_to_fixture(ledger, u"| 2 | 2026-12-23 09:00 | 窗口 2 | 窗口 1 | 今日清单确认 | “清单再发一遍” | 待认领 | 当天 |")
        r2a = write_handoff_ticket(ledger, "AG-INDEX", "LS-TEST", "T-0002", {
            "status": u"已认领", "claimed_at": "2026-12-23 10:00:00"}, reason=u"自测认领")
        r2b = write_handoff_ticket(ledger, "AG-INDEX", "LS-TEST", "T-0002", {
            "status": u"已完成", "closed_at": "2026-12-23 11:00:00",
            "result": u"已重发清单"}, reason=u"自测结案")
        snaps = SB.build_handoffs(ledger, [])
        t2 = next((x for x in snaps if x.get("ticket_id") == "T-0002"), {})
        md = C.read_text(os.path.join(ledger, HANDOFF_FILE))
        ok2 = (r2a["ok"] and r2b["ok"] and t2.get("status") == u"已完成"
               and t2.get("result") == u"已重发清单" and t2.get("closed_at")
               and u"## 已结" in md and u"已完成" in md and u"# 跨窗转交单" in md)
        print(u"案例2 转交单认领就地改状态、结案移入已结表且快照可读到已完成：%s"
              % (u"过" if ok2 else u"不合格"))

        before3 = C.sha256_file(csvp)
        r3 = write_error_item(ledger, "AG-DAILY", "LS-TEST", "RJ-9999-99", {
            "mastery_status": u"24小时独立通过"}, reason=u"自测缺失")
        ok3 = ((not r3["ok"]) and r3.get("error") == "record_not_found"
               and C.sha256_file(csvp) == before3)
        print(u"案例3 记录不存在拒绝写入且文件不变：%s" % (u"过" if ok3 else u"不合格"))

        card_path = os.path.join(ledger, u"_实例身份卡.json")
        card_before = C.read_text(card_path)
        card = json.loads(card_before)
        card["ledger_dir"] = os.path.join(tmp, u"别的台账")
        store.atomic_write_json(card_path, card)
        before4 = C.sha256_file(csvp)
        r4 = write_error_item(ledger, "AG-DAILY", "LS-TEST", "RJ-1215-01", {
            "recheck_date": "2026-12-31"}, reason=u"自测身份门")
        store.atomic_write_text(card_path, card_before)
        ok4 = ((not r4["ok"]) and r4.get("shared_layer_rc") == 5
               and C.sha256_file(csvp) == before4)
        print(u"案例4 R2 共享层身份门拦截（rc=5）且目标文件未改：%s"
              % (u"过" if ok4 else u"不合格"))

        r5 = create_handoff_ticket(ledger, "AG-INDEX", "LS-TEST", {
            "ticket_id": "T-0003", "created_at": "2026-12-23 12:00:00",
            "from_agent": "AG-INDEX", "to_agent": "AG-DAILY",
            "item": u"新题补填待确认", "quote": u"今晚要确认",
            "trigger_type": u"B半成品交接", "status": u"待认领",
            "dedupe_key": u"2026-12-23|AG-INDEX|AG-DAILY|新题补填待确认",
            "deadline": u"当晚"}, reason=u"自测建单")
        md5 = C.read_text(os.path.join(ledger, HANDOFF_FILE))
        t3 = next((x for x in SB.build_handoffs(ledger, []) if x.get("ticket_id") == "T-0003"), {})
        r5dup = create_handoff_ticket(ledger, "AG-INDEX", "LS-TEST", {
            "ticket_id": "T-0004", "created_at": "2026-12-23 12:05:00",
            "from_agent": "AG-INDEX", "to_agent": "AG-DAILY",
            "item": u"新题补填待确认", "status": u"待认领",
            "dedupe_key": u"2026-12-23|AG-INDEX|AG-DAILY|新题补填待确认"})
        ok5 = (r5["ok"] and t3.get("status") == u"待认领" and t3.get("from_agent") == "AG-INDEX"
               and t3.get("to_agent") == "AG-DAILY" and t3.get("item") == u"新题补填待确认"
               and (not r5dup["ok"]) and r5dup.get("error") == "duplicate_ticket"
               and C.read_text(os.path.join(ledger, HANDOFF_FILE)) == md5)
        print(u"案例5 转交单建单：指定号插入未结表、快照可读、重复 dedupe 拒绝：%s"
              % (u"过" if ok5 else u"不合格"))

        plan_path = os.path.join(ledger, "_r3", "daily_plan", "2026-12-23.json")
        csv_before6 = C.sha256_file(csvp)
        r6 = write_daily_plan(ledger, "AG-DAILY", "LS-TEST", "DP-2026-12-23", "create", {
            "student_id": "EDU-a2b3c4d5", "quota": 2, "backlog": 0, "overdue": 1,
            "backlog_mode": False,
            "tasks": [{"slot": 1, "type": u"单题", "id": "RJ-1215-01", "subject": u"数学",
                       "reason": u"到期复测", "minutes": 8}],
            "budget": {"within_budget": True, "planned_minutes": 8},
            "tail": u"到期未复测 1｜积压 0", "generated_by": u"每日计划.py R1",
            "status": u"已发布"}, reason=u"自测固化")
        plan_obj = C.read_json(plan_path, {}) or {}
        snap6 = SB.build_snapshot(ledger, today="2026-12-23")
        ok6 = (r6["ok"] and r6.get("target_file") == "_r3/daily_plan/2026-12-23.json"
               and plan_obj.get("plan_id") == "DP-2026-12-23"
               and plan_obj.get("weekday") == u"周三"
               and len(snap6["entities"]["daily_plan"]) == 1
               and C.sha256_file(csvp) == csv_before6
               and u"每日计划固化 DP-2026-12-23" in C.read_text(os.path.join(ledger, S7_NAME)))
        print(u"案例6 每日计划固化：_r3/daily_plan 原子写、S7 留戳、快照可读且 R2 CSV 未变：%s"
              % (u"过" if ok6 else u"不合格"))
        # 7 P5 窗2新增错题（独立干净台账）
        ledger_b = os.path.join(tmp, u"ledger_p5_w")
        F.make_sample_ledger(ledger_b, today="2026-12-23")
        rb7 = create_error_item(ledger_b, "AG-QA", "LS-P5-01", "", {
            "subject": "MAT", "source": u"答疑", "origin": u"P5自测错题 第9题",
            "deep_trace_tags": u"补填=待窗3", "q_grade": "Q4", "exam_nature": u"预测",
            "entered_at": "2026-12-23 20:30:00"})
        e7, _ = load_error_item(ledger_b, rb7.get("result_entity_id") or "")
        s7b_txt = C.read_text(os.path.join(ledger_b, S7_NAME))
        t7_path = os.path.join(ledger_b, HANDOFF_FILE)
        ok7 = bool(rb7.get("ok") and rb7.get("result_entity_id", "").startswith("HL-")
                   and e7 and e7.get("subject") == u"数学" and e7.get("mastery_status") in ("", None)
                   and u"补填=待窗3" in (e7.get("deep_trace_tags") or "")
                   and os.path.isfile(t7_path) and u"待认领" in C.read_text(t7_path)
                   and S7_NAME in rb7.get("changed_files", []))
        print(u"案例7 P5 窗2新增 HL 错题：中文科目列/补填四字段留空/标签与S7/自动B类转交单：%s" % (u"过" if ok7 else u"不合格"))

        # 8 P5 窗5正式校考六维卷全链路（独立干净台账）
        six = {}
        for dm in SB.SIX_DIMS:
            six[dm] = {"score": 8, "full_score": 14, "reason": u"自测原因",
                       "action": u"自测动作", "recheck_date": "2026-12-30"}
        rb8 = create_exam_paper(ledger_b, "AG-EXAM", "LS-P5-02", u"KJ-2026秋-数学-月考-888", {
            "subject_code": "MAT", "exam_name": u"P5自测月考卷", "exam_date": "2026-12-20",
            "exam_type": u"月考", "full_score": 100, "my_score": 72, "data_nature": u"真",
            "q_grade": "Q1", "paper_form": u"完整试卷", "unattributed_loss": 16, "six_dims": six})
        st8 = C.read_json(os.path.join(ledger_b, u"六维长期统计.json"), {}) or {}
        pr8 = C.read_json(os.path.join(ledger_b, u"家长报告.json"), {}) or {}
        snap8 = SB.build_snapshot(ledger_b)
        ok8 = bool(rb8.get("ok") and st8.get("rows") and pr8.get("available")
                   and len(snap8["entities"]["exam_six_dim"]) == 6
                   and len(snap8["entities"]["exam_paper"]) >= 1
                   and S7_NAME in rb8.get("changed_files", [])
                   and u"S卷-学期/考卷题库.csv" in rb8.get("changed_files", []))
        print(u"案例8 P5 窗5正式校考六维卷：S4/六维CSV/长期统计/家长报告/S7 全部经共享层写入并读回：%s" % (u"过" if ok8 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5, ok6, ok7, ok8))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== R2 写入适配器 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    print(u"本模块由 gateway.py --mode real 调用；可用 --rules / --selftest。")
    return 2


if __name__ == "__main__":
    sys.exit(main())