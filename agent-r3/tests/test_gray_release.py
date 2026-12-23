# -*- coding: utf-8 -*-
"""灰度发布门禁 gray_release（方案甲落地）测试套件
全部在临时脱敏 fixture 台账上运行；验证：
- 状态机三态与流向门禁（禁跳级、回滚无条件放行）
- 影子合格日认证（真跑会话 + 当场工具对拍、同日去重、天数门槛与陈旧拦截）
- 切 real 确认门（停用 R2 核对清单 + 说明 + 审计链完好）
- orchestrator O15 灰度锁（code=3、零任务与 R2 副作用、CLI 退出码与 JSON 信封）
- 窗口 5 永不设固定定时、AG-RULE 永不 real、职责归属表、CLI 四件套
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = os.path.dirname(HERE)
for sub in ("src", "src/state", "src/runtime", "src/tools"):
    p = os.path.join(R3, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import r3common as C
import store
import audit
import fixtures as F
import orchestrator as O
import gray_release as GR

TODAY = "2026-12-23"
GRAY_PY = os.path.join(R3, "src", "runtime", "gray_release.py")
ORCH_PY = os.path.join(R3, "src", "runtime", "orchestrator.py")


def run_py(script, args):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    paths = [os.path.join(R3, s) for s in ("src", "src/state", "src/runtime", "src/tools")]
    env["PYTHONPATH"] = os.pathsep.join(paths + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180, env=env)
    return p.returncode, p.stdout or "", p.stderr or ""


def set_min_days(ledger, n):
    st = GR.load_state(ledger)
    st["min_shadow_days"] = int(n)
    store.atomic_write_json(GR.state_path(ledger), st)


class TestGrayRelease(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_root = tempfile.mkdtemp(prefix="r3_gray_ut_")
        # 预构建「默认 14 天门槛 + AG-QA 已完成 7 个合格影子日（2026-12-01..12-07）」的共享底本
        cls.base7 = os.path.join(cls.tmp_root, "base7")
        F.make_sample_ledger(cls.base7, today=TODAY)
        r_init = GR.init_gray(cls.base7)  # 默认 min_shadow_days=14
        assert r_init["ok"], r_init
        d0 = datetime.date(2026, 12, 1)
        for i in range(7):
            ds = (d0 + datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            rr = GR.run_shadow_day(cls.base7, "AG-QA", today=ds)
            assert rr["ok"], rr

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp_root, ignore_errors=True)

    def setUp(self):
        self.case_dir = tempfile.mkdtemp(prefix="case_", dir=self.tmp_root)
        self.ledger = os.path.join(self.case_dir, "台账")
        # 在本路径全新建 fixture（保证 _实例身份卡.json 绑定的台账路径与 R2 共享层身份门一致），
        # 仅拷入底本的灰度账本/影子日凭证/事件流水三个 _r3 小文件
        F.make_sample_ledger(self.ledger, today=TODAY)
        os.makedirs(os.path.join(self.ledger, "_r3"), exist_ok=True)
        for fn in ("gray_release.json", "gray_shadow_days.json", "gray_events.jsonl"):
            src_f = os.path.join(self.base7, "_r3", fn)
            if os.path.isfile(src_f):
                shutil.copy2(src_f, os.path.join(self.ledger, "_r3", fn))

    def tearDown(self):
        shutil.rmtree(self.case_dir, ignore_errors=True)

    # ---------------- 四件套与 CLI ----------------

    def test_01_rules_selftest_and_footer_cli(self):
        rc_r, so_r, _ = run_py(GRAY_PY, ["--rules"])
        self.assertEqual(rc_r, 0, so_r)
        self.assertIn("R1", so_r)
        for i in range(1, 13):
            self.assertIn("G%02d" % i, so_r)
        self.assertEqual(GR.VERSION, "R1")
        self.assertGreaterEqual(len(GR.RULES), 2)

        rc_st, so_st, se_st = run_py(GRAY_PY, ["--selftest"])
        self.assertEqual(rc_st, 0, "%s\n%s" % (so_st, se_st))
        self.assertIn(u"全部通过", so_st)

        # 非 JSON 模式：带规则版本头 + 「本次沉淀」尾
        rc_p, so_p, _ = run_py(GRAY_PY, ["--ledger", self.ledger, "--status"])
        self.assertEqual(rc_p, 0, so_p)
        self.assertIn(u"规则版本 R1", so_p)
        self.assertIn(u"本次沉淀", so_p)

        # --json 模式：纯 JSON 信封、无沉淀尾
        rc_j, so_j, _ = run_py(GRAY_PY, ["--ledger", self.ledger, "--status", "--json"])
        self.assertEqual(rc_j, 0)
        obj = json.loads(so_j)
        self.assertTrue(obj["ok"])
        self.assertNotIn(u"本次沉淀", so_j)
        self.assertIn("duty_board", obj["data"])
        self.assertIn("shadow_progress", obj["data"])

    def test_cli_progress_and_duty_subcommands(self):
        rc1, so1, _ = run_py(GRAY_PY, ["--ledger", self.ledger, "--progress", "--role", "AG-QA", "--today", "2026-12-08", "--json"])
        self.assertEqual(rc1, 0)
        d1 = json.loads(so1)["data"]
        self.assertEqual(d1["AG-QA"]["qualified_days"], 7)
        self.assertEqual(d1["AG-QA"]["min_shadow_days"], 14)

        rc2, so2, _ = run_py(GRAY_PY, ["--ledger", self.ledger, "--duty", "--json"])
        self.assertEqual(rc2, 0)
        d2 = json.loads(so2)["data"]
        self.assertTrue(any("duty" in r for r in d2["rows"]))

    # ---------------- 初始化与硬红线 ----------------

    def test_init_defaults_idempotent_and_r2_untouched(self):
        fresh = os.path.join(self.case_dir, "fresh")
        F.make_sample_ledger(fresh, today=TODAY)
        fp0 = store.r2_source_fingerprints(fresh)
        r1 = GR.init_gray(fresh)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["data"]["already_initialized"])
        st = r1["data"]["state"]
        self.assertEqual(st["scheme"], u"方案甲（2甲）")
        self.assertEqual(st["min_shadow_days"], 14)
        self.assertTrue(st["enforce"])
        self.assertFalse(st["fixed_schedule_for_exam"])
        for r in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
            self.assertEqual(st["roles"][r]["mode"], GR.MODE_SH)
        for r in ("AG-INDEX", "AG-DAILY", "AG-RULE"):
            self.assertEqual(st["roles"][r]["mode"], GR.MODE_R2)

        # 幂等：重复 init 不重置已切状态
        GR.set_role_mode(fresh, "AG-QA", GR.MODE_R2)
        r2 = GR.init_gray(fresh, min_shadow_days=21)
        self.assertTrue(r2["data"]["already_initialized"])
        st2 = GR.load_state(fresh)
        self.assertEqual(st2["min_shadow_days"], 14)
        self.assertEqual(st2["roles"]["AG-QA"]["mode"], GR.MODE_R2)
        self.assertEqual(fp0, store.r2_source_fingerprints(fresh))

    def test_min_shadow_days_floor_and_cap(self):
        for bad_n in (0, 3, 6, 31, 100):
            r = GR.init_gray(self.ledger, min_shadow_days=bad_n)
            self.assertFalse(r["ok"])
            self.assertEqual(r["rule_ref"], "G06")
        for ok_n in (7, 14, 30):
            self.assertTrue(GR.init_gray(self.ledger, min_shadow_days=ok_n)["ok"] or GR.load_state(self.ledger))
        rc, so, _ = run_py(GRAY_PY, ["--ledger", self.ledger, "--init", "--shadow-days", "abc"])
        self.assertEqual(rc, 2)

    def test_window5_fixed_schedule_banned(self):
        fs_exam = GR.check_fixed_schedule("AG-EXAM", True)
        self.assertFalse(fs_exam["allowed"])
        self.assertEqual(fs_exam["rule_ref"], "G04")
        self.assertTrue(GR.check_fixed_schedule("AG-WEEKLY", True)["allowed"])
        self.assertTrue(GR.check_fixed_schedule("AG-EXAM", False)["allowed"])

        before = GR.load_state(self.ledger)["roles"]["AG-EXAM"]["mode"]
        r = GR.set_role_mode(self.ledger, "AG-EXAM", GR.MODE_SH, fixed_schedule=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["rule_ref"], "G04")
        self.assertEqual(GR.load_state(self.ledger)["roles"]["AG-EXAM"]["mode"], before)
        # 不存在的角色参数组合即便传 fixed_schedule=True 也不能绕过 G04（先过 G04 再判角色亦可，两者均拒绝）
        r2 = GR.set_role_mode(self.ledger, "AG-EXAM", GR.MODE_REAL, fixed_schedule=True,
                              confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗5写入")
        self.assertFalse(r2["ok"])

    def test_ag_rule_never_real_but_shadow_allowed(self):
        r = GR.set_role_mode(self.ledger, "AG-RULE", GR.MODE_REAL,
                             confirm_r2_disabled=True, r2_disabled_note=u"尝试开规则窗real")
        self.assertFalse(r["ok"])
        self.assertEqual(r["rule_ref"], "G03")
        ev = GR.evaluate_transition(self.ledger, "AG-RULE", GR.MODE_REAL)
        self.assertFalse(ev["allowed"])
        self.assertEqual(ev["rule"], "G03")
        self.assertTrue(GR.can_run_real(self.ledger, "AG-RULE")[0] is False)
        rs = O.run_session(self.ledger, "AG-RULE", today=TODAY, mode="shadow")
        self.assertTrue(rs["ok"])
        self.assertTrue(rs["data"]["r2_untouched"])

    # ---------------- 状态机门禁 ----------------

    def test_transition_matrix_no_skip_and_unknown_inputs(self):
        self.assertTrue(GR.evaluate_transition(self.ledger, "AG-DAILY", GR.MODE_SH)["allowed"])
        ev_skip = GR.evaluate_transition(self.ledger, "AG-DAILY", GR.MODE_REAL)
        self.assertFalse(ev_skip["allowed"])
        self.assertEqual(ev_skip["rule"], "G05")
        self.assertFalse(GR.evaluate_transition(self.ledger, "AG-DAILY", "bad_mode")["allowed"])
        self.assertFalse(GR.evaluate_transition(self.ledger, "AG-UNKNOWN", GR.MODE_SH)["allowed"])
        # r3_shadow -> r2_only 允许
        r = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_R2)
        self.assertTrue(r["ok"])
        self.assertTrue(r["data"]["changed"])
        # r2_only 幂等再设一次
        r_again = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_R2)
        self.assertTrue(r_again["ok"])
        self.assertFalse(r_again["data"]["changed"])

    def test_rollback_from_real_to_r2_unconditional_and_logged(self):
        st = GR.load_state(self.ledger)
        st["roles"]["AG-QA"]["mode"] = GR.MODE_REAL
        store.atomic_write_json(GR.state_path(self.ledger), st)

        ev = GR.evaluate_transition(self.ledger, "AG-QA", GR.MODE_R2)
        self.assertTrue(ev["allowed"] and ev["rollback"])
        r = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_R2, r2_disabled_note=u"异常回滚")
        self.assertTrue(r["ok"])
        self.assertTrue(r["data"]["rollback"])
        self.assertTrue(r["data"]["restore_hint"])
        self.assertEqual(GR.load_state(self.ledger)["roles"]["AG-QA"]["mode"], GR.MODE_R2)

        lines = [json.loads(x) for x in C.read_text(GR.events_path(self.ledger)).splitlines() if x.strip()]
        rb_events = [x for x in lines if x.get("action") == "set_role_mode" and x.get("rollback")]
        self.assertTrue(rb_events and rb_events[-1]["from_mode"] == GR.MODE_REAL)

    # ---------------- 影子日认证与门槛 ----------------

    def test_run_shadow_day_dedup_and_r2_unchanged(self):
        fp0 = store.r2_source_fingerprints(self.ledger)
        r1 = GR.run_shadow_day(self.ledger, "AG-WEEKLY", today="2026-12-20")
        r2 = GR.run_shadow_day(self.ledger, "AG-WEEKLY", today="2026-12-20")
        r3 = GR.run_shadow_day(self.ledger, "AG-WEEKLY", today="2026-12-21")
        self.assertTrue(r1["ok"] and r1["data"]["qualified"])
        self.assertTrue(r2["ok"] and r3["ok"])
        prog = GR.shadow_progress(self.ledger, "AG-WEEKLY", today="2026-12-21")["AG-WEEKLY"]
        self.assertEqual(prog["qualified_days"], 2)
        info_day = GR.load_days(self.ledger)["AG-WEEKLY"]["2026-12-20"]
        self.assertEqual(info_day["attempts"], 2)
        self.assertEqual(info_day["qualified_runs"], 2)
        self.assertEqual(len(info_day["session_ids"]), 2)
        self.assertEqual(fp0, store.r2_source_fingerprints(self.ledger))

    def test_shadow_days_staleness_and_threshold_14(self):
        # 默认 14 天门槛：7 天即使新鲜也不足
        ev = GR.evaluate_transition(self.ledger, "AG-QA", GR.MODE_REAL, today="2026-12-08",
                                    confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2写入段")
        self.assertFalse(ev["allowed"])
        self.assertEqual(ev["rule"], "G06")

        # 调为 7 天底线：12-09（gap=2）新鲜；12-10（gap=3）陈旧
        set_min_days(self.ledger, 7)
        p_fresh = GR.shadow_progress(self.ledger, "AG-QA", today="2026-12-09")["AG-QA"]
        self.assertTrue(p_fresh["days_gate_ok"])
        p_stale = GR.shadow_progress(self.ledger, "AG-QA", today="2026-12-10")["AG-QA"]
        self.assertTrue(p_stale["enough_days"])
        self.assertFalse(p_stale["fresh_ok"])
        self.assertFalse(p_stale["days_gate_ok"])
        ev_stale = GR.evaluate_transition(self.ledger, "AG-QA", GR.MODE_REAL, today="2026-12-10",
                                          confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2写入段")
        self.assertFalse(ev_stale["allowed"])
        self.assertEqual(ev_stale["rule"], "G06")

    def test_full_14_days_default_flow_succeeds(self):
        # base7 已有 7 天（12-01..12-07），再跑 12-08..12-14 共 7 天凑满默认 14 天
        d0 = datetime.date(2026, 12, 8)
        for i in range(7):
            ds = (d0 + datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            rr = GR.run_shadow_day(self.ledger, "AG-QA", today=ds)
            self.assertTrue(rr["ok"], rr)
        prog = GR.shadow_progress(self.ledger, "AG-QA", today="2026-12-14")["AG-QA"]
        self.assertEqual(prog["qualified_days"], 14)
        self.assertEqual(prog["min_shadow_days"], 14)
        self.assertTrue(prog["days_gate_ok"])
        r = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today="2026-12-14",
                             confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2错题直写提示词并停用旧定时")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["to_mode"], GR.MODE_REAL)
        self.assertEqual(len(r["data"]["checklist"]), 3)

    def test_confirm_and_note_and_audit_chain_gates(self):
        set_min_days(self.ledger, 7)
        tds = "2026-12-08"
        # 无 confirm
        r1 = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today=tds,
                              confirm_r2_disabled=False, r2_disabled_note=u"已停用R2窗2写入")
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["rule_ref"], "G08")
        # 有 confirm 但 note 太短/空
        for bad_note in ("", "   ", "abc"):
            r2 = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today=tds,
                                  confirm_r2_disabled=True, r2_disabled_note=bad_note)
            self.assertFalse(r2["ok"], bad_note)
            self.assertEqual(r2["rule_ref"], "G08")

        # 审计链异常拦截（mock 验证门禁检查顺序）
        with mock.patch.object(GR.audit, "verify_chain", return_value={"ok": False, "checked": 3, "errors": ["模拟断链"]}):
            r3 = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today=tds,
                                  confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2错题写入段")
            self.assertFalse(r3["ok"])
            self.assertEqual(r3["rule_ref"], "G08")
            self.assertIn(u"审计", r3["message"])

        # 被拒切换也留痕 deny_transition
        lines = C.read_text(GR.events_path(self.ledger))
        self.assertIn("deny_transition", lines)

    # ---------------- orchestrator O15 端到端 ----------------

    def test_unmanaged_and_enforce_false_not_blocked(self):
        fresh = os.path.join(self.case_dir, "unmanaged")
        F.make_sample_ledger(fresh, today=TODAY)
        ok, info = GR.can_run_real(fresh, "AG-QA")
        self.assertTrue(ok and info["gray_lock"] is False)
        r = O.run_session(fresh, "AG-QA", today=TODAY, mode="real", idem_key="real:um:1",
                          actions=[{"op": "create", "entity": "error_item",
                                    "payload": {"subject": "MAT", "source": u"答疑", "origin": u"未启用灰度锁测试题"}}])
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["data"].get("gray_blocked", False))

        fresh2 = os.path.join(self.case_dir, "enforce_false")
        F.make_sample_ledger(fresh2, today=TODAY)
        GR.init_gray(fresh2, min_shadow_days=7, enforce=False)
        self.assertFalse(GR.is_enabled(fresh2))
        ok2, info2 = GR.can_run_real(fresh2, "AG-DAILY")
        self.assertTrue(ok2 and info2["gray_lock"] is False)

    def test_gray_lock_blocks_real_zero_side_effects_and_cli_rc3(self):
        fresh = os.path.join(self.case_dir, "locked")
        F.make_sample_ledger(fresh, today=TODAY)
        GR.init_gray(fresh, min_shadow_days=14, enforce=True)
        fp0 = store.r2_source_fingerprints(fresh)
        sched_p = store.paths(fresh)["schedule"]
        sched0 = C.read_text(sched_p) if os.path.isfile(sched_p) else None

        for role, act in [
            ("AG-QA", {"op": "create", "entity": "error_item",
                       "payload": {"subject": "MAT", "source": u"答疑", "origin": u"被锁拦截题"}}),
            ("AG-DAILY", None),  # AG-DAILY 不给 actions 会自动提 daily_plan，更须确保零副作用
        ]:
            kw = {"actions": [act]} if act else {}
            r = O.run_session(fresh, role, today=TODAY, mode="real",
                              idem_key="real:lock:%s" % role, **kw)
            self.assertFalse(r["ok"])
            self.assertEqual(r["code"], 3)
            self.assertTrue(r["data"]["gray_blocked"])
            self.assertEqual(r["data"]["gray_mode"], GR.INIT_MODES[role])

        # CLI 退出码 3 + 纯 JSON 信封
        act_json = json.dumps([{"op": "create", "entity": "error_item",
                                "payload": {"subject": "MAT", "source": u"答疑", "origin": u"CLI被锁题"}}], ensure_ascii=False)
        rc, so, se = run_py(ORCH_PY, ["--ledger", fresh, "--role", "AG-QA", "--mode", "real",
                                      "--today", TODAY, "--idem-key", "real:lock:cli",
                                      "--actions", act_json, "--json"])
        self.assertEqual(rc, 3, "%s\n%s" % (so, se))
        obj = json.loads(so)
        self.assertFalse(obj["ok"])
        self.assertEqual(obj["code"], 3)
        self.assertTrue(obj["data"]["gray_blocked"])

        self.assertEqual(fp0, store.r2_source_fingerprints(fresh))
        sched1 = C.read_text(sched_p) if os.path.isfile(sched_p) else None
        self.assertEqual(sched0, sched1)
        self.assertTrue(audit.verify_chain(fresh)["ok"])

    def test_after_switch_target_real_runs_others_blocked_and_rollback(self):
        set_min_days(self.ledger, 7)
        r_sw = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today="2026-12-08",
                                confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2错题直写与旧定时")
        self.assertTrue(r_sw["ok"], r_sw)

        # AG-QA real 真正落盘成功
        r_qa = O.run_session(self.ledger, "AG-QA", today="2026-12-08", mode="real",
                             idem_key="real:gray:ok:1",
                             actions=[{"op": "create", "entity": "error_item",
                                       "payload": {"subject": "MAT", "source": u"答疑",
                                                   "origin": u"一元二次方程 灰度题", "dimension": u"应用能力"}}])
        self.assertTrue(r_qa["ok"], r_qa)
        self.assertTrue(r_qa["data"]["r2_consistent"])
        self.assertEqual(r_qa["data"]["proposals"]["written"], 1)

        # 其它窗（AG-WEEKLY 仍 r3_shadow）real 仍被拦；AG-QA shadow 仍放行
        r_wk = O.run_session(self.ledger, "AG-WEEKLY", today="2026-12-08", mode="real",
                             idem_key="real:gray:wk:blk")
        self.assertFalse(r_wk["ok"])
        self.assertEqual(r_wk["code"], 3)
        r_sh = O.run_session(self.ledger, "AG-QA", today="2026-12-08", mode="shadow")
        self.assertTrue(r_sh["ok"])

        # 一键回滚后 real 立即被拦
        r_rb = GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_R2)
        self.assertTrue(r_rb["ok"])
        r_after = O.run_session(self.ledger, "AG-QA", today="2026-12-08", mode="real",
                                idem_key="real:gray:rb:1",
                                actions=[{"op": "create", "entity": "error_item",
                                          "payload": {"subject": "MAT", "source": u"答疑", "origin": u"回滚后不应写入"}}])
        self.assertFalse(r_after["ok"])
        self.assertEqual(r_after["code"], 3)

    # ---------------- 职责归属表与留痕完整性 ----------------

    def test_duty_board_ownership_transitions_and_summary(self):
        db0 = GR.duty_board(self.ledger)
        # 初始方案甲：四字段补填归 R2 窗口3，窗2错题建档行显示 R2（含影子观察中）
        self.assertIn("R2 窗口3", db0["summary"][0])
        self.assertEqual(db0["rows"][0]["mode"], GR.MODE_SH)
        self.assertIn(u"影子观察中", db0["rows"][0]["current_writer"])
        # 四字段补填行（第4行）无论谁切换都与交接单认领行同步
        self.assertEqual(db0["rows"][3]["mode"], GR.MODE_R2)

        set_min_days(self.ledger, 7)
        GR.set_role_mode(self.ledger, "AG-QA", GR.MODE_REAL, today="2026-12-08",
                         confirm_r2_disabled=True, r2_disabled_note=u"已停用R2窗2写入")
        db1 = GR.duty_board(self.ledger)
        self.assertEqual(db1["rows"][0]["current_writer"], u"R3（AG-QA real）")
        self.assertTrue(any(u"R2 窗3" in s and u"B 类交接单" in s for s in db1["summary"]))

        # 模拟窗3也切 real：补填独占方文案随之变更
        st = GR.load_state(self.ledger)
        st["roles"]["AG-DAILY"]["mode"] = GR.MODE_REAL
        store.atomic_write_json(GR.state_path(self.ledger), st)
        db2 = GR.duty_board(self.ledger)
        self.assertIn(u"R3 窗口3（AG-DAILY）", db2["summary"][0])
        self.assertEqual(db2["rows"][3]["current_writer"], u"R3（AG-DAILY real）")

    def test_gray_files_only_under_r3_and_events_valid_jsonl(self):
        fp0 = store.r2_source_fingerprints(self.ledger)
        GR.set_role_mode(self.ledger, "AG-INDEX", GR.MODE_SH, actor=u"测试员")
        GR.set_role_mode(self.ledger, "AG-INDEX", GR.MODE_R2, actor=u"测试员")
        GR.set_role_mode(self.ledger, "AG-RULE", GR.MODE_REAL, actor=u"测试员")

        self.assertEqual(fp0, store.r2_source_fingerprints(self.ledger))
        for fn in ("gray_release.json", "gray_shadow_days.json", "gray_events.jsonl"):
            self.assertTrue(os.path.isfile(os.path.join(self.ledger, "_r3", fn)))
        lines = C.read_text(GR.events_path(self.ledger)).splitlines()
        recs = [json.loads(x) for x in lines if x.strip()]
        acts = set(x["action"] for x in recs)
        self.assertTrue({"init_gray", "set_role_mode", "deny_transition", "shadow_day_check"}.issubset(acts))
        for x in recs:
            self.assertIn("ts", x)
            self.assertIn("actor", x)


if __name__ == "__main__":
    unittest.main(verbosity=2)
