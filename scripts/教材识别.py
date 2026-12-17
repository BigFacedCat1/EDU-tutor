# -*- coding: utf-8 -*-
"""edu-tutor 教材照片识别与自动回填（四张照 → 结构化识别 → 校验 → 回填两表）
VERSION: R2（R2.9.19，2026-12-17）

它解决什么：
  教材建档过去靠家长拍完照，再由窗口逐科逐字段口述/手写版次、印次、目录锚点，
  七科来回十几轮，还容易把「第 1 版」「第 5 次印刷」念错、漏填。
  本脚本把流程收成：
    1) --plan：生成《_教材识别口令.md》+ 计划 JSON，家长只需把每科四张照（封面/版权页/
       目录/当前单元页）发进系统规则窗，窗口读图后按固定 schema 写《_教材识别结果.json》。
    2) --verify：校验识别结果（科目归一、册次枚举、版次/印次格式、年份与页码、目录锚点），
       生成《_教材回填计划.json》与回执；加 --apply 才真正回填《课时进度.md》《教材页码对照表.md》
       （只补空列、不覆盖已有值；锚点按 科目+单元+课 去重追加）。

能力边界（诚实）：
  脚本本身不做图像 OCR（只用标准库、不联网）：读图识别由窗口的多模态 AI 完成，
  脚本负责把识别口径定死、把结果验死、把回填做对。识别结果真假仍靠现场复核。

用法：
  python scripts\\教材识别.py --plan --ledger "<台账路径>"
  python scripts\\教材识别.py --verify "<_教材识别结果.json>" --ledger "<台账>"
  python scripts\\教材识别.py --verify "<结果.json>" --ledger "<台账>" --apply
  python scripts\\教材识别.py --rules / --selftest

退出码：0 通过｜2 校验不合格或回填失败｜4 文件读不到或参数错
"""
import io, os, sys, re, json, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
PLAN_SCHEMA = "edu-textbook-extract-plan/v1"
EXTRACT_SCHEMA = "edu-textbook-extract/v1"
RECEIPT_SCHEMA = "edu-textbook-extract-receipt/v1"
CARD_NAME = u"_实例身份卡.json"
PLAN_MD = u"_教材识别口令.md"
PLAN_JSON = u"_教材识别计划.json"
RESULT_JSON = u"_教材识别结果.json"
FILL_PLAN_JSON = u"_教材回填计划.json"
RECEIPT_MD = u"_教材识别回执.md"
RECEIPT_JSON = u"_教材识别回执.json"
KECHENG = u"课时进度.md"
DUIZHAO = u"教材页码对照表.md"

SUBJ = [(u"语文", [u"语文"]), (u"数学", [u"数学"]), (u"英语", [u"英语"]),
        (u"历史", [u"历史"]), (u"道法", [u"道法", u"道德与法治", u"政治"]),
        (u"地理", [u"地理"]), (u"生物", [u"生物"])]
CE_ENUMS = [u"上册", u"下册", u"全一册"]
PHOTOS = [u"封面", u"版权页", u"目录", u"当前单元页"]
BAN_RE = re.compile(u"第\\s*[0-9一二三四五六七八九十]+\\s*版")
YIN_RE = re.compile(u"第\\s*[0-9一二三四五六七八九十]+\\s*次")
YEAR_RE = re.compile(u"^(19|20)[0-9]{2}$")
PAGE_RE = re.compile(u"^[0-9]+\\s*[-–—]\\s*[0-9]+$|^[0-9]+$")

RULES = [
    ("B01", "科目归一为七科固定名（道德与法治/政治→道法）；不认识的科目判不合格"),
    ("B02", "册次只认 上册/下册/全一册；封面在则版本、册次必填"),
    ("B03", "版次须含「第N版」、印次须含「第N次」；版权页缺失时允许留空并标待核"),
    ("B04", "出版年份须四位数字；页码与页码范围须为数字，目录锚点 单元/课/起始页 不许空"),
    ("B05", "回填只补空列、不覆盖已有值；页码锚点按 科目+单元+课 去重追加"),
    ("B06", "脚本不读图不 OCR：识别由窗口 AI 完成，脚本只定口径、验结果、做回填"),
    ("B07", "退出码：0 通过／2 不合格或回填失败／4 文件读不到或参数错"),
    ("B08", "回执必须带 instance_id（取自身份卡）；没有实例标识的回执总报告不认，拒绝跨实例拼单"),
]


def read_instance_id(ledger):
    """取本台账身份卡的实例 ID（只读；没有卡返回空串）。"""
    p = os.path.join(os.path.abspath(ledger or "."), CARD_NAME)
    txt = rd(p)
    if not txt:
        return u""
    try:
        return json.loads(txt).get("instance_id", u"") or u""
    except Exception:
        return u""


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        elif a.startswith(name + "="):
            return a[len(name) + 1:]
    return default


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LEDGER = arg("--ledger", "") or arg("--led", "")
RESULT_P = arg("--verify", "") or arg("--readback", "")
APPLY = "--apply" in sys.argv


def rd(p):
    if not p or not os.path.exists(p):
        return ""
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def norm_subj(s):
    for canon, alts in SUBJ:
        for a in alts:
            if a in (s or ""):
                return canon
    return ""


# ---------- 1. 计划与口令 ----------
def build_plan():
    return {
        "schema": PLAN_SCHEMA,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "photos": PHOTOS,
        "photo_fields": {
            u"封面": [u"科目", u"册次", u"版本"],
            u"版权页": [u"版次", u"印次", u"出版年份", u"出版社"],
            u"目录": [u"单元", u"课", u"起始页", u"页码范围"],
            u"当前单元页": [u"当前单元", u"当前课", u"起始页", u"页码范围"],
        },
        "result_schema": {
            "schema": EXTRACT_SCHEMA,
            "subjects": [{
                "subject": u"七科之一",
                "photos": PHOTOS,
                "cover": {u"科目": u"", u"册次": u"上册/下册/全一册", u"版本": u"如 人教版"},
                "copyright": {u"版次": u"如 2016年7月第1版", u"印次": u"如 2023年6月第5次印刷",
                              u"出版年份": u"四位数字", u"出版社": u""},
                "toc": [{u"单元": u"", u"课": u"", u"起始页": u"数字", u"页码范围": u"如 2-6"}],
                "current": {u"单元": u"", u"课": u"", u"起始页": u"", u"页码范围": u""},
            }],
        },
        "ce_enums": CE_ENUMS,
        "verify_cmd": u'python scripts\\教材识别.py --verify "<台账>\\%s" --ledger "<台账>"' % RESULT_JSON,
    }


def build_plan_text(plan):
    L = [u"# 教材照片识别 · 一次性口令（家长只拍照，识别与回填机器做）", u"",
         u"> 生成：%s ｜ 用法：在「大脸猫 AI 家教系统」窗按下面整段执行。" % plan["generated_at"],
         u"", u"```text",
         u"任务：教材照片识别建档（七科，有几本拍几本，不用凑齐）", u"",
         u"1. 家长每科发四张照（缺哪张在结果里标缺，不猜）：封面／版权页／目录／当前单元页。",
         u"2. 窗口逐张读图，按固定 schema 提取，结果写台账目录 %s：" % RESULT_JSON,
         u"   - 封面：科目、册次（上册/下册/全一册）、版本（如 人教版）；",
         u"   - 版权页：版次（如 2016年7月第1版）、印次（如 2023年6月第5次印刷）、出版年份（四位）、出版社；",
         u"   - 目录：逐条提 单元/课/起始页/页码范围；",
         u"   - 当前单元页：当前单元/当前课/起始页/页码范围。",
         u"3. 看不清的字段留空，不许猜、不许用别科信息补；科目名照书上写。",
         u"4. 跑校验：",
         u'   python scripts\\教材识别.py --verify "<台账>\\%s" --ledger "<台账>"' % RESULT_JSON,
         u"   退出码 2 按回执点名的项重拍或补识别，再验，直到 0。",
         u"5. 校验 0 后加 --apply 回填（只补空列、不覆盖已有值）：",
         u'   python scripts\\教材识别.py --verify "<台账>\\%s" --ledger "<台账>" --apply' % RESULT_JSON,
         u"   自动回填《课时进度.md》七科行与《教材页码对照表.md》版本登记、页码锚点。",
         u"6. 回填后在 _共享层变更日志.md 记一行：教材建档｜日期｜科目数｜识别回填完成。",
         u"```", u""]
    return u"\n".join(L)


# ---------- 2. 校验识别结果 ----------
def validate_subject(rec):
    issues = []
    raw = rec.get("subject", "")
    subj = norm_subj(raw)
    if not subj:
        issues.append(u"科目无法识别：%s" % raw)
        return subj, issues, {}
    photos = [p for p in (rec.get("photos") or PHOTOS) if p in PHOTOS]
    cover = rec.get("cover") or {}
    cr = rec.get("copyright") or {}
    toc = rec.get("toc") or []
    cur = rec.get("current") or {}

    ce = (cover.get("册次") or "").strip()
    ver = (cover.get("版本") or "").strip()
    if u"封面" in photos:
        if ce not in CE_ENUMS:
            issues.append(u"%s 册次不合法：%r（只认 上册/下册/全一册）" % (subj, ce))
        if not ver:
            issues.append(u"%s 封面缺版本" % subj)
    ban = (cr.get("版次") or "").strip()
    yin = (cr.get("印次") or "").strip()
    year = (cr.get("出版年份") or "").strip()
    pub = (cr.get("出版社") or "").strip()
    if u"版权页" in photos:
        if ban and not BAN_RE.search(ban):
            issues.append(u"%s 版次格式不对：%r（须含「第N版」）" % (subj, ban))
        if yin and not YIN_RE.search(yin):
            issues.append(u"%s 印次格式不对：%r（须含「第N次」）" % (subj, yin))
        if year and not YEAR_RE.match(year):
            issues.append(u"%s 出版年份不是四位数字：%r" % (subj, year))
        if not (ban or yin or year or pub):
            issues.append(u"%s 版权页无任何有效字段（建议重拍）" % subj)
    anchors = []
    if u"目录" in photos:
        if not toc:
            issues.append(u"%s 有目录照但未提取目录锚点" % subj)
        for i, a in enumerate(toc):
            if not isinstance(a, dict):
                issues.append(u"%s 目录第 %d 条不是对象" % (subj, i + 1)); continue
            unit, lesson, start, rng = (a.get("单元") or "").strip(), (a.get("课") or "").strip(), \
                (a.get("起始页") or "").strip(), (a.get("页码范围") or "").strip()
            if not unit or not lesson or not start:
                issues.append(u"%s 目录第 %d 条缺 单元/课/起始页" % (subj, i + 1))
            elif not start.isdigit():
                issues.append(u"%s 目录第 %d 条起始页不是数字：%r" % (subj, i + 1, start))
            if rng and not PAGE_RE.match(rng):
                issues.append(u"%s 目录第 %d 条页码范围格式不对：%r" % (subj, i + 1, rng))
            anchors.append({u"科目": subj, u"单元": unit, u"课": lesson,
                           u"起始页": start, u"页码范围": rng})
    cur_unit = (cur.get("单元") or "").strip()
    cur_lesson = (cur.get("课") or "").strip()
    cur_start = (cur.get("起始页") or "").strip()
    cur_rng = (cur.get("页码范围") or "").strip()
    if u"当前单元页" in photos and not (cur_unit and cur_lesson):
        issues.append(u"%s 当前单元页缺 当前单元/当前课" % subj)

    norm = {
        "subject": subj, "photos": photos,
        "册次": ce, "版本": ver,
        "版次": ban, "印次": yin, "出版年份": year, "出版社": pub,
        "anchors": anchors,
        "current": {u"单元": cur_unit, u"课": cur_lesson, u"起始页": cur_start, u"页码范围": cur_rng},
    }
    return subj, issues, norm


def verify(data, instance_id=u""):
    issues_all = []
    if not isinstance(data, dict):
        return {"schema": RECEIPT_SCHEMA, "instance_id": instance_id, "status": "fail",
                "issues": [u"结果不是 JSON 对象"], "subjects": {}, "fill_plan": {}}
    if data.get("schema") not in (EXTRACT_SCHEMA, None):
        issues_all.append(u"结果 schema 不符：%r" % data.get("schema"))
    recs = data.get("subjects")
    if not isinstance(recs, list) or not recs:
        issues_all.append(u"结果里没有 subjects 列表")
        return {"schema": RECEIPT_SCHEMA, "instance_id": instance_id, "status": "fail",
                "issues": issues_all, "subjects": {}, "fill_plan": {}}
    subjects, seen = {}, set()
    for rec in recs:
        subj, iss, norm = validate_subject(rec)
        if not subj:
            issues_all.extend(iss)
            continue
        if subj in seen:
            issues_all.append(u"科目重复：%s" % subj)
        seen.add(subj)
        subjects[subj] = norm
        issues_all.extend(iss)
    fill_plan = build_fill_plan(subjects)
    return {
        "schema": RECEIPT_SCHEMA,
        "instance_id": instance_id,
        "verified_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "pass" if not issues_all else "fail",
        "issues": issues_all,
        "subject_count": len(subjects),
        "subjects": subjects,
        "fill_plan": fill_plan,
    }


# ---------- 3. 回填计划 ----------
def build_fill_plan(subjects):
    today = datetime.date.today().strftime("%Y-%m-%d")
    kc_rows, dz_rows, anchor_rows = [], [], []
    for subj, n in subjects.items():
        kc_rows.append({
            "科目": subj, "册次": n["册次"], "版本": n["版本"],
            "当前单元": n["current"]["单元"], "当前课": n["current"]["课"],
            "页码区间": n["current"]["页码范围"],
            "来源": u"教材照片识别", "更新日期": today, "状态": u"待核",
        })
        dz_rows.append({
            "科目": subj, "版本": n["版本"], "册次": n["册次"], "版次": n["版次"],
            "印次": n["印次"], "出版年份": n["出版年份"], "出版社": n["出版社"],
            "建档日期": today, "电子版文件": u"", "备注": u"",
        })
        anchor_rows.extend(n["anchors"])
    return {"课时进度": kc_rows, "版本登记": dz_rows, "页码锚点": anchor_rows}


# ---------- 4. 回填执行（只补空列）----------
def split_row(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def make_row(cells):
    return u"| " + u" | ".join(cells) + u" |"


def update_fixed_table(path, key_col, updates, col_order):
    """对含固定科目行的 markdown 表，按 key 只补空列。返回更新格数。"""
    if not os.path.exists(path):
        return 0, u"缺文件：%s" % path
    lines = rd(path).split("\n")
    changed = 0
    # 两表模板科目名不一致（课时进度用「道法」、对照表用「道德与法治」），统一归一后匹配
    keys = {norm_subj(u[key_col]) or u[key_col]: u for u in updates}
    for i, ln in enumerate(lines):
        if not ln.lstrip().startswith("|"):
            continue
        cells = split_row(ln)
        if not cells:
            continue
        row_key = norm_subj(cells[0]) or cells[0]
        if row_key not in keys:
            continue
        u = keys[row_key]
        for ci, col in enumerate(col_order):
            if col in u and u[col] and ci < len(cells) and not cells[ci]:
                cells[ci] = u[col]
                changed += 1
        lines[i] = make_row(cells)
    wr(path, u"\n".join(lines))
    return changed, u""


def append_anchors(path, anchors):
    """页码锚点按 科目+单元+课 去重后追加到对照表最后一个锚点表。"""
    if not anchors or not os.path.exists(path):
        return 0, (u"缺文件：%s" % path if not os.path.exists(path) else u"")
    lines = rd(path).split("\n")
    existing = set()
    for ln in lines:
        if ln.lstrip().startswith("|"):
            c = split_row(ln)
            if len(c) >= 3:
                existing.add((norm_subj(c[0]) or c[0], c[1], c[2]))
    add = [a for a in anchors
           if (norm_subj(a["科目"]) or a["科目"], a["单元"], a["课"]) not in existing]
    if add:
        lines.append(u"")
        for a in add:
            lines.append(make_row([a["科目"], a["单元"], a["课"], a["起始页"],
                                  a["页码范围"], u"否", u"", u""]))
        wr(path, u"\n".join(lines))
    return len(add), u""


def apply_fill(plan):
    kc_p = os.path.join(LEDGER, KECHENG)
    dz_p = os.path.join(LEDGER, DUIZHAO)
    n1, e1 = update_fixed_table(
        kc_p, u"科目", plan["课时进度"],
        [u"科目", u"册次", u"版本", u"当前单元", u"当前课", u"页码区间", u"来源", u"更新日期", u"状态"])
    if e1:
        return None, e1
    n2, e2 = update_fixed_table(
        dz_p, u"科目", plan["版本登记"],
        [u"科目", u"版本", u"册次", u"版次", u"印次", u"出版年份", u"出版社",
         u"建档日期", u"电子版文件", u"备注"])
    if e2:
        return None, e2
    n3, e3 = append_anchors(dz_p, plan["页码锚点"])
    if e3:
        return None, e3
    return {"课时进度补格": n1, "版本登记补格": n2, "页码锚点新增": n3}, ""


def receipt_md(receipt, applied):
    L = [u"# 教材照片识别回执", u"", u"- 校验时间：%s" % receipt.get("verified_at", ""),
         u"- 实例：%s" % (receipt.get("instance_id") or u"（未取到身份卡实例 ID）"),
         u"- 识别科目：%d 科" % receipt.get("subject_count", 0),
         u"- 结论：%s" % (u"全部通过" if receipt.get("status") == "pass" else u"有不合格项"),
         u""]
    if receipt.get("issues"):
        L += [u"## 待处理", u""]
        for x in receipt["issues"]:
            L.append(u"- " + x)
        L.append(u"")
    if applied:
        L += [u"## 回填结果", u"",
              u"- 课时进度补格：%d" % applied["课时进度补格"],
              u"- 版本登记补格：%d" % applied["版本登记补格"],
              u"- 页码锚点新增：%d" % applied["页码锚点新增"], u""]
    else:
        L += [u"校验通过后加 --apply 执行回填（只补空列、不覆盖已有值）。", u""]
    return u"\n".join(L)


# ---------- 5. 命令入口 ----------
def run_plan():
    if not LEDGER or not os.path.isdir(LEDGER):
        print(u"✗ --plan 需要 --ledger 指向已存在的台账目录")
        return 4
    plan = build_plan()
    wr(os.path.join(LEDGER, PLAN_JSON), json.dumps(plan, ensure_ascii=False, indent=2))
    wr(os.path.join(LEDGER, PLAN_MD), build_plan_text(plan))
    print(u"✓ 识别口令：%s" % os.path.join(LEDGER, PLAN_MD))
    print(u"✓ 识别计划：%s" % os.path.join(LEDGER, PLAN_JSON))
    return 0


def run_verify():
    if not RESULT_P:
        print(u"✗ 需要 --verify 指向 %s" % RESULT_JSON)
        return 4
    txt = rd(RESULT_P)
    if not txt:
        print(u"✗ 读不到识别结果：%s" % RESULT_P)
        return 4
    try:
        data = json.loads(txt)
    except Exception as e:
        print(u"✗ 结果 JSON 损坏：%s" % e)
        return 4
    out_dir = LEDGER if (LEDGER and os.path.isdir(LEDGER)) else os.path.dirname(os.path.abspath(RESULT_P))
    receipt = verify(data, read_instance_id(out_dir))
    applied = None
    if receipt["status"] == "pass" and APPLY:
        if not LEDGER or not os.path.isdir(LEDGER):
            print(u"✗ --apply 需要 --ledger 指向已存在的台账目录")
            return 4
        applied, err = apply_fill(receipt["fill_plan"])
        if err:
            print(u"✗ 回填失败：" + err)
            return 2
    wr(os.path.join(out_dir, FILL_PLAN_JSON),
       json.dumps(receipt["fill_plan"], ensure_ascii=False, indent=2))
    wr(os.path.join(out_dir, RECEIPT_JSON),
       json.dumps(receipt, ensure_ascii=False, indent=2))
    wr(os.path.join(out_dir, RECEIPT_MD), receipt_md(receipt, applied))
    print(u"=== 教材识别校验 ===")
    for subj, n in receipt["subjects"].items():
        print(u"  %-4s 册次=%s 版本=%s 版次=%s 印次=%s 锚点=%d 条" % (
            subj, n["册次"] or u"—", n["版本"] or u"—",
            n["版次"] or u"—", n["印次"] or u"—", len(n["anchors"])))
    if receipt["issues"]:
        print(u"结论：不合格（%d 处）" % len(receipt["issues"]))
        for x in receipt["issues"][:10]:
            print(u"  - " + x)
    else:
        print(u"结论：通过。回执：%s" % os.path.join(out_dir, RECEIPT_MD))
        if applied:
            print(u"回填：课时进度补 %d 格、版本登记补 %d 格、锚点新增 %d 条" % (
                applied["课时进度补格"], applied["版本登记补格"], applied["页码锚点新增"]))
    return 0 if receipt["status"] == "pass" else 2


def run_selftest():
    print(u"=== 教材识别 回归集（%s）===" % VERSION)
    bad = 0
    ok1 = norm_subj(u"《道德与法治》") == u"道法" and norm_subj(u"生物") == u"生物" \
        and norm_subj(u"美术") == u""
    print(u"案例1 科目归一（道德与法治→道法、未知科目为空）：%s" % (u"过" if ok1 else u"不合格"))
    bad += 0 if ok1 else 1

    good = {"schema": EXTRACT_SCHEMA, "subjects": [
        {"subject": u"语文", "photos": PHOTOS,
         "cover": {"科目": u"语文", "册次": u"上册", "版本": u"人教版"},
         "copyright": {"版次": u"2016年7月第1版", "印次": u"2023年6月第5次印刷",
                       "出版年份": u"2016", "出版社": u"人民教育出版社"},
         "toc": [{"单元": u"第一单元", "课": u"春", "起始页": u"2", "页码范围": u"2-6"}],
         "current": {"单元": u"第三单元", "课": u"从百草园到三味书屋",
                     "起始页": u"42", "页码范围": u"42-46"}},
        {"subject": u"数学", "photos": [u"封面", u"版权页"],
         "cover": {"科目": u"数学", "册次": u"上册", "版本": u"人教版"},
         "copyright": {"版次": u"2013年6月第1版", "印次": u"2022年5月第3次印刷",
                       "出版年份": u"2013", "出版社": u"人民教育出版社"},
         "toc": [], "current": {}},
    ]}
    r2 = verify(good)
    ok2 = (r2["status"] == "pass" and r2["subject_count"] == 2
           and len(r2["fill_plan"]["页码锚点"]) == 1)
    print(u"案例2 合规两科识别判过且回填计划正确：%s" % (u"过" if ok2 else u"不合格"))
    bad += 0 if ok2 else 1

    bad_data = json.loads(json.dumps(good))
    bad_data["subjects"][0]["cover"]["册次"] = u"第一册"
    bad_data["subjects"][0]["copyright"]["印次"] = u"第五刷"
    bad_data["subjects"][0]["toc"][0]["起始页"] = u"二"
    r3 = verify(bad_data)
    iss = u"；".join(r3["issues"])
    ok3 = (r3["status"] == "fail" and u"册次不合法" in iss and u"印次格式不对" in iss
           and u"起始页不是数字" in iss)
    print(u"案例3 册次/印次/页码错误判不合格并点名：%s" % (u"过" if ok3 else u"不合格"))
    bad += 0 if ok3 else 1

    import tempfile, shutil
    tmp = tempfile.mkdtemp(prefix="edu-bk-")
    try:
        shutil.copy2(os.path.join(ROOT, "assets", u"台账模板", KECHENG), os.path.join(tmp, KECHENG))
        shutil.copy2(os.path.join(ROOT, "assets", u"台账模板", DUIZHAO), os.path.join(tmp, DUIZHAO))
        global LEDGER
        old = LEDGER
        LEDGER = tmp
        try:
            applied, err = apply_fill(r2["fill_plan"])
            ok4 = (not err and applied["课时进度补格"] >= 2 and applied["版本登记补格"] >= 2
                   and applied["页码锚点新增"] == 1)
            applied2, _ = apply_fill(r2["fill_plan"])
            ok4 = ok4 and applied2["课时进度补格"] == 0 and applied2["页码锚点新增"] == 0
        finally:
            LEDGER = old
        print(u"案例4 只补空列、二次运行幂等：%s（%s）" %
              (u"过" if ok4 else u"不合格", applied))
        bad += 0 if ok4 else 1

        r5 = verify(good, u"EDU-test2222")
        ok5 = (r5.get("instance_id") == u"EDU-test2222"
               and u"EDU-test2222" in receipt_md(r5, None))
        print(u"案例5 回执带实例 ID 且回执单可见：%s" % (u"过" if ok5 else u"不合格"))
        bad += 0 if ok5 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(u"-" * 48)
    print(u"结论：%s" % (u"全部通过" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 教材识别 %s · 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--plan" in sys.argv:
        rc = run_plan()
    elif RESULT_P:
        rc = run_verify()
    else:
        print(u"用法：--plan --ledger <台账> ｜ --verify <结果.json> [--apply] ｜ --rules ｜ --selftest")
        return 4
    if rc in (0, 2):
        print(u"")
        print(u"本次沉淀（记 references/edu-tutor-log.md 三行）")
        print(u"- 是什么：")
        print(u"- 哪一次升级：")
        print(u"- 够不够转正（同一个坑再现 2 次就改规则）：")
    return rc


if __name__ == "__main__":
    sys.exit(main())