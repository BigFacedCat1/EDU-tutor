# -*- coding: utf-8 -*-
"""R3 P3 回归自测（unittest）
覆盖：真实写入权限门 P10/P11/P12、R2 写入适配器（经共享层）、网关 real 模式、
总控循环 real 模式、幂等、审计与 R2 只读保护、CLI。
运行：
  python agent-r3/tests/test_p3.py -v
"""
import os
import sys
import json
import unittest
import tempfile
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = os.path.abspath(os.path.join(HERE, os.pardir))
SRC = os.path.join(R3, "src")
STATE = os.path.join(SRC, "state")
TOOLS = os.path.join(SRC, "tools")
RUNTIME = os.path.join(SRC, "runtime")
for _p in (SRC, STATE, TOOLS, RUNTIME):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import r3common as C  # noqa: E402
import fixtures as F  # noqa: E402
import model as M  # noqa: E402
import audit  # noqa: E402
import store  # noqa: E402
import policy  # noqa: E402
import session as S  # noqa: E402
import gateway as GW  # noqa: E402
import writer as WR  # noqa: E402
import orchestrator as O  # noqa: E402
import snapshot_builder as SB  # noqa: E402

PY = sys.executable
ORCH = os.path.join(RUNTIME, "orchestrator.py")
GWCLI = os.path.join(RUNTIME, "gateway.py")
T2_ROW = u"| 2 | 2026-12-23 09:00 | 窗口 2 | 窗口 1 | 今日清单确认 | “清单再发一遍” | 待认领 | 当天 |"


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env,
                       cwd=os.path.dirname(R3))
    return p.returncode, p.stdout or "", p.stderr or ""


def sample_daily_action(**over):
    act = {
        "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
        "payload": {"mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
                    "last_action_at": "2026-12-23"},
        "reason": u"P3 测试复测回写",
    }
    act.update(over)
    return act


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p3_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today="2026-12-23")
        self.model = M.load_model()
        self.csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")

    def tearDown(self):
        F.cleanup(self.tmp)

    def csv_sha(self):
        return C.sha256_file(self.csvp)


class TestPolicyReal(Base):
    def test_real_allow_daily_error_item(self):
        r = policy.check_operation(
            "AG-DAILY", "error_item", "update",
            {"mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
             "last_action_at": "2026-12-23"},
            {"record_id": "RJ-1215-01", "mastery_status": u"短期通过"},
            self.model, mode="real")
        self.assertTrue(r["allowed"])
        self.assertEqual(r["policy_ref"], "OK")

    def test_real_deny_daily_forbidden_field(self):
        r = policy.check_operation(
            "AG-DAILY", "error_item", "update",
            {"mastery_status": u"24小时独立通过", "record_id": "RJ-1215-02"},
            {"record_id": "RJ-1215-01", "mastery_status": u"短期通过"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_real_daily_handoff_own_window_only_policy(self):
        # P5 起按 R2 SKILL 37 接收方闭环：窗3可认领发往本窗的单（P5 补齐 REAL_ALLOW），但不可替别窗认领
        r_own = policy.check_operation(
            "AG-DAILY", "handoff_ticket", "update",
            {"status": u"已认领"}, {"ticket_id": "T-0001", "status": u"待认领",
                                     "to_agent": "AG-DAILY"},
            self.model, mode="real")
        self.assertTrue(r_own["allowed"], r_own)
        r_cross = policy.check_operation(
            "AG-DAILY", "handoff_ticket", "update",
            {"status": u"已认领"}, {"ticket_id": "T-0088", "status": u"待认领",
                                     "to_agent": "AG-EXAM"},
            self.model, mode="real")
        self.assertFalse(r_cross["allowed"])
        self.assertIn(r_cross["policy_ref"], ("P08", "P12"))

    def test_real_deny_index_error_item(self):
        r = policy.check_operation(
            "AG-INDEX", "error_item", "update",
            {"mastery_status": u"24小时独立通过"},
            {"record_id": "RJ-1215-01", "mastery_status": u"短期通过"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_real_p12_bad_transition(self):
        r = policy.check_operation(
            "AG-DAILY", "error_item", "update",
            {"mastery_status": u"稳定", "recheck_date": "2026-12-30"},
            {"record_id": "RJ-1215-01", "mastery_status": u"未开始"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_p12_bad_date(self):
        r = policy.check_operation(
            "AG-DAILY", "error_item", "update",
            {"mastery_status": u"24小时独立通过", "recheck_date": "2026/12/30"},
            {"record_id": "RJ-1215-01", "mastery_status": u"短期通过"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_p12_ticket_not_mine(self):
        r = policy.check_operation(
            "AG-INDEX", "handoff_ticket", "update",
            {"status": u"已认领", "claimed_at": "2026-12-23 09:00:00"},
            {"ticket_id": "T-0001", "status": u"待认领", "to_agent": "AG-DAILY"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_p12_status_unchanged(self):
        r = policy.check_operation(
            "AG-INDEX", "handoff_ticket", "update",
            {"status": u"待认领"},
            {"ticket_id": "T-0002", "status": u"待认领", "to_agent": "AG-INDEX"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_p12_close_requires_result(self):
        r = policy.check_operation(
            "AG-INDEX", "handoff_ticket", "update",
            {"status": u"已完成", "closed_at": "2026-12-23 10:00:00"},
            {"ticket_id": "T-0002", "status": u"已认领", "to_agent": "AG-INDEX"},
            self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")


class TestWriterAdapter(Base):
    def test_write_error_item_preserves_csv_and_s7(self):
        before_txt = C.read_text(self.csvp)
        lines0 = before_txt.split("\n")
        other_before = lines0[2]
        r = WR.apply(self.ledger, "AG-DAILY", "LS-TEST-01", {
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01"},
            {"mastery_status": u"24小时独立通过", "recheck_date": "2026-12-30",
             "last_action_at": "2026-12-23"}, reason=u"测试")
        after_txt = C.read_text(self.csvp)
        lines1 = after_txt.split("\n")
        self.assertTrue(r["ok"])
        self.assertEqual(r["shared_layer_rc"], 0)
        self.assertEqual(len(lines1[0].split(",")), 17)
        self.assertEqual(lines1[2], other_before)
        self.assertIn(u"24小时独立通过", after_txt)
        self.assertIn(u"R3写入", C.read_text(os.path.join(self.ledger, WR.S7_NAME)))
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_write_error_item_missing_record(self):
        sha0 = self.csv_sha()
        r = WR.apply(self.ledger, "AG-DAILY", "LS-TEST-01", {
            "op": "update", "entity": "error_item", "entity_id": "RJ-9999-99"},
            {"mastery_status": u"24小时独立通过"})
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "record_not_found")
        self.assertEqual(self.csv_sha(), sha0)

    def test_identity_gate_denies_and_no_change(self):
        fn = F
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = json.loads(C.read_text(card_path))
        card["ledger_dir"] = os.path.join(self.tmp, u"别的台账")
        store.atomic_write_json(card_path, card)
        sha0 = self.csv_sha()
        r = WR.apply(self.ledger, "AG-DAILY", "LS-TEST-01", {
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01"},
            {"mastery_status": u"24小时独立通过"})
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("shared_layer_rc"), 5)
        self.assertEqual(self.csv_sha(), sha0)
        del fn

    def test_handoff_claim_in_place(self):
        WR._add_ticket_to_fixture(self.ledger, T2_ROW)
        r = WR.write_handoff_ticket(self.ledger, "AG-INDEX", "LS-TEST-02", "T-0002",
                                    {"status": u"已认领", "claimed_at": "2026-12-23 09:10"})
        self.assertTrue(r["ok"])
        t2 = next(x for x in SB.build_handoffs(self.ledger, []) if x.get("ticket_id") == "T-0002")
        self.assertEqual(t2.get("status"), u"已认领")
        txt = C.read_text(os.path.join(self.ledger, WR.HANDOFF_FILE))
        self.assertIn(u"| 2 | 2026-12-23 09:00 |", txt)
        self.assertIn(u"R3写入", C.read_text(os.path.join(self.ledger, WR.S7_NAME)))

    def test_handoff_close_moves_to_settled(self):
        WR._add_ticket_to_fixture(self.ledger, T2_ROW)
        r1 = WR.write_handoff_ticket(self.ledger, "AG-INDEX", "LS-TEST-02", "T-0002",
                                     {"status": u"已认领"})
        r2 = WR.write_handoff_ticket(self.ledger, "AG-INDEX", "LS-TEST-02", "T-0002",
                                     {"status": u"已完成", "result": u"已重发清单",
                                      "closed_at": "2026-12-23 10:05"})
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        t2 = next(x for x in SB.build_handoffs(self.ledger, []) if x.get("ticket_id") == "T-0002")
        self.assertEqual(t2.get("status"), u"已完成")
        self.assertEqual(t2.get("result"), u"已重发清单")
        txt = C.read_text(os.path.join(self.ledger, WR.HANDOFF_FILE))
        self.assertIn(u"已结", txt)
        self.assertIn(u"已重发清单", txt)

    def test_handoff_missing_ticket(self):
        r = WR.write_handoff_ticket(self.ledger, "AG-INDEX", "LS-TEST-02", "T-0999",
                                    {"status": u"已认领"})
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "record_not_found")


class TestGatewayReal(Base):
    def setUp(self):
        Base.setUp(self)
        self.sess = S.start_session(self.ledger, "AG-DAILY", today="2026-12-23")
        self.gw = GW.Gateway(self.ledger, mode="real")

    def test_real_daily_success_audit_event(self):
        r = self.gw.submit("AG-DAILY", self.sess, [sample_daily_action()])
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["written"], 1)
        self.assertEqual(r["data"]["mode"], "real")
        item = r["data"]["results"][0]
        self.assertEqual(item["policy_ref"], "OK")
        self.assertEqual(item["shared_layer_rc"], 0)
        self.assertIn(u"_共享层变更日志.md", item["changed_files"])
        self.assertIn(u"24小时独立通过", C.read_text(self.csvp))
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])
        evs = os.listdir(os.path.join(store.r3_root(self.ledger), "events"))
        blob = "\n".join(C.read_text(os.path.join(store.r3_root(self.ledger), "events", f))
                         for f in evs)
        self.assertIn("real_write", blob)

    def test_real_single_action_limit(self):
        sha0 = self.csv_sha()
        r = self.gw.submit("AG-DAILY", self.sess, [sample_daily_action(), sample_daily_action()])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["written"], 0)
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P10")
        self.assertEqual(self.csv_sha(), sha0)

    def test_real_uses_live_existing_not_stale(self):
        act = sample_daily_action(existing={"record_id": "RJ-1215-01", "mastery_status": u"未开始"})
        r = self.gw.submit("AG-DAILY", self.sess, [act])
        self.assertTrue(r["ok"])
        ent, _meta = WR.load_error_item(self.ledger, "RJ-1215-01")
        self.assertEqual(ent.get("mastery_status"), u"24小时独立通过")

    def test_real_missing_record_p11(self):
        sha0 = self.csv_sha()
        act = sample_daily_action(entity_id="RJ-9999-99")
        r = self.gw.submit("AG-DAILY", self.sess, [act])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P11")
        self.assertEqual(self.csv_sha(), sha0)

    def test_real_daily_handoff_cross_window_denied_gw(self):
        sha0 = self.csv_sha()
        WR._add_ticket_to_fixture(self.ledger, u"| 88 | 2026-12-23 09:30 | 窗口 2 | 窗口 5 | 校考错题复核 | “第3题算校考” | 待认领 | 本周 |")
        hsha0 = C.sha256_file(os.path.join(self.ledger, u"_跨窗转交单.md"))
        r_cross = self.gw.submit("AG-DAILY", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0088",
            "payload": {"status": u"已认领"}}])
        self.assertFalse(r_cross["ok"])
        self.assertIn(r_cross["data"]["results"][0]["policy_ref"], ("P08", "P12"))
        self.assertEqual(C.sha256_file(os.path.join(self.ledger, u"_跨窗转交单.md")), hsha0)
        self.assertEqual(self.csv_sha(), sha0)
        # 本窗（窗口3）T-0001 认领允许
        r_own = self.gw.submit("AG-DAILY", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "payload": {"status": u"已认领"}}])
        self.assertTrue(r_own["ok"], r_own.get("message"))
        self.assertEqual(self.csv_sha(), sha0)

    def test_real_index_claim_and_close_need_result(self):
        WR._add_ticket_to_fixture(self.ledger, T2_ROW)
        r1 = self.gw.submit("AG-INDEX", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": {"status": u"已认领"}, "reason": u"测试认领"}])
        self.assertTrue(r1["ok"])
        r2 = self.gw.submit("AG-INDEX", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": {"status": u"已完成"}, "reason": u"缺结果"}])
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["results"][0]["policy_ref"], "P12")
        r3 = self.gw.submit("AG-INDEX", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": {"status": u"已完成", "result": u"已重发清单"}, "reason": u"结案"}])
        self.assertTrue(r3["ok"])
        t2 = next(x for x in SB.build_handoffs(self.ledger, []) if x.get("ticket_id") == "T-0002")
        self.assertEqual(t2.get("status"), u"已完成")
        self.assertEqual(t2.get("result"), u"已重发清单")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_real_index_not_mine_p12(self):
        r = self.gw.submit("AG-INDEX", self.sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "payload": {"status": u"已认领"}}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P12")

    def test_real_failed_write_audit_w_fail(self):
        card_path = os.path.join(self.ledger, u"_实例身份卡.json")
        card = json.loads(C.read_text(card_path))
        card["ledger_dir"] = os.path.join(self.tmp, u"别的台账")
        store.atomic_write_json(card_path, card)
        sha0 = self.csv_sha()
        r = self.gw.submit("AG-DAILY", self.sess, [sample_daily_action()])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["written"], 0)
        adir = os.path.join(store.r3_root(self.ledger), "audit")
        blob = "\n".join(C.read_text(os.path.join(adir, f)) for f in os.listdir(adir))
        self.assertIn("W_FAIL", blob)
        self.assertEqual(self.csv_sha(), sha0)


class TestOrchestratorReal(Base):
    def test_real_daily_ok_and_artifacts(self):
        r = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                          idem_key="real:2026-12-23:AG-DAILY", mode="real",
                          actions=[sample_daily_action()])
        d = r["data"]
        self.assertTrue(r["ok"])
        self.assertEqual(d["mode"], "real")
        self.assertIs(d["session"].get("shadow"), False)
        self.assertTrue(d["r2_consistent"])
        self.assertFalse(d["r2_untouched"])
        self.assertIn(u"S卷-学期/错题库-S.csv", d["changed_files"])
        self.assertIn(u"_共享层变更日志.md", d["expected_changed"])
        self.assertEqual(d["unexpected_changed"], [])
        adir = os.path.join(store.r3_root(self.ledger), d["artifact_dir"])
        self.assertTrue(os.path.isfile(os.path.join(adir, "proposals_result.json")))
        self.assertTrue(d["artifact_dir"].startswith("writes/"))

    def test_real_index_auto_claim_and_idempotent(self):
        WR._add_ticket_to_fixture(self.ledger, T2_ROW)
        r1 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-INDEX", mode="real")
        sha1 = self.csv_sha()
        r2 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-INDEX", mode="real")
        t2 = next(x for x in SB.build_handoffs(self.ledger, []) if x.get("ticket_id") == "T-0002")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["data"]["proposals"]["written"], 1)
        self.assertEqual(t2.get("status"), u"已认领")
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["data"].get("idempotent"))
        self.assertEqual(self.csv_sha(), sha1)

    def test_real_rejects_other_role(self):
        # P5 起 AG-QA 已开放 real，改用未开放 real 的 AG-RULE 验证角色门拦截
        r = O.run_session(self.ledger, "AG-RULE", today="2026-12-23",
                          idem_key="real:x", mode="real")
        self.assertEqual(r["code"], 2)
        self.assertFalse(r["ok"])

    def test_real_requires_idem_or_task(self):
        r = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                          mode="real", actions=[sample_daily_action()])
        self.assertEqual(r["code"], 2)

    def test_real_policy_denied_no_change(self):
        sha0 = self.csv_sha()
        bad = sample_daily_action(payload={"mastery_status": u"稳定", "recheck_date": "2026-12-30"})
        r = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                          idem_key="real:2026-12-23:bad", mode="real", actions=[bad])
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], 1)
        self.assertEqual(self.csv_sha(), sha0)
        self.assertEqual(r["data"]["changed_files"], [])
        self.assertTrue(r["data"]["r2_consistent"])

    def test_shadow_still_untouched(self):
        r = O.run_shadow_session(self.ledger, "AG-DAILY", today="2026-12-23")
        self.assertTrue(r["ok"])
        self.assertTrue(r["data"]["r2_untouched"])
        self.assertEqual(r["data"]["mode"], "shadow")
        self.assertIn("LS-20261223-AG-DAILY-01", r["data"]["session"]["session_id"])


class TestCliP3(Base):
    def test_cli_real_requires_idem(self):
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-DAILY", "--today", "2026-12-23"])
        self.assertEqual(rc, 2)
        self.assertIn("idem-key", out + err)

    def test_cli_real_rejects_non_whitelist_role(self):
        # P5 起 AG-WEEKLY 已开放 real，改用未开放 real 的 AG-RULE 验证 CLI 角色门
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-RULE", "--today", "2026-12-23",
                                      "--idem-key", "real:x"])
        self.assertEqual(rc, 2)

    def test_cli_shadow_ok(self):
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--role", "AG-QA",
                                      "--today", "2026-12-23", "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-600:])
        rc2, out2, err2 = run_cli(GWCLI, ["--ledger", self.ledger, "--role", "AG-QA",
                                          "--op", "update", "--entity", "handoff_ticket",
                                          "--entity-id", "T-0001", "--payload", "{\"status\":\"x\"}"])
        self.assertEqual(rc2, 1, msg=(out2 + err2)[-600:])

    def test_cli_real_daily_with_actions_file(self):
        apath = os.path.join(self.tmp, "actions.json")
        store.atomic_write_json(apath, [sample_daily_action()])
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-DAILY", "--today", "2026-12-23",
                                      "--idem-key", "real:2026-12-23:AG-DAILY",
                                      "--actions-file", apath, "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-800:])
        self.assertIn(u"24小时独立通过", C.read_text(self.csvp))


if __name__ == "__main__":
    unittest.main(verbosity=2)