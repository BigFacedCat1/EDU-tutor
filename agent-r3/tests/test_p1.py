# -*- coding: utf-8 -*-
"""R3 P1 回归自测（unittest）
覆盖：状态模型校验、快照迁移器只读与数量、查询器、只读工具封装、CLI 入口。
运行：
  python agent-r3/tests/test_p1.py -v
或
  python -m unittest discover -s agent-r3/tests -p "test_*.py" -v
"""
import os
import sys
import json
import shutil
import unittest
import tempfile
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = os.path.abspath(os.path.join(HERE, os.pardir))
SRC = os.path.join(R3, "src")
STATE = os.path.join(SRC, "state")
TOOLS = os.path.join(SRC, "tools")
for _p in (SRC, STATE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import model as M  # noqa: E402
import fixtures as F  # noqa: E402
import snapshot_builder as SB  # noqa: E402
import query as Q  # noqa: E402
import readonly as RO  # noqa: E402

PY = sys.executable


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env)
    return p.returncode, p.stdout or "", p.stderr or ""


class BaseLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="edu_r3_test_")
        cls.ledger = os.path.join(cls.tmp, u"学情台账")
        F.make_sample_ledger(cls.ledger, today="2026-12-23")
        cls.snap = SB.build_snapshot(cls.ledger, today="2026-12-23")

    @classmethod
    def tearDownClass(cls):
        F.cleanup(cls.tmp)


class TestStateModel(BaseLedger):
    def test_entities_loaded(self):
        m = M.load_model()
        self.assertEqual(m["schema"], "edu-state-model/v1")
        names = M.entity_names(m)
        self.assertEqual(len(names), 14)
        for must in ("student_profile", "subject", "knowledge_point", "error_item",
                     "recheck_task", "exam_paper", "learning_session", "daily_plan",
                     "event_log", "audit_record"):
            self.assertIn(must, names)

    def test_fixture_snapshot_ok(self):
        v = self.snap["meta"]["validation"]
        self.assertTrue(v["ok"], v["errors"])
        self.assertEqual(self.snap["meta"]["errors"], [])

    def test_duplicate_pk_error(self):
        bad = json.loads(json.dumps(self.snap))
        bad["entities"]["error_item"].append(dict(bad["entities"]["error_item"][0]))
        v = M.validate_snapshot(bad, M.load_model())
        self.assertFalse(v["ok"])
        self.assertTrue(any(u"主键重复" in e for e in v["errors"]))

    def test_enum_and_missing_required(self):
        bad = json.loads(json.dumps(self.snap))
        bad["entities"]["error_item"][0]["subject"] = "XX"
        del bad["entities"]["handoff_ticket"][0]["item"]
        v = M.validate_snapshot(bad, M.load_model())
        self.assertFalse(v["ok"])
        self.assertTrue(any("handoff_ticket" in e and u"缺必填字段" in e for e in v["errors"]))
        self.assertTrue(any("error_item" in w and u"subject" in w for w in v["warnings"]))


class TestSnapshotBuilder(BaseLedger):
    def test_counts(self):
        c = self.snap["meta"]["counts"]
        self.assertEqual(c["student_profile"], 1)
        self.assertEqual(c["subject"], 9)
        self.assertEqual(c["knowledge_point"], 3)
        self.assertEqual(c["error_item"], 5)
        self.assertEqual(c["textbook_volume"], 2)
        self.assertEqual(c["handoff_ticket"], 1)
        self.assertGreaterEqual(c["recheck_task"], 4)

    def test_books_not_merged(self):
        books = [e["book"] for e in self.snap["entities"]["error_item"]]
        self.assertEqual(books.count("S"), 4)
        self.assertEqual(books.count("D"), 1)

    def test_derived_flags(self):
        by_id = dict((e["record_id"], e) for e in self.snap["entities"]["error_item"])
        self.assertTrue(by_id["RJ-1215-01"]["derived.is_backlog"])
        self.assertTrue(by_id["RJ-1215-01"]["derived.is_overdue"])
        self.assertEqual(by_id["XK-1222-03"]["derived.class_label"], "C")
        self.assertEqual(by_id["ZY-1218-04"]["derived.class_label"], "A")

    def test_pending_tags_preserved(self):
        by_id = dict((e["record_id"], e) for e in self.snap["entities"]["error_item"])
        self.assertIn(u"补填=待窗3", by_id["HL-1222-02"]["deep_trace_tags"])
        self.assertIn(u"排期=待排", by_id["ZY-1218-04"]["deep_trace_tags"])

    def test_handoff_mapping(self):
        h = self.snap["entities"]["handoff_ticket"][0]
        self.assertEqual(h["ticket_id"], "T-0001")
        self.assertIn(h["from_agent"], ("AG-INDEX", "AG-QA", "AG-DAILY", "AG-WEEKLY", "AG-EXAM", "AG-RULE"))
        self.assertEqual(h["status"], u"待认领")

    def test_snapshot_build_is_read_only(self):
        csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        before = C.sha256_file(csvp)
        r3dir = os.path.join(self.ledger, "_r3")
        existed = os.path.isdir(r3dir)
        SB.build_snapshot(self.ledger, today="2026-12-23")
        self.assertEqual(before, C.sha256_file(csvp))
        self.assertEqual(existed, os.path.isdir(r3dir))

    def test_cli_dry_run_json(self):
        script = os.path.join(STATE, "snapshot_builder.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--today", "2026-12-23",
                                      "--dry-run", "--json"])
        self.assertEqual(rc, 0, se or so)
        data = json.loads(so)
        self.assertTrue(data["ok"])
        self.assertTrue(data["data"]["dry_run"])
        self.assertFalse(os.path.exists(os.path.join(self.ledger, "_r3")))

    def test_cli_out_writes_only_target(self):
        script = os.path.join(STATE, "snapshot_builder.py")
        out = os.path.join(self.tmp, "snap", "STATE-v1.json")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--today", "2026-12-23",
                                      "--out", out, "--json"])
        self.assertEqual(rc, 0, se or so)
        self.assertTrue(os.path.isfile(out))
        saved = C.read_json(out, {})
        self.assertEqual(saved["schema"], "edu-state-model/v1")
        # 只写 out，未在台账下建 _r3
        self.assertFalse(os.path.exists(os.path.join(self.ledger, "_r3")))

    def test_rules_cli(self):
        script = os.path.join(STATE, "snapshot_builder.py")
        rc, so, _ = run_cli(script, ["--rules"])
        self.assertEqual(rc, 0)
        self.assertIn("S01", so)


class TestQuery(BaseLedger):
    def test_filter_and_get(self):
        v = Q.StateView(self.snap)
        self.assertEqual(len(v.list("error_item")), 5)
        self.assertEqual(len(v.filter("error_item", ["subject=MAT"])), 2)
        self.assertIsNotNone(v.get("error_item", "RJ-1215-01"))
        self.assertIsNone(v.get("error_item", "RJ-0000-00"))

    def test_pending(self):
        p = Q.StateView(self.snap).pending()
        self.assertEqual(p["counts"]["补填待窗3"], 1)
        self.assertEqual(p["counts"]["排期待排"], 1)
        self.assertEqual(p["counts"]["转交待认领"], 1)
        self.assertGreaterEqual(p["counts"]["到期未复测"], 2)
        self.assertGreaterEqual(p["counts"]["积压"], 1)

    def test_summary(self):
        s = Q.StateView(self.snap).summary()
        self.assertEqual(s["counts"]["error_item"], 5)
        self.assertTrue(s["validation"]["ok"])
        rt = s["recheck_task"]
        self.assertEqual(rt["total"], rt["waiting"] + rt["scheduled"] + rt["done"])

    def test_cli_summary_json(self):
        script = os.path.join(STATE, "query.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--today", "2026-12-23",
                                      "--summary", "--json"])
        self.assertEqual(rc, 0, se or so)
        self.assertTrue(json.loads(so)["ok"])

    def test_cli_text_has_sediment_footer(self):
        script = os.path.join(STATE, "query.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--today", "2026-12-23", "--pending"])
        self.assertEqual(rc, 0, se or so)
        self.assertIn(u"本次沉淀", so)


class TestReadonlyTools(BaseLedger):
    def test_queue_matches_direct_script(self):
        r = RO.t_recheck_queue(self.ledger, today="2026-12-23")
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["upstream_code"], 0)
        direct = os.path.join(C.repo_root_from(os.path.abspath(__file__)), "scripts", u"复测队列.py")
        p = subprocess.run([PY, direct, "--input", os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv"),
                            "--today", "2026-12-23", "--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        d = json.loads(p.stdout)
        for k in ("quota", "overdue", "backlog", "backlog_mode", "new_count", "c_cap", "c_accepted"):
            self.assertEqual(r["data"].get(k), d.get(k), k)
        self.assertEqual(r["data"].get("queue"), d.get("queue"))

    def test_queue_does_not_change_csv(self):
        csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        before = C.sha256_file(csvp)
        RO.t_recheck_queue(self.ledger, today="2026-12-23")
        self.assertEqual(before, C.sha256_file(csvp))

    def test_scan_todo_readonly(self):
        r = RO.t_scan_todo(self.ledger, win="3")
        self.assertTrue(r["ok"], r.get("message"))
        self.assertIn(u"窗口 3", r["data"]["stdout"])
        self.assertIn(u"今日复测调度", r["data"]["stdout"])

    def test_daily_plan_no_write(self):
        r = RO.t_daily_plan(self.ledger, today="2026-12-23")
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["data"].get("schema"), "edu-daily-plan/v1")
        self.assertFalse(os.path.exists(os.path.join(self.ledger, u"_每日学习计划.json")))
        self.assertFalse(os.path.exists(os.path.join(self.ledger, u"_每日学习计划.md")))
        self.assertIn("--no-write", r["argv"])

    def test_write_status(self):
        r = RO.t_write_status(self.ledger)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertIn(u"共享层写入状态", r["data"]["stdout"])

    def test_cli_tool_queue_json(self):
        script = os.path.join(TOOLS, "readonly.py")
        rc, so, se = run_cli(script, ["--tool", "recheck_queue", "--ledger", self.ledger,
                                      "--today", "2026-12-23", "--json"])
        self.assertEqual(rc, 0, se or so)
        env = json.loads(so)
        self.assertTrue(env["ok"])
        self.assertIn("quota", env["data"])

    def test_cli_tool_unknown_ledger(self):
        script = os.path.join(TOOLS, "readonly.py")
        rc, so, _ = run_cli(script, ["--tool", "recheck_queue", "--ledger",
                                     os.path.join(self.tmp, "no_such_ledger")])
        self.assertEqual(rc, 2)
        self.assertIn(u"需要 --ledger", so)

    def test_cli_rules(self):
        script = os.path.join(TOOLS, "readonly.py")
        rc, so, _ = run_cli(script, ["--rules"])
        self.assertEqual(rc, 0)
        self.assertIn("T01", so)


class TestSelftests(unittest.TestCase):
    def test_script_selftests_pass(self):
        for script, label in [
            (os.path.join(STATE, "snapshot_builder.py"), "snapshot"),
            (os.path.join(STATE, "query.py"), "query"),
            (os.path.join(TOOLS, "readonly.py"), "readonly"),
        ]:
            rc, so, se = run_cli(script, ["--selftest"])
            self.assertEqual(rc, 0, "%s selftest failed:\n%s\n%s" % (label, so, se))
            self.assertIn(u"全部通过", so, label)


if __name__ == "__main__":
    unittest.main(verbosity=2)