# -*- coding: utf-8 -*-
"""R3 P4.1-A 回归自测（unittest）

覆盖：飞书只读镜像本地载荷构建（8 表、主键排序、不联网、不写 R2）、
载荷落盘 `_r3/mirror/<date>/payload.json`、易变字段忽略、逐表逐行对拍、
CLI --build/--diff/--rules、R2 只读保护与 schema 校验。
运行：
  python agent-r3/tests/test_p4_1.py -v
"""
import os
import sys
import ast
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
import writer as WR  # noqa: E402
import mirror as MR  # noqa: E402

PY = sys.executable
MIRROR_CLI = os.path.join(RUNTIME, "mirror.py")


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env,
                       cwd=os.path.dirname(R3))
    return p.returncode, p.stdout or "", p.stderr or ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p41_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today="2026-12-23")
        self.csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        self.payload_path = os.path.join(self.ledger, "_r3", "mirror", "2026-12-23", "payload.json")

    def tearDown(self):
        F.cleanup(self.tmp)

    def payload(self):
        return MR.build_payload(self.ledger, today="2026-12-23")


class TestMirrorPayload(Base):
    def test_schema_and_table_counts(self):
        p = self.payload()
        self.assertEqual(p["schema"], "edu-mirror/v1")
        self.assertEqual(p["version"], "R1")
        self.assertTrue(p["network_touched"] is False)
        self.assertEqual(p["today"], "2026-12-23")
        c = p["manifest"]["table_counts"]
        self.assertEqual(c["student_profile"], 1)
        self.assertEqual(c["subject"], 9)
        self.assertEqual(c["knowledge_point"], 3)
        self.assertEqual(c["error_item"], 5)
        self.assertGreaterEqual(c["recheck_task"], 4)
        self.assertEqual(c["daily_plan"], 0)
        self.assertEqual(c["handoff_ticket"], 1)
        self.assertEqual(c["textbook_volume"], 2)
        self.assertEqual(p["manifest"]["row_total"], sum(c.values()))

    def test_rows_sorted_and_primary_keys(self):
        p = self.payload()
        for name, spec in p["tables"].items():
            keys = [r["key"] for r in spec["rows"]]
            self.assertEqual(keys, sorted(keys), msg=name)
            self.assertEqual(spec["row_count"], len(keys), msg=name)
            self.assertTrue(all(k for k in keys), msg=name)
            for r in spec["rows"]:
                self.assertIn(spec["primary_key"], r["data"])

    def test_content_sha_stable_and_ignore_fields(self):
        p1 = self.payload()
        p2 = self.payload()
        p2["generated_at"] = "1999-01-01 00:00:00"
        for row in p2["tables"]["student_profile"]["rows"]:
            row["data"]["updated_at"] = "1999-01-01 00:00:00"
        self.assertEqual(p1["manifest"]["content_sha256"], p2["manifest"]["content_sha256"])
        self.assertTrue(MR.diff_payloads(p1, p2)["ok"])
        self.assertEqual(p1["manifest"]["normalize_ignore"], list(MR.VOLATILE_FIELDS))

    def test_content_sha_changes_on_real_change(self):
        p1 = self.payload()
        p2 = copy.deepcopy(p1)
        p2["tables"]["error_item"]["rows"][0]["data"]["mastery_status"] = u"稳定"
        self.assertNotEqual(
            MR._content_sha("2026-12-23", p1["tables"]),
            MR._content_sha("2026-12-23", p2["tables"]))

    def test_missing_ledger_rejected(self):
        with self.assertRaises(MR.MirrorError):
            MR.build_payload(os.path.join(self.tmp, "nope"), today="2026-12-23")

    def test_invalid_snapshot_rejected(self):
        snap = {"meta": {"validation": {"ok": False, "error_count": 2}},
                "entities": {}}
        with self.assertRaises(MR.MirrorError) as cm:
            MR.build_payload(self.ledger, today="2026-12-23", snapshot=snap)
        self.assertIn("校验未通过", str(cm.exception))

    def test_duplicate_primary_key_rejected(self):
        snap = {
            "schema": "edu-state-model/v1",
            "generated_at": "2026-12-23 20:00:00",
            "baseline": "R2.9.39",
            "entities": {
                "error_item": [
                    {"record_id": "RJ-1215-01", "mastery_status": u"未开始"},
                    {"record_id": "RJ-1215-01", "mastery_status": u"短期通过"},
                ],
            },
            "meta": {"validation": {"ok": True, "counts": {}}, "counts": {}},
        }
        with self.assertRaises(MR.MirrorError) as cm:
            MR.build_payload(self.ledger, today="2026-12-23", snapshot=snap)
        self.assertIn("主键重复", str(cm.exception))

    def test_missing_primary_key_rejected(self):
        snap = {
            "schema": "edu-state-model/v1",
            "generated_at": "2026-12-23 20:00:00",
            "baseline": "R2.9.39",
            "entities": {"handoff_ticket": [{"item": u"缺单号"}]},
            "meta": {"validation": {"ok": True, "counts": {}}, "counts": {}},
        }
        with self.assertRaises(MR.MirrorError) as cm:
            MR.build_payload(self.ledger, today="2026-12-23", snapshot=snap)
        self.assertIn("缺少主键", str(cm.exception))


class TestMirrorDiff(Base):
    def test_identical_with_different_volatile_fields(self):
        p1 = self.payload()
        p2 = self.payload()
        p2["generated_at"] = "2099-01-01 00:00:00"
        p2["source"]["snapshot_generated_at"] = "2099-01-01 00:00:00"
        for table in p2["tables"].values():
            for row in table["rows"]:
                if "created_at" in row["data"]:
                    row["data"]["created_at"] = "2099-01-01 00:00:00"
                if "updated_at" in row["data"]:
                    row["data"]["updated_at"] = "2099-01-01 00:00:00"
        d = MR.diff_payloads(p1, p2)
        self.assertTrue(d["ok"], msg=d)
        self.assertTrue(d["summary"]["identical"])
        self.assertEqual(d["summary"]["tables_changed"], [])
        self.assertEqual(d["content_sha256"]["mirror"], d["content_sha256"]["current"])

    def test_changed_field_detail(self):
        p1 = self.payload()
        p2 = copy.deepcopy(p1)
        row = p2["tables"]["error_item"]["rows"][0]
        old = row["data"]["mastery_status"]
        row["data"]["mastery_status"] = u"稳定"
        d = MR.diff_payloads(p1, p2)
        self.assertFalse(d["ok"])
        self.assertEqual(d["summary"]["changed"], 1)
        self.assertEqual(d["summary"]["tables_changed"], ["error_item"])
        item = d["tables"]["error_item"]["changed"][0]
        self.assertEqual(item["key"], row["key"])
        fields = dict((f["field"], f) for f in item["fields"])
        self.assertEqual(fields["mastery_status"]["before"], old)
        self.assertEqual(fields["mastery_status"]["after"], u"稳定")

    def test_added_and_removed_rows(self):
        p1 = self.payload()
        p2 = copy.deepcopy(p1)
        p2["tables"]["daily_plan"]["rows"].append({
            "key": "DP-2026-12-23",
            "data": {"plan_id": "DP-2026-12-23", "quota": 2, "tail": u"到期未复测 1｜积压 0"},
        })
        p2["tables"]["daily_plan"]["row_count"] = 1
        p2["tables"]["handoff_ticket"]["rows"] = []
        p2["tables"]["handoff_ticket"]["row_count"] = 0
        d = MR.diff_payloads(p1, p2)
        self.assertFalse(d["ok"])
        self.assertEqual(d["summary"]["added"], 1)
        self.assertEqual(d["summary"]["removed"], 1)
        self.assertEqual(d["tables"]["daily_plan"]["added"], ["DP-2026-12-23"])
        self.assertEqual(d["tables"]["handoff_ticket"]["removed"], ["T-0001"])

    def test_row_order_does_not_create_diff(self):
        p1 = self.payload()
        p2 = copy.deepcopy(p1)
        p2["tables"]["error_item"]["rows"].reverse()
        self.assertTrue(MR.diff_payloads(p1, p2)["ok"])

    def test_schema_mismatch(self):
        p1 = self.payload()
        p2 = dict(p1, schema="edu-mirror/v0")
        d = MR.diff_payloads(p2, p1)
        self.assertFalse(d["ok"])
        self.assertEqual(d.get("error"), "schema_mismatch")

    def test_invalid_payload(self):
        d = MR.diff_payloads([], {})
        self.assertFalse(d["ok"])
        self.assertEqual(d.get("error"), "invalid_payload")


class TestMirrorWriteAndCli(Base):
    def test_write_payload_path_and_r2_untouched(self):
        fp0 = store.r2_source_fingerprints(self.ledger)
        p = self.payload()
        wr = MR.write_payload(self.ledger, p)
        self.assertTrue(wr["ok"])
        self.assertEqual(wr["mirror_file"], "_r3/mirror/2026-12-23/payload.json")
        self.assertTrue(os.path.isfile(self.payload_path))
        saved = C.read_json(self.payload_path)
        self.assertEqual(saved["manifest"]["content_sha256"], p["manifest"]["content_sha256"])
        self.assertEqual(store.r2_source_fingerprints(self.ledger), fp0)

    def test_cli_rules(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--rules"])
        self.assertEqual(rc, 0, msg=out + err)
        self.assertIn("M01", out)
        self.assertIn("M08", out)
        self.assertIn("不联网", out)

    def test_cli_build_and_diff_match(self):
        fp0 = store.r2_source_fingerprints(self.ledger)
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026-12-23", "--build", "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-800:])
        env = json.loads(out)
        self.assertTrue(env["ok"])
        self.assertFalse(env["data"]["network_touched"])
        self.assertEqual(env["data"]["mirror_file"], "_r3/mirror/2026-12-23/payload.json")
        self.assertEqual(env["data"]["table_counts"]["daily_plan"], 0)
        self.assertTrue(os.path.isfile(self.payload_path))
        sha0 = C.sha256_file(self.payload_path)
        rc2, out2, err2 = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                               "--today", "2026-12-23", "--diff", "--json"])
        self.assertEqual(rc2, 0, msg=(out2 + err2)[-800:])
        env2 = json.loads(out2)
        self.assertTrue(env2["ok"])
        self.assertTrue(env2["data"]["summary"]["identical"])
        self.assertEqual(C.sha256_file(self.payload_path), sha0)
        self.assertEqual(store.r2_source_fingerprints(self.ledger), fp0)

    def test_cli_diff_detects_r2_update(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026-12-23", "--build", "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-500:])
        orig = WR.load_error_item(self.ledger, "RJ-1215-01")[0]
        w = WR.write_error_item(self.ledger, "AG-DAILY", "LS-TEST", "RJ-1215-01", {
            "mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
            "last_action_at": "2026-12-23"}, existing=orig, reason=u"镜像对拍测试")
        self.assertTrue(w["ok"], msg=w)
        rc2, out2, err2 = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                               "--today", "2026-12-23", "--diff", "--json"])
        self.assertEqual(rc2, 3, msg=(out2 + err2)[-800:])
        env = json.loads(out2)
        self.assertFalse(env["ok"])
        self.assertEqual(env["data"]["summary"]["changed"], 1)
        self.assertIn("error_item", env["data"]["summary"]["tables_changed"])
        item = env["data"]["tables"]["error_item"]["changed"][0]
        self.assertTrue(any(f["field"] == "mastery_status" for f in item["fields"]))

    def test_cli_diff_detects_new_daily_plan(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026-12-23", "--build", "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-500:])
        WR.write_daily_plan(self.ledger, "AG-DAILY", "LS-TEST", "DP-2026-12-23", "create", {
            "student_id": "EDU-a2b3c4d5", "quota": 0, "backlog": 0, "overdue": 1,
            "backlog_mode": False, "tasks": [], "budget": {},
            "tail": u"到期未复测 1｜积压 0", "generated_by": u"每日计划.py R1",
            "status": u"已发布"})
        rc2, out2, err2 = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                               "--today", "2026-12-23", "--diff", "--json"])
        self.assertEqual(rc2, 3, msg=(out2 + err2)[-800:])
        env = json.loads(out2)
        self.assertEqual(env["data"]["summary"]["added"], 1)
        self.assertEqual(env["data"]["tables"]["daily_plan"]["added"], ["DP-2026-12-23"])

    def test_cli_diff_missing_file(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026-12-23", "--diff", "--json"])
        self.assertEqual(rc, 3)
        env = json.loads(out)
        self.assertFalse(env["ok"])
        self.assertFalse(env["data"]["network_touched"])

    def test_cli_build_human_footer(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026-12-23", "--build"])
        self.assertEqual(rc, 0, msg=(out + err)[-500:])
        self.assertIn(u"本次沉淀", out)

    def test_cli_bad_args(self):
        rc, out, err = run_cli(MIRROR_CLI, ["--ledger", self.ledger,
                                            "--today", "2026/12/23", "--build"])
        self.assertEqual(rc, 2)
        rc2, out2, err2 = run_cli(MIRROR_CLI, ["--today", "2026-12-23", "--build"])
        self.assertEqual(rc2, 2)

    def test_no_network_imports(self):
        src = C.read_text(MIRROR_CLI)
        tree = ast.parse(src)
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        for banned in ("urllib", "requests", "http", "httpx", "socket", "feishu", "lark"):
            self.assertNotIn(banned, mods, msg=banned)
        self.assertNotIn("http://", src)
        self.assertNotIn("https://", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
