# -*- coding: utf-8 -*-
"""R3 P3.1 回归自测（unittest，按 R2 第30条收敛后）

覆盖：AG-INDEX 转交单建单（handoff_ticket create）真实写入；AG-INDEX 新错题初始录入
（error_item create）按 R2 第30条一律 P10 拒绝；全部经网关与 R2 共享层。
运行：
  python agent-r3/tests/test_p3_1.py -v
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


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env,
                       cwd=os.path.dirname(R3))
    return p.returncode, p.stdout or "", p.stderr or ""


def ticket_payload(**over):
    p = {
        "ticket_id": "T-0002",
        "created_at": "2026-12-23 14:00:00",
        "from_agent": "AG-INDEX",
        "to_agent": "AG-DAILY",
        "item": u"补填线索待确认",
        "quote": u"刚才说过",
        "trigger_type": u"B半成品交接",
        "status": u"待认领",
        "dedupe_key": u"2026-12-23|AG-INDEX|AG-DAILY|补填线索待确认",
        "deadline": u"当晚",
    }
    p.update(over)
    return p


def error_payload(**over):
    p = {
        "record_id": "RJ-1223-05",
        "subject": "MAT",
        "source": u"答疑",
        "origin": u"P3.1 测试新题 第1题",
        "entered_at": "2026-12-23",
    }
    p.update(over)
    return p


def ticket_action(**over):
    act = {
        "op": "create", "entity": "handoff_ticket",
        "payload": ticket_payload(),
        "reason": u"P3.1 测试建单",
    }
    act.update(over)
    return act


def error_action(**over):
    act = {
        "op": "create", "entity": "error_item",
        "payload": error_payload(),
        "reason": u"P3.1 测试新错录入",
    }
    act.update(over)
    return act


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p31_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today="2026-12-23")
        self.model = M.load_model()
        self.csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        self.mdp = os.path.join(self.ledger, u"_跨窗转交单.md")

    def tearDown(self):
        F.cleanup(self.tmp)

    def sha(self, path):
        return C.sha256_file(path)

    def snap_tickets(self):
        return SB.build_handoffs(self.ledger, [])


class TestPolicyR2Boundary(Base):
    def test_allow_index_create_ticket(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(), {}, self.model, mode="real")
        self.assertTrue(r["allowed"], r)
        self.assertEqual(r["policy_ref"], "OK")

    def test_deny_index_create_error_p10(self):
        r = policy.check_operation("AG-INDEX", "error_item", "create",
                                   error_payload(), {}, self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_deny_daily_create_error_p10(self):
        r = policy.check_operation("AG-DAILY", "error_item", "create",
                                   error_payload(), {}, self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_deny_ticket_from_not_index_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(from_agent="AG-DAILY"), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_to_self_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(to_agent="AG-INDEX"), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_bad_status_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(status=u"已认领"), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_item_too_long_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(item=u"超" * 21), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_quote_too_long_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(quote=u"话" * 31), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_bad_created_at_p12(self):
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   ticket_payload(created_at="2026/12/23"), {},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_deny_ticket_missing_dedupe_p09(self):
        p = ticket_payload()
        p.pop("dedupe_key")
        r = policy.check_operation("AG-INDEX", "handoff_ticket", "create",
                                   p, {}, self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P09")


class TestWriterTicketCreate(Base):
    def test_writer_apply_rejects_error_create(self):
        r = WR.apply(self.ledger, "AG-INDEX", "LS-T", {
            "op": "create", "entity": "error_item", "entity_id": "RJ-1223-05"},
            error_payload(), existing={}, reason=u"应拒绝")
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "create_not_allowed")

    def test_writer_next_ticket_id(self):
        self.assertEqual(WR.next_ticket_id(self.ledger), "T-0002")

    def test_writer_create_handoff_auto_number(self):
        r = WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T", ticket_payload())
        t = next(x for x in self.snap_tickets() if x.get("ticket_id") == "T-0002")
        self.assertTrue(r["ok"], r)
        self.assertEqual(t.get("status"), u"待认领")
        self.assertEqual(t.get("from_agent"), "AG-INDEX")
        self.assertEqual(t.get("to_agent"), "AG-DAILY")
        self.assertIn(u"| 2 | 2026-12-23 14:00:00", C.read_text(self.mdp))

    def test_writer_create_handoff_two_numbers(self):
        WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T", ticket_payload())
        p2 = ticket_payload(
            ticket_id="T-0003", item=u"明日清单确认", quote=u"记得发清单",
            dedupe_key=u"2026-12-23|AG-INDEX|AG-DAILY|明日清单确认")
        r2 = WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T", p2)
        self.assertTrue(r2["ok"], r2)
        self.assertEqual(WR.next_ticket_id(self.ledger), "T-0004")

    def test_writer_create_handoff_duplicate_dedupe(self):
        WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T", ticket_payload())
        sha = self.sha(self.mdp)
        p2 = ticket_payload(ticket_id="T-0003")
        r = WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T", p2)
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "duplicate_ticket")
        self.assertEqual(self.sha(self.mdp), sha)

    def test_writer_create_handoff_duplicate_ticket_id(self):
        r = WR.create_handoff_ticket(self.ledger, "AG-INDEX", "LS-T",
                                     ticket_payload(ticket_id="T-0001"))
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "duplicate_ticket")


class TestGatewayTicketCreate(Base):
    def setUp(self):
        super(TestGatewayTicketCreate, self).setUp()
        self.gw = GW.Gateway(self.ledger, mode="real")
        self.sess = S.start_session(self.ledger, "AG-INDEX", today="2026-12-23")

    def _submit(self, action):
        return self.gw.submit("AG-INDEX", self.sess, [action])

    def test_gateway_ticket_auto_number_and_fill_fields(self):
        act = ticket_action(payload={
            "from_agent": "AG-INDEX", "to_agent": "AG-DAILY",
            "item": u"补填线索待确认", "quote": u"刚才说过", "deadline": u"当晚"})
        r = self._submit(act)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["written"], 1)
        self.assertEqual(r["data"]["results"][0]["entity_id"], "T-0002")
        t = next(x for x in self.snap_tickets() if x.get("ticket_id") == "T-0002")
        self.assertEqual(t.get("status"), u"待认领")
        self.assertEqual(t.get("to_agent"), "AG-DAILY")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_gateway_ticket_ticket_id_spoof_overridden(self):
        act = ticket_action(payload=ticket_payload(ticket_id="T-0099"))
        r = self._submit(act)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["results"][0]["entity_id"], "T-0002")
        ids = [x.get("ticket_id") for x in self.snap_tickets()]
        self.assertIn("T-0002", ids)
        self.assertNotIn("T-0099", ids)

    def test_gateway_ticket_duplicate_dedupe_p12(self):
        self.assertTrue(self._submit(ticket_action())["ok"])
        sha = self.sha(self.mdp)
        r2 = self._submit(ticket_action())
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["results"][0]["policy_ref"], "P12")
        self.assertEqual(self.sha(self.mdp), sha)
        self.assertEqual(WR.next_ticket_id(self.ledger), "T-0003")

    def test_gateway_ticket_to_self_p12(self):
        r = self._submit(ticket_action(payload=ticket_payload(to_agent="AG-INDEX")))
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P12")

    def test_gateway_ticket_from_wrong_p12(self):
        r = self._submit(ticket_action(payload=ticket_payload(from_agent="AG-DAILY")))
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P12")

    def test_gateway_error_create_denied_p10(self):
        sha = self.sha(self.csvp)
        r = self._submit(error_action())
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P10")
        self.assertEqual(self.sha(self.csvp), sha)
        self.assertEqual(r["data"]["written"], 0)

    def test_gateway_error_create_with_book_denied_p10(self):
        sha = self.sha(self.csvp)
        r = self._submit(error_action(book="D"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P10")
        self.assertEqual(self.sha(self.csvp), sha)


class TestOrchestratorTicketCreate(Base):
    def test_orch_index_create_ticket_real(self):
        r = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                          idem_key="p31:ticket:1", mode="real",
                          actions=[ticket_action()])
        d = r["data"]
        self.assertTrue(r["ok"], r)
        self.assertEqual(d["mode"], "real")
        self.assertEqual(d["proposals"]["written"], 1)
        self.assertTrue(d["r2_consistent"])
        self.assertIn(u"_跨窗转交单.md", d["changed_files"])
        self.assertEqual(d["unexpected_changed"], [])
        self.assertTrue(d["artifact_dir"].startswith("writes/"))
        t = next(x for x in self.snap_tickets() if x.get("ticket_id") == "T-0002")
        self.assertEqual(t.get("status"), u"待认领")
        adir = os.path.join(store.r3_root(self.ledger), d["artifact_dir"])
        self.assertTrue(os.path.isfile(os.path.join(adir, "proposals_result.json")))

    def test_orch_index_create_error_denied_p10(self):
        sha = self.sha(self.csvp)
        r = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                          idem_key="p31:error:denied", mode="real",
                          actions=[error_action()])
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], 1)
        self.assertEqual(r["data"]["changed_files"], [])
        self.assertTrue(r["data"]["r2_consistent"])
        self.assertEqual(self.sha(self.csvp), sha)

    def test_orch_index_create_idempotent(self):
        r1 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="p31:ticket:same", mode="real",
                           actions=[ticket_action()])
        sha1 = self.sha(self.mdp)
        r2 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="p31:ticket:same", mode="real",
                           actions=[ticket_action()])
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r2["ok"], r2)
        self.assertTrue(r2["data"].get("idempotent"))
        self.assertEqual(self.sha(self.mdp), sha1)
        self.assertEqual(WR.next_ticket_id(self.ledger), "T-0003")

    def test_orch_index_duplicate_dedupe_no_change(self):
        r1 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="p31:ticket:a", mode="real",
                           actions=[ticket_action()])
        sha1 = self.sha(self.mdp)
        r2 = O.run_session(self.ledger, "AG-INDEX", today="2026-12-23",
                           idem_key="p31:ticket:b", mode="real",
                           actions=[ticket_action()])
        self.assertTrue(r1["ok"], r1)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["code"], 1)
        self.assertEqual(r2["data"]["changed_files"], [])
        self.assertTrue(r2["data"]["r2_consistent"])
        self.assertEqual(self.sha(self.mdp), sha1)


class TestCliP31(Base):
    def test_cli_orch_real_index_create_ticket(self):
        apath = os.path.join(self.tmp, "ticket_actions.json")
        store.atomic_write_json(apath, [ticket_action()])
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-INDEX", "--today", "2026-12-23",
                                      "--idem-key", "p31:cli:ticket",
                                      "--actions-file", apath, "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-1000:])
        t = next(x for x in self.snap_tickets() if x.get("ticket_id") == "T-0002")
        self.assertEqual(t.get("status"), u"待认领")
        self.assertIn(u"| 2 | 2026-12-23 14:00:00", C.read_text(self.mdp))

    def test_cli_gateway_real_create_ticket(self):
        payload = json.dumps(ticket_payload(ticket_id="T-0099"), ensure_ascii=False)
        rc, out, err = run_cli(GWCLI, ["--ledger", self.ledger, "--mode", "real",
                                       "--role", "AG-INDEX", "--op", "create",
                                       "--entity", "handoff_ticket", "--payload", payload,
                                       "--reason", u"CLI建单", "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-1000:])
        md = C.read_text(self.mdp)
        self.assertIn(u"| 2 | 2026-12-23 14:00:00", md)
        self.assertNotIn("T-0099", md)
        t = next(x for x in self.snap_tickets() if x.get("ticket_id") == "T-0002")
        self.assertEqual(t.get("status"), u"待认领")

    def test_cli_orch_real_index_create_error_denied(self):
        apath = os.path.join(self.tmp, "error_actions.json")
        store.atomic_write_json(apath, [error_action()])
        sha = self.sha(self.csvp)
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-INDEX", "--today", "2026-12-23",
                                      "--idem-key", "p31:cli:error",
                                      "--actions-file", apath, "--json"])
        self.assertEqual(rc, 1, msg=(out + err)[-1000:])
        self.assertEqual(self.sha(self.csvp), sha)


if __name__ == "__main__":
    unittest.main(verbosity=2)