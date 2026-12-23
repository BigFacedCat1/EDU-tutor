# -*- coding: utf-8 -*-
"""R3 飞书只读镜像本地载荷与对拍（VERSION R1 · P4.1-A）

目标：在未授权接入飞书前，先把「要镜像到飞书只读表」的载荷与对拍做成可离线
验证的本地产物：
  --build  从当前本地权威状态构建只读镜像载荷，写 <台账>/_r3/mirror/<date>/payload.json
  --diff   用当前实时状态重新构建载荷，与已保存的镜像 payload 逐表逐行对拍

硬边界：
  · 不联网、不调用飞书、不读不写任何飞书表；network_touched 恒为 false；
  · 不写 R2 文件/脚本；只读 snapshot_builder 的内存快照；
  · --build 只写 <台账>/_r3/mirror/<date>/payload.json；--diff 只读不写镜像文件；
  · 比较与 content_sha256 忽略易变时间戳字段，避免每次快照重建误报差异。

用法：
  python agent-r3/src/runtime/mirror.py --ledger "<学情台账>" --today 2026-12-23 --build [--json]
  python agent-r3/src/runtime/mirror.py --ledger "<学情台账>" --today 2026-12-23 --diff [--mirror-file "<payload.json>"] [--json]
  python agent-r3/src/runtime/mirror.py --rules
  python agent-r3/src/runtime/mirror.py --selftest
退出码：0 成功/一致｜2 参数/构建错｜3 对拍有差异或镜像文件缺失/格式错
"""
import os
import sys
import json
import copy
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (HERE, SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import snapshot_builder as SB  # noqa: E402
import model as M  # noqa: E402

VERSION = "R1"
SCHEMA = "edu-mirror/v1"
VOLATILE_FIELDS = ("generated_at", "created_at", "updated_at", "last_synced_at")

# 固定镜像表范围：实体名 -> 契约主键；只读展示用，不写回本地/R2
MIRROR_TABLES = [
    ("student_profile", "student_id"),
    ("subject", "subject_code"),
    ("knowledge_point", "kp_id"),
    ("error_item", "record_id"),
    ("recheck_task", "recheck_id"),
    ("daily_plan", "plan_id"),
    ("handoff_ticket", "ticket_id"),
    ("textbook_volume", "tb_id"),
]

RULES = [
    ("M01", "本地只读镜像载荷与对拍：不联网、不调用飞书、不读不写飞书表；network_touched 恒为 false"),
    ("M02", "只以本地快照为源，表范围固定 8 表（student_profile/subject/knowledge_point/error_item/recheck_task/daily_plan/handoff_ticket/textbook_volume），按契约主键排序"),
    ("M03", "主键缺失或重复的镜像行直接构建失败，不猜主键、不合并、不丢弃"),
    ("M04", "载荷保留完整行；比较与 content_sha256 递归忽略易变字段 generated_at/created_at/updated_at/last_synced_at，避免快照重建误报"),
    ("M05", "--build 只写 <台账>/_r3/mirror/<date>/payload.json（文件锁+原子写）；不写 R2 任何文件"),
    ("M06", "--diff 用当前实时快照重建载荷并与已保存镜像文件逐表逐行对拍；一致 exit 0，差异/缺失/格式错 exit 3"),
    ("M07", "manifest 记录各表行数、content_sha256 与忽略字段清单；同一业务状态重复构建 content_sha256 稳定"),
    ("M08", "--diff 只读，不覆盖已保存镜像文件；快照校验有 error 时拒绝构建/对拍（exit 2）"),
]


class MirrorError(Exception):
    pass


def _strip_volatile(obj):
    """递归去掉易变时间戳字段，用于比较与内容哈希。"""
    if isinstance(obj, dict):
        return dict((k, _strip_volatile(v)) for k, v in obj.items() if k not in VOLATILE_FIELDS)
    if isinstance(obj, list):
        return [_strip_volatile(x) for x in obj]
    return obj


def _key_str(v):
    if isinstance(v, list):
        return "|".join(str(x) for x in v)
    return str(v) if v is not None else ""


def _content_sha(today_s, tables):
    norm = {}
    for name in sorted(tables.keys()):
        t = tables[name]
        norm[name] = {
            "primary_key": t.get("primary_key"),
            "rows": [{"key": r.get("key"), "data": _strip_volatile(r.get("data") or {})}
                     for r in (t.get("rows") or [])],
        }
    blob = json.dumps({"today": today_s, "tables": norm}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_payload(ledger, today=None, snapshot=None, model=None):
    """从本地权威状态构建只读镜像载荷（不写盘、不联网）。"""
    if not ledger or not os.path.isdir(ledger):
        raise MirrorError(u"台账目录不存在：%s" % ledger)
    today_s = C.today_date(today).strftime("%Y-%m-%d") if today else C.today_date().strftime("%Y-%m-%d")
    snap = snapshot if snapshot is not None else SB.build_snapshot(ledger, today=today_s, model=model)
    meta = snap.get("meta") or {}
    val = meta.get("validation") or {}
    if not val.get("ok", False):
        raise MirrorError(u"快照校验未通过，拒绝构建镜像载荷（error=%s）" % (val.get("error_count"),))
    entities = snap.get("entities") or {}
    tables = {}
    for entity, pk in MIRROR_TABLES:
        rows_in = entities.get(entity) or []
        row_map = {}
        for idx, row in enumerate(rows_in):
            if not isinstance(row, dict):
                raise MirrorError(u"镜像表 %s 第 %d 行不是对象" % (entity, idx + 1))
            raw_key = row.get(pk)
            if isinstance(raw_key, list) and not raw_key:
                raw_key = None
            key = _key_str(raw_key).strip()
            if not key:
                raise MirrorError(u"镜像表 %s 第 %d 行缺少主键 %s" % (entity, idx + 1, pk))
            if key in row_map:
                raise MirrorError(u"镜像表 %s 主键重复：%s=%s" % (entity, pk, key))
            row_map[key] = copy.deepcopy(row)
        sorted_rows = [{"key": k, "data": row_map[k]} for k in sorted(row_map.keys())]
        tables[entity] = {
            "primary_key": pk,
            "row_count": len(sorted_rows),
            "rows": sorted_rows,
        }
    table_counts = dict((k, tables[k]["row_count"]) for k in tables)
    manifest = {
        "table_counts": table_counts,
        "content_sha256": _content_sha(today_s, tables),
        "normalize_ignore": list(VOLATILE_FIELDS),
        "row_total": sum(table_counts.values()),
    }
    return {
        "schema": SCHEMA,
        "version": VERSION,
        "generated_at": C.now_str(),
        "today": today_s,
        "ledger": os.path.abspath(ledger),
        "network_touched": False,
        "source": {
            "baseline": snap.get("baseline"),
            "snapshot_generated_at": snap.get("generated_at"),
            "snapshot_counts": meta.get("counts") or {},
        },
        "tables": tables,
        "manifest": manifest,
    }


def mirror_path(ledger, today_s):
    return os.path.join(store.r3_root(ledger), "mirror", today_s, "payload.json")


def write_payload(ledger, payload):
    """只写 _r3/mirror/<today>/payload.json；不写 R2、不联网。"""
    today_s = payload.get("today") or C.today_date().strftime("%Y-%m-%d")
    path = mirror_path(ledger, today_s)
    store.ensure_dir(os.path.dirname(path))
    with store.FileLock(path):
        store.atomic_write_json(path, payload)
    rel = os.path.relpath(path, os.path.abspath(ledger)).replace("\\", "/")
    return {"ok": True, "path": path, "mirror_file": rel,
            "file_sha256": C.sha256_file(path)}


def load_payload(path):
    obj = C.read_json(path, None)
    if not isinstance(obj, dict):
        raise MirrorError(u"镜像载荷文件无法解析：%s" % path)
    return obj


def _rows_map(table):
    out = {}
    for r in (table.get("rows") or []):
        if not isinstance(r, dict):
            continue
        k = _key_str(r.get("key"))
        out[k] = _strip_volatile(r.get("data") or {})
    return out


def diff_payloads(old_payload, new_payload):
    """逐表逐行比较已保存镜像载荷与当前载荷；忽略易变时间戳字段。"""
    if not isinstance(old_payload, dict) or not isinstance(new_payload, dict):
        return {"ok": False, "error": "invalid_payload", "message": u"载荷不是对象"}
    if old_payload.get("schema") != SCHEMA or new_payload.get("schema") != SCHEMA:
        return {"ok": False, "error": "schema_mismatch",
                "message": u"镜像载荷 schema 不一致：old=%s new=%s" % (
                    old_payload.get("schema"), new_payload.get("schema"))}
    old_tables = old_payload.get("tables") or {}
    new_tables = new_payload.get("tables") or {}
    names = sorted(set(old_tables.keys()) | set(new_tables.keys()))
    details = {}
    total_added = total_removed = total_changed = 0
    changed_tables = []
    for name in names:
        old_rows = _rows_map(old_tables.get(name) or {})
        new_rows = _rows_map(new_tables.get(name) or {})
        added = sorted(set(new_rows.keys()) - set(old_rows.keys()))
        removed = sorted(set(old_rows.keys()) - set(new_rows.keys()))
        changed = []
        for key in sorted(set(old_rows.keys()) & set(new_rows.keys())):
            if old_rows[key] == new_rows[key]:
                continue
            fields = []
            for fn in sorted(set(old_rows[key].keys()) | set(new_rows[key].keys())):
                before = old_rows[key].get(fn)
                after = new_rows[key].get(fn)
                if before != after:
                    fields.append({"field": fn, "before": before, "after": after})
            changed.append({"key": key, "fields": fields})
        if added or removed or changed:
            changed_tables.append(name)
        details[name] = {
            "primary_key": (new_tables.get(name) or old_tables.get(name) or {}).get("primary_key"),
            "added": added,
            "removed": removed,
            "changed": changed,
            "counts": {"mirror": len(old_rows), "current": len(new_rows)},
        }
        total_added += len(added)
        total_removed += len(removed)
        total_changed += len(changed)
    identical = (total_added == 0 and total_removed == 0 and total_changed == 0)
    return {
        "ok": identical,
        "schema": SCHEMA,
        "summary": {
            "identical": identical,
            "added": total_added,
            "removed": total_removed,
            "changed": total_changed,
            "tables_changed": changed_tables,
        },
        "tables": details,
        "content_sha256": {
            "mirror": (old_payload.get("manifest") or {}).get("content_sha256"),
            "current": (new_payload.get("manifest") or {}).get("content_sha256"),
        },
    }


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== 飞书只读镜像本地载荷/对拍 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_mirror_")
    bad = 0
    total = 5
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        fp_before = store.r2_source_fingerprints(ledger)
        p1 = build_payload(ledger, today="2026-12-23")
        counts = p1["manifest"]["table_counts"]
        ok1 = (p1["schema"] == SCHEMA and p1["network_touched"] is False
               and counts.get("student_profile") == 1 and counts.get("subject") == 9
               and counts.get("knowledge_point") == 3 and counts.get("error_item") == 5
               and counts.get("recheck_task") >= 4 and counts.get("handoff_ticket") == 1
               and counts.get("daily_plan") == 0 and counts.get("textbook_volume") == 2
               and store.r2_source_fingerprints(ledger) == fp_before)
        print(u"案例1 构建本地镜像载荷：8 表行数正确、network_touched=false、R2 指纹未变：%s"
              % (u"过" if ok1 else u"不合格"))

        wr = write_payload(ledger, p1)
        p2 = build_payload(ledger, today="2026-12-23")
        d2 = diff_payloads(load_payload(wr["path"]), p2)
        ok2 = (wr["ok"] and os.path.isfile(wr["path"])
               and d2["ok"] and d2["summary"]["identical"]
               and d2["summary"]["added"] == 0 and d2["summary"]["removed"] == 0
               and d2["summary"]["changed"] == 0
               and p1["manifest"]["content_sha256"] == p2["manifest"]["content_sha256"])
        print(u"案例2 已保存载荷 vs 当前快照对拍：忽略时间戳仍一致且 content_sha 稳定：%s"
              % (u"过" if ok2 else u"不合格"))

        p3 = copy.deepcopy(p1)
        erows = p3["tables"]["error_item"]["rows"]
        erows[0]["data"]["mastery_status"] = u"稳定"
        d3 = diff_payloads(p1, p3)
        one = next((x for x in d3["tables"]["error_item"]["changed"] if x["key"] == erows[0]["key"]), None)
        ok3 = (not d3["ok"] and d3["summary"]["changed"] == 1
               and one is not None
               and any(f["field"] == "mastery_status" and f["after"] == u"稳定" for f in one["fields"]))
        print(u"案例3 字段变化可定位到表/主键/字段与前后值：%s" % (u"过" if ok3 else u"不合格"))

        p4 = copy.deepcopy(p1)
        p4["tables"]["daily_plan"]["rows"].append({
            "key": "DP-2026-12-23",
            "data": {"plan_id": "DP-2026-12-23", "quota": 2, "tail": u"到期未复测 1｜积压 0"},
        })
        p4["tables"]["daily_plan"]["row_count"] = 1
        p4["tables"]["handoff_ticket"]["rows"] = []
        p4["tables"]["handoff_ticket"]["row_count"] = 0
        d4 = diff_payloads(p1, p4)
        ok4 = (not d4["ok"] and d4["summary"]["added"] == 1 and d4["summary"]["removed"] == 1
               and d4["tables"]["daily_plan"]["added"] == ["DP-2026-12-23"]
               and d4["tables"]["handoff_ticket"]["removed"] == ["T-0001"])
        print(u"案例4 新增/删除行按表与主键列出：%s" % (u"过" if ok4 else u"不合格"))

        bad_schema = dict(p1, schema="edu-mirror/v0")
        d5 = diff_payloads(bad_schema, p1)
        ok5 = (not d5["ok"] and d5.get("error") == "schema_mismatch"
               and store.r2_source_fingerprints(ledger) == fp_before)
        print(u"案例5 schema 不一致拒绝比较且 R2 指纹未变：%s" % (u"过" if ok5 else u"不合格"))
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5))
        print(u"-" * 44)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 飞书只读镜像本地载荷/对拍 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = None
    for i, a in enumerate(sys.argv):
        if a == "--ledger" and i + 1 < len(sys.argv):
            ledger = sys.argv[i + 1]
        elif a.startswith("--ledger="):
            ledger = a.split("=", 1)[1]
    if not ledger or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    today = None
    for i, a in enumerate(sys.argv):
        if a == "--today" and i + 1 < len(sys.argv):
            today = sys.argv[i + 1]
        elif a.startswith("--today="):
            today = a.split("=", 1)[1]
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    today = today or C.today_date().strftime("%Y-%m-%d")
    as_json = "--json" in sys.argv
    try:
        if "--build" in sys.argv:
            payload = build_payload(ledger, today=today)
            wr = write_payload(ledger, payload)
            res = {
                "ok": True, "code": 0,
                "message": u"镜像本地载荷已生成（不联网，未触碰飞书）",
                "data": {
                    "today": today,
                    "mirror_file": wr["mirror_file"],
                    "file_sha256": wr["file_sha256"],
                    "table_counts": payload["manifest"]["table_counts"],
                    "content_sha256": payload["manifest"]["content_sha256"],
                    "network_touched": False,
                },
            }
            C.output_envelope(res, as_json=as_json, title=u"R3 飞书只读镜像载荷 %s" % VERSION)
            if not as_json:
                C.print_sediment_footer()
            return 0
        if "--diff" in sys.argv:
            mf = None
            for i, a in enumerate(sys.argv):
                if a == "--mirror-file" and i + 1 < len(sys.argv):
                    mf = sys.argv[i + 1]
                elif a.startswith("--mirror-file="):
                    mf = a.split("=", 1)[1]
            if not mf:
                mf = mirror_path(ledger, today)
            if not os.path.isfile(mf):
                res = {"ok": False, "code": 3,
                       "message": u"镜像载荷文件不存在，请先 --build：%s" % mf,
                       "data": {"ok": False, "mirror_file": mf, "network_touched": False}}
                C.output_envelope(res, as_json=as_json, title=u"R3 飞书只读镜像对拍 %s" % VERSION)
                if not as_json:
                    C.print_sediment_footer()
                return 3
            old = load_payload(mf)
            new = build_payload(ledger, today=today)
            diff = diff_payloads(old, new)
            code = 0 if diff.get("ok") else 3
            msg = (u"镜像对拍一致（未联网）" if code == 0
                   else u"镜像对拍有差异：新增 %d/删除 %d/变更 %d" % (
                       diff["summary"]["added"], diff["summary"]["removed"], diff["summary"]["changed"])) \
                if diff.get("summary") else (diff.get("message") or u"镜像对拍失败")
            res = {"ok": code == 0, "code": code, "message": msg,
                   "data": dict(diff, mirror_file=mf, today=today, network_touched=False)}
            C.output_envelope(res, as_json=as_json, title=u"R3 飞书只读镜像对拍 %s" % VERSION)
            if not as_json:
                C.print_sediment_footer()
            return code
        print(u"请指定 --build 或 --diff（可加 --ledger/--today/--mirror-file/--json）")
        return 2
    except MirrorError as e:
        res = {"ok": False, "code": 2, "message": str(e), "data": {"network_touched": False}}
        C.output_envelope(res, as_json=as_json, title=u"R3 飞书只读镜像 %s" % VERSION)
        return 2


if __name__ == "__main__":
    sys.exit(main())
