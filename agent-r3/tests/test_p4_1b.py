# -*- coding: utf-8 -*-
"""R3 P4.1-B 回归自测（unittest）

覆盖：飞书只读镜像归档表绑定的 R2 隔离护栏、载荷→归档行转换、
差异计划（创建/更新/标记已删除/幂等/分批）、--plan 只读、--push 落痕、
本地载荷缺失/过期拒绝、CLI 参数与 --rules、R2 指纹不变。
运行：
  python agent-r3/tests/test_p4_1b.py -v
"""
import os
import sys
import json
import copy
import tempfile
import unittest
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = os.path.abspath(os.path.join(HERE, os.pardir))
SRC = os.path.join(R3, "src")
STATE = os.path.join(SRC, "state")
RUNTIME = os.path.join(SRC, "runtime")
for _p in (SRC, STATE, RUNTIME):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import fixtures as F  # noqa: E402
import store  # noqa: E402
import mirror as MR  # noqa: E402
import feishu_mirror as FM  # noqa: E402

PY = sys.executable
FEISHU_CLI = os.path.join(RUNTIME, "feishu_mirror.py")
TODAY = "2026-12-23"

FAKE_CLI = r'''#!%s
import sys, json, os
state_path = os.environ["R3_FAKE_STATE"]
state = json.load(open(state_path, "r", encoding="utf-8"))
args = sys.argv[1:]
if not args or args[0] != "base":
    print(json.dumps({"ok": False, "error": {"message": "need base"}})); sys.exit(1)
args = args[1:]
cmd = args[0]
state.setdefault("calls", []).append(list(args))

def flag(name):
    if name in args:
        i = args.index(name)
        return args[i + 1] if i + 1 < len(args) else ""
    return ""

def save():
    json.dump(state, open(state_path, "w", encoding="utf-8"), ensure_ascii=False)

if cmd == "+record-list":
    recs = state.setdefault("records", [])
    names = state.setdefault("names", [])
    offset = int(flag("--offset") or 0)
    limit = int(flag("--limit") or 200)
    page = recs[offset:offset + limit]
    out = {"ok": True, "data": {
        "fields": names,
        "data": [[r["fields"].get(n, "") for n in names] for r in page],
        "record_id_list": [r["record_id"] for r in page],
        "has_more": offset + limit < len(recs),
    }}
    save(); print(json.dumps(out, ensure_ascii=False)); sys.exit(0)
if cmd == "+record-batch-create":
    payload = json.loads(flag("--json"))
    ids = []
    for rec in payload.get("create_records", []):
        rid = "rec%%04d" %% (len(state.setdefault("records", [])) + 1)
        state.setdefault("records", []).append({"record_id": rid, "fields": dict(rec)})
        ids.append(rid)
    save(); print(json.dumps({"ok": True, "data": {"record_id_list": ids}}, ensure_ascii=False)); sys.exit(0)
if cmd == "+record-batch-update":
    payload = json.loads(flag("--json"))
    by_id = dict((r["record_id"], r) for r in state.setdefault("records", []))
    for rid, patch in (payload.get("update_records") or {}).items():
        if rid in by_id:
            by_id[rid]["fields"].update(patch)
    save(); print(json.dumps({"ok": True, "data": {}}, ensure_ascii=False)); sys.exit(0)
print(json.dumps({"ok": False, "error": {"message": "unknown"}})); sys.exit(1)
''' % PY


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p41b_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today=TODAY)
        self.fake_state = os.path.join(self.tmp, "fake_state.json")
        self.fake_cli = os.path.join(self.tmp, "fake_lark.py")
        with open(self.fake_state, "w", encoding="utf-8") as f:
            json.dump({"records": [], "names": FM.ARCHIVE_FIELDS, "calls": []}, f, ensure_ascii=False)
        with open(self.fake_cli, "w", encoding="utf-8") as f:
            f.write(FAKE_CLI)
        os.chmod(self.fake_cli, 0o755)
        self.old_env = os.environ.get("R3_LARK_CLI")
        self.old_fake_state = os.environ.get("R3_FAKE_STATE")
        os.environ["R3_LARK_CLI"] = self.fake_cli
        os.environ["R3_FAKE_STATE"] = self.fake_state

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("R3_LARK_CLI", None)
        else:
            os.environ["R3_LARK_CLI"] = self.old_env
        if self.old_fake_state is None:
            os.environ.pop("R3_FAKE_STATE", None)
        else:
            os.environ["R3_FAKE_STATE"] = self.old_fake_state
        F.cleanup(self.tmp)

    def payload(self):
        return MR.build_payload(self.ledger, today=TODAY)

    def prepare(self):
        p = self.payload()
        MR.write_payload(self.ledger, p)
        FM.bind_target(self.ledger, "baseMirror001", "tblMirror001")
        return p

    def fake(self):
        with open(self.fake_state, "r", encoding="utf-8") as f:
            return json.load(f)

    def run_cli(self, args):
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["R3_LARK_CLI"] = self.fake_cli
        env["R3_FAKE_STATE"] = self.fake_state
        p = subprocess.run([PY, FEISHU_CLI] + list(args), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120, env=env)
        return p.returncode, p.stdout or "", p.stderr or ""

    def existing_from_payload(self, p, batch="FB-OLD", now="2026-12-23 09:00:00"):
        recs = []
        for i, row in enumerate(FM.payload_to_archive_rows(p), 1):
            full = dict(row)
            full[FM.FIELD_BATCH] = batch
            full[FM.FIELD_TIME] = now
            recs.append({"record_id": "rec%04d" % i,
                         "fields": FM._row_to_api_fields(full)})
        return recs


class TestArchiveRows(Base):
    def test_rows_fixed_fields_and_order(self):
        p = self.payload()
        rows = FM.payload_to_archive_rows(p)
        self.assertEqual(len(rows), p["manifest"]["row_total"])
        self.assertEqual(rows, sorted(rows, key=lambda r: (r[FM.FIELD_TABLE], r[FM.FIELD_PK])))
        self.assertEqual(set(rows[0].keys()),
                         {FM.FIELD_ID, FM.FIELD_TABLE, FM.FIELD_PK, FM.FIELD_JSON,
                          FM.FIELD_HASH, FM.FIELD_STATUS})
        for r in rows:
            self.assertEqual(r[FM.FIELD_ID], "%s|%s" % (r[FM.FIELD_TABLE], r[FM.FIELD_PK]))
            self.assertEqual(len(r[FM.FIELD_HASH]), 64)

    def test_hash_ignores_volatile_fields(self):
        p1 = self.payload()
        p2 = copy.deepcopy(p1)
        p2["tables"]["student_profile"]["rows"][0]["data"]["updated_at"] = "1999-01-01 00:00:00"
        r1 = FM.payload_to_archive_rows(p1)
        r2 = FM.payload_to_archive_rows(p2)
        self.assertEqual([r[FM.FIELD_HASH] for r in r1], [r[FM.FIELD_HASH] for r in r2])

    def test_invalid_schema_rejected(self):
        p = self.payload()
        p["schema"] = "edu-mirror/v0"
        with self.assertRaises(FM.FeishuMirrorError):
            FM.payload_to_archive_rows(p)

    def test_missing_mirror_table_rejected(self):
        p = self.payload()
        del p["tables"]["handoff_ticket"]
        with self.assertRaises(FM.FeishuMirrorError):
            FM.payload_to_archive_rows(p)

    def test_empty_key_rejected(self):
        p = self.payload()
        p["tables"]["student_profile"]["rows"][0]["key"] = " "
        with self.assertRaises(FM.FeishuMirrorError):
            FM.payload_to_archive_rows(p)


class TestBindGuard(Base):
    def test_bind_success_and_file(self):
        res = FM.bind_target(self.ledger, "baseMirror001", "tblMirror001")
        self.assertTrue(res["ok"])
        obj = C.read_json(FM.target_path(self.ledger), {})
        self.assertEqual(obj["schema"], FM.ARCHIVE_SCHEMA)
        self.assertEqual(obj["base_token"], "baseMirror001")
        self.assertEqual(obj["table_id"], "tblMirror001")
        self.assertEqual(obj["table_name"], FM.DEFAULT_TABLE_NAME)

    def test_bind_rejects_same_r2_base(self):
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = C.read_json(card_path, {})
        card["feishu"] = {"base_id": "baseR2001", "tables": {"error_item": {"table_id": "tblR2A"}}}
        C.write_json(card_path, card)
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "baseR2001", "tblMirror001")

    def test_bind_rejects_r2_slot_table(self):
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = C.read_json(card_path, {})
        card["feishu"] = {"base_id": "baseR2001", "tables": {"error_item": {"table_id": "tblR2A"}}}
        C.write_json(card_path, card)
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "baseMirror001", "tblR2A")

    def test_bind_rejects_wrong_table_name(self):
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "baseMirror001", "tblMirror001", u"错题库")

    def test_bind_rejects_missing_ids(self):
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "", "tblMirror001")
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "baseMirror001", "")

    def test_bind_rejects_string_slot_table(self):
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = C.read_json(card_path, {})
        card["feishu"] = {"base_id": "baseR2001", "tables": {"error_item": "tblR2A"}}
        C.write_json(card_path, card)
        with self.assertRaises(FM.FeishuMirrorError):
            FM.bind_target(self.ledger, "baseMirror001", "tblR2A")


class TestBuildPlan(Base):
    def test_initial_plan_all_creates(self):
        p = self.payload()
        plan = FM.build_plan(p, [], "FB-1", now_s="2026-12-23 10:00:00")
        self.assertEqual(plan["create_count"], p["manifest"]["row_total"])
        self.assertEqual(plan["update_count"], 0)
        self.assertEqual(plan["unchanged_count"], 0)
        self.assertEqual(sum(len(c) for c in plan["create_records"]), plan["create_count"])
        first = plan["create_records"][0][0]
        self.assertEqual(first[FM.FIELD_BATCH], "FB-1")
        self.assertEqual(first[FM.FIELD_TIME], "2026-12-23 10:00:00")
        self.assertIn(FM.FIELD_ID, first)

    def test_plan_idempotent(self):
        p = self.payload()
        existing = self.existing_from_payload(p)
        plan = FM.build_plan(p, existing, "FB-2", now_s="2026-12-23 10:01:00")
        self.assertEqual(plan["create_count"], 0)
        self.assertEqual(plan["update_count"], 0)
        self.assertEqual(plan["unchanged_count"], plan["desired_total"])

    def test_plan_changed_row_updates_hash(self):
        p = self.payload()
        existing = self.existing_from_payload(p)
        p2 = copy.deepcopy(p)
        erows = p2["tables"]["error_item"]["rows"]
        erows[0]["data"]["mastery_status"] = u"稳定"
        plan = FM.build_plan(p2, existing, "FB-3", now_s="2026-12-23 10:02:00")
        self.assertEqual(plan["create_count"], 0)
        self.assertEqual(plan["update_count"], 1)
        item = plan["update_records"][0]
        rid = list(item.keys())[0]
        self.assertIn(FM.FIELD_HASH, item[rid])
        self.assertNotIn(FM.FIELD_ID, item[rid])

    def test_plan_retires_missing_rows_without_delete(self):
        p = self.payload()
        existing = self.existing_from_payload(p)
        p2 = copy.deepcopy(p)
        p2["tables"]["handoff_ticket"]["rows"] = []
        p2["tables"]["handoff_ticket"]["row_count"] = 0
        plan = FM.build_plan(p2, existing, "FB-4", now_s="2026-12-23 10:03:00")
        self.assertEqual(plan["create_count"], 0)
        self.assertEqual(plan["update_count"], 1)
        self.assertEqual(len(plan["retired_keys"]), 1)
        rid = list(plan["update_records"][0].keys())[0]
        patch = plan["update_records"][0][rid]
        self.assertEqual(patch[FM.FIELD_STATUS], [FM.STATUS_RETIRED])
        self.assertNotIn("+record-delete", json.dumps(plan, ensure_ascii=False))

    def test_plan_restores_retired_row(self):
        p = self.payload()
        existing = self.existing_from_payload(p)
        for r in existing:
            if FM._norm_text(r["fields"][FM.FIELD_ID]).startswith("handoff_ticket|"):
                r["fields"][FM.FIELD_STATUS] = [FM.STATUS_RETIRED]
        plan = FM.build_plan(p, existing, "FB-5", now_s="2026-12-23 10:04:00")
        self.assertEqual(plan["create_count"], 0)
        self.assertEqual(plan["update_count"], 1)
        rid = list(plan["update_records"][0].keys())[0]
        self.assertEqual(plan["update_records"][0][rid][FM.FIELD_STATUS], [FM.STATUS_CURRENT])

    def test_create_chunking_over_200(self):
        p = self.payload()
        rows = []
        for i in range(205):
            rows.append({"key": "DP-2026-%04d" % i, "data": {"plan_id": "DP-2026-%04d" % i, "quota": 0}})
        for t in p["tables"].values():
            t["rows"] = []
            t["row_count"] = 0
        p["tables"]["daily_plan"] = {"primary_key": "plan_id", "row_count": len(rows), "rows": rows}
        plan = FM.build_plan(p, [], "FB-6")
        self.assertEqual(len(plan["create_records"]), 2)
        self.assertEqual(len(plan["create_records"][0]), 200)
        self.assertEqual(len(plan["create_records"][1]), 5)

    def test_plan_keys_sorted_deterministic(self):
        p = self.payload()
        a = FM.build_plan(p, [], "FB-7", now_s="2026-12-23 10:00:00")
        b = FM.build_plan(p, [], "FB-7", now_s="2026-12-23 10:00:00")
        self.assertEqual(a["create_keys"], b["create_keys"])
        self.assertEqual(a["create_keys"], sorted(a["create_keys"]))


class TestSyncWithFakeCli(Base):
    def test_plan_only_reads_feishu(self):
        self.prepare()
        res = FM.sync(self.ledger, TODAY, mode="plan")
        self.assertTrue(res["ok"])
        self.assertTrue(res["network_touched"])
        self.assertFalse(res["network_write_touched"])
        self.assertEqual(res["plan"]["create_count"], res["plan"]["desired_total"])
        calls = self.fake()["calls"]
        self.assertTrue(any(c[0] == "+record-list" for c in calls))
        self.assertFalse(any(c[0] in ("+record-batch-create", "+record-batch-update") for c in calls))
        self.assertFalse(os.path.exists(FM.sync_log_path(self.ledger)))

    def test_push_creates_then_second_plan_idempotent(self):
        p = self.prepare()
        res = FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-P1",
                      now_s="2026-12-23 10:10:00")
        self.assertTrue(res["network_write_touched"])
        self.assertEqual(len(res["created_record_ids"]), p["manifest"]["row_total"])
        self.assertEqual(res["updated_record_count"], 0)
        self.assertTrue(os.path.isfile(FM.sync_log_path(self.ledger)))
        state = self.fake()
        self.assertEqual(len(state["records"]), p["manifest"]["row_total"])
        plan2 = FM.sync(self.ledger, TODAY, mode="plan", batch_id="FB-P2",
                        now_s="2026-12-23 10:11:00")
        self.assertEqual(plan2["plan"]["create_count"], 0)
        self.assertEqual(plan2["plan"]["update_count"], 0)
        self.assertEqual(plan2["plan"]["unchanged_count"], p["manifest"]["row_total"])

    def test_push_update_and_retire_path(self):
        self.prepare()
        FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-P1",
                now_s="2026-12-23 10:10:00")
        # 直接在假飞书状态里模拟归档表需更新/淘汰
        state = self.fake()
        target_id = next(r["record_id"] for r in state["records"]
                         if FM._norm_text(r["fields"].get(FM.FIELD_ID)).startswith("handoff_ticket|"))
        for r in state["records"]:
            if r["record_id"] == target_id:
                r["fields"][FM.FIELD_STATUS] = [FM.STATUS_RETIRED]
        # 把一行内容哈希改坏，触发更新
        first_id = state["records"][0]["record_id"]
        state["records"][0]["fields"][FM.FIELD_HASH] = "0" * 64
        with open(self.fake_state, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        res = FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-P2",
                      now_s="2026-12-23 10:12:00")
        self.assertEqual(res["plan"]["create_count"], 0)
        self.assertEqual(res["plan"]["update_count"], 2)
        self.assertEqual(res["updated_record_count"], 2)
        after = self.fake()
        row_handoff = next(r for r in after["records"] if r["record_id"] == target_id)
        self.assertEqual(FM._norm_text(row_handoff["fields"][FM.FIELD_STATUS]), FM.STATUS_CURRENT)
        row_first = next(r for r in after["records"] if r["record_id"] == first_id)
        self.assertNotEqual(FM._norm_text(row_first["fields"][FM.FIELD_HASH]), "0" * 64)

    def test_push_log_appends_only_push(self):
        self.prepare()
        FM.sync(self.ledger, TODAY, mode="plan", batch_id="FB-L0")
        self.assertFalse(os.path.exists(FM.sync_log_path(self.ledger)))
        FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-L1")
        FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-L2")
        lines = store.read_jsonl(FM.sync_log_path(self.ledger))
        self.assertEqual(len(lines), 2)
        self.assertEqual([x["batch_id"] for x in lines], ["FB-L1", "FB-L2"])
        self.assertTrue(lines[0]["network_write_touched"])
        self.assertFalse(lines[1]["network_write_touched"])

    def test_missing_payload_rejected(self):
        FM.bind_target(self.ledger, "baseMirror001", "tblMirror001")
        with self.assertRaises(FM.FeishuMirrorError):
            FM.sync(self.ledger, TODAY, mode="plan")
        self.assertEqual(self.fake()["calls"], [])

    def test_stale_payload_rejected(self):
        self.prepare()
        csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        txt = C.read_text(csvp)
        with open(csvp, "w", encoding="utf-8", newline="") as f:
            f.write(txt.replace(u"把相向看成同向，未画线段图", u"把相向看成同向，未画线段图。", 1))
        with self.assertRaises(FM.FeishuMirrorError):
            FM.sync(self.ledger, TODAY, mode="plan")

    def test_unbound_target_rejected(self):
        MR.write_payload(self.ledger, self.payload())
        with self.assertRaises(FM.FeishuMirrorError):
            FM.sync(self.ledger, TODAY, mode="plan")

    def test_r2_guard_at_sync_time(self):
        self.prepare()
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = C.read_json(card_path, {})
        card["feishu"] = {"base_id": "baseMirror001", "tables": {}}
        C.write_json(card_path, card)
        with self.assertRaises(FM.FeishuMirrorError):
            FM.sync(self.ledger, TODAY, mode="plan")

    def test_sync_does_not_change_r2_fingerprints(self):
        self.prepare()
        fp_before = store.r2_source_fingerprints(self.ledger)
        FM.sync(self.ledger, TODAY, mode="push", batch_id="FB-FP")
        self.assertEqual(store.r2_source_fingerprints(self.ledger), fp_before)

    def test_norm_text_shapes(self):
        self.assertEqual(FM._norm_text(["当前"]), "当前")
        self.assertEqual(FM._norm_text({"text": "abc"}), "abc")
        self.assertEqual(FM._norm_text(None), "")


class TestCli(Base):
    def test_rules_include_f01_to_f08(self):
        p = subprocess.run([PY, FEISHU_CLI, "--rules"], capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        self.assertEqual(p.returncode, 0)
        for i in range(1, 9):
            self.assertIn("F%02d" % i, p.stdout)

    def test_cli_bind_and_plan_json(self):
        MR.write_payload(self.ledger, self.payload())
        rc, out, err = self.run_cli(["--ledger", self.ledger, "--bind",
                                     "--base-token", "baseMirror001", "--table-id", "tblMirror001",
                                     "--json"])
        self.assertEqual(rc, 0, msg=err)
        obj = json.loads(out)
        self.assertTrue(obj["ok"])
        rc, out, err = self.run_cli(["--ledger", self.ledger, "--today", TODAY,
                                     "--plan", "--json"])
        self.assertEqual(rc, 0, msg=err)
        obj = json.loads(out)
        self.assertTrue(obj["ok"])
        self.assertEqual(obj["data"]["mode"], "plan")
        self.assertFalse(obj["data"]["network_write_touched"])

    def test_cli_push_without_bind_fails_exit2(self):
        MR.write_payload(self.ledger, self.payload())
        rc, out, err = self.run_cli(["--ledger", self.ledger, "--today", TODAY,
                                     "--push", "--json"])
        self.assertEqual(rc, 2)
        obj = json.loads(out)
        self.assertFalse(obj["ok"])

    def test_cli_bad_today_exit2(self):
        rc, out, err = self.run_cli(["--ledger", self.ledger, "--today", "2026/12/23", "--plan"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)