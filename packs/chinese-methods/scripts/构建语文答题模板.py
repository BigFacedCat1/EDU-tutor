# -*- coding: utf-8 -*-
import json, os
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

HERE = os.path.dirname(os.path.abspath(__file__))
PACK_DIR = os.path.dirname(HERE)
BASE = os.path.join(PACK_DIR, "assets")
SRC_DIR = os.path.join(BASE, u"答题模板源数据")
rows = []
for f in ["_data_1.json", "_data_2.json", "_data_3.json", "_data_4.json"]:
    with open(os.path.join(SRC_DIR, f), encoding="utf-8") as fh:
        rows.extend(json.load(fh))
# 原四条「缺口」占位行（缺失模板）已由 102—105 条实体补齐，剔除占位行
rows = [r for r in rows if (r[4] if len(r) > 4 else "") != "缺失模板"]
# 归一化到 12 列
norm = []
for r in rows:
    r = [("" if c is None else str(c)) for c in r]
    if len(r) < 12:
        r += [""] * (12 - len(r))
    norm.append(r[:12])
rows = norm
assert len(rows) == 108, len(rows)

HEAD = ["序号", "原条目（摘要）", "文体·卷区", "题型", "裁定", "判定理由",
        "固定句式（{}为填空位）", "必含采分点", "不给分写法", "分值对应", "常见漏点", "修正／入库动作"]
WIDTH = [8, 24, 20, 13, 11, 34, 46, 34, 28, 16, 22, 34]

wb = Workbook()
ws = wb.active
ws.title = "01_逐条裁定与采分点"

TITLE_FILL = PatternFill("solid", fgColor="1F3864")
HEAD_FILL = PatternFill("solid", fgColor="2E5C8A")
thin = Side(style="thin", color="BFBFBF")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)

ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEAD))
c = ws.cell(row=1, column=1,
            value="初中语文答题模板 · 逐条裁定与采分点补全（v3｜2026-12-18｜山西大同 2029 届口径）")
c.font = Font(bold=True, size=13, color="FFFFFF")
c.fill = TITLE_FILL
c.alignment = Alignment(horizontal="left", vertical="center")
ws.row_dimensions[1].height = 30

for i, h in enumerate(HEAD, 1):
    c = ws.cell(row=2, column=i, value=h)
    c.font = Font(bold=True, color="FFFFFF", size=10)
    c.fill = HEAD_FILL
    c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    c.border = BORDER
    ws.column_dimensions[get_column_letter(i)].width = WIDTH[i - 1]
ws.row_dimensions[2].height = 42

FILLS = {
    "可直接套": PatternFill("solid", fgColor="E2EFDA"),
    "半成品": PatternFill("solid", fgColor="FFF2CC"),
    "非模板": PatternFill("solid", fgColor="DEEAF6"),
    "需删": PatternFill("solid", fgColor="FBE5E1"),
    "缺失": PatternFill("solid", fgColor="F2F2F2"),
    "缺失模板": PatternFill("solid", fgColor="FCE4D6"),
}
for ri, r in enumerate(rows, start=3):
    for ci, v in enumerate(r, start=1):
        c = ws.cell(row=ri, column=ci, value=v)
        c.border = BORDER
        c.alignment = Alignment(vertical="top",
                                wrap_text=ci in (2, 3, 6, 7, 8, 9, 11, 12),
                                horizontal="center" if ci in (1, 4, 5, 10) else "left")
        c.font = Font(size=10)
        if ci in (1, 2):
            c.font = Font(size=10, bold=True)
    fill = FILLS.get(r[4])
    if fill:
        ws.cell(row=ri, column=5).fill = fill
        ws.cell(row=ri, column=5).font = Font(size=10, bold=True)
ws.freeze_panes = "C3"
ws.auto_filter.ref = "A2:L%d" % (len(rows) + 2)

# 02 汇总
s2 = wb.create_sheet("02_汇总与缺口")
s2.column_dimensions["A"].width = 30
for col in "BCDE":
    s2.column_dimensions[col].width = 14
s2.merge_cells("A1:E1")
t = s2.cell(row=1, column=1, value="裁定汇总（数值由 01 表公式统计，改动 01 表会自动更新）")
t.font = Font(bold=True, size=12, color="FFFFFF")
t.fill = TITLE_FILL
t.alignment = Alignment(horizontal="left", vertical="center")

S1 = "'01_逐条裁定与采分点'"
hdr = ["统计项", "条数", "占比", "说明"]
for i, h in enumerate(hdr, 1):
    c = s2.cell(row=2, column=i, value=h)
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = HEAD_FILL
    c.border = BORDER
    c.alignment = Alignment(horizontal="center")

data = [
    ("可直接套（真模板）", '=COUNTIF(%s!E3:E200,"可直接套")', "句式完整、采分点齐；含原31条半成品补全后改判"),
    ("半成品（须补采分点）", '=COUNTIF(%s!E3:E200,"半成品")', "（已闭环）原31条半成品已补全句式，全部改判可直接套"),
    ("非模板（转知识/方法卡）", '=COUNTIF(%s!E3:E200,"非模板")', "判断题或解题方法，套不出固定句式；另存知识卡"),
    ("需删（原文截断）", '=COUNTIF(%s!E3:E200,"需删")', "（已闭环）原第96条截断稿已补全，改判半成品"),
    ("缺失（原文未提供）", '=COUNTIF(%s!E3:E200,"缺失")', "（已闭环）第97—101条原文已补入，均已完成裁定"),
    ("缺口（卷面必考但无模板）", '=COUNTIF(%s!E3:E200,"缺失模板")', "（已闭环）四项缺口已由 102—105 条补齐"),
]
start = 3
for i, (name, formula, note) in enumerate(data):
    r = start + i
    s2.cell(row=r, column=1, value=name).font = Font(size=10, bold=True)
    s2.cell(row=r, column=2, value=formula % S1).alignment = Alignment(horizontal="center")
    s2.cell(row=r, column=4, value=note).font = Font(size=10)
    s2.cell(row=r, column=3, value='=ROUND(B%d/$B$9*100,1)&"%%"' % r).alignment = Alignment(horizontal="center")
    for col in range(1, 5):
        s2.cell(row=r, column=col).border = BORDER
        s2.cell(row=r, column=col).alignment = Alignment(vertical="center", wrap_text=(col == 4))
tot = start + len(data)
s2.cell(row=tot, column=1, value="合计行数").font = Font(size=10, bold=True)
s2.cell(row=tot, column=2, value="=SUM(B%d:B%d)" % (start, tot - 1)).alignment = Alignment(horizontal="center")
s2.cell(row=tot, column=4, value="108 条＝101 条原文＋7 条补充（102—108）")
c3 = s2.cell(row=tot, column=3, value='=ROUND(B%d/$B$9*100,1)&"%%"' % tot)
c3.alignment = Alignment(horizontal="center")
c3.font = Font(size=10)
for col in range(1, 5):
    s2.cell(row=tot, column=col).border = BORDER

r0 = tot + 2
s2.cell(row=r0, column=1, value="按文体分布").font = Font(bold=True, size=11)
subj = ["记叙文·散文·小说", "说明文（山西卷低频）", "议论文（山西卷现实之思）",
        "文言文·古典之美", "古诗词·古典之美", "综合运用·基础", "综合运用·现实之思",
        "综合运用·文学之约", "综合运用", "书法·古典之美"]
for i, h in enumerate(["文体·卷区", "条数", "可直接套", "半成品"], 1):
    c = s2.cell(row=r0 + 1, column=i, value=h)
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = HEAD_FILL
    c.border = BORDER
    c.alignment = Alignment(horizontal="center")
for i, sj in enumerate(subj):
    r = r0 + 2 + i
    s2.cell(row=r, column=1, value=sj).font = Font(size=10)
    s2.cell(row=r, column=2, value='=COUNTIF(%s!$C$3:$C$200,A%d)' % (S1, r))
    s2.cell(row=r, column=3, value='=COUNTIFS(%s!$C$3:$C$200,A%d,%s!$E$3:$E$200,"可直接套")' % (S1, r, S1))
    s2.cell(row=r, column=4, value='=COUNTIFS(%s!$C$3:$C$200,A%d,%s!$E$3:$E$200,"半成品")' % (S1, r, S1))
    for col in range(1, 5):
        s2.cell(row=r, column=col).border = BORDER
        s2.cell(row=r, column=col).alignment = Alignment(horizontal="center" if col > 1 else "left")

r_note = r0 + 2 + len(subj)
s2.cell(row=r_note, column=1, value="注：本表统计 108 条（原文 101 条＋补充 102—108）；原四项缺口已由 102 书法赏读、103 跨文本比较、104 情境化默写、105 综合实践小写作补齐，无遗留缺口行。").font = Font(size=9, italic=True, color="808080")

# 03 字段说明
s3 = wb.create_sheet("03_字段说明与用法")
s3.column_dimensions["A"].width = 24
s3.column_dimensions["B"].width = 88
s3.merge_cells("A1:B1")
t = s3.cell(row=1, column=1, value="字段说明与给 AI 的使用规则")
t.font = Font(bold=True, size=12, color="FFFFFF")
t.fill = TITLE_FILL
t.alignment = Alignment(horizontal="left", vertical="center")
doc = [
    ("裁定口径", "可直接套＝句式完整且能对上采分点，可原样入库；半成品＝有句式但缺必答采分点或结论绝对化，补全后才可入库；非模板＝判断题或解题方法，应转知识卡/方法卡；需删＝原文不完整；缺失＝原文未提供。"),
    ("固定句式", "{} 为填空位，原模板的\"（ ）\"已统一替换；入库时须保持占位符，不得写死具体内容。"),
    ("必含采分点", "阅卷必须看到的关键词或要素；学生作答缺任一项，按项扣分。这是本次补全的核心列。"),
    ("不给分写法", "反例。AI 批改时先指认\"你写的是这一种\"，再给正确句式，比只讲正确答案更有效。"),
    ("分值对应", "按山西语文 120 分卷常见设问给出；2 分题答两点、3 分题答三点、4 分题答三点以上，按点给分。"),
    ("常见漏点", "该题型学生最常丢的那一项，用于训练收口时的自我检查。"),
    ("AI 调用规则", "①先判题型，再按\"题型＋文体\"只取 1 条，不整库投喂；②学生作答后逐项对\"必含采分点\"打勾，缺哪项说哪项；③同一模板连用 3 次仍漏同一采分点，判定为理解缺失，转阅读方法卡，停练模板。"),
    ("入库边界", "108 条中 103 条可直接入库（原 31 条半成品已于 2026-12-18 补全句式、改判可直接套）；“非模板”5 条另存知识卡，不入模板库；第 96—101 条、补充 102—108 条均已入表，原四项缺口清零；后续缺口须从山西 2025、2026 真题继续归纳，标来源=真题归纳、状态=待核。"),
    ("版本", "v3｜2026-12-18（补入 102—108，31 条半成品补全句式）｜对应山西 2027 起新方案（8 科 720 分），语文 120 分四大板块：古典之美 27、文学之约 27、现实之思 26、心灵之旅 40（含书写 3）。"),
]
for i, (k, v) in enumerate(doc, start=2):
    s3.cell(row=i, column=1, value=k).font = Font(size=10, bold=True)
    s3.cell(row=i, column=1).alignment = Alignment(vertical="top")
    c = s3.cell(row=i, column=2, value=v)
    c.font = Font(size=10)
    c.alignment = Alignment(vertical="top", wrap_text=True)
    s3.row_dimensions[i].height = 46

out = os.path.join(BASE, u"语文答题模板-裁定与采分点补全-v3.xlsx")
wb.save(out)
print("SAVED", out, os.path.getsize(out), "rows", len(rows))

# 运行库只读镜像：给 答题模板库.py 用标准库检索，避免运行时依赖 openpyxl
jout = os.path.join(BASE, u"语文答题模板.json")
mirror = {
    "schema": "edu-tutor-answer-templates/v1",
    "subject": u"语文",
    "version": "v3",
    "date": "2026-12-18",
    "caliber": u"初中语文答题模板·逐条裁定与采分点补全（山西大同 2029 届口径）",
    "columns": HEAD,
    "counts": {
        "total": len(rows),
        "可直接套": sum(1 for r in rows if r[4] == u"可直接套"),
        "非模板": sum(1 for r in rows if r[4] == u"非模板"),
    },
    "rows": [dict(zip(HEAD, r)) for r in rows],
}
with open(jout, "w", encoding="utf-8") as fh:
    json.dump(mirror, fh, ensure_ascii=False, indent=2)
print("SAVED", jout, os.path.getsize(jout), "rows", len(rows))