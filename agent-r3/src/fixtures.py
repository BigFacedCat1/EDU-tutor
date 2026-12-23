# -*- coding: utf-8 -*-
"""R3 自测用示例台账生成器（VERSION R1）
只在临时目录里造脱敏示例数据，用于 --selftest 与单元测试；不接触真实台账。
"""
import os
import io
import csv
import json
import datetime

import r3common as C

VERSION = "R1"


def _w(path, text, encoding="utf-8"):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "w", encoding=encoding, newline="\n") as f:
        f.write(text)


def make_sample_ledger(root, today="2026-12-23"):
    """在 root 下造一份最小但完整的示例台账，返回 root。"""
    os.makedirs(root, exist_ok=True)

    # 1) 实例身份卡
    C.write_json(os.path.join(root, u"_实例身份卡.json"), {
        "schema": "edu-instance-card/v1",
        "instance_id": "EDU-a2b3c4d5",
        "ledger_dir": os.path.abspath(root),
        "skill_version": "R2.9.39-demo",
    })

    # 2) 学生配置
    C.write_json(os.path.join(root, u"学生配置.json"), {
        "schema": "edu-student-config/v1",
        "child_nickname": u"示例生",
        "stage": u"初中",
        "grade": u"初一",
        "term": u"上学期",
        "region": u"示例地区",
        "textbook_version": u"人教版",
        "exam_mode": u"中考",
        "subjects": [u"语文", u"数学", u"英语", u"道法", u"历史", u"地理", u"生物"],
        "weekly_available_hours": 5,
        "homework_pressure": u"中",
        "base_level": u"标准",
        "target_level": u"提高",
        "weak_subjects": [u"数学"],
        "parent_support": u"每天固定 10 分钟复盘",
    })

    # 3) 知识图谱
    kg = [
        [u"数学", u"第一章 有理数", u"有理数概念", u"", u"概念混淆", u"未开始", u"", u"", u""],
        [u"数学", u"第一章 有理数", u"有理数加减", u"有理数概念", u"计算失误", u"未开始", u"", u"", u""],
        [u"英语", u"Unit 1", u"一般现在时", u"", u"词汇概念", u"短期通过", u"RJ-1215-01", u"2026-12-20", u"RJ-1215-01"],
    ]
    with io.open(os.path.join(root, u"知识图谱.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([u"科目", u"章节", u"知识点", u"前置知识点", u"常见错因", u"掌握状态", u"复测记录", u"最近复核日期", u"证据"])
        w.writerows(kg)

    # 4) 学期错题库（17 列）
    head = C.FIELDS_17
    rows_s = [
        ["RJ-1215-01", u"数学", u"应用能力", u"日检", u"KJ-2026秋-数学-月考-001 第12题",
         u"七上｜一元一次方程应用", u"第 92 页", u"七上｜人教｜2024.7第1版｜偏移+7",
         u"审题", u"把相向看成同向，未画线段图", u"短期通过", u"",
         "Q2", u"真", "2026-12-15", "2026-12-22", "2026-12-10"],
        ["HL-1222-02", u"英语", u"词汇概念", u"答疑", u"Unit 1 第 3 题",
         u"七上｜词汇运用", u"第 18 页", u"七上｜人教｜2024.7第1版｜偏移+2",
         u"", u"", u"", u"补填=待窗3",
         "Q4", u"预测", "2026-12-22", "2026-12-23", "2026-12-22"],
        ["XK-1222-03", u"物理", u"概念理解", u"校", u"KJ-2026秋-物理-月考-002 第 5 题",
         u"八上｜声现象", u"第 30 页", u"八上｜人教｜2024.7第1版｜偏移+3",
         u"概念理解", u"概念迁移错误", u"短期通过", u"分流=C｜组=",
         "Q1", u"真", "2026-12-22", "2026-12-30", "2026-12-22"],
        ["ZY-1218-04", u"语文", u"基础识记", u"周检", u"七上课本 第 4 课 第 2 题",
         u"七上｜古代诗歌", u"第 22 页", u"七上｜人教｜2024.7第1版｜偏移+5",
         u"注意力", u"漏看限定词", u"24小时独立通过", u"分流=A｜排期=待排",
         "Q2", u"小测验", "2026-12-18", "2026-12-20", "2026-12-18"],
    ]
    for r in rows_s:
        if len(r) != 17:
            raise AssertionError("fixture row width %d" % len(r))
    p_s = os.path.join(root, u"S卷-学期", u"错题库-S.csv")
    d = os.path.dirname(p_s)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p_s, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows_s)

    # 5) 假期错题库（17 列同结构，来源=预）
    rows_d = [
        ["XK-1218-05", u"数学", u"基础识记", u"预", u"七上课本 第 1 课 第 1 题",
         u"七上｜正负数", u"第 3 页", u"七上｜人教｜2024.7第1版｜偏移+0",
         u"计算", u"符号错", u"短期通过", u"",
         "Q3", u"小测验", "2026-12-18", "2026-12-25", "2026-12-18"],
    ]
    p_d = os.path.join(root, u"D卷-假期", u"错题库-D.csv")
    d = os.path.dirname(p_d)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p_d, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows_d)

    # 6) 教材页码对照表
    tb = u"""# 教材页码对照表（示例）

| 科目 | 册次 | 版本 | 版次 | 印次 | 单元 | 课 | 起始页 | 页码范围 | 四张照齐 | 电子版文件 | 确认日期 | 是否已拍正文页 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 数学 | 上册 | 人教版 | 2016 版 | 第 3 次 | 第三单元 | 一元一次方程 | 第 88 页 | 第 88 页到 102 页 | 齐（4/4） | 教材/数学/上册-人教-2016版第3次印.pdf | 2026-09-05 | 有 |
| 英语 | 上册 | 人教版 | 2016 版 | 第 2 次 | Unit 1 | 一般现在时 | 第 16 页 | 第 16 页到 20 页 | 齐（4/4） |  | 待核 | 无 |
"""
    p_tb = os.path.join(root, u"教材", u"教材页码对照表.md")
    d = os.path.dirname(p_tb)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    _w(p_tb, tb)

    # 7) 跨窗转交单
    ho = u"""# 跨窗转交单

## 未结

| # | 时间 | 从 | 到 | 事项 | 原话摘要 | 状态 | 期限 |
|---|---|---|---|---|---|---|---|
| 1 | 2026-12-22 20:10 | 窗口 2 | 窗口 3 | 进度线索落表·数学第三单元 | “今天讲的就是这一课” | 待认领 | 当晚 |

## 已结
"""
    _w(os.path.join(root, u"_跨窗转交单.md"), ho)

    # 8) 共享层变更日志 + 写入日志（供 --status 指纹检查）
    _w(os.path.join(root, u"_共享层变更日志.md"),
       u"# 共享层变更日志（示例）\n2026-12-22｜窗口2｜登记｜S2｜1｜示例\n")
    return root


def cleanup(root):
    import shutil
    shutil.rmtree(root, ignore_errors=True)