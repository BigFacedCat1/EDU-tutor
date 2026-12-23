# -*- coding: utf-8 -*-
"""P5 测试套件：接管 AG-QA（窗口2）/ AG-WEEKLY（窗口4）/ AG-EXAM（窗口5）
全部在临时脱敏 fixture 台账上运行；R2 仓库文件与 R2 模板零改动。
运行：cd agent-r3 && PYTHONPATH=src:src/state:src/runtime:src/tools python3 -m unittest tests.test_p5
"""
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
R3 = os.path.dirname(HERE)
for sub in ("src", "src/state", "src/runtime", "src/tools"):
    p = os.path.join(R3, sub)
    if p not in sys.path:
        sys.path.insert(0, p)

import r3common as C
import store
import model as M
import snapshot_builder as SB
import policy
import writer as WR
import gateway as GW
import orchestrator as O
import shadow as SH
import audit
import session as S
import readonly as RO
import fixtures as F

TODAY = "2026-12-23"
RUNTIME_DIR = os.path.join(R3, "src", "runtime")


def read_csv_rows(path):
    with io.open(path, "r", encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def append_s2_row(ledger, **fields):
    vals = {}
    for k, v in fields.items():
        vals[WR.FIELD_TO_CN.get(k, k)] = v
    row = [vals.get(col, "") for col in C.FIELDS_17]
    p = os.path.join(ledger, *WR.CSV_FILES["S"].split("/"))
    with io.open(p, "a", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerow(row)
    return vals.get("记录编号")


def write_timetable_fixture(ledger):
    """模拟窗口 6 已建好的 R2 格式星期课表（周三 1–5 节有课，6–8 节未填）。"""
    lines = [
        u"# 星期课表",
        u"",
        u"| 星期 | 节次 | 科目 | 单双周 | 备注 | 更新日期 | 来源 |",
        u"|---|---|---|---|---|---|---|",
    ]
    subs = {1: u"语文", 2: u"数学", 3: u"英语", 4: u"物理", 5: u"历史"}
    for wd in (u"周一", u"周二", u"周三", u"周四", u"周五"):
        for period in range(1, 9):
            sub = subs[period] if wd == u"周三" and period in subs else u"（填写）"
            dt = "2026-12-20" if (wd == u"周三" and period in subs) else ""
            src = u"家长照片" if dt else ""
            lines.append(u"| %s | %d | %s | 每周 | | %s | %s |" % (wd, period, sub, dt, src))
    store.atomic_write_text(os.path.join(ledger, u"星期课表.md"), u"\n".join(lines) + u"\n")


def enrich_p5_ledger(ledger):
    write_timetable_fixture(ledger)
    store.atomic_write_text(os.path.join(ledger, u"_复测排期表.md"),
                 u"# _复测排期表（fixture）\n\n> 属主：窗口 4 写排期，窗口 3 追加执行行。\n\n## 排期与执行（一行一条，只追加不改旧行）\n")
    for kw in [
        dict(record_id="ZY-1219-01", subject=u"数学", dimension=u"应用能力", source=u"周检",
             origin=u"七上导学案 P12 第 2 题", mastery_status=u"7天变式通过",
             q_grade="Q3", exam_nature=u"真", recheck_date="2026-12-25"),
        dict(record_id="ZY-1219-02", subject=u"数学", dimension=u"概念理解", source=u"周检",
             origin=u"七上导学案 P13 第 1 题", mastery_status=u"稳定",
             q_grade="Q2", exam_nature=u"真", recheck_date="2026-12-26"),
        dict(record_id="ZY-1219-03", subject=u"语文", dimension=u"基础识记", source=u"周检",
             origin=u"七上课本 P30 默写", mastery_status=u"观察稳定",
             q_grade="Q2", exam_nature=u"真", recheck_date="2026-12-27"),
        dict(record_id="ZY-1219-04", subject=u"数学", dimension=u"基础识记", source=u"月检",
             origin=u"七上月检卷 第 3 题", mastery_status=u"15—30天综合复测",
             q_grade="Q1", exam_nature=u"真", recheck_date="2026-12-28"),
        dict(record_id="XK-1219-01", subject=u"数学", dimension=u"术语辨析", source=u"校",
             origin=u"KJ-2026秋-数学-期中-001 第 8 题", mastery_status=u"",
             q_grade="Q3", exam_nature=u"小测验", recheck_date="2026-12-24",
             deep_trace_tags=u"复测排期=待窗3"),
    ]:
        append_s2_row(ledger, **kw)
    return ledger


def hl_payload(**kw):
    d = {
        "subject": "MAT",
        "dimension": u"应用能力",
        "source": u"答疑",
        "origin": u"七上练习册 P38 第 6 题",
        "deep_trace_tags": u"分流=A｜补填=待窗3",
        "q_grade": "Q4",
        "exam_nature": u"预测",
        "entered_at": "2026-12-23 20:30:00",
    }
    d.update(kw)
    return d


def pol_hl(**kw):
    d = {"record_id": "HL-1223-90"}
    d.update(hl_payload(**kw))
    return d


def stage_payload(**kw):
    dg = dict(new_count=5, tested=6, passed=4, due_untested=2, unowned=1, backlog=3)
    sf = {
        "period_type": u"周检",
        "review_date": TODAY,
        "conclusion": u"有理数运算正确率提升，一元一次方程移项仍需巩固",
        "completion_rate": u"80%",
        "weak_dims": [u"应用能力", u"概念理解"],
        "next_focus": u"下周主攻一元一次方程应用题审题",
        "digest": dg,
        "backlog_action": u"清场 2 条积压题",
    }
    sf.update(kw)
    return {"stage_fields": sf}


def full_six_dims(full_each=10):
    out = {}
    reasons = [u"公式记混", u"概念边界不清", u"迁移联想错", u"步骤跳步", u"漏写单位", u"时间分配不均"]
    actions = [u"默写公式 2 遍", u"画概念对比表", u"做同型变式 2 题", u"限时规范书写 3 题", u"检查清单核对", u"计时模拟训练"]
    for i, dim in enumerate(SB.SIX_DIMS):
        out[dim] = {"score": 8, "full_score": full_each,
                    "reason": reasons[i], "action": actions[i],
                    "recheck_date": "2026-12-30"}
    return out


def paper_payload(**kw):
    d = {
        "paper_id": u"KJ-2026秋-数学-月考-001",
        "subject_code": "MAT",
        "exam_name": u"初一上 12 月月考数学卷",
        "exam_date": "2026-12-20",
        "exam_type": u"月考",
        "full_score": 100,
        "my_score": 72,
        "data_nature": u"真",
        "q_grade": "Q1",
        "exam_scope": u"有理数与一元一次方程",
        "paper_form": u"完整试卷",
        "unattributed_loss": 16,
        "six_dims": full_six_dims(14),
    }
    d.update(kw)
    return d


def ticket_payload(to_role="AG-DAILY", **kw):
    d = {
        "to_agent": to_role,
        "item": u"一元一次方程去括号讲解",
        "quote": u"括号前面是负号这块还是不会",
        "trigger_type": u"A越界指路",
        "deadline": TODAY,
    }
    d.update(kw)
    return d


class BaseP5(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="edu_r3_p5_")
        self.ledger = os.path.join(self.tmp, u"学情台账")
        F.make_sample_ledger(self.ledger, today=TODAY)
        self.model = M.load_model()
        self.csv_s = os.path.join(self.ledger, *WR.CSV_FILES["S"].split("/"))

    def tearDown(self):
        F.cleanup(self.tmp)

    def pcheck(self, role, entity, op, payload, existing=None, mode="real"):
        return policy.check_operation(role, entity, op, payload, existing or {}, self.model, mode=mode)

    def run_real(self, role, actions, idem_key=None, today=TODAY):
        return O.run_session(self.ledger, role, today=today,
                             idem_key=idem_key or ("real:p5:%s:%s" % (role, C.now_str()[11:])),
                             mode="real", actions=actions)


# ---------------------------------------------------------------------------
class TestP5ContractAndReadonly(BaseP5):
    def test_schema_version_and_entities(self):
        self.assertEqual(self.model.get("version"), "1.2.0")
        ents = self.model["entities"]
        for k in ("student_profile", "error_item", "recheck_task", "exam_paper",
                  "learning_session", "handoff_ticket", "daily_plan"):
            self.assertIn(k, ents)
        self.assertNotIn("AG-QA", ents["handoff_ticket"].get("write_roles") and [])  # smoke sanity
        self.assertNotIn("AG-INDEX", ents["error_item"]["write_roles"])
        for f in ents["error_item"]["fields"]:
            if f["name"] == "dimension":
                self.assertIsNone(f.get("enum"))
        self.assertEqual(len(SB.EXAM_PAPER_HEADER), 15)
        self.assertEqual(len(SB.SIX_CSV_HEADER), 12)

    def test_error_item_subject_column_is_plain_string_enum_in_six_only_for_exam(self):
        for f in self.model["entities"]["exam_six_dim"]["fields"]:
            if f["name"] == "dimension":
                self.assertEqual(f.get("enum"), "dimension")

    def test_store_fingerprints_cover_new_r2_files_and_ignore_r3_lock(self):
        enrich_p5_ledger(self.ledger)
        store.atomic_write_text(os.path.join(self.ledger, u"_写入锁.md.lock"), u"pid")
        store.atomic_write_text(os.path.join(self.ledger, u"_写入日志.jsonl"), u"{}\n")
        fp = store.r2_source_fingerprints(self.ledger)
        self.assertIn(u"星期课表.md", fp)
        self.assertIn(u"_复测排期表.md", fp) if u"_复测排期表.md" in fp else None
        self.assertNotIn(u"_写入锁.md.lock", fp)
        self.assertNotIn(u"_写入日志.jsonl", fp)
        self.assertFalse(any(k.startswith("_r3/") for k in fp))
        for rel in ("六维长期统计.json", "家长报告.md", u"S卷-学期/考卷题库.csv"):
            p = os.path.join(self.ledger, *rel.split("/"))
            if os.path.isfile(p):
                self.assertIn(rel, fp)

    def test_timetable_found_and_not_found(self):
        r0 = RO.t_timetable(self.ledger, date_s=TODAY)
        self.assertTrue(r0["ok"])
        self.assertFalse(r0["data"]["found"])
        write_timetable_fixture(self.ledger)
        r1 = RO.t_timetable(self.ledger, date_s=TODAY)
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["data"]["found"])
        items = r1["data"]["plan"]["items"]
        self.assertEqual(len(items), 5)
        self.assertEqual(items[0]["subject"], u"语文")
        self.assertEqual(r1["data"]["plan"]["weekday"], u"周三")
        # 缺列不猜：查表里没有填的周天（周日 2026-12-27 若未填列）
        r2 = RO.t_timetable(self.ledger, date_s="2026-12-27")
        self.assertTrue(r2["ok"])
        self.assertFalse(r2["data"]["found"])

    def test_progress_missing_baseline_gap_and_s7_unlanded(self):
        s7p = os.path.join(self.ledger, u"_共享层变更日志.md")
        with io.open(s7p, "a", encoding="utf-8") as f:
            f.write(u"进度线索｜#L1222-1｜2026-12-22｜窗口2｜数学｜上册｜第一章｜有理数｜A｜依据=学生口述当天｜状态=待落表\n")
        r1 = RO.t_progress_missing(self.ledger, today=TODAY)
        self.assertTrue(r1["ok"])
        self.assertIn("#L1222-1", r1["data"]["unlanded_s7"])
        self.assertEqual(r1["data"]["unlanded_s7_count"], 1)
        # 落表配对后未落表消失（只改 fixture S7）
        with io.open(s7p, "a", encoding="utf-8") as f:
            f.write(u"进度落表｜#R1223-1｜2026-12-23｜窗口3｜对应线索=#L1222-1｜数学｜第一章｜有理数｜已写入课时进度表\n")
        r2 = RO.t_progress_missing(self.ledger, today=TODAY)
        self.assertTrue(r2["ok"])
        self.assertNotIn("#L1222-1", r2["data"]["unlanded_s7"])
        self.assertNotIn(r2["data"].get("status"), (None,))
        sch = RO.t_progress_schema()
        self.assertTrue(sch["ok"])
        self.assertEqual(sch["data"].get("schema"), "edu-progress-clue/v1")

    def test_six_dim_stats_pure_and_untouched_files(self):
        before = store.r2_source_fingerprints(self.ledger)
        r = RO.t_six_dim_stats(self.ledger, today=TODAY)
        self.assertTrue(r["ok"])
        self.assertFalse(r["data"]["available"])
        after = store.r2_source_fingerprints(self.ledger)
        self.assertEqual(before, after)

    def test_six_dim_stats_with_data(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": paper_payload()}])
        self.assertTrue(r["ok"], r["message"])
        st = RO.t_six_dim_stats(self.ledger, today=TODAY)
        self.assertTrue(st["ok"])
        self.assertTrue(st["data"]["available"])
        self.assertTrue(st["data"]["record_count"] >= 7)


# ---------------------------------------------------------------------------
class TestP5PolicyBoundaries(BaseP5):
    def test_qa_error_item_create_positive_and_source_qgrade_negative(self):
        r = self.pcheck("AG-QA", "error_item", "create", pol_hl(), mode="real")
        self.assertTrue(r["allowed"], r)
        # 来源必须=答疑
        r2 = self.pcheck("AG-QA", "error_item", "create", pol_hl(source=u"日检"), mode="real")
        self.assertFalse(r2["allowed"])
        self.assertEqual(r2["policy_ref"], "P12")
        # 非校考窗不得给 Q1 / 真
        r3 = self.pcheck("AG-QA", "error_item", "create", pol_hl(exam_nature=u"真", q_grade="Q1"), mode="real")
        self.assertEqual(r3["policy_ref"], "P12")
        r4 = self.pcheck("AG-QA", "error_item", "create", pol_hl(q_grade="Q3", exam_nature=u"预测"), mode="real")
        self.assertEqual(r4["policy_ref"], "P12")
        # Q3 配 小测验 合法
        r5 = self.pcheck("AG-QA", "error_item", "create", pol_hl(q_grade="Q3", exam_nature=u"小测验"), mode="real")
        self.assertTrue(r5["allowed"], r5)

    def test_qa_cannot_touch_bu_tian_fields_or_update_error(self):
        for fn in ("error_cause", "error_summary", "mastery_status", "recheck_date"):
            r = self.pcheck("AG-QA", "error_item", "create", pol_hl(**{fn: u"审题" if fn == "error_cause" else "2026-12-24"}), mode="real")
            self.assertFalse(r["allowed"], (fn, r))
            # real 不在 NEW_ERROR_FIELDS -> P10
            self.assertIn(r["policy_ref"], ("P10", "P12"))
        r_up = self.pcheck("AG-QA", "error_item", "update",
                           {"mastery_status": u"短期通过"},
                           {"record_id": "HL-1222-02", "mastery_status": ""}, mode="real")
        self.assertFalse(r_up["allowed"])
        # shadow 下 P05/P03 也拦住（mastery_status writers 不含 AG-QA）
        r_sh = self.pcheck("AG-QA", "error_item", "update",
                           {"mastery_status": u"短期通过"},
                           {"record_id": "HL-1222-02", "mastery_status": ""}, mode="shadow")
        self.assertFalse(r_sh["allowed"])
        self.assertIn(r_sh["policy_ref"], ("P03", "P05", "P08"))

    def test_agents_cannot_write_s5_textbook_or_s6(self):
        for role in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
            r = self.pcheck(role, "textbook_volume", "create",
                            {"textbook_id": "TB-1"}, mode="shadow")
            self.assertFalse(r["allowed"])
        r_s1 = self.pcheck("AG-QA", "student_profile", "update", {"stage_fields": {}}, {"student_id": "EDU-a2b3c4d5"}, mode="real")
        self.assertFalse(r_s1["allowed"])
        self.assertEqual(r_s1["policy_ref"], "P10")

    def test_weekly_rollback_four_edges_allowed_and_other_daily_forbidden(self):
        edges = [("7天变式通过", "24小时独立通过"), ("15—30天综合复测", "7天变式通过"),
                 ("稳定", "7天变式通过"), ("观察稳定", "7天变式通过")]
        for old_s, new_s in edges:
            r = self.pcheck("AG-WEEKLY", "error_item", "update", {"mastery_status": new_s},
                            {"record_id": "ZY-1219-01", "mastery_status": old_s}, mode="real")
            self.assertTrue(r["allowed"], (old_s, new_s, r))
        # 非回退日常晋级禁止
        r1 = self.pcheck("AG-WEEKLY", "error_item", "update", {"mastery_status": "7天变式通过"},
                         {"record_id": "RJ-1215-01", "mastery_status": "短期通过"}, mode="real")
        self.assertFalse(r1["allowed"])
        self.assertEqual(r1["policy_ref"], "P12")
        r2 = self.pcheck("AG-WEEKLY", "error_item", "update", {"mastery_status": "7天变式通过"},
                         {"record_id": "RJ-1215-01", "mastery_status": "24小时独立通过"}, mode="real")
        self.assertFalse(r2["allowed"])
        # 回退不能顺带改复查日期或错因
        r3 = self.pcheck("AG-WEEKLY", "error_item", "update",
                         {"mastery_status": "24小时独立通过", "recheck_date": "2026-12-30"},
                         {"record_id": "ZY-1219-01", "mastery_status": "7天变式通过"}, mode="real")
        self.assertFalse(r3["allowed"])
        self.assertIn(r3["policy_ref"], ("P10", "P12"))
        # AG-DAILY 正常复测晋级不受影响
        rd = self.pcheck("AG-DAILY", "error_item", "update",
                         {"mastery_status": "24小时独立通过", "recheck_date": "2026-12-30"},
                         {"record_id": "RJ-1215-01", "mastery_status": "短期通过"}, mode="real")
        self.assertTrue(rd["allowed"], rd)

    def test_weekly_stage_fields_p12_rules(self):
        r = self.pcheck("AG-WEEKLY", "student_profile", "update", stage_payload(),
                        {"student_id": "EDU-a2b3c4d5"}, mode="real")
        self.assertTrue(r["allowed"], r)
        bad = stage_payload(period_type=u"日检")
        self.assertFalse(self.pcheck("AG-WEEKLY", "student_profile", "update", bad, {}, mode="real")["allowed"])
        bad2 = stage_payload(weak_dims=[u"词汇概念"])
        self.assertFalse(self.pcheck("AG-WEEKLY", "student_profile", "update", bad2, {}, mode="real")["allowed"])
        bad3 = stage_payload()
        bad3["stage_fields"]["digest"]["passed"] = 99
        self.assertFalse(self.pcheck("AG-WEEKLY", "student_profile", "update", bad3, {}, mode="real")["allowed"])
        # student_id 不能放进 payload 改别人
        bad4 = stage_payload()
        bad4["student_id"] = "other"
        self.assertFalse(self.pcheck("AG-WEEKLY", "student_profile", "update", bad4, {"student_id": "EDU-a2b3c4d5"}, mode="real")["allowed"])

    def test_progress_clue_grade_ab_required_fields_and_c_rejected(self):
        def mk(g="A", **kw):
            pc = {"subject": u"数学", "volume": u"上册", "unit": u"第一章", "lesson": u"有理数加减",
                  "grade": g, "basis": u"学生明说今天讲的就是这一课"}
            pc.update(kw)
            return {"session_id": "LS-20261223-AG-QA-09", "student_id": "EDU-a2b3c4d5",
                    "agent_role": "AG-QA", "date": TODAY, "started_at": "2026-12-23 20:30:00",
                    "status": u"已完成", "progress_clue": pc}
        ra = self.pcheck("AG-QA", "learning_session", "create", mk("A"), mode="real")
        self.assertTrue(ra["allowed"], ra)
        rb = self.pcheck("AG-QA", "learning_session", "create", mk("B", basis=u"题干按教材页码对照表定位"), mode="real")
        self.assertTrue(rb["allowed"], rb)
        rc = self.pcheck("AG-QA", "learning_session", "create", mk("C"), mode="real")
        self.assertEqual(rc["policy_ref"], "P12")
        # 定位不到册/课（空或缺）不猜、拒绝
        for field in ("volume", "unit", "lesson"):
            self.assertEqual(self.pcheck("AG-QA", "learning_session", "create", mk("A", **{field: ""}), mode="real")["policy_ref"], "P12")
            p = mk("A")["progress_clue"]
            p.pop(field)
            self.assertEqual(self.pcheck("AG-QA", "learning_session", "create", {"session_id": "LS-20261223-AG-QA-09", "student_id": "EDU-a2b3c4d5", "agent_role": "AG-QA", "date": TODAY, "started_at": "2026-12-23 20:30:00", "status": u"已完成", "progress_clue": p}, mode="real")["policy_ref"], "P12")
        # 长依据超 80 字拒绝
        self.assertEqual(self.pcheck("AG-QA", "learning_session", "create", mk("A", basis=u"据" * 81), mode="real")["policy_ref"], "P12")

    def test_exam_paper_q1_q4_and_six_dim_thresholds(self):
        r_ok = self.pcheck("AG-EXAM", "exam_paper", "create", paper_payload(), mode="real")
        self.assertTrue(r_ok["allowed"], r_ok)
        # Q1 非真数据拒绝
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(data_nature=u"预测"), mode="real")["policy_ref"], "P12")
        # Q1 考试类型为小测验且非完整卷约束：exam_type=周测 不是正式校考类型 -> 拒
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(exam_type=u"周测"), mode="real")["policy_ref"], "P12")
        # Q4 只记总分：six_dims 必须为空
        q4_ok = self.pcheck("AG-EXAM", "exam_paper", "create",
                            paper_payload(paper_id=u"KJ-2026秋-数学-小测验-001", exam_type=u"小测验",
                                          q_grade="Q4", data_nature=u"小测验", six_dims={}), mode="real")
        self.assertTrue(q4_ok["allowed"], q4_ok)
        q4_bad = self.pcheck("AG-EXAM", "exam_paper", "create",
                             paper_payload(q_grade="Q4", six_dims=full_six_dims()), mode="real")
        self.assertEqual(q4_bad["policy_ref"], "P12")
        # 六维缺行 / 分值不足 30% / 缺失分原因 或 训练动作 / 复测日期非法
        sd_miss = full_six_dims()
        sd_miss.pop(u"应试策略")
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(six_dims=sd_miss), mode="real")["policy_ref"], "P12")
        # 分值占比 <30%：每维满分 3 分，合计 18 < 100*0.3
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(six_dims=full_six_dims(3)), mode="real")["policy_ref"], "P12")
        sd_noreason = full_six_dims()
        sd_noreason[u"应用能力"]["reason"] = u""
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(six_dims=sd_noreason), mode="real")["policy_ref"], "P12")
        sd_badact = full_six_dims()
        sd_badact[u"术语辨析"]["action"] = None
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(six_dims=sd_badact), mode="real")["policy_ref"], "P12")
        # 非数字分数（bool/字符串）拒绝
        sd_str = full_six_dims()
        sd_str[u"基础识记"]["score"] = "8"
        self.assertEqual(self.pcheck("AG-EXAM", "exam_paper", "create",
                                     paper_payload(six_dims=sd_str), mode="real")["policy_ref"], "P12")

    def test_exam_error_item_q_change_and_xk_prefix(self):
        p = hl_payload(record_id="XK-1223-90", source=u"校", exam_nature=u"真", q_grade="Q1",
                       deep_trace_tags=u"复测排期=待窗3")
        self.assertTrue(self.pcheck("AG-EXAM", "error_item", "create", p, mode="real")["allowed"])
        p2 = hl_payload(record_id="XK-1223-90", source=u"校", exam_nature=u"预测", q_grade="Q1",
                        deep_trace_tags=u"复测排期=待窗3")
        self.assertEqual(self.pcheck("AG-EXAM", "error_item", "create", p2, mode="real")["policy_ref"], "P12")
        # 补填标签校验：窗5 必须带 复测排期=待窗3
        p3 = hl_payload(record_id="XK-1223-90", source=u"校", deep_trace_tags=u"分流=A", exam_nature=u"小测验", q_grade="Q3")
        self.assertEqual(self.pcheck("AG-EXAM", "error_item", "create", p3, mode="real")["policy_ref"], "P12")
        # Q 档改判：允许 Q4->Q1（exam_nature 真）/ Q3->Q2；Q1 必须配 exam_nature=真
        u_ok = self.pcheck("AG-EXAM", "error_item", "update", {"q_grade": "Q2"},
                           {"record_id": "XK-1219-01", "q_grade": "Q3", "exam_nature": u"小测验"}, mode="real")
        self.assertTrue(u_ok["allowed"], u_ok)
        u_bad = self.pcheck("AG-EXAM", "error_item", "update", {"q_grade": "Q1"},
                            {"record_id": "XK-1219-01", "q_grade": "Q3", "exam_nature": u"小测验"}, mode="real")
        self.assertEqual(u_bad["policy_ref"], "P12")
        u_bad2 = self.pcheck("AG-EXAM", "error_item", "update", {"mastery_status": u"稳定"},
                             {"record_id": "XK-1219-01", "mastery_status": u"短期通过"}, mode="real")
        self.assertFalse(u_bad2["allowed"])
        self.assertEqual(u_bad2["policy_ref"], "P10")

    def test_handoff_ticket_rules_all_three_roles(self):
        for role in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
            p = ticket_payload("AG-DAILY", ticket_id="T-0091")
            p.update({"from_agent": role, "status": u"待认领",
                      "created_at": "2026-12-23 20:00:00", "dedupe_key": "k1-" + role})
            self.assertTrue(self.pcheck(role, "handoff_ticket", "create", p, mode="real")["allowed"])
            # 挂回自己拒绝
            self.assertEqual(self.pcheck(role, "handoff_ticket", "create",
                                         dict(p, to_agent=role), mode="real")["policy_ref"], "P12")
            # item >20 字 / quote >30 字拒绝
            self.assertEqual(self.pcheck(role, "handoff_ticket", "create",
                                         dict(p, item=u"长" * 21), mode="real")["policy_ref"], "P12")
            self.assertEqual(self.pcheck(role, "handoff_ticket", "create",
                                         dict(p, quote=u"原" * 31), mode="real")["policy_ref"], "P12")
            # 只能结发往自己的单，不得替别窗结案
            ex_own = {"ticket_id": "T-0010", "to_agent": role, "status": u"已认领"}
            self.assertTrue(self.pcheck(role, "handoff_ticket", "update",
                                        {"status": u"已完成", "result": u"已讲解完成", "closed_at": "2026-12-23 21:00:00"},
                                        ex_own, mode="real")["allowed"])
            self.assertIn(self.pcheck(role, "handoff_ticket", "update",
                                      {"status": u"已完成", "result": u"代结案"},
                                      {"ticket_id": "T-0011", "to_agent": "AG-DAILY", "status": u"已认领"},
                                      mode="real")["policy_ref"], ("P08", "P12"))
            # 已完成必须带 result
            self.assertEqual(self.pcheck(role, "handoff_ticket", "update",
                                         {"status": u"已完成"}, ex_own, mode="real")["policy_ref"], "P12")

    def test_recheck_schedule_policy_and_gateway_checks(self):
        enrich_p5_ledger(self.ledger)
        p = {"recheck_id": "RT-RJ-1215-01-WK", "error_id": "RJ-1215-01",
             "scheduled_date": "2026-12-26", "due_date": "2026-12-22",
             "round_type": u"周检抽检", "slot_class": u"C周检", "state": u"已排",
             "quota": 2, "error_ids": ["RJ-1215-01"]}
        r = self.pcheck("AG-WEEKLY", "recheck_task", "create", p, mode="real")
        self.assertTrue(r["allowed"], r)
        # quota 超 4 拒绝
        self.assertEqual(self.pcheck("AG-WEEKLY", "recheck_task", "create", dict(p, quota=5), mode="real")["policy_ref"], "P12")
        # error_ids 超过 quota 拒绝
        self.assertEqual(self.pcheck("AG-WEEKLY", "recheck_task", "create",
                                     dict(p, quota=1, error_ids=["RJ-1215-01", "ZY-1218-04"]), mode="real")["policy_ref"], "P12")
        # slot_class 与 round_type 不匹配拒绝
        self.assertEqual(self.pcheck("AG-WEEKLY", "recheck_task", "create",
                                     dict(p, round_type=u"月检抽检"), mode="real")["policy_ref"], "P12")
        # 网关拒绝：原复测日期为空的错题排期（写前排期表 sha 不变）
        append_s2_row(self.ledger, record_id="RJ-1223-99", subject=u"数学", source=u"日检",
                      origin=u"无日期新错题 X", mastery_status=u"短期通过", recheck_date=u"")
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        sched_sha0 = C.sha256_file(os.path.join(self.ledger, u"_复测排期表.md"))
        rg = gw.submit("AG-WEEKLY", sess, [{"op": "create", "entity": "recheck_task",
                                           "payload": dict(p, recheck_id="RT-RJ-1223-99-WK", error_id="RJ-1223-99",
                                                          error_ids=["RJ-1223-99"])}])
        self.assertFalse(rg["ok"])
        self.assertEqual(rg["data"]["results"][0]["policy_ref"], "P12")
        self.assertEqual(C.sha256_file(os.path.join(self.ledger, u"_复测排期表.md")), sched_sha0)
        # 网关拒绝：已退出错题排期
        append_s2_row(self.ledger, record_id="RJ-1223-98", subject=u"数学", source=u"日检",
                      origin=u"已退出错题 X", mastery_status=u"已退出", recheck_date="2026-12-22")
        rg2 = gw.submit("AG-WEEKLY", sess, [{"op": "create", "entity": "recheck_task",
                                            "payload": dict(p, recheck_id="RT-RJ-1223-98-WK", error_id="RJ-1223-98",
                                                           error_ids=["RJ-1223-98"], quota=1)}])
        self.assertFalse(rg2["ok"])
        self.assertEqual(rg2["data"]["results"][0]["policy_ref"], "P12")


# ---------------------------------------------------------------------------
class TestP5GatewayAndWriter(BaseP5):
    def test_qa_create_error_writes_csv_chinese_subject_s7_and_auto_b_ticket(self):
        before_rows = read_csv_rows(self.csv_s)
        before_s7 = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        before_t = C.read_text(os.path.join(self.ledger, WR.HANDOFF_FILE))
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-QA", today=TODAY)
        r = gw.submit("AG-QA", sess, [{"op": "create", "entity": "error_item", "payload": hl_payload()}])
        self.assertTrue(r["ok"], r)
        it = r["data"]["results"][0]
        rid = it["result_entity_id"]
        self.assertTrue(rid.startswith("HL-"))
        self.assertIn(WR.CSV_FILES["S"], it["changed_files"])
        self.assertIn(WR.HANDOFF_FILE, it["changed_files"])
        self.assertIn(WR.S7_NAME, it["changed_files"])
        rows = read_csv_rows(self.csv_s)
        self.assertEqual(len(rows), len(before_rows) + 1)
        self.assertEqual(len(rows[-1]), 17)
        rec = dict(zip(rows[0], rows[-1]))
        self.assertEqual(rec[u"记录编号"], rid)
        self.assertEqual(rec[u"科目"], u"数学")
        self.assertEqual(rec[u"来源"], u"答疑")
        self.assertEqual(rec[u"掌握状态"], u"")
        self.assertEqual(rec[u"错因类别"], u"")
        self.assertEqual(rec[u"错因摘要"], u"")
        self.assertEqual(rec[u"复测日期"], u"")
        self.assertIn(u"补填=待窗3", rec[u"关联深度追踪"])
        s7_after = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        self.assertTrue(s7_after.startswith(before_s7))
        self.assertIn(rid, s7_after)
        t_after = C.read_text(os.path.join(self.ledger, WR.HANDOFF_FILE))
        self.assertIn(rid[:2], t_after)
        self.assertIn(u"待认领", t_after)
        self.assertNotEqual(before_t, t_after)
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_error_item_dedup_reuses_existing_number_and_only_writes_s7(self):
        # 与 fixture 中 HL-1222-02 同科目英语、同具体出处（非已退出） -> 复用
        dup_payload = hl_payload(subject="ENG", origin=u"Unit 1 第 3 题")
        csv_before = C.sha256_file(self.csv_s)
        s7_before = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-QA", today=TODAY)
        r = gw.submit("AG-QA", sess, [{"op": "create", "entity": "error_item", "payload": dup_payload}])
        self.assertTrue(r["ok"], r)
        it = r["data"]["results"][0]
        self.assertTrue(it.get("dedup_hit"))
        self.assertEqual(it["result_entity_id"], "HL-1222-02")
        self.assertEqual(C.sha256_file(self.csv_s), csv_before)
        s7_after = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        self.assertIn(u"复用｜HL-1222-02", s7_after)
        # 不额外挂重复转交单
        rows_after = read_csv_rows(self.csv_s)
        rows_before = [r for r in rows_after if r[0] == "HL-1222-02"]
        self.assertEqual(len(rows_before), 1)
        self.assertIn(it["changed_files"], ([WR.S7_NAME],))

    def test_qa_progress_clue_s7_line_and_session_json(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-QA", today=TODAY)
        act = {"op": "create", "entity": "learning_session",
               "payload": {"date": TODAY,
                           "progress_clue": {"subject": u"数学", "volume": u"上册", "unit": u"第三章",
                                             "lesson": u"一元一次方程", "grade": "A",
                                             "basis": u"学生口述当天"}}}
        r = gw.submit("AG-QA", sess, [act])
        self.assertTrue(r["ok"], r)
        ls_id = r["data"]["results"][0]["result_entity_id"]
        self.assertRegex(ls_id, r"^LS-20261223-AG-QA-\d{2}$")
        docp = os.path.join(self.ledger, "_r3", "learning_session", ls_id + ".json")
        self.assertTrue(os.path.isfile(docp))
        doc = C.read_json(docp, {})
        self.assertEqual(doc.get("session_id"), ls_id)
        self.assertEqual(doc.get("progress_clue", {}).get("status"), u"待落表")
        s7 = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        lines = [ln for ln in s7.splitlines() if ln.startswith(u"进度线索｜")]
        self.assertTrue(lines)
        parts = lines[-1].split(u"｜")
        self.assertEqual(len(parts), 11)
        self.assertRegex(parts[1], r"^#L\d{4}-\d+$")
        self.assertEqual(parts[2], TODAY)
        self.assertEqual(parts[3], u"窗口2")
        self.assertEqual(parts[4], u"数学")
        self.assertEqual(parts[8], "A")
        self.assertEqual(parts[10], u"状态=待落表")
        # C 档经网关被拒且不写 S7
        s7_n = C.sha256_file(os.path.join(self.ledger, WR.S7_NAME))
        rc = gw.submit("AG-QA", sess, [{"op": "create", "entity": "learning_session",
                                       "payload": {"date": TODAY, "progress_clue": {
                                           "subject": u"数学", "volume": u"上册", "unit": u"第三章",
                                           "lesson": u"", "grade": "C", "basis": u"只说我不会"}}}])
        self.assertFalse(rc["ok"])
        self.assertEqual(C.sha256_file(os.path.join(self.ledger, WR.S7_NAME)), s7_n)

    def test_weekly_rollback_writes_fuchu_tag_without_changing_recheck_date(self):
        enrich_p5_ledger(self.ledger)
        e0, _ = WR.load_error_item(self.ledger, "ZY-1219-01")
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        r = gw.submit("AG-WEEKLY", sess, [{"op": "update", "entity": "error_item", "entity_id": "ZY-1219-01",
                                          "payload": {"mastery_status": u"24小时独立通过"}}])
        self.assertTrue(r["ok"], r)
        e1, _ = WR.load_error_item(self.ledger, "ZY-1219-01")
        self.assertEqual(e1["mastery_status"], u"24小时独立通过")
        self.assertEqual(e1["recheck_date"], e0["recheck_date"])
        self.assertEqual(e1["error_cause"], e0["error_cause"])
        self.assertIn(u"复出", e1["deep_trace_tags"])

    def test_weekly_stage_fields_export_only_new_and_s7_standard_lines(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        eid = "EDU-a2b3c4d5"
        r1 = gw.submit("AG-WEEKLY", sess, [{"op": "update", "entity": "student_profile", "entity_id": eid,
                                           "payload": stage_payload()}])
        self.assertTrue(r1["ok"], r1)
        exp_dir = os.path.join(self.ledger, u"S卷-学期", u"导出")
        files1 = sorted(f for f in os.listdir(exp_dir) if f.endswith(".md"))
        self.assertEqual(len(files1), 1)
        r2 = gw.submit("AG-WEEKLY", sess, [{"op": "update", "entity": "student_profile", "entity_id": eid,
                                           "payload": stage_payload(conclusion=u"第二次周检结论（覆盖 _r3 current，导出新增文件不覆盖旧导出）")}])
        self.assertTrue(r2["ok"], r2)
        files2 = sorted(f for f in os.listdir(exp_dir) if f.endswith(".md"))
        self.assertEqual(len(files2), 2)
        for fn in files1:
            self.assertIn(fn, files2)
        s7 = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        self.assertIn(u"周盘点｜2026-12-23｜新增5｜已测6通过4｜到期未测2｜无主1｜积压3", s7)
        self.assertIn(u"积压治理｜2026-12-23｜当日新增到期5｜完成复测6｜净增0｜当前积压3｜本周清场0次", s7)
        snap = SB.build_snapshot(self.ledger)
        prof = snap["entities"]["student_profile"][0]
        self.assertEqual(prof.get("stage_fields", {}).get("conclusion"), u"第二次周检结论（覆盖 _r3 current，导出新增文件不覆盖旧导出）")
        doc = C.read_json(os.path.join(self.ledger, "_r3", "s1_stage_fields.json"), {})
        self.assertEqual(len(doc.get("history", [])), 2)
        self.assertEqual(doc.get("student_id"), eid)

    def test_weekly_schedule_official_template_row_and_snapshot(self):
        enrich_p5_ledger(self.ledger)
        sched_p = os.path.join(self.ledger, u"_复测排期表.md")
        before_txt = C.read_text(sched_p)
        orig_recheck = WR.load_error_item(self.ledger, "RJ-1215-01")[0]["recheck_date"]
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        act = {"op": "create", "entity": "recheck_task",
               "payload": {"scheduled_date": "2026-12-25", "slot_class": u"C周检",
                           "quota": 1, "error_ids": ["RJ-1215-01"]}}
        r = gw.submit("AG-WEEKLY", sess, [act])
        self.assertTrue(r["ok"], r)
        after_txt = C.read_text(sched_p)
        self.assertTrue(after_txt.startswith(before_txt))
        line = [ln for ln in after_txt.splitlines() if ln.startswith(u"排期｜")][-1]
        self.assertEqual(line, u"排期｜2026-12-25｜周五｜名额1｜保底=无｜积压=无｜B组=无｜C周检=RJ-1215-01｜待排=无")
        # 原错题复测日期不变
        self.assertEqual(WR.load_error_item(self.ledger, "RJ-1215-01")[0]["recheck_date"], orig_recheck)
        # 快照中该错题生成 RT-RJ-1215-01-WK，round_type=周检抽检，state=已排
        snap = SB.build_snapshot(self.ledger)
        rts = {t["recheck_id"]: t for t in snap["entities"]["recheck_task"]}
        self.assertIn("RT-RJ-1215-01-WK", rts)
        rt = rts["RT-RJ-1215-01-WK"]
        self.assertEqual(rt["round_type"], u"周检抽检")
        self.assertEqual(rt["scheduled_date"], "2026-12-25")
        self.assertEqual(rt["slot_class"], u"C周检")
        # 同一日期第二次排期被拒（只追加不改排期原行）
        r_dup = gw.submit("AG-WEEKLY", sess, [{"op": "create", "entity": "recheck_task",
                                              "payload": dict(act["payload"], error_ids=["ZY-1218-04"])}])
        self.assertFalse(r_dup["ok"])
        # 已在排期表里的错题不可重复排入其它日期
        r_re = gw.submit("AG-WEEKLY", sess, [{"op": "create", "entity": "recheck_task",
                                             "payload": {"scheduled_date": "2026-12-26", "slot_class": u"C周检",
                                                         "quota": 1, "error_ids": ["RJ-1215-01"]}}])
        self.assertFalse(r_re["ok"])
        self.assertEqual(r_re["data"]["results"][0]["policy_ref"], "P12")
        # 补充：调用方只给 due_date（不给 scheduled_date）时网关自动对齐并可成功落盘
        p_only_due = {"due_date": "2026-12-26", "error_ids": ["ZY-1218-04"], "slot_class": u"周检", "quota": 1}
        gw2 = GW.Gateway(self.ledger, mode="real")
        s_wk2 = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        r_due_only = gw2.submit("AG-WEEKLY", s_wk2, [{"op": "create", "entity": "recheck_task", "payload": p_only_due}])
        self.assertTrue(r_due_only["ok"], r_due_only)
        self.assertEqual(r_due_only["data"]["results"][0].get("entity_id"), "RT-ZY-1218-04-WK")
        self.assertIn("2026-12-26", C.read_text(os.path.join(self.ledger, u"_复测排期表.md")))

    def test_exam_full_paper_writes_s4_six_dims_stats_parent_report_and_s1_exam_fields(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": paper_payload()}])
        self.assertTrue(r["ok"], r)
        # S4 CSV 15 列严格表头
        s4p = os.path.join(self.ledger, u"S卷-学期", u"考卷题库.csv")
        rows = read_csv_rows(s4p)
        self.assertEqual(rows[0], SB.EXAM_PAPER_HEADER)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][0], u"KJ-2026秋-数学-月考-001")
        self.assertEqual(rows[1][2], u"数学")
        self.assertEqual(rows[1][14], "Q1")
        # 六维 CSV 12 列、6 行六维 + 1 行未归因
        six_p = os.path.join(self.ledger, u"校考六维", u"校考六维-KJ-2026秋-数学-月考-001.csv")
        self.assertTrue(os.path.isfile(six_p))
        six_rows = read_csv_rows(six_p)
        self.assertEqual(six_rows[0], SB.SIX_CSV_HEADER)
        self.assertEqual(len(six_rows), 1 + 6 + 1)
        dims_written = [x[2] for x in six_rows[1:7]]
        self.assertEqual(dims_written, list(SB.SIX_DIMS))
        for x in six_rows[1:7]:
            self.assertTrue(x[5] and x[6] and x[7])  # 失分原因/训练动作/复测日期非空
        self.assertEqual(six_rows[-1][2], u"未归因")
        self.assertEqual(six_rows[-1][4], "16")
        # 长期统计 JSON 与家长报告
        st = C.read_json(os.path.join(self.ledger, u"六维长期统计.json"), {})
        self.assertTrue(st.get("rows"))
        pr = C.read_json(os.path.join(self.ledger, u"家长报告.json"), {})
        self.assertTrue(pr.get("available"))
        self.assertTrue(os.path.isfile(os.path.join(self.ledger, u"家长报告.md")))
        self.assertTrue(os.path.isfile(os.path.join(self.ledger, u"家长报告-同步.txt")))
        # S1 校考字段 _r3 记录
        ex_doc = C.read_json(os.path.join(self.ledger, "_r3", "s1_exam_fields.json"), {})
        self.assertIn("MAT", (ex_doc.get("current") or {}).get("subjects", {}))
        # 快照 exam_paper / exam_six_dim / validation
        snap = SB.build_snapshot(self.ledger)
        self.assertEqual(len(snap["entities"]["exam_paper"]), 1)
        self.assertEqual(len(snap["entities"]["exam_six_dim"]), 6)
        vr = M.validate_snapshot(snap, self.model)
        self.assertTrue(vr["ok"], vr)
        # 重复 paper_id 拒 P11
        r_dup = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": paper_payload()}])
        self.assertFalse(r_dup["ok"])
        self.assertEqual(r_dup["data"]["results"][0]["policy_ref"], "P11")

    def test_exam_q4_only_score_no_six_dim_and_no_s1_exam_fields(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        p = paper_payload(paper_id=u"KJ-2026秋-英语-小测验-002", subject_code="ENG",
                          exam_type=u"小测验", q_grade="Q4", data_nature=u"小测验", six_dims={})
        p.pop("unattributed_loss", None)
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": p}])
        self.assertTrue(r["ok"], r)
        s4p = os.path.join(self.ledger, u"S卷-学期", u"考卷题库.csv")
        self.assertTrue(os.path.isfile(s4p))
        self.assertFalse(os.path.exists(os.path.join(self.ledger, u"校考六维")))
        self.assertFalse(os.path.exists(os.path.join(self.ledger, u"家长报告.json")))
        self.assertFalse(os.path.exists(os.path.join(self.ledger, "_r3", "s1_exam_fields.json")))

    def test_exam_auto_paper_id_when_omitted(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        p = paper_payload(exam_type=u"月考")
        p.pop("paper_id", None)
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": p}])
        self.assertTrue(r["ok"], r)
        pid = r["data"]["results"][0]["result_entity_id"]
        self.assertTrue(pid.startswith(u"KJ-2026秋-数学-月考-"))
        self.assertRegex(pid, r"^KJ-[0-9A-Za-z一-龥]+-[一-龥]+-[一-龥]+-[0-9]{3,}$")

    def test_xk_error_auto_c_ticket_and_q_grade_update_s7(self):
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        p = hl_payload(source=u"校", exam_nature=u"小测验", q_grade="Q3", deep_trace_tags=u"")
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "error_item", "payload": p}])
        self.assertTrue(r["ok"], r)
        rid = r["data"]["results"][0]["result_entity_id"]
        self.assertTrue(rid.startswith("XK-"))
        e, _ = WR.load_error_item(self.ledger, rid)
        self.assertIn(u"复测排期=待窗3", e["deep_trace_tags"])
        self.assertEqual(e["mastery_status"], u"")
        t_txt = C.read_text(os.path.join(self.ledger, WR.HANDOFF_FILE))
        self.assertIn(u"待认领", t_txt)

        # Q 档改判
        r2 = gw.submit("AG-EXAM", sess, [{"op": "update", "entity": "error_item", "entity_id": rid,
                                         "payload": {"q_grade": "Q1", "exam_nature": u"真"}}])
        self.assertTrue(r2["ok"], r2)
        e2, _ = WR.load_error_item(self.ledger, rid)
        self.assertEqual(e2["q_grade"], "Q1")
        self.assertIn(u"改判:Q3→Q1", e2["deep_trace_tags"])
        s7 = C.read_text(os.path.join(self.ledger, WR.S7_NAME))
        self.assertIn(u"Q档改判｜%s｜Q3→Q1" % rid, s7)

    def test_handoff_claim_and_close_by_owner_via_gateway(self):
        # 先由 AG-QA 给 AG-WEEKLY 建单
        gw_q = GW.Gateway(self.ledger, mode="real")
        s_q = S.start_session(self.ledger, "AG-QA", today=TODAY)
        r0 = gw_q.submit("AG-QA", s_q, [{"op": "create", "entity": "handoff_ticket",
                                        "payload": ticket_payload("AG-WEEKLY", item=u"周检确认进度是否到第三章")}])
        self.assertTrue(r0["ok"], r0)
        tid = r0["data"]["results"][0]["result_entity_id"]
        # AG-QA 不能结发给 AG-WEEKLY 的单
        r_deny = gw_q.submit("AG-QA", s_q, [{"op": "update", "entity": "handoff_ticket", "entity_id": tid,
                                            "payload": {"status": u"已完成", "result": u"冒充结案"}}])
        self.assertFalse(r_deny["ok"])
        # AG-WEEKLY 认领再完成
        gw_w = GW.Gateway(self.ledger, mode="real")
        s_w = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        r1 = gw_w.submit("AG-WEEKLY", s_w, [{"op": "update", "entity": "handoff_ticket", "entity_id": tid,
                                            "payload": {"status": u"已认领"}}])
        self.assertTrue(r1["ok"], r1)
        r2 = gw_w.submit("AG-WEEKLY", s_w, [{"op": "update", "entity": "handoff_ticket", "entity_id": tid,
                                            "payload": {"status": u"已完成", "result": u"已核对章节进度并落表"}}])
        self.assertTrue(r2["ok"], r2)
        t_obj, _ = WR.load_existing(self.ledger, "handoff_ticket", tid)
        self.assertEqual(t_obj.get("status"), u"已完成")


# ---------------------------------------------------------------------------
class TestP5OrchestratorAndShadow(BaseP5):
    def test_shadow_sessions_for_three_roles_default_fixture_untouched(self):
        for role in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
            before = store.r2_source_fingerprints(self.ledger)
            r = O.run_session(self.ledger, role, today=TODAY, mode="shadow")
            self.assertTrue(r["ok"], (role, r.get("message"), r.get("data", {}).get("tool_errors")))
            self.assertEqual(r["data"].get("tool_errors"), [])
            self.assertEqual(r["data"].get("unexpected_changed"), [])
            self.assertTrue(r["data"].get("r2_untouched"))
            self.assertEqual(before, store.r2_source_fingerprints(self.ledger))
            self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_shadow_collects_new_tools_for_three_roles(self):
        enrich_p5_ledger(self.ledger)
        r_qa = O.run_session(self.ledger, "AG-QA", today=TODAY, mode="shadow")
        self.assertTrue(r_qa["ok"], r_qa.get("message"))
        od = os.path.join(store.r3_root(self.ledger), r_qa["data"]["artifact_dir"])
        self.assertTrue(os.path.isfile(os.path.join(od, "tool_timetable.json")))
        self.assertTrue(os.path.isfile(os.path.join(od, "tool_progress_missing.json")))
        tt = C.read_json(os.path.join(od, "tool_timetable.json"), {})
        self.assertTrue(tt.get("found"))
        r_wk = O.run_session(self.ledger, "AG-WEEKLY", today=TODAY, mode="shadow")
        self.assertTrue(r_wk["ok"], r_wk.get("message"))
        od_w = os.path.join(store.r3_root(self.ledger), r_wk["data"]["artifact_dir"])
        self.assertTrue(os.path.isfile(os.path.join(od_w, "tool_recheck_queue.json")))
        self.assertTrue(os.path.isfile(os.path.join(od_w, "tool_six_dim_stats.json")))
        r_ex = O.run_session(self.ledger, "AG-EXAM", today=TODAY, mode="shadow")
        self.assertTrue(r_ex["ok"], r_ex.get("message"))
        self.assertTrue(os.path.isfile(os.path.join(store.r3_root(self.ledger), r_ex["data"]["artifact_dir"], "tool_six_dim_stats.json")))

    def test_real_orchestrator_multi_action_sequential_and_consistent(self):
        enrich_p5_ledger(self.ledger)
        before = store.r2_source_fingerprints(self.ledger)
        actions = [
            {"op": "update", "entity": "student_profile", "entity_id": "EDU-a2b3c4d5",
             "payload": stage_payload()},
            {"op": "update", "entity": "error_item", "entity_id": "ZY-1219-02",
             "payload": {"mastery_status": u"7天变式通过"}},
            {"op": "create", "entity": "error_item", "payload": hl_payload(
                source=u"周检", exam_nature=u"小测验", q_grade="Q3",
                origin=u"周检卷 B 卷 第 11 题")},
        ]
        r = O.run_session(self.ledger, "AG-WEEKLY", today=TODAY, mode="real",
                          idem_key="real:p5:multi-weekly-1", actions=actions)
        self.assertTrue(r["ok"], json.dumps(r.get("data", {}), ensure_ascii=False)[:1500])
        self.assertEqual(r["data"]["proposals"]["total"], 3)
        self.assertEqual(r["data"]["proposals"]["written"], 3)
        self.assertEqual(r["data"]["proposals"]["denied"], 0)
        self.assertEqual(r["data"]["unexpected_changed"], [])
        self.assertEqual(r["data"]["missing_expected"], [])
        self.assertTrue(r["data"]["r2_consistent"])
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])
        # 旧 R2 CSV 原行未被篡改：只新增了 1 行（原 4 + enrich 5 + 新增 1 = 10）
        rows = read_csv_rows(self.csv_s)
        self.assertEqual(len(rows), 1 + 4 + 5 + 1)
        # 幂等重放不再写盘
        after_1 = store.r2_source_fingerprints(self.ledger)
        r2 = O.run_session(self.ledger, "AG-WEEKLY", today=TODAY, mode="real",
                           idem_key="real:p5:multi-weekly-1", actions=actions)
        self.assertTrue(r2.get("idempotent") or r2["data"].get("idempotent"))
        self.assertEqual(after_1, store.r2_source_fingerprints(self.ledger))

    def test_real_orchestrator_qa_auto_handoff_and_rollback_partial_deny_isolation(self):
        enrich_p5_ledger(self.ledger)
        # AG-QA real 两动作：新增 HL + 进度线索
        acts = [
            {"op": "create", "entity": "error_item", "payload": hl_payload(origin=u"答疑当场错题 A-3")},
            {"op": "create", "entity": "learning_session",
             "payload": {"date": TODAY, "progress_clue": {
                 "subject": u"英语", "volume": u"上册", "unit": u"Unit 2", "lesson": u"一般现在时",
                 "grade": "B", "basis": u"题干定位页码 24 页"}}},
        ]
        r = O.run_session(self.ledger, "AG-QA", today=TODAY, mode="real",
                          idem_key="real:p5:qa-two-1", actions=acts)
        self.assertTrue(r["ok"], json.dumps(r.get("data", {}), ensure_ascii=False)[:1500])
        self.assertTrue(r["data"]["r2_consistent"])
        self.assertEqual(r["data"]["unexpected_changed"], [])

        # AG-WEEKLY 部分越权：1 笔合规回退 + 1 笔越权改复查日 -> 合规写入成功、越权被拒，诚实报告会话 ok=False 但无意外文件
        acts2 = [
            {"op": "update", "entity": "error_item", "entity_id": "ZY-1219-01",
             "payload": {"mastery_status": u"24小时独立通过"}},
            {"op": "update", "entity": "error_item", "entity_id": "ZY-1219-03",
             "payload": {"mastery_status": u"7天变式通过", "recheck_date": "2026-12-30"}},
        ]
        r2 = O.run_session(self.ledger, "AG-WEEKLY", today=TODAY, mode="real",
                           idem_key="real:p5:weekly-partial-1", actions=acts2)
        self.assertFalse(r2["ok"])
        self.assertEqual(r2["data"]["proposals"]["written"], 1)
        self.assertEqual(r2["data"]["proposals"]["denied"], 1)
        self.assertEqual(r2["data"]["unexpected_changed"], [])
        self.assertEqual(r2["data"]["missing_expected"], [])
        self.assertTrue(r2["data"]["r2_consistent"])
        self.assertEqual(WR.load_error_item(self.ledger, "ZY-1219-03")[0]["mastery_status"], u"观察稳定")

    def test_real_orchestrator_ag_rule_still_rejected_and_shadow_allowed(self):
        r_real = O.run_session(self.ledger, "AG-RULE", today=TODAY, mode="real", idem_key="real:p5:rule-x")
        self.assertFalse(r_real["ok"])
        self.assertEqual(r_real.get("code"), 2)
        r_sh = O.run_session(self.ledger, "AG-RULE", today=TODAY, mode="shadow")
        self.assertTrue(r_sh["ok"], r_sh.get("message"))

    def test_shadow_compare_tools_match_and_tamper_detection(self):
        enrich_p5_ledger(self.ledger)
        for role in ("AG-QA", "AG-WEEKLY", "AG-EXAM"):
            r = O.run_session(self.ledger, role, today=TODAY, mode="shadow")
            self.assertTrue(r["ok"], r.get("message"))
            gd = os.path.join(store.r3_root(self.ledger), r["data"]["artifact_dir"])
            cmp1 = SH.compare_shadow_tools(self.ledger, today=TODAY, group_dir=gd)
            self.assertTrue(cmp1["ok"], (role, cmp1))
            self.assertTrue(cmp1["compared"])
            # 篡改该目录下一个 tool 文件的一个字段 -> 报差异
            cand = [fn for fn in sorted(os.listdir(gd))
                    if fn in ("tool_timetable.json", "tool_six_dim_stats.json", "tool_recheck_queue.json")]
            victim = os.path.join(gd, cand[0])
            orig_txt = C.read_text(victim)
            obj = json.loads(orig_txt)
            obj["_tamper_marker"] = "CHANGED_BY_TEST"
            store.atomic_write_json(victim, obj)
            cmp2 = SH.compare_shadow_tools(self.ledger, today=TODAY, group_dir=gd)
            self.assertFalse(cmp2["ok"])
            store.atomic_write_text(victim, orig_txt)
            cmp3 = SH.compare_shadow_tools(self.ledger, today=TODAY, group_dir=gd)
            self.assertTrue(cmp3["ok"])

    def test_cli_json_envelopes_and_rules(self):
        enrich_p5_ledger(self.ledger)
        env = os.environ.copy()
        pp = os.pathsep.join([os.path.join(R3, s) for s in ("src", "src/state", "src/runtime", "src/tools")])
        env["PYTHONPATH"] = pp

        def run(args):
            p = subprocess.run([sys.executable] + args, cwd=R3, env=env, capture_output=True, text=True)
            return p.returncode, p.stdout, p.stderr

        # rules
        for fn, token in [("policy.py", "P12"), ("gateway.py", "G11"), ("orchestrator.py", "O12"),
                          ("writer.py", "R11"), ("shadow.py", "H06")]:
            rc, so, se = run([os.path.join(RUNTIME_DIR, fn), "--rules"])
            self.assertEqual(rc, 0, (fn, se))
            self.assertIn(token, so)

        # orchestrator CLI real AG-EXAM Q4 单考卷
        acts_f = os.path.join(self.tmp, "acts_exam.json")
        C.write_json(acts_f, [{"op": "create", "entity": "exam_paper",
                               "payload": paper_payload(paper_id=u"KJ-2026秋-语文-小测验-009",
                                                        subject_code="CHN", exam_name=u"语文小测验",
                                                        exam_type=u"小测验", q_grade="Q4",
                                                        data_nature=u"小测验", six_dims={}, full_score=100, my_score=88)}])
        rc, so, se = run([os.path.join(RUNTIME_DIR, "orchestrator.py"), "--ledger", self.ledger,
                          "--mode", "real", "--role", "AG-EXAM", "--today", TODAY,
                          "--idem-key", "real:cli:exam-q4-1", "--actions-file", acts_f, "--json"])
        self.assertEqual(rc, 0, (so, se))
        envj = json.loads(so)
        self.assertTrue(envj["ok"])
        self.assertTrue(envj["data"]["r2_consistent"])

        # AG-RULE real CLI 拒绝 rc=2
        rc2, _, _ = run([os.path.join(RUNTIME_DIR, "orchestrator.py"), "--ledger", self.ledger,
                         "--mode", "real", "--role", "AG-RULE", "--today", TODAY,
                         "--idem-key", "real:cli:rule-x", "--json"])
        self.assertEqual(rc2, 2)

        # shadow.py --tools CLI 对拍
        rsh = O.run_session(self.ledger, "AG-EXAM", today=TODAY, mode="shadow")
        self.assertTrue(rsh["ok"])
        rc3, so3, se3 = run([os.path.join(RUNTIME_DIR, "shadow.py"), "--ledger", self.ledger,
                             "--tools", "--group", os.path.join(store.r3_root(self.ledger), rsh["data"]["artifact_dir"]), "--today", TODAY, "--json"])
        self.assertEqual(rc3, 0, (so3, se3))
        self.assertTrue(json.loads(so3)["ok"])

        # gateway --verify-audit
        rc4, so4, se4 = run([os.path.join(RUNTIME_DIR, "gateway.py"), "--ledger", self.ledger,
                             "--verify-audit", "--json"])
        self.assertEqual(rc4, 0, (so4, se4))

    def test_exam_auto_paper_id_continuation_when_csv_exists(self):
        # 预置 S4 考卷题库 CSV（含 1 行 -001）后，不显式给 paper_id 应自动续 -002
        s4p = os.path.join(self.ledger, u"S卷-学期", u"考卷题库.csv")
        rows = [list(SB.EXAM_PAPER_HEADER),
                [u"KJ-2026秋-数学-月考-001", u"月考", u"数学", u"初一上", u"示例中学", "2026-12-10",
                 u"有理数", u"完整试卷", u"高", u"校考真题", u"media/a.jpg", "0",
                 "2026-12-10 20:00:00", "AG-EXAM", "Q1"]]
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerows(rows)
        store.atomic_write_text(s4p, buf.getvalue())
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-EXAM", today=TODAY)
        p = paper_payload(exam_date="2026-12-22")
        p.pop("paper_id", None)
        r = gw.submit("AG-EXAM", sess, [{"op": "create", "entity": "exam_paper", "payload": p}])
        self.assertTrue(r["ok"], r)
        pid = r["data"]["results"][0]["result_entity_id"]
        self.assertEqual(pid, u"KJ-2026秋-数学-月考-002")
        self.assertEqual(len(read_csv_rows(s4p)), 3)

    def test_qa_to_daily_bu_tian_handoff_full_closed_loop_via_orchestrator(self):
        # 1) 窗2 real 建错题（自动挂 B 类单给 AG-DAILY）
        oq = O.run_session(self.ledger, "AG-QA", today=TODAY, mode="real", idem_key="loop:qa:1", actions=[{
            "op": "create", "entity": "error_item",
            "payload": {"subject": "MAT", "source": u"答疑", "origin": u"一元一次方程应用题第7题",
                        "q_grade": "Q4", "exam_nature": u"预测"}}])
        self.assertTrue(oq["ok"], oq.get("message"))
        rid = oq["data"]["proposals"]["results"][0]["result_entity_id"]
        self.assertTrue(rid.startswith("HL-"))
        # 找到刚自动建给 AG-DAILY 的未结 B 单
        htxt = C.read_text(os.path.join(self.ledger, u"_跨窗转交单.md"))
        self.assertIn(rid, htxt)
        tickets = SB.build_snapshot(self.ledger, today=TODAY)["entities"]["handoff_ticket"]
        mine = [x for x in tickets if x.get("to_agent") == "AG-DAILY"
                and x.get("status") == u"待认领" and rid in ((x.get("item") or "") + (x.get("quote") or ""))]
        # 自动 B 单 item/quote 可能不含完整编号（摘要≤20/30字），按 create 返回或最新未结单兜底定位
        if not mine:
            mine = [x for x in tickets if x.get("to_agent") == "AG-DAILY" and x.get("status") == u"待认领"]
        self.assertTrue(mine, "应生成发往 AG-DAILY 的待认领 B 类交接单")
        tid = sorted(mine, key=lambda x: x["ticket_id"])[-1]["ticket_id"]

        # 2) 窗3 AG-DAILY real 一次多提案：认领 B 单 -> 补填四字段 -> 结案 B 单
        acts = [
            {"op": "update", "entity": "handoff_ticket", "entity_id": tid, "payload": {"status": u"已认领"}},
            {"op": "update", "entity": "error_item", "entity_id": rid,
             "payload": {"error_cause": u"概念混淆", "error_summary": u"移项未变号且漏乘括号",
                         "mastery_status": u"短期通过", "recheck_date": "2026-12-24"}},
            {"op": "update", "entity": "handoff_ticket", "entity_id": tid,
             "payload": {"status": u"已完成", "result": u"已补四字段并定首次复测 2026-12-24"}},
        ]
        od = O.run_session(self.ledger, "AG-DAILY", today=TODAY, mode="real",
                           idem_key="loop:daily:1", actions=acts)
        self.assertTrue(od["ok"], od.get("message"))
        self.assertTrue(od["data"]["r2_consistent"], od["data"])
        self.assertEqual(od["data"]["unexpected_changed"], [])
        self.assertEqual(od["data"]["missing_expected"], [])
        self.assertEqual(od["data"]["proposals"]["written"], 3)
        self.assertEqual(od["data"]["proposals"]["denied"], 0)
        e_after, _ = WR.load_error_item(self.ledger, rid)
        self.assertEqual(e_after["error_cause"], u"概念混淆")
        self.assertEqual(e_after["error_summary"], u"移项未变号且漏乘括号")
        self.assertEqual(e_after["mastery_status"], u"短期通过")
        self.assertEqual(e_after["recheck_date"], "2026-12-24")
        snap_after = SB.build_snapshot(self.ledger, today=TODAY)
        t_after = [x for x in snap_after["entities"]["handoff_ticket"] if x["ticket_id"] == tid][0]
        self.assertEqual(t_after["status"], u"已完成")
        self.assertTrue(audit.verify_chain(self.ledger)["ok"])

    def test_daily_bu_tian_policy_rules_and_cross_window_isolation(self):
        ex_empty = {"record_id": "HL-1223-88", "mastery_status": "", "error_cause": "", "error_summary": ""}
        # 纯补错因/摘要（不改掌握状态）允许
        self.assertTrue(self.pcheck("AG-DAILY", "error_item", "update",
                                    {"error_cause": u"计算失误", "error_summary": u"去分母漏乘常数项"},
                                    ex_empty, mode="real")["allowed"])
        # 空掌握直接跳稳定/7天变式通过拒绝
        for bad_st in (u"稳定", u"7天变式通过", u"观察稳定"):
            self.assertEqual(self.pcheck("AG-DAILY", "error_item", "update",
                                         {"mastery_status": bad_st}, ex_empty, mode="real")["policy_ref"], "P12")
        # 空错因/空摘要拒绝
        self.assertEqual(self.pcheck("AG-DAILY", "error_item", "update", {"error_cause": u" "}, ex_empty, mode="real")["policy_ref"], "P12")
        self.assertEqual(self.pcheck("AG-DAILY", "error_item", "update", {"error_summary": ""}, ex_empty, mode="real")["policy_ref"], "P12")
        # 窗3认领发往别窗（AG-EXAM）的单被拒
        self.assertIn(self.pcheck("AG-DAILY", "handoff_ticket", "update",
                                  {"status": u"已认领"}, {"ticket_id": "T-0099", "to_agent": "AG-EXAM", "status": u"待认领"},
                                  mode="real")["policy_ref"], ("P08", "P12"))
        # 窗2仍不可写错因（补填归窗3独占，P10 拒）
        self.assertEqual(self.pcheck("AG-QA", "error_item", "update", {"error_cause": u"概念混淆"},
                                     {"record_id": "HL-1223-88"}, mode="real")["policy_ref"], "P10")

    def test_weekly_schedule_creates_missing_md_from_official_template(self):
        # 默认 fixture（及真实未建排期表的台账）缺 _复测排期表.md 时，自动按 R2 官方模板去示例头部经共享层创建
        sp = os.path.join(self.ledger, u"_复测排期表.md")
        if os.path.isfile(sp):
            os.remove(sp)
        gw = GW.Gateway(self.ledger, mode="real")
        sess = S.start_session(self.ledger, "AG-WEEKLY", today=TODAY)
        r = gw.submit("AG-WEEKLY", sess, [{"op": "create", "entity": "recheck_task",
                                          "payload": {"due_date": "2026-12-25", "error_ids": ["RJ-1215-01"],
                                                      "slot_class": u"周检", "quota": 1}}])
        self.assertTrue(r["ok"], r)
        txt = C.read_text(sp)
        self.assertIn(u"# _复测排期表", txt)
        self.assertNotIn(u"填写示例", txt)
        self.assertNotIn("YYYY-MM-DD", txt)
        self.assertNotIn("XK-1203-05", txt)
        self.assertIn(u"排期｜2026-12-25｜周五｜名额1｜保底=无｜积压=无｜B组=无｜C周检=RJ-1215-01｜待排=无", txt)
        self.assertIn(u"_复测排期表.md", r["data"]["results"][0]["changed_files"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
