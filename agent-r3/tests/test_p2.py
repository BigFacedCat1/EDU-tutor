# -*- coding: utf-8 -*-
"""R3 P2 回归自测（unittest）
覆盖：权限门 policy、网关 GW、审计哈希链、学习会话、调度器、总控循环影子模式、影子对拍、CLI。
运行：
  python agent-r3/tests/test_p2.py -v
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
import scheduler  # noqa: E402
import gateway as GW  # noqa: E402
import orchestrator as O  # noqa: E402
import shadow as SH  # noqa: E402
import readonly as RO  # noqa: E402

PY = sys.executable


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env, cwd=os.path.dirname(R3))
    return p.returncode, p.stdout or "", p.stderr or ""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p2_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today="2026-12-23")
        self.model = M.load_model()

    def tearDown(self):
        F.cleanup(self.tmp)


class TestPolicy(Base):
    def test_p01_unknown_role(self):
        r = policy.check_operation("HACKER", "handoff_ticket", "update",
                                   {"status": u"已认领"}, {"status": u"待认领"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P01")

    def test_p02_unknown_entity(self):
        r = policy.check_operation("AG-DAILY", "ghost_table", "update",
                                   {"x": 1}, {}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P02")

    def test_p03_readonly_role_and_entity_scope(self):
        r = policy.check_operation("STUDENT", "handoff_ticket", "update",
                                   {"status": u"已认领"}, {"status": u"待认领"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P03")
        r2 = policy.check_operation("AG-QA", "audit_record", "append",
                                    {"action": "x"}, {}, self.model)
        self.assertFalse(r2["allowed"])
        self.assertEqual(r2["policy_ref"], "P03")

    def test_p04_derived_field(self):
        r = policy.check_operation("AG-DAILY", "error_item", "update",
                                   {"derived.is_backlog": True}, {}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P04")

    def test_p05_field_owner(self):
        r = policy.check_operation("AG-DAILY", "error_item", "update",
                                   {"record_id": "RJ-9999-99"}, {"record_id": "RJ-1215-01"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P05")
        r2 = policy.check_operation("AG-DAILY", "error_item", "update",
                                    {"mastery_status": u"24小时独立通过"},
                                    {"mastery_status": u"短期通过"}, self.model)
        self.assertTrue(r2["allowed"], r2)

    def test_p06_append_only(self):
        r = policy.check_operation("GW", "audit_record", "update",
                                   {"reason": "x"}, {}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P06")

    def test_p07_student_id_immutable(self):
        r = policy.check_operation("PARENT", "student_profile", "update",
                                   {"student_id": "EDU-deadbeef", "nickname": u"新称呼"},
                                   {"student_id": "EDU-1a2b3c4d"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P07")
        r2 = policy.check_operation("PARENT", "student_profile", "update",
                                    {"nickname": u"新称呼"},
                                    {"student_id": "EDU-1a2b3c4d"}, self.model)
        self.assertTrue(r2["allowed"], r2)

    def test_p08_ticket_rules(self):
        # 非接收方认领
        r = policy.check_operation("AG-QA", "handoff_ticket", "update",
                                   {"status": u"已认领"},
                                   {"status": u"待认领", "to_agent": "AG-DAILY"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P08")
        # 非法迁移（待认领→已完成 直接跳过已认领）
        r2 = policy.check_operation("AG-DAILY", "handoff_ticket", "update",
                                    {"status": u"已完成"},
                                    {"status": u"待认领", "to_agent": "AG-DAILY"}, self.model)
        self.assertFalse(r2["allowed"])
        self.assertEqual(r2["policy_ref"], "P08")
        # 合法认领
        r3 = policy.check_operation("AG-DAILY", "handoff_ticket", "update",
                                    {"status": u"已认领"},
                                    {"status": u"待认领", "to_agent": "AG-DAILY"}, self.model)
        self.assertTrue(r3["allowed"], r3)

    def test_p09_enum_and_required(self):
        r = policy.check_operation("AG-DAILY", "handoff_ticket", "update",
                                   {"status": u"不存在的状态"},
                                   {"status": u"待认领", "to_agent": "AG-DAILY"}, self.model)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P09")
        r2 = policy.check_operation("AG-QA", "handoff_ticket", "create",
                                    {"item": u"只有事项"}, {}, self.model)
        self.assertFalse(r2["allowed"])
        self.assertEqual(r2["policy_ref"], "P09")
        r3 = policy.check_operation("AG-EXAM", "error_item", "update",
                                    {"q_grade": "Q9"}, {"q_grade": "Q2"}, self.model)
        self.assertFalse(r3["allowed"])
        self.assertEqual(r3["policy_ref"], "P09")

    def test_p10_real_mode_denied(self):
        # P5 按 R2 SKILL 29①/37 补齐窗3补填与本窗收单后，改测仍非窗3权限的字段（source 归各建号窗）
        r = policy.check_operation("AG-DAILY", "error_item", "update",
                                   {"source": u"答疑"},
                                   {"record_id": "RJ-1215-01", "source": u"日检"},
                                   self.model, mode="real")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_describe_role(self):
        d = policy.describe_role("AG-EXAM", self.model)
        self.assertIn("exam_paper", d)
        self.assertIn("q_grade", d["error_item"])
        self.assertNotIn("mastery_status", d["error_item"])
        d2 = policy.describe_role("STUDENT", self.model)
        self.assertEqual(d2, {})


class TestGateway(Base):
    def _sess(self, role="AG-DAILY"):
        return S.start_session(self.ledger, role, today="2026-12-23")

    def test_allowed_shadow_write_and_audit(self):
        before = store.r2_source_fingerprints(self.ledger)
        sess = self._sess()
        gw = GW.Gateway(self.ledger)
        res = gw.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "existing": {"ticket_id": "T-0001", "status": u"待认领", "to_agent": "AG-DAILY"},
            "payload": {"status": u"已认领", "claimed_at": "2026-12-23 20:30:00"},
            "reason": u"测试认领",
        }])
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["allowed"], 1)
        self.assertEqual(len(res["data"]["shadow_files"]), 1)
        sp = os.path.join(store.r3_root(self.ledger), res["data"]["shadow_files"][0])
        self.assertTrue(os.path.isfile(sp))
        art = C.read_json(sp, {})
        self.assertEqual(art["mode"], "shadow")
        self.assertEqual(art["payload"]["status"], u"已认领")
        self.assertEqual(art["correlation_id"], res["data"]["correlation_id"])
        # 审计与事件
        chain = audit.verify_chain(self.ledger)
        self.assertTrue(chain["ok"], chain["errors"])
        audits = audit.list_audit(self.ledger)
        self.assertTrue(any(a["allowed"] and a["correlation_id"] == res["data"]["correlation_id"] for a in audits))
        events = audit.list_events(self.ledger)
        self.assertTrue(any(e["event_type"] == u"影子对拍" and e["session_id"] == sess["session_id"] for e in events))
        # R2 未改
        self.assertEqual(before, store.r2_source_fingerprints(self.ledger))

    def test_denied_write_audits_and_no_shadow(self):
        sess = self._sess()
        gw = GW.Gateway(self.ledger)
        res = gw.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
            "existing": {"record_id": "RJ-1215-01"},
            "payload": {"record_id": "RJ-9999-99"},
        }])
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], 1)
        self.assertEqual(res["data"]["denied"], 1)
        self.assertEqual(res["data"]["results"][0]["policy_ref"], "P05")
        self.assertEqual(res["data"]["shadow_files"], [])
        shadow_dir = os.path.join(store.r3_root(self.ledger), "shadow")
        self.assertFalse(os.path.isdir(shadow_dir) and any(
            f for _, _, fs in os.walk(shadow_dir) for f in fs))
        audits = audit.list_audit(self.ledger)
        self.assertEqual(len(audits), 1)
        self.assertFalse(audits[0]["allowed"])
        self.assertEqual(audits[0]["policy_ref"], "P05")
        events = audit.list_events(self.ledger)
        self.assertEqual(events[-1]["event_type"], u"告警")
        self.assertEqual(events[-1]["severity"], "warn")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_create_ticket_allowed(self):
        sess = self._sess("AG-QA")
        gw = GW.Gateway(self.ledger)
        payload = {
            "created_at": "2026-12-23 21:00:00",
            "from_agent": "AG-QA", "to_agent": "AG-DAILY",
            "item": u"答疑线索：函数概念混淆", "quote": u"原话摘要",
            "trigger_type": u"B半成品交接", "status": u"待认领",
            "deadline": u"当晚", "dedupe_key": "2026-12-23|AG-QA|AG-DAILY|函数概念混淆",
        }
        res = gw.submit("AG-QA", sess, [{
            "op": "create", "entity": "handoff_ticket", "entity_id": "T-0002",
            "payload": payload, "reason": u"测试建单",
        }])
        self.assertTrue(res["ok"], res)
        sp = os.path.join(store.r3_root(self.ledger), res["data"]["shadow_files"][0])
        art = C.read_json(sp, {})
        self.assertEqual(art["payload"]["ticket_id"], "T-0002")
        self.assertEqual(art["payload"]["from_agent"], "AG-QA")

    def test_tamper_detected(self):
        sess = self._sess()
        gw = GW.Gateway(self.ledger)
        gw.submit("AG-DAILY", sess, [{
            "op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
            "existing": {"ticket_id": "T-0001", "status": u"待认领", "to_agent": "AG-DAILY"},
            "payload": {"status": u"已认领", "claimed_at": "2026-12-23 20:30:00"},
        }])
        adir = os.path.join(store.r3_root(self.ledger), "audit")
        fn = sorted(os.listdir(adir))[0]
        p = os.path.join(adir, fn)
        lines = C.read_text(p).splitlines()
        rec = json.loads(lines[0])
        rec["allowed"] = False
        lines[0] = json.dumps(rec, ensure_ascii=False)
        store.atomic_write_text(p, "\n".join(lines) + "\n")
        v = audit.verify_chain(self.ledger)
        self.assertFalse(v["ok"])
        self.assertTrue(any(u"记录哈希不匹配" in e for e in v["errors"]))

    def test_multi_action_mixed(self):
        sess = self._sess()
        gw = GW.Gateway(self.ledger)
        res = gw.submit("AG-DAILY", sess, [
            {"op": "update", "entity": "handoff_ticket", "entity_id": "T-0001",
             "existing": {"status": u"待认领", "to_agent": "AG-DAILY"},
             "payload": {"status": u"已认领", "claimed_at": "2026-12-23 20:30:00"}},
            {"op": "update", "entity": "error_item", "entity_id": "RJ-1215-01",
             "payload": {"q_grade": "Q1"}},
        ])
        self.assertFalse(res["ok"])
        self.assertEqual(res["data"]["total"], 2)
        self.assertEqual(res["data"]["allowed"], 1)
        self.assertEqual(res["data"]["denied"], 1)
        self.assertEqual(res["data"]["results"][1]["policy_ref"], "P05")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])


class TestSessionAndScheduler(Base):
    def test_session_lifecycle(self):
        s1 = S.start_session(self.ledger, "AG-DAILY", today="2026-12-23")
        s2 = S.start_session(self.ledger, "AG-DAILY", today="2026-12-23")
        s3 = S.start_session(self.ledger, "AG-INDEX", today="2026-12-23")
        self.assertEqual(s1["session_id"], "LS-20261223-AG-DAILY-01")
        self.assertEqual(s2["session_id"], "LS-20261223-AG-DAILY-02")
        self.assertEqual(s3["session_id"], "LS-20261223-AG-INDEX-01")
        self.assertEqual(s1["shadow"], True)
        self.assertEqual(s1["status"], u"进行中")
        fin = S.finish_session(self.ledger, s1["session_id"], summary="x", output_refs=["a"])
        self.assertEqual(fin["status"], u"已完成")
        self.assertTrue(fin["ended_at"])
        self.assertEqual(len(S.list_sessions(self.ledger)), 3)
        self.assertEqual(S.get_session(self.ledger, s1["session_id"])["summary"], "x")

    def test_scheduler_idempotent_priority_lifecycle(self):
        t1, c1 = scheduler.add_task(self.ledger, "AG-DAILY", u"窗口任务", "k1", "2026-12-23 20:00:00")
        t2, c2 = scheduler.add_task(self.ledger, "AG-DAILY", u"窗口任务", "k1", "2026-12-23 20:00:00")
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(t1["task_id"], t2["task_id"])
        scheduler.add_task(self.ledger, "AG-INDEX", u"A越界指路", "k2", "2026-12-23 09:00:00")
        scheduler.add_task(self.ledger, "AG-DAILY", u"复测到期", "k3", "2026-12-23 19:00:00")
        rows = scheduler.list_tasks(self.ledger)
        self.assertEqual(rows[0]["kind"], u"复测到期")
        self.assertEqual(rows[-1]["kind"], u"A越界指路")
        claimed, err = scheduler.claim_task(self.ledger, t1["task_id"])
        self.assertEqual(err, "")
        self.assertEqual(claimed["state"], u"执行中")
        done = scheduler.complete_task(self.ledger, t1["task_id"], session_id="LS-20261223-AG-DAILY-01")
        self.assertEqual(done["state"], u"已执行")
        self.assertEqual(done["attempts"], 1)

    def test_scheduler_failure_retry(self):
        t, _ = scheduler.add_task(self.ledger, "AG-QA", u"用户消息", "u1")
        scheduler.claim_task(self.ledger, t["task_id"])
        f1 = scheduler.fail_task(self.ledger, t["task_id"], "err1")
        self.assertEqual(f1["state"], u"待执行")
        scheduler.claim_task(self.ledger, t["task_id"])
        f2 = scheduler.fail_task(self.ledger, t["task_id"], "err2")
        self.assertEqual(f2["state"], u"失败")
        self.assertEqual(f2["attempts"], 2)

    def test_scheduler_skip(self):
        t, _ = scheduler.add_task(self.ledger, "AG-QA", u"用户消息", "u2")
        s = scheduler.skip_task(self.ledger, t["task_id"], "用户撤回")
        self.assertEqual(s["state"], u"已跳过")


class TestOrchestratorShadow(Base):
    def test_ag_daily_shadow_and_compare(self):
        before = store.r2_source_fingerprints(self.ledger)
        res = O.run_shadow_session(self.ledger, "AG-DAILY", today="2026-12-23")
        self.assertTrue(res["ok"], res["message"])
        d = res["data"]
        self.assertEqual(d["session"]["session_id"], "LS-20261223-AG-DAILY-01")
        self.assertEqual(d["session"]["status"], u"已完成")
        self.assertTrue(d["r2_untouched"])
        self.assertEqual(before, store.r2_source_fingerprints(self.ledger))
        sdir = os.path.join(store.r3_root(self.ledger), d["shadow_dir"])
        for fn in ("snapshot_summary.json", "source_fingerprints.json",
                   "tool_recheck_queue.json", "tool_daily_plan.json",
                   "tool_scan_todo_win3.json", "proposals_result.json"):
            self.assertTrue(os.path.isfile(os.path.join(sdir, fn)), fn)
        self.assertEqual(d["proposals"]["total"], 1)
        self.assertEqual(d["proposals"]["allowed"], 1)
        self.assertEqual(len(d["proposals"]["shadow_files"]), 1)
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])
        cmp = SH.compare_recheck(self.ledger, today="2026-12-23")
        self.assertTrue(cmp["ok"], cmp)
        self.assertEqual(cmp["diff_count"], 0)
        self.assertTrue(cmp["r2_fingerprints"]["ok"])

    def test_ag_index_shadow(self):
        res = O.run_shadow_session(self.ledger, "AG-INDEX", today="2026-12-23")
        self.assertTrue(res["ok"], res["message"])
        d = res["data"]
        self.assertEqual(d["session"]["session_id"], "LS-20261223-AG-INDEX-01")
        self.assertEqual(d["proposals"]["total"], 0)
        sdir = os.path.join(store.r3_root(self.ledger), d["shadow_dir"])
        self.assertTrue(os.path.isfile(os.path.join(sdir, "tool_scan_todo_win1.json")))

    def test_all_six_roles_run(self):
        for role in O.AGENT_ROLES:
            res = O.run_shadow_session(self.ledger, role, today="2026-12-23")
            self.assertTrue(res["ok"], "%s: %s" % (role, res["message"]))
            self.assertEqual(res["data"]["session"]["agent_role"], role)
            self.assertEqual(res["data"]["session"]["status"], u"已完成")
            self.assertTrue(res["data"]["r2_untouched"])
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])
        self.assertEqual(len(S.list_sessions(self.ledger)), 6)

    def test_idem_key_idempotent(self):
        r1 = O.run_shadow_session(self.ledger, "AG-QA", today="2026-12-23",
                                  idem_key="window:2026-12-23:AG-QA")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["data"]["task"]["state"], u"已执行")
        n_sessions = len(S.list_sessions(self.ledger))
        r2 = O.run_shadow_session(self.ledger, "AG-QA", today="2026-12-23",
                                  idem_key="window:2026-12-23:AG-QA")
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["data"].get("idempotent"))
        self.assertEqual(len(S.list_sessions(self.ledger)), n_sessions)

    def test_invalid_role(self):
        r = O.run_shadow_session(self.ledger, "HACKER", today="2026-12-23")
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], 2)


class TestCLI(Base):
    def test_orchestrator_cli_json(self):
        script = os.path.join(RUNTIME, "orchestrator.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--role", "AG-DAILY",
                                      "--today", "2026-12-23", "--idem-key", "cli:1", "--json"])
        self.assertEqual(rc, 0, se or so)
        env = json.loads(so)
        self.assertTrue(env["ok"])
        self.assertEqual(env["data"]["session"]["agent_role"], "AG-DAILY")

    def test_orchestrator_cli_text_footer(self):
        script = os.path.join(RUNTIME, "orchestrator.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--role", "AG-INDEX",
                                      "--today", "2026-12-23", "--idem-key", "cli:2"])
        self.assertEqual(rc, 0, se or so)
        self.assertIn(u"本次沉淀", so)

    def test_gateway_cli_and_verify_audit(self):
        script = os.path.join(RUNTIME, "gateway.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--role", "AG-DAILY",
                                      "--op", "update", "--entity", "handoff_ticket",
                                      "--entity-id", "T-0001",
                                      "--payload", json.dumps({"status": u"已认领", "claimed_at": "2026-12-23 20:30:00"}, ensure_ascii=False),
                                      "--existing", json.dumps({"status": u"待认领", "to_agent": "AG-DAILY"}, ensure_ascii=False),
                                      "--json"])
        self.assertEqual(rc, 0, se or so)
        env = json.loads(so)
        self.assertTrue(env["ok"])
        rc2, so2, _ = run_cli(script, ["--ledger", self.ledger, "--verify-audit", "--json"])
        self.assertEqual(rc2, 0, so2)
        self.assertTrue(json.loads(so2)["data"]["ok"])

    def test_shadow_cli_after_orchestrator(self):
        O.run_shadow_session(self.ledger, "AG-DAILY", today="2026-12-23")
        script = os.path.join(RUNTIME, "shadow.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--today", "2026-12-23", "--json"])
        self.assertEqual(rc, 0, se or so)
        self.assertTrue(json.loads(so)["ok"])

    def test_scheduler_cli_add_and_list(self):
        script = os.path.join(RUNTIME, "scheduler.py")
        rc, so, se = run_cli(script, ["--ledger", self.ledger, "--add", "--role", "AG-DAILY",
                                      "--kind", u"复测到期", "--idem-key", "due:x", "--json"])
        self.assertEqual(rc, 0, se or so)
        self.assertTrue(json.loads(so)["data"]["created"])
        rc2, so2, _ = run_cli(script, ["--ledger", self.ledger, "--list", "--json"])
        self.assertEqual(rc2, 0, so2)
        self.assertEqual(len(json.loads(so2)["data"]["tasks"]), 1)

    def test_rules_cli(self):
        for fn, token in [("gateway.py", "G01"), ("scheduler.py", "D01"),
                          ("shadow.py", "H01"), ("orchestrator.py", "O01")]:
            rc, so, _ = run_cli(os.path.join(RUNTIME, fn), ["--rules"])
            self.assertEqual(rc, 0)
            self.assertIn(token, so)


if __name__ == "__main__":
    unittest.main(verbosity=2)