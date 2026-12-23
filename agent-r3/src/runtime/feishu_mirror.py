# -*- coding: utf-8 -*-
"""R3 飞书只读镜像归档表同步（VERSION R1 · P4.1-B）

把 P4.1-A 生成的本地镜像载荷同步到飞书「R3镜像归档」表。
硬边界：
  · 只写本次绑定的飞书镜像归档表；目标 Base 必须是独立于 R2 台账的新 Base，
    目标表不得是身份卡中 R2 五表任一槽位表；
  · 不写 R2 任何文件/表；不修改本地台账主数据；
  · 写入前要求本地镜像载荷与当前快照对拍一致（P4.1-A --diff == 0）；
  · 飞书归档表只做 upsert + 标记「已删除」，不做物理删除；
  · --plan 只读飞书表并输出计划；--push 才执行飞书写入；所有写入逐批留痕。

用法：
  python agent-r3/src/runtime/feishu_mirror.py --ledger "<学情台账>" --bind \
      --base-token <base_token> --table-id <table_id> [--table-name "R3镜像归档"]
  python agent-r3/src/runtime/feishu_mirror.py --ledger "<学情台账>" --today 2026-12-23 --plan [--json]
  python agent-r3/src/runtime/feishu_mirror.py --ledger "<学情台账>" --today 2026-12-23 --push [--json]
  python agent-r3/src/runtime/feishu_mirror.py --rules
  python agent-r3/src/runtime/feishu_mirror.py --selftest
退出码：0 成功｜2 参数/安全校验/飞书调用失败
"""
import os
import sys
import json
import copy
import hashlib
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
STATE = os.path.join(SRC, "state")
for _p in (HERE, SRC, STATE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import store  # noqa: E402
import mirror as MR  # noqa: E402

VERSION = "R1"
ARCHIVE_SCHEMA = "edu-feishu-mirror/v1"
DEFAULT_TABLE_NAME = u"R3镜像归档"

ARCHIVE_FIELDS = [
    u"记录标识",
    u"表名",
    u"主键",
    u"内容JSON",
    u"内容哈希",
    u"同步批次",
    u"状态",
    u"同步时间",
]
FIELD_ID = u"记录标识"
FIELD_TABLE = u"表名"
FIELD_PK = u"主键"
FIELD_JSON = u"内容JSON"
FIELD_HASH = u"内容哈希"
FIELD_BATCH = u"同步批次"
FIELD_STATUS = u"状态"
FIELD_TIME = u"同步时间"
STATUS_CURRENT = u"当前"
STATUS_RETIRED = u"已删除"
TABLE_LABELS = {
    "student_profile": u"学生档案",
    "subject": u"科目",
    "knowledge_point": u"知识点",
    "error_item": u"错题",
    "recheck_task": u"复测任务",
    "daily_plan": u"每日计划",
    "handoff_ticket": u"转交单",
    "textbook_volume": u"教材版本",
}
MAX_CONTENT_CHARS = 50000

RULES = [
    ("F01", "P4.1-B 只把本地只读镜像载荷同步到独立飞书 Base 的「R3镜像归档」表；不写 R2 数据表与 R2 本地文件"),
    ("F02", "目标 Base 不得等于身份卡 R2 base_id；目标表不得是身份卡 feishu.tables 任一槽位表；命中即拒绝（exit 2）"),
    ("F03", "同步前要求本地镜像载荷存在且与当前快照对拍一致；不一致先回到 mirror.py --build，不把过期载荷写入飞书"),
    ("F04", "归档表字段固定为：记录标识/表名/主键/内容JSON/内容哈希/同步批次/状态/同步时间；记录标识=表名|主键"),
    ("F05", "内容JSON 与内容哈希均忽略易变时间戳（MR.VOLATILE_FIELDS），同一业务状态重复同步计划为 0 变更"),
    ("F06", "只做 upsert + 标记已删除：新键批量创建、哈希变化批量更新、消失的旧键只把状态改为「已删除」，不物理删除"),
    ("F07", "--plan 仅读取飞书表算差异，不写飞书；--push 才调用飞书批量创建/更新并追加 _r3/mirror/feishu_sync.jsonl 留痕"),
    ("F08", "所有飞书调用固定 --as user，经 lark-cli 类型化命令；任何失败不改用其它身份或绕过，直接返回失败"),
]


class FeishuMirrorError(Exception):
    pass


def target_path(ledger):
    return os.path.join(store.r3_root(ledger), "mirror", "feishu_target.json")


def sync_log_path(ledger):
    return os.path.join(store.r3_root(ledger), "mirror", "feishu_sync.jsonl")


def _norm_text(v):
    if v is None:
        return ""
    if isinstance(v, list):
        parts = []
        for x in v:
            parts.append(_norm_text(x))
        return "".join(parts)
    if isinstance(v, dict):
        for k in ("text", "name", "value"):
            if k in v:
                return _norm_text(v.get(k))
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    return str(v)


def _sha_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_content(data):
    return json.dumps(MR._strip_volatile(data or {}), ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))


def payload_to_archive_rows(payload):
    """把 edu-mirror/v1 payload 转成归档表行（纯函数，不联网）。"""
    if not isinstance(payload, dict) or payload.get("schema") != MR.SCHEMA:
        raise FeishuMirrorError(u"镜像载荷 schema 不是 %s" % MR.SCHEMA)
    tables = payload.get("tables") or {}
    rows = []
    for entity, _pk in MR.MIRROR_TABLES:
        spec = tables.get(entity)
        if not isinstance(spec, dict):
            raise FeishuMirrorError(u"镜像载荷缺少表：%s" % entity)
        for row in (spec.get("rows") or []):
            if not isinstance(row, dict):
                raise FeishuMirrorError(u"镜像表 %s 存在非对象行" % entity)
            key = _norm_text(row.get("key")).strip()
            if not key:
                raise FeishuMirrorError(u"镜像表 %s 存在空主键行" % entity)
            data = row.get("data") or {}
            if not isinstance(data, dict):
                raise FeishuMirrorError(u"镜像表 %s 主键 %s 的 data 不是对象" % (entity, key))
            content = canonical_content(data)
            if len(content) > MAX_CONTENT_CHARS:
                raise FeishuMirrorError(u"镜像行 %s|%s 内容超过 %d 字符" % (entity, key, MAX_CONTENT_CHARS))
            rows.append({
                FIELD_ID: u"%s|%s" % (entity, key),
                FIELD_TABLE: entity,
                FIELD_PK: key,
                FIELD_JSON: content,
                FIELD_HASH: _sha_text(content),
                FIELD_STATUS: STATUS_CURRENT,
            })
    rows.sort(key=lambda r: (r[FIELD_TABLE], r[FIELD_PK]))
    return rows


def _as_select_list(value):
    return [value] if isinstance(value, str) else list(value or [])


def _row_to_api_fields(row, include_status=True):
    """归档行 → 飞书批量创建/更新字段值；单选字段按平台协议送数组。"""
    out = {
        FIELD_ID: row[FIELD_ID],
        FIELD_TABLE: [row[FIELD_TABLE]],
        FIELD_PK: row[FIELD_PK],
        FIELD_JSON: row[FIELD_JSON],
        FIELD_HASH: row[FIELD_HASH],
        FIELD_BATCH: row[FIELD_BATCH],
        FIELD_STATUS: [row[FIELD_STATUS]],
        FIELD_TIME: row[FIELD_TIME],
    }
    if not include_status:
        out.pop(FIELD_STATUS, None)
    return out


def build_plan(payload, existing_records, batch_id, now_s=None):
    """对比归档表现状，生成只含幂等写操作的同步计划（纯函数）。"""
    now_s = now_s or C.now_str()
    desired = payload_to_archive_rows(payload)
    desired_map = dict((r[FIELD_ID], r) for r in desired)
    existing_map = {}
    for rec in (existing_records or []):
        if not isinstance(rec, dict):
            continue
        rid = _norm_text(rec.get("record_id")).strip()
        fields = rec.get("fields") or {}
        key = _norm_text(fields.get(FIELD_ID)).strip()
        if not rid or not key:
            continue
        existing_map[key] = {"record_id": rid, "fields": fields}

    creates = []
    updates = {}
    unchanged = []
    retired = []
    for row in desired:
        key = row[FIELD_ID]
        old = existing_map.get(key)
        if old is None:
            full = dict(row)
            full[FIELD_BATCH] = batch_id
            full[FIELD_TIME] = now_s
            creates.append(full)
            continue
        old_fields = old["fields"]
        old_hash = _norm_text(old_fields.get(FIELD_HASH))
        old_status = _norm_text(old_fields.get(FIELD_STATUS))
        if old_hash == row[FIELD_HASH] and old_status == STATUS_CURRENT:
            unchanged.append(key)
            continue
        patch = {
            FIELD_JSON: row[FIELD_JSON],
            FIELD_HASH: row[FIELD_HASH],
            FIELD_BATCH: batch_id,
            FIELD_STATUS: [STATUS_CURRENT],
            FIELD_TIME: now_s,
        }
        # 表名/主键/记录标识是键，不因普通内容变化改写；若状态从已删除恢复需显式补回
        if not _norm_text(old_fields.get(FIELD_TABLE)):
            patch[FIELD_TABLE] = [row[FIELD_TABLE]]
        if not _norm_text(old_fields.get(FIELD_PK)):
            patch[FIELD_PK] = row[FIELD_PK]
        updates[old["record_id"]] = patch

    for key in sorted(existing_map.keys()):
        if key in desired_map:
            continue
        old = existing_map[key]
        old_status = _norm_text(old["fields"].get(FIELD_STATUS))
        if old_status == STATUS_RETIRED:
            continue
        updates[old["record_id"]] = {
            FIELD_STATUS: [STATUS_RETIRED],
            FIELD_BATCH: batch_id,
            FIELD_TIME: now_s,
        }
        retired.append(key)

    create_payload = []
    for i in range(0, len(creates), 200):
        create_payload.append([_row_to_api_fields(r) for r in creates[i:i + 200]])
    update_payload = []
    for rid in sorted(updates.keys()):
        update_payload.append({rid: updates[rid]})

    return {
        "batch_id": batch_id,
        "now": now_s,
        "desired_total": len(desired),
        "existing_total": len(existing_map),
        "create_count": len(creates),
        "update_count": len(updates),
        "unchanged_count": len(unchanged),
        "retired_count": len(retired),
        "create_records": create_payload,
        "update_records": update_payload,
        "create_keys": [r[FIELD_ID] for r in creates],
        "update_record_ids": sorted(updates.keys()),
        "retired_keys": retired,
    }


def _identity_guard(ledger, target):
    card = C.read_json(os.path.join(ledger, u"_实例身份卡.json"), {}) or {}
    feishu = card.get("feishu") or {}
    r2_base = (feishu.get("base_id") or u"").strip()
    base = (target.get("base_token") or u"").strip()
    table_id = (target.get("table_id") or u"").strip()
    table_name = (target.get("table_name") or u"").strip()
    if not base or not table_id:
        raise FeishuMirrorError(u"镜像目标缺 base_token/table_id，请先 --bind")
    if table_name != DEFAULT_TABLE_NAME:
        raise FeishuMirrorError(u"镜像归档表名必须为「%s」，收到「%s」" % (DEFAULT_TABLE_NAME, table_name))
    if r2_base and base == r2_base:
        raise FeishuMirrorError(u"安全拒绝：镜像归档不得写入 R2 台账 Base（%s）" % base)
    r2_tables = feishu.get("tables") or {}
    for slot, val in r2_tables.items():
        tid = val.get("table_id") if isinstance(val, dict) else val
        if tid and tid == table_id:
            raise FeishuMirrorError(u"安全拒绝：目标表 %s 是 R2 槽位表 %s" % (table_id, slot))
    return {"r2_base_protected": True, "r2_tables_checked": len(r2_tables)}


def load_target(ledger):
    obj = C.read_json(target_path(ledger), None)
    if not isinstance(obj, dict):
        raise FeishuMirrorError(u"尚未绑定飞书镜像归档表，请先 --bind")
    if obj.get("schema") != ARCHIVE_SCHEMA:
        raise FeishuMirrorError(u"飞书镜像目标配置 schema 不符")
    return obj


def bind_target(ledger, base_token, table_id, table_name=DEFAULT_TABLE_NAME, now_s=None):
    now_s = now_s or C.now_str()
    target = {
        "schema": ARCHIVE_SCHEMA,
        "base_token": (base_token or u"").strip(),
        "table_id": (table_id or u"").strip(),
        "table_name": (table_name or u"").strip(),
        "bound_at": now_s,
    }
    _identity_guard(ledger, target)
    path = target_path(ledger)
    store.ensure_dir(os.path.dirname(path))
    with store.FileLock(path):
        store.atomic_write_json(path, target)
    return {"ok": True, "target_file": path, "target": target}


def _lark_cli_path(cli_path=None):
    return cli_path or os.environ.get("R3_LARK_CLI") or "lark-cli"


def run_lark(args, cli_path=None, timeout=60):
    """执行 lark-cli --as user 并解析 JSON；失败抛 FeishuMirrorError。"""
    cmd = [_lark_cli_path(cli_path), "base"] + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except OSError as e:
        raise FeishuMirrorError(u"无法执行 lark-cli：%s" % e)
    except subprocess.TimeoutExpired:
        raise FeishuMirrorError(u"lark-cli 调用超时：%s" % " ".join(cmd[:3]))
    out = (p.stdout or "").strip()
    try:
        obj = json.loads(out) if out else {}
    except ValueError:
        raise FeishuMirrorError(u"lark-cli 返回不是 JSON（exit=%s）：%s" % (p.returncode, (p.stderr or out)[:300]))
    if p.returncode != 0 or obj.get("ok") is not True:
        err = obj.get("error") or {}
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise FeishuMirrorError(u"飞书调用失败（exit=%s）：%s" % (p.returncode, msg or (p.stderr or out)[:300]))
    return obj


def fetch_existing(base_token, table_id, cli_path=None):
    """读取归档表现有记录（自动分页），返回 [{record_id, fields}]。"""
    out = []
    offset = 0
    while True:
        obj = run_lark([
            "+record-list", "--base-token", base_token, "--table-id", table_id,
            "--as", "user", "--format", "json", "--limit", "200", "--offset", str(offset),
        ], cli_path=cli_path)
        data = obj.get("data") or {}
        names = data.get("fields") or []
        matrix = data.get("data") or []
        rids = data.get("record_id_list") or []
        for idx, row in enumerate(matrix):
            fields = {}
            for j, name in enumerate(names):
                fields[name] = row[j] if j < len(row) else None
            rid = rids[idx] if idx < len(rids) else ""
            out.append({"record_id": rid, "fields": fields})
        if not data.get("has_more"):
            break
        offset += len(matrix)
        if not matrix:
            break
    return out


def _create_in_feishu(base_token, table_id, chunks, cli_path=None):
    ids = []
    for chunk in chunks:
        obj = run_lark([
            "+record-batch-create", "--base-token", base_token, "--table-id", table_id,
            "--as", "user", "--json", json.dumps({"create_records": chunk}, ensure_ascii=False,
                                                  separators=(",", ":")),
        ], cli_path=cli_path)
        data = obj.get("data") or {}
        ids.extend(data.get("record_id_list") or [])
    return ids


def _update_in_feishu(base_token, table_id, updates, cli_path=None):
    done = 0
    for i in range(0, len(updates), 100):
        chunk = {}
        for item in updates[i:i + 100]:
            chunk.update(item)
        run_lark([
            "+record-batch-update", "--base-token", base_token, "--table-id", table_id,
            "--as", "user", "--json", json.dumps({"update_records": chunk}, ensure_ascii=False,
                                                  separators=(",", ":")),
        ], cli_path=cli_path)
        done += len(chunk)
    return done


def make_batch_id(today_s=None):
    now = C.now_str()
    date_s = today_s or C.today_date().strftime("%Y-%m-%d")
    return "FB-%s-%s" % (date_s, now.replace("-", "").replace(":", "").replace(" ", "-"))


def _check_current_payload(ledger, today_s):
    saved_path = MR.mirror_path(ledger, today_s)
    if not os.path.isfile(saved_path):
        raise FeishuMirrorError(u"本地镜像载荷不存在，请先执行 mirror.py --build：%s" % saved_path)
    saved = MR.load_payload(saved_path)
    try:
        current = MR.build_payload(ledger, today=today_s)
    except MR.MirrorError as e:
        raise FeishuMirrorError(u"当前快照无法构建镜像：%s" % e)
    diff = MR.diff_payloads(saved, current)
    if not diff.get("ok"):
        s = diff.get("summary") or {}
        raise FeishuMirrorError(u"本地镜像载荷与当前快照不一致（新增 %s/删除 %s/变更 %s），请先 mirror.py --build" % (
            s.get("added"), s.get("removed"), s.get("changed")))
    return current, saved_path


def sync(ledger, today_s, mode="plan", cli_path=None, batch_id=None, now_s=None):
    """mode=plan 只读飞书；mode=push 执行 upsert。返回结构化结果。"""
    if mode not in ("plan", "push"):
        raise FeishuMirrorError(u"mode 只能是 plan 或 push")
    target = load_target(ledger)
    guard = _identity_guard(ledger, target)
    payload, payload_path = _check_current_payload(ledger, today_s)
    base_token = target["base_token"]
    table_id = target["table_id"]
    existing = fetch_existing(base_token, table_id, cli_path=cli_path)
    batch = batch_id or make_batch_id(today_s)
    plan = build_plan(payload, existing, batch, now_s=now_s)
    result = {
        "ok": True,
        "mode": mode,
        "today": today_s,
        "batch_id": batch,
        "payload_file": payload_path,
        "content_sha256": (payload.get("manifest") or {}).get("content_sha256"),
        "target": {"base_token": base_token, "table_id": table_id,
                   "table_name": target.get("table_name")},
        "guard": guard,
        "network_touched": True,
        "network_write_touched": False,
        "plan": {
            "desired_total": plan["desired_total"],
            "existing_total": plan["existing_total"],
            "create_count": plan["create_count"],
            "update_count": plan["update_count"],
            "unchanged_count": plan["unchanged_count"],
            "retired_count": plan["retired_count"],
        },
        "created_record_ids": [],
        "updated_record_count": 0,
    }
    if mode == "push" and (plan["create_count"] or plan["update_count"]):
        created = _create_in_feishu(base_token, table_id, plan["create_records"], cli_path=cli_path)
        updated = _update_in_feishu(base_token, table_id, plan["update_records"], cli_path=cli_path)
        result["created_record_ids"] = created
        result["updated_record_count"] = updated
        result["network_write_touched"] = True
    log_entry = {
        "synced_at": now_s or C.now_str(),
        "mode": mode,
        "today": today_s,
        "batch_id": batch,
        "content_sha256": result["content_sha256"],
        "plan": result["plan"],
        "created": len(result["created_record_ids"]),
        "updated": result["updated_record_count"],
        "network_write_touched": result["network_write_touched"],
    }
    if mode == "push":
        store.ensure_dir(os.path.dirname(sync_log_path(ledger)))
        store.append_jsonl(sync_log_path(ledger), log_entry)
    return result


def _fake_runner_factory(state):
    """selftest 用假 lark-cli：state 里维护 records 与调用轨迹。"""
    def runner(args, cli_path=None, timeout=60):
        state.setdefault("calls", []).append(list(args))
        cmd = args[0]
        if cmd == "+record-list":
            recs = state.setdefault("records", [])
            names = state.setdefault("names", [])
            start = int(args[args.index("--offset") + 1]) if "--offset" in args else 0
            limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 200
            page = recs[start:start + limit]
            return {"ok": True, "data": {
                "fields": names,
                "data": [[r["fields"].get(n, "") for n in names] for r in page],
                "record_id_list": [r["record_id"] for r in page],
                "has_more": start + limit < len(recs),
            }}
        if cmd == "+record-batch-create":
            payload = json.loads(args[args.index("--json") + 1])
            ids = []
            for rec in payload.get("create_records", []):
                rid = "rec%04d" % (len(state.setdefault("records", [])) + 1)
                state.setdefault("records", []).append({"record_id": rid, "fields": dict(rec)})
                ids.append(rid)
            return {"ok": True, "data": {"record_id_list": ids}}
        if cmd == "+record-batch-update":
            payload = json.loads(args[args.index("--json") + 1])
            by_id = dict((r["record_id"], r) for r in state.setdefault("records", []))
            for rid, patch in (payload.get("update_records") or {}).items():
                if rid in by_id:
                    by_id[rid]["fields"].update(patch)
            return {"ok": True, "data": {}}
        return {"ok": False, "error": {"message": u"未知假命令 %s" % cmd}}
    return runner


def _selftest_sync(ledger, today_s, mode, runner, batch_id=None, now_s=None):
    """selftest 专用：允许注入假 runner，不触达真实飞书。"""
    target = load_target(ledger)
    guard = _identity_guard(ledger, target)
    payload, payload_path = _check_current_payload(ledger, today_s)
    existing = []
    offset = 0
    while True:
        obj = runner(["+record-list", "--base-token", target["base_token"], "--table-id",
                      target["table_id"], "--as", "user", "--format", "json",
                      "--limit", "200", "--offset", str(offset)])
        data = obj.get("data") or {}
        names = data.get("fields") or []
        matrix = data.get("data") or []
        rids = data.get("record_id_list") or []
        for idx, row in enumerate(matrix):
            existing.append({"record_id": rids[idx],
                             "fields": dict((names[j], row[j]) for j in range(len(names)))})
        if not data.get("has_more") or not matrix:
            break
        offset += len(matrix)
    batch = batch_id or make_batch_id(today_s)
    plan = build_plan(payload, existing, batch, now_s=now_s)
    res = {"plan": {k: plan[k] for k in (
        "desired_total", "existing_total", "create_count", "update_count",
        "unchanged_count", "retired_count")}, "network_write_touched": False,
        "created_record_ids": [], "updated_record_count": 0, "guard": guard}
    if mode == "push" and (plan["create_count"] or plan["update_count"]):
        ids = []
        for chunk in plan["create_records"]:
            obj = runner(["+record-batch-create", "--base-token", target["base_token"],
                          "--table-id", target["table_id"], "--as", "user",
                          "--json", json.dumps({"create_records": chunk}, ensure_ascii=False)])
            ids.extend((obj.get("data") or {}).get("record_id_list") or [])
        done = 0
        for item in plan["update_records"]:
            runner(["+record-batch-update", "--base-token", target["base_token"],
                    "--table-id", target["table_id"], "--as", "user",
                    "--json", json.dumps({"update_records": item}, ensure_ascii=False)])
            done += len(item)
        res["created_record_ids"] = ids
        res["updated_record_count"] = done
        res["network_write_touched"] = True
    return res


def run_selftest():
    import tempfile
    import fixtures as F
    print(u"=== 飞书只读镜像归档同步 自测（%s） ===" % VERSION)
    tmp = tempfile.mkdtemp(prefix="edu_r3_feishu_")
    bad = 0
    total = 5
    try:
        ledger = os.path.join(tmp, u"学情台账")
        F.make_sample_ledger(ledger, today="2026-12-23")
        fp_before = store.r2_source_fingerprints(ledger)
        p1 = MR.build_payload(ledger, today="2026-12-23")
        rows = payload_to_archive_rows(p1)
        ok1 = (len(rows) == p1["manifest"]["row_total"]
               and rows == sorted(rows, key=lambda r: (r[FIELD_TABLE], r[FIELD_PK]))
               and all(r[FIELD_ID] == u"%s|%s" % (r[FIELD_TABLE], r[FIELD_PK]) for r in rows)
               and all(len(r[FIELD_HASH]) == 64 for r in rows)
               and store.r2_source_fingerprints(ledger) == fp_before)
        print(u"案例1 载荷转归档行：行数一致、按表/主键排序、记录标识=表|主键：%s"
              % (u"过" if ok1 else u"不合格"))

        MR.write_payload(ledger, p1)
        target = bind_target(ledger, "baseMirror001", "tblMirror001", DEFAULT_TABLE_NAME,
                             now_s="2026-12-23 10:00:00")
        guard = _identity_guard(ledger, target["target"] if "target" in target else target)
        ok2 = (os.path.isfile(target_path(ledger)) and guard["r2_base_protected"] is True)
        print(u"案例2 目标绑定与 R2 隔离护栏就绪：%s" % (u"过" if ok2 else u"不合格"))

        state = {"records": [], "names": ARCHIVE_FIELDS, "calls": []}
        runner = _fake_runner_factory(state)
        s3 = _selftest_sync(ledger, "2026-12-23", "plan", runner,
                            batch_id="FB-T1", now_s="2026-12-23 10:01:00")
        ok3 = (s3["plan"]["create_count"] == p1["manifest"]["row_total"]
               and s3["plan"]["update_count"] == 0
               and s3["network_write_touched"] is False
               and not any(c[0] in ("+record-batch-create", "+record-batch-update")
                           for c in state["calls"]))
        print(u"案例3 --plan 只读列出待创建行，不出现飞书写入调用：%s"
              % (u"过" if ok3 else u"不合格"))

        s4 = _selftest_sync(ledger, "2026-12-23", "push", runner,
                            batch_id="FB-T1", now_s="2026-12-23 10:01:00")
        s4b = _selftest_sync(ledger, "2026-12-23", "plan", runner,
                             batch_id="FB-T2", now_s="2026-12-23 10:02:00")
        ok4 = (s4["created_record_ids"] and len(s4["created_record_ids"]) == p1["manifest"]["row_total"]
               and s4b["plan"]["create_count"] == 0 and s4b["plan"]["update_count"] == 0
               and s4b["plan"]["unchanged_count"] == s4["plan"]["desired_total"]
               and all(r["fields"].get(FIELD_BATCH) == "FB-T1" for r in state["records"]))
        print(u"案例4 --push 首次全量创建，第二次 plan 幂等为 0 变更：%s"
              % (u"过" if ok4 else u"不合格"))

        # 改动一行、删除一行，验证 update 与 retired
        p2 = copy.deepcopy(p1)
        erows = p2["tables"]["error_item"]["rows"]
        erows[0]["data"]["mastery_status"] = u"稳定"
        p2["tables"]["handoff_ticket"]["rows"] = []
        p2["tables"]["handoff_ticket"]["row_count"] = 0
        p2["manifest"]["row_total"] -= 1
        p2["manifest"]["table_counts"]["handoff_ticket"] = 0
        MR.write_payload(ledger, p2)
        # 注意 _check_current_payload 会重建实时快照；这里直接对 build_plan 做等价验证
        plan5 = build_plan(p2, state["records"], "FB-T3", now_s="2026-12-23 10:03:00")
        retired_key = next((k for k in plan5["retired_keys"] if k.startswith("handoff_ticket|")), None)
        changed_rid = None
        for r in state["records"]:
            if _norm_text(r["fields"].get(FIELD_ID)) == u"error_item|" + erows[0]["key"]:
                changed_rid = r["record_id"]
        ok5 = (plan5["create_count"] == 0 and plan5["update_count"] == 2
               and retired_key is not None and changed_rid in plan5["update_record_ids"]
               and any(item[changed_rid].get(FIELD_HASH) for item in plan5["update_records"]
                       if changed_rid in item))
        print(u"案例5 内容变化→更新哈希；行消失→只标记已删除（不物理删除）：%s"
              % (u"过" if ok5 else u"不合格"))
        print(u"-" * 44)
        bad = sum(0 if x else 1 for x in (ok1, ok2, ok3, ok4, ok5))
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0 else u"有 %d 项不通过" % bad))
    finally:
        F.cleanup(tmp)
    return 0 if bad == 0 else 1


def _arg_value(flag):
    for i, a in enumerate(sys.argv):
        if a == flag and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return None


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 飞书只读镜像归档同步 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    ledger = _arg_value("--ledger")
    if not ledger or not os.path.isdir(ledger):
        print(u"需要 --ledger 指向存在的学情台账目录。")
        return 2
    as_json = "--json" in sys.argv
    today = _arg_value("--today")
    if today and not C.is_iso_date(today):
        print(u"--today 格式应为 YYYY-MM-DD")
        return 2
    today = today or C.today_date().strftime("%Y-%m-%d")
    try:
        if "--bind" in sys.argv:
            base_token = _arg_value("--base-token") or u""
            table_id = _arg_value("--table-id") or u""
            table_name = _arg_value("--table-name") or DEFAULT_TABLE_NAME
            res = bind_target(ledger, base_token, table_id, table_name)
            data = dict(res, network_touched=False)
            C.output_envelope({"ok": True, "code": 0, "message": u"已绑定飞书镜像归档表（未联网）",
                               "data": data}, as_json=as_json,
                              title=u"R3 飞书只读镜像归档绑定 %s" % VERSION)
            if not as_json:
                C.print_sediment_footer()
            return 0
        if "--plan" in sys.argv or "--push" in sys.argv:
            mode = "push" if "--push" in sys.argv else "plan"
            res = sync(ledger, today, mode=mode)
            msg = (u"飞书镜像归档同步完成" if mode == "push"
                   else u"飞书镜像归档同步计划已生成（只读飞书，未写入）")
            C.output_envelope({"ok": True, "code": 0, "message": msg, "data": res},
                              as_json=as_json,
                              title=u"R3 飞书只读镜像归档同步 %s" % VERSION)
            if not as_json:
                C.print_sediment_footer()
            return 0
        print(u"请指定 --bind / --plan / --push（可加 --ledger/--today/--json）")
        return 2
    except FeishuMirrorError as e:
        res = {"ok": False, "code": 2, "message": str(e),
               "data": {"network_touched": False, "network_write_touched": False}}
        C.output_envelope(res, as_json=as_json, title=u"R3 飞书只读镜像归档同步 %s" % VERSION)
        if not as_json:
            C.print_sediment_footer()
        return 2


if __name__ == "__main__":
    sys.exit(main())