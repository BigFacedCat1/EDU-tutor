# -*- coding: utf-8 -*-
"""R3 R2 真实写入适配器（VERSION R3 · P3/P3.1 白名单）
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

VERSION = "R3"
REPO_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir, os.pardir))
SHARED_LAYER = os.path.join(REPO_ROOT, "scripts", u"共享层写入.py")
S7_NAME = u"_共享层变更日志.md"
CSV_FILES = {"S": u"S卷-学期/错题库-S.csv", "D": u"D卷-假期/错题库-D.csv"}
HANDOFF_FILE = u"_跨窗转交单.md"
FIELD_TO_CN = dict((v, k) for k, v in C.FIELD_MAP_17.items())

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


def apply_text_via_shared(ledger, rel, new_text, who):
    """经 R2 共享层把 rel 改成 new_text（单处替换）；写后全文校验。"""
    rel = _norm_rel(rel)
    path = os.path.join(os.path.abspath(ledger), *rel.split("/"))
    if not os.path.isfile(path):
        return {"ok": False, "code": 2, "message": u"目标文件不存在：%s" % rel,
                "target_file": rel, "shared_layer_rc": None}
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
    after_ent = dict(ent)
    for c in changes:
        after_ent[c["field"]] = c["after"]
    return {"ok": bool(s7["ok"]), "code": 0 if s7["ok"] else 1,
            "message": u"错题复测结果已回写（共享层）" if s7["ok"] else u"主写入成功但 S7 追加失败",
            "target_file": meta["rel"], "before_sha256": ap["before_sha256"],
            "after_sha256": ap["after_sha256"], "shared_layer_rc": ap.get("shared_layer_rc"),
            "s7": s7, "changes": changes, "before": ent, "after": after_ent,
            "error": None if s7["ok"] else "s7_append_failed"}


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


def load_existing(ledger, entity, entity_id):
    if entity == "error_item":
        ent, meta = load_error_item(ledger, entity_id)
        return ent, meta
    if entity == "handoff_ticket":
        return load_handoff_ticket(ledger, entity_id)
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
            return {"ok": False, "code": 1, "message": u"按 R2 第30条窗口1不写教学台账，不支持新增错题",
                    "target_file": None, "error": "create_not_allowed"}
        return write_error_item(ledger, actor_role, session_id, eid, payload, existing,
                                reason=reason, correlation_id=correlation_id)
    if entity == "handoff_ticket":
        if op == "create":
            return create_handoff_ticket(ledger, actor_role, session_id, payload,
                                         reason=reason, correlation_id=correlation_id)
        return write_handoff_ticket(ledger, actor_role, session_id, eid, payload, existing,
                                    reason=reason, correlation_id=correlation_id)
    return {"ok": False, "code": 1, "message": u"P3 真实写入不支持该实体：%s" % entity,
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
    total = 5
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
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5))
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