# -*- coding: utf-8 -*-
"""R3 P4.0 回归自测（unittest）

覆盖：AG-DAILY 每日计划固化（daily_plan create/update）、网关自动 plan_id/重复 P11、
权限 P10/P12（名额/任务/slot/尾行/不可变字段/状态迁移角色）、_r3 原子落盘 + S7、
快照读取每日计划、总控未给 actions 时自动固化、幂等与 R2 主数据只读保护、CLI。
运行：
  python agent-r3/tests/test_p4.py -v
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
import readonly as RO  # noqa: E402
import orchestrator as O  # noqa: E402
import snapshot_builder as SB  # noqa: E402

PY = sys.executable
ORCH = os.path.join(RUNTIME, "orchestrator.py")
GWCLI = os.path.join(RUNTIME, "gateway.py")
PLAN_REL = "_r3/daily_plan/2026-12-23.json"


def run_cli(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run([PY, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120, env=env,
                       cwd=os.path.dirname(R3))
    return p.returncode, p.stdout or "", p.stderr or ""


def plan_payload(**over):
    p = {
        "plan_id": "DP-2026-12-23",
        "student_id": "EDU-a2b3c4d5",
        "plan_date": "2026-12-23",
        "weekday": u"周三",
        "quota": 2,
        "backlog": 0,
        "overdue": 1,
        "backlog_mode": False,
        "tasks": [{
            "slot": 1, "type": u"单题", "id": "RJ-1215-01", "subject": u"数学",
            "reason": u"到期复测", "minutes": 8,
        }],
        "budget": {"within_budget": True, "planned_minutes": 8},
        "tail": u"到期未复测 1｜积压 0",
        "generated_by": u"每日计划.py R1",
        "generated_at": "2026-12-23 20:00:00",
        "status": u"已发布",
    }
    p.update(over)
    return p


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p4_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today="2026-12-23")
        self.model = M.load_model()
        self.csvp = os.path.join(self.ledger, u"S卷-学期", u"错题库-S.csv")
        self.planp = os.path.join(self.ledger, "_r3", "daily_plan", "2026-12-23.json")

    def tearDown(self):
        F.cleanup(self.tmp)

    def csv_sha(self):
        return C.sha256_file(self.csvp)


class TestPolicyP4(Base):
    def _check(self, payload, existing=None, op="create", role="AG-DAILY", entity="daily_plan"):
        return policy.check_operation(role, entity, op, payload, existing or {}, self.model, mode="real")

    def test_real_allow_daily_create(self):
        r = self._check(plan_payload())
        self.assertTrue(r["allowed"], msg=r)
        self.assertEqual(r["policy_ref"], "OK")

    def test_real_allow_daily_update_status(self):
        ex = {"plan_id": "DP-2026-12-23", "plan_date": "2026-12-23", "status": u"草稿"}
        r = self._check({"status": u"已发布"}, ex, op="update")
        self.assertTrue(r["allowed"], msg=r)

    def test_real_deny_index_daily_plan(self):
        r = self._check(plan_payload(), role="AG-INDEX")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P10")

    def test_real_deny_quota_over4(self):
        r = self._check(plan_payload(quota=5))
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_task_count_over_quota(self):
        p = plan_payload(quota=2)
        p["tasks"] = [dict(p["tasks"][0], slot=i) for i in (1, 2, 3)]
        r = self._check(p)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_bad_slot(self):
        p = plan_payload()
        p["tasks"][0]["slot"] = 2
        r = self._check(p)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_empty_tail(self):
        r = self._check(plan_payload(tail="   "))
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_plan_id_mismatch(self):
        r = self._check(plan_payload(plan_id="DP-2026-12-24"))
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_tasks_with_zero_quota(self):
        p = plan_payload(quota=0)
        p["tasks"] = []
        # 无任务且配额 0 合法（空计划）
        self.assertTrue(self._check(p)["allowed"])
        p2 = plan_payload(quota=0)
        self.assertFalse(self._check(p2)["allowed"])
        self.assertEqual(self._check(p2)["policy_ref"], "P12")

    def test_real_deny_update_non_status_field(self):
        ex = {"plan_id": "DP-2026-12-23", "plan_date": "2026-12-23", "status": u"草稿"}
        r = self._check({"status": u"已发布", "quota": 3}, ex, op="update")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_real_deny_update_bad_transition(self):
        ex = {"plan_id": "DP-2026-12-23", "plan_date": "2026-12-23", "status": u"已发布"}
        r = self._check({"status": u"草稿"}, ex, op="update")
        self.assertFalse(r["allowed"])
        self.assertEqual(r["policy_ref"], "P12")

    def test_mastery_transition_role_by_list(self):
        ok, _ = policy._state_transition_allowed(
            self.model, "error_item", "mastery_status", u"稳定", u"观察稳定", actor_role="AG-DAILY")
        self.assertFalse(ok)
        ok2, _ = policy._state_transition_allowed(
            self.model, "error_item", "mastery_status", u"稳定", u"观察稳定", actor_role="AG-WEEKLY")
        self.assertTrue(ok2)

    def test_real_allow_daily_7day_to_stable(self):
        r = policy.check_operation(
            "AG-DAILY", "error_item", "update",
            {"mastery_status": u"稳定", "recheck_date": "2026-12-30"},
            {"record_id": "RJ-1215-01", "mastery_status": u"7天变式通过"},
            self.model, mode="real")
        self.assertTrue(r["allowed"], msg=r)


class TestWriterDailyPlan(Base):
    def test_write_create_and_s7(self):
        before = self.csv_sha()
        payload = plan_payload()
        payload.pop("plan_id")
        payload.pop("plan_date")
        r = WR.write_daily_plan(self.ledger, "AG-DAILY", "LS-TEST", "DP-2026-12-23", "create", payload)
        self.assertTrue(r["ok"], msg=r)
        self.assertEqual(r["target_file"], PLAN_REL)
        self.assertTrue(os.path.isfile(self.planp))
        obj = C.read_json(self.planp)
        self.assertEqual(obj["plan_id"], "DP-2026-12-23")
        self.assertEqual(obj["session_id"], "LS-TEST")
        self.assertTrue(obj.get("created_at") and obj.get("updated_at"))
        self.assertIn(u"每日计划固化 DP-2026-12-23", C.read_text(os.path.join(self.ledger, WR.S7_NAME)))
        self.assertEqual(self.csv_sha(), before)

    def test_write_duplicate_rejected(self):
        p = plan_payload(plan_id=None, plan_date=None)
        p.pop("plan_id", None)
        r1 = WR.write_daily_plan(self.ledger, "AG-DAILY", "LS-TEST", "DP-2026-12-23", "create", p)
        self.assertTrue(r1["ok"], msg=r1)
        sha = C.sha256_file(self.planp)
        r2 = WR.write_daily_plan(self.ledger, "AG-DAILY", "LS-TEST", "DP-2026-12-23", "create", p)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2.get("error"), "duplicate_daily_plan")
        self.assertEqual(C.sha256_file(self.planp), sha)

    def test_write_bad_plan_id(self):
        r = WR.write_daily_plan(self.ledger, "AG-DAILY", "LS-TEST", "DP-2026-1-2", "create", {})
        self.assertFalse(r["ok"])
        self.assertEqual(r.get("error"), "bad_plan_id")


class TestGatewayP4(Base):
    def setUp(self):
        super().setUp()
        self.gw = GW.Gateway(self.ledger, mode="real")
        self.sess = S.start_session(self.ledger, "AG-DAILY", today="2026-12-23")

    def _create_act(self, **over):
        payload = plan_payload()
        payload.pop("plan_id")
        if over:
            payload.update(over)
        return {"op": "create", "entity": "daily_plan", "payload": payload,
                "reason": u"P4 测试每日计划固化"}

    def test_create_auto_fields_and_audit(self):
        before = self.csv_sha()
        r = self.gw.submit("AG-DAILY", self.sess, [self._create_act()])
        self.assertTrue(r["ok"], msg=r)
        self.assertEqual(r["data"]["written"], 1)
        res = r["data"]["results"][0]
        self.assertEqual(res["entity_id"], "DP-2026-12-23")
        self.assertEqual(res["target_file"], PLAN_REL)
        obj = C.read_json(self.planp)
        self.assertEqual(obj["plan_id"], "DP-2026-12-23")
        self.assertEqual(obj["status"], u"已发布")
        self.assertEqual(obj["weekday"], u"周三")
        self.assertTrue(obj.get("generated_at"))
        self.assertEqual(obj.get("session_id"), self.sess["session_id"])
        self.assertEqual(self.csv_sha(), before)
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])
        self.assertIn(u"每日计划固化 DP-2026-12-23", C.read_text(os.path.join(self.ledger, WR.S7_NAME)))

    def test_overrides_client_plan_id(self):
        r = self.gw.submit("AG-DAILY", self.sess, [self._create_act(plan_id="DP-1999-01-01")])
        self.assertTrue(r["ok"], msg=r)
        self.assertEqual(C.read_json(self.planp)["plan_id"], "DP-2026-12-23")

    def test_duplicate_create_p11(self):
        r1 = self.gw.submit("AG-DAILY", self.sess, [self._create_act()])
        self.assertTrue(r1["ok"], msg=r1)
        sha = C.sha256_file(self.planp)
        r2 = self.gw.submit("AG-DAILY", self.sess, [self._create_act()])
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["results"][0]["policy_ref"], "P11")
        self.assertEqual(C.sha256_file(self.planp), sha)

    def test_update_draft_to_published(self):
        r1 = self.gw.submit("AG-DAILY", self.sess, [self._create_act(status=u"草稿")])
        self.assertTrue(r1["ok"], msg=r1)
        r2 = self.gw.submit("AG-DAILY", self.sess, [{
            "op": "update", "entity": "daily_plan", "entity_id": "DP-2026-12-23",
            "payload": {"status": u"已发布"}, "reason": u"发布计划"}])
        self.assertTrue(r2["ok"], msg=r2)
        self.assertEqual(C.read_json(self.planp)["status"], u"已发布")
        self.assertEqual(r2["data"]["results"][0]["target_file"], PLAN_REL)

    def test_update_forbidden_field_p12(self):
        r1 = self.gw.submit("AG-DAILY", self.sess, [self._create_act()])
        self.assertTrue(r1["ok"], msg=r1)
        sha = C.sha256_file(self.planp)
        r2 = self.gw.submit("AG-DAILY", self.sess, [{
            "op": "update", "entity": "daily_plan", "entity_id": "DP-2026-12-23",
            "payload": {"quota": 3}, "reason": u"篡改"}])
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["results"][0]["policy_ref"], "P12")
        self.assertEqual(C.sha256_file(self.planp), sha)

    def test_bad_tasks_p12(self):
        act = self._create_act()
        act["payload"]["quota"] = 2
        act["payload"]["tasks"] = [
            {"slot": 1, "type": u"单题", "id": "RJ-1215-01", "subject": u"数学",
             "reason": u"到期复测", "minutes": 8},
            {"slot": 2, "type": u"单题", "id": "HL-1222-02", "subject": u"英语",
             "reason": u"到期复测", "minutes": 8},
            {"slot": 3, "type": u"单题", "id": "ZY-1218-04", "subject": u"语文",
             "reason": u"到期复测", "minutes": 8},
        ]
        r = self.gw.submit("AG-DAILY", self.sess, [act])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P12")
        self.assertFalse(os.path.isfile(self.planp))

    def test_index_denied_p10(self):
        sess_idx = S.start_session(self.ledger, "AG-INDEX", today="2026-12-23")
        r = self.gw.submit("AG-INDEX", sess_idx, [self._create_act()])
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["results"][0]["policy_ref"], "P10")
        self.assertFalse(os.path.isfile(self.planp))


class TestOrchestratorP4(Base):
    def test_real_auto_plan_and_consistency(self):
        before = self.csv_sha()
        r = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                          idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        self.assertTrue(r["ok"], msg=r)
        d = r["data"]
        self.assertFalse(d["session"].get("shadow"))
        self.assertEqual(d["proposals"]["written"], 1)
        self.assertTrue(d["r2_consistent"])
        self.assertTrue(d["runtime_targets_ok"])
        self.assertIn(PLAN_REL, d["runtime_targets"])
        self.assertEqual(d["changed_files"], [u"_共享层变更日志.md"])
        self.assertEqual(self.csv_sha(), before)
        obj = C.read_json(self.planp)
        self.assertEqual(obj["plan_id"], "DP-2026-12-23")
        self.assertEqual(obj["status"], u"已发布")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_real_auto_plan_idempotent_same_key(self):
        r1 = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        self.assertTrue(r1["ok"], msg=r1)
        sha = C.sha256_file(self.planp)
        s7_sha = C.sha256_file(os.path.join(self.ledger, WR.S7_NAME))
        r2 = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["data"].get("idempotent"))
        self.assertEqual(C.sha256_file(self.planp), sha)
        self.assertEqual(C.sha256_file(os.path.join(self.ledger, WR.S7_NAME)), s7_sha)

    def test_real_auto_plan_second_key_p11(self):
        r1 = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        self.assertTrue(r1["ok"], msg=r1)
        sha = C.sha256_file(self.planp)
        r2 = O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                           idem_key="real:2026-12-23:AG-DAILY:plan2", mode="real")
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["proposals"]["results"][0]["policy_ref"], "P11")
        self.assertEqual(C.sha256_file(self.planp), sha)

    def test_auto_plan_matches_r2_tool(self):
        O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                      idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        plan = C.read_json(self.planp)
        direct = RO.t_daily_plan(self.ledger, today="2026-12-23")["data"]
        for k in ("quota", "backlog", "overdue", "backlog_mode", "tasks", "budget", "tail"):
            self.assertEqual(plan.get(k), direct.get(k), msg=k)

    def test_snapshot_reads_daily_plan(self):
        O.run_session(self.ledger, "AG-DAILY", today="2026-12-23",
                      idem_key="real:2026-12-23:AG-DAILY:plan", mode="real")
        snap = SB.build_snapshot(self.ledger, today="2026-12-23")
        self.assertEqual(len(snap["entities"]["daily_plan"]), 1)
        self.assertEqual(snap["entities"]["daily_plan"][0]["plan_id"], "DP-2026-12-23")
        self.assertTrue(snap["meta"]["validation"]["ok"], msg=snap["meta"]["errors"][:3])

    def test_shadow_does_not_write_daily_plan(self):
        before = self.csv_sha()
        r = O.run_shadow_session(self.ledger, "AG-DAILY", today="2026-12-23")
        self.assertTrue(r["ok"])
        self.assertFalse(os.path.isfile(self.planp))
        self.assertEqual(self.csv_sha(), before)

    def test_invalid_daily_plan_file_warns(self):
        store.atomic_write_text(self.planp, "{not-json")
        snap = SB.build_snapshot(self.ledger, today="2026-12-23")
        self.assertEqual(len(snap["entities"]["daily_plan"]), 0)
        self.assertTrue(any(u"每日计划文件无法解析" in w for w in snap["meta"]["warnings"]))

    def test_cli_real_auto_plan(self):
        rc, out, err = run_cli(ORCH, ["--ledger", self.ledger, "--mode", "real",
                                      "--role", "AG-DAILY", "--today", "2026-12-23",
                                      "--idem-key", "real:2026-12-23:AG-DAILY:plan",
                                      "--json"])
        self.assertEqual(rc, 0, msg=(out + err)[-800:])
        self.assertTrue(os.path.isfile(self.planp))
        self.assertEqual(C.read_json(self.planp)["plan_id"], "DP-2026-12-23")

    def test_cli_gateway_create_daily_plan(self):
        payload = plan_payload()
        payload.pop("plan_id")
        rc, out, err = run_cli(GWCLI, ["--ledger", self.ledger, "--role", "AG-DAILY",
                                       "--op", "create", "--entity", "daily_plan",
                                       "--payload", json.dumps(payload, ensure_ascii=False),
                                       "--mode", "real", "--reason", u"CLI 固化"])
        self.assertEqual(rc, 0, msg=(out + err)[-800:])
        self.assertTrue(os.path.isfile(self.planp))

    def test_rules_and_versions(self):
        # P5 版本升级：policy R6 / gateway R6 / writer R5 / orchestrator R5 / snapshot_builder R3
        self.assertEqual(policy.VERSION, "R6")
        self.assertEqual(GW.VERSION, "R6")
        self.assertEqual(WR.VERSION, "R5")
        self.assertEqual(O.VERSION, "R5")
        self.assertEqual(SB.VERSION, "R3")
        for script, token in ((ORCH, "O11"), (GWCLI, "G10"), (os.path.join(RUNTIME, "writer.py"), "R10")):
            rc, out, err = run_cli(script, ["--rules"])
            self.assertEqual(rc, 0, msg=(out + err)[-400:])
            self.assertIn(token, out + err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
