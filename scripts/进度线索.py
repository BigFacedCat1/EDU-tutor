# -*- coding: utf-8 -*-
"""edu-tutor 进度线索与缺日补问（R2.9.20 缺日补问＋截图识别进度两条规则配套）
VERSION: R1

它解决什么：
  ① 学生病了/作业多没录课堂答疑 → 学校教学进度与系统差一天，没人发现。
     本脚本 --missing 查《课时进度线索.md》最近日期：早于昨天就报「昨天没有做课堂答疑」，
     并给出要逐日补问的日期表（语数英史道生地逐科：哪一课哪一页、讲什么类型、不懂之处）。
  ② 家长把班级群作业通知截图发到窗口 2（或窗口 3 代收）：AI 读图按固定 schema 提取，
     脚本 --append 校验后落表（状态=待落表，来源标「群通知截图」），本地与飞书各读回。
  脚本只做「定 schema、校验、落表、查缺日」；读图由窗口里的 AI 做。

用法：
  python scripts\\进度线索.py --schema
  python scripts\\进度线索.py --ledger "<台账>" --append "<提取.json>"
  python scripts\\进度线索.py --ledger "<台账>" --missing [--today 2026-12-17]
  python scripts\\进度线索.py --ledger "<台账>" --list
  python scripts\\进度线索.py --rules
  python scripts\\进度线索.py --selftest
退出码：0 成功｜2 输入不合规或缺日（--missing 有缺日返回 2）｜3 参数错
"""
import io, os, sys, json, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

VERSION = "R1"
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FILE_NAME = u"课时进度线索.md"
SUBJECTS = [u"语文", u"数学", u"英语", u"历史", u"道法", u"生物", u"地理"]
KINDS = [u"生字词", u"读文章/课文", u"英语文章讲解", u"单词背诵默写", u"数学习题", u"习题讲评",
         u"新课讲解", u"考试/测验", u"作业布置", u"自习", u"其他"]
SOURCES = [u"课堂答疑", u"群通知截图", u"家长口述", u"公开信息", u"晚间日检补录"]
GRADES = [u"A", u"B", u"C"]
STATUS = [u"待落表", u"已落表"]
HEAD = u"| 记录日期 | 来源 | 科目 | 课次/页码 | 内容类型 | 不懂之处 | 证据档 | 状态 | 写入时间 |"
SEP = u"|---|---|---|---|---|---|---|---|---|"
SCHEMA = {
    "schema": "edu-progress-clue/v1",
    "fields": [
        {"name": u"记录日期", "type": "YYYY-MM-DD", "required": True},
        {"name": u"来源", "enum": SOURCES, "required": True, "note": u"截图统一写「群通知截图」"},
        {"name": u"科目", "enum": SUBJECTS, "required": False, "note": u"全科通知可写「全科」或拆行"},
        {"name": u"课次/页码", "type": "string", "required": True},
        {"name": u"内容类型", "enum": KINDS, "required": True},
        {"name": u"不懂之处", "type": "string", "required": False},
        {"name": u"证据档", "enum": GRADES, "required": True, "note": u"学生口述明说=A；截图=B；转述=C"},
        {"name": u"状态", "enum": STATUS, "required": True},
    ],
    "extract_prompt": u"你是提取器：只按上述字段从家长截图/口述中摘录，不推测、不补全；"
                      u"识别不清的字段留空并列入 unclear_fields，只问一项一次一问；"
                      u"通知里没有的科目不要造行；写完本地与飞书各读回一遍。",
    "channels": [u"①公开通道（学校官网/公众号/教育局公开信息，需家长提供学校全称）",
                 u"②正门采集：窗口2课堂答疑", u"③落表补录：窗口3晚间日检",
                 u"④错题侧复核（归因闭环）"],
}

RULES = [
    ("P01", "窗2统一承接主动报与班级群作业通知截图；只开窗3时窗3代收按补录落表；窗1不承接教学数据"),
    ("P02", "AI 读图按 --schema 固定字段提取；识别不清只问一项一次一问，不编不补；先写「状态=待落表」"),
    ("P03", "来源按证据档：学生口述明说=A；截图=B；转述=C（第 36 条三档）；写后本地与飞书各读回"),
    ("P04", "当日无窗2答疑记录且无任何科目进度线索（考试/自习/放假也须记录才算闭合）→ 次日开窗2先提示"
            "「昨天没有做课堂答疑」，逐科问哪一课哪一页、讲什么类型，再问不懂之处，然后进当天流程"),
    ("P05", "连缺多天按日期从早到晚逐日补；学生没开窗2直接开窗3，窗3开场同样先补问；一次一问，不搞长问卷"),
    ("P06", "学校进度缺口与学生任务顺延两条线分开：补问只补进度线索，不顺延也不删除原任务"),
    ("P07", "诚实边界：只处理家长有权查看的通知，不代登录、不爬未授权平台；AI 读图有误由家长确认纠正"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default


def rd(p):
    with io.open(p, "r", encoding="utf-8-sig") as f:
        return f.read()


def wr(p, s):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(s)


def validate(rec):
    probs = []
    if not isinstance(rec, dict):
        return [u"记录不是对象"]
    d = (rec.get(u"记录日期") or u"").strip()
    try:
        datetime.datetime.strptime(d[:10], "%Y-%m-%d")
    except Exception:
        probs.append(u"记录日期 须 YYYY-MM-DD：%s" % d[:12])
    src = (rec.get(u"来源") or u"").strip()
    if src not in SOURCES:
        probs.append(u"来源 不认：%s（只认 %s）" % (src[:12], u"/".join(SOURCES)))
    sub = (rec.get(u"科目") or u"").strip()
    if sub not in SUBJECTS and sub != u"全科":
        probs.append(u"科目 不认：%s（只认 %s 或 全科）" % (sub[:8], u"/".join(SUBJECTS)))
    if not (rec.get(u"课次/页码") or u"").strip():
        probs.append(u"课次/页码 不能空")
    kind = (rec.get(u"内容类型") or u"").strip()
    if kind not in KINDS:
        probs.append(u"内容类型 不认：%s" % kind[:12])
    g = (rec.get(u"证据档") or u"").strip()
    if g not in GRADES:
        probs.append(u"证据档 只认 A/B/C：%s" % g[:6])
    st = (rec.get(u"状态") or u"").strip()
    if st not in STATUS:
        probs.append(u"状态 只认 待落表/已落表：%s" % st[:8])
    return probs


def append_recs(ledger, recs):
    if isinstance(recs, dict):
        recs = [recs]
    if not isinstance(recs, list) or not recs:
        return 2, [u"提取结果要是记录或记录数组"]
    allprobs = []
    for i, r in enumerate(recs):
        ps = validate(r)
        if ps:
            allprobs += [u"第%d条：%s" % (i + 1, p) for p in ps]
    if allprobs:
        return 2, allprobs
    p = os.path.join(ledger, FILE_NAME)
    head = HEAD + u"\n" + SEP + u"\n"
    if not os.path.exists(p):
        wr(p, u"# 课时进度线索\n\n> 来源：窗2课堂答疑／群通知截图／家长口述／公开信息／窗3补录。只增不改；落表后由窗3改状态。\n\n" + head)
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = []
    for r in recs:
        lines.append(u"| %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            (r.get(u"记录日期") or u"").strip()[:10], (r.get(u"来源") or u"").strip(),
            (r.get(u"科目") or u"").strip(), (r.get(u"课次/页码") or u"").strip().replace(u"|", u"/"),
            (r.get(u"内容类型") or u"").strip(), (r.get(u"不懂之处") or u"").strip().replace(u"|", u"/"),
            (r.get(u"证据档") or u"").strip(), (r.get(u"状态") or u"").strip(), ts))
    with io.open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(u"\n".join(lines) + u"\n")
    return 0, [u"已落 %d 条到 %s；读回：头 3 行\n%s" % (len(lines), p, u"\n".join(lines[:3]))]


def dates_in(ledger):
    p = os.path.join(ledger, FILE_NAME)
    out = []
    if os.path.exists(p):
        for ln in rd(p).splitlines():
            s = ln.strip()
            if s.startswith(u"|"):
                c = [x.strip() for x in s.strip(u"|").split(u"|")]
                if c and len(c[0]) == 10:
                    try:
                        out.append(datetime.datetime.strptime(c[0], "%Y-%m-%d").date())
                    except Exception:
                        pass
    return out


def missing_days(ledger, today):
    """返回 (缺日列表, 最近有记录日期)。只判断「最近记录早于昨天」及之间空档。"""
    ds = sorted(set(dates_in(ledger)))
    if not ds:
        return None, None
    last = ds[-1]
    gap = []
    cur = last + datetime.timedelta(days=1)
    while cur <= today:
        gap.append(cur)
        cur += datetime.timedelta(days=1)
    return gap, last


def run_selftest():
    print(u"=== 进度线索 回归集（%s）===" % VERSION)
    import tempfile, shutil
    d = tempfile.mkdtemp(prefix="edu_prog_")
    bad = 0
    try:
        today = datetime.date(2026, 12, 17)
        ok0 = validate({"记录日期": "2026-12-16", "来源": u"课堂答疑", "科目": u"数学",
                        "课次/页码": u"第四章 第2节 P88", "内容类型": u"数学习题", "不懂之处": u"",
                        "证据档": "A", "状态": u"待落表"}) == []
        print(u"案例0 合规记录校验零问题：%s" % (u"过" if ok0 else u"不合格")); bad += 0 if ok0 else 1
        # 案例1 缺日：最近记录 12-15，今天 12-17 → 缺 12-16、12-17；昨天没答疑要点名
        rc, msg = append_recs(d, {"记录日期": "2026-12-15", "来源": u"课堂答疑", "科目": u"语文",
                                   "课次/页码": u"第5课 P20", "内容类型": u"读文章/课文",
                                   "证据档": "A", "状态": u"已落表"})
        gap, last = missing_days(d, today)
        ok1 = rc == 0 and last == datetime.date(2026, 12, 15) and gap == [datetime.date(2026, 12, 16), today]
        print(u"案例1 最近记录早于昨天检出缺日：%s" % (u"过" if ok1 else u"不合格")); bad += 0 if ok1 else 1
        # 案例2 补上昨天 → 缺日只剩今天（今天还没结束不算缺），昨天不点名
        append_recs(d, {"记录日期": "2026-12-16", "来源": u"群通知截图", "科目": u"英语",
                        "课次/页码": u"Unit5 P60", "内容类型": u"单词背诵默写",
                        "证据档": "B", "状态": u"待落表"})
        gap2, last2 = missing_days(d, today)
        ok2 = last2 == datetime.date(2026, 12, 16) and datetime.date(2026, 12, 16) not in gap2
        print(u"案例2 昨天有记录就不再点名：%s" % (u"过" if ok2 else u"不合格")); bad += 0 if ok2 else 1
        # 案例3 截图来源允许；乱写来源/科目/证据档 → 拒绝且不落表
        p3 = os.path.join(d, FILE_NAME)
        before = rd(p3)
        rc3, probs3 = append_recs(d, {"记录日期": "2026-12-16", "来源": u"截图", "科目": u"物理",
                                       "课次/页码": u"", "内容类型": u"啥", "证据档": "X", "状态": u"待落表"})
        ok3 = rc3 == 2 and len(probs3) >= 4 and rd(p3) == before
        print(u"案例3 不合规提取被拒且表不变：%s" % (u"过" if ok3 else u"不合格")); bad += 0 if ok3 else 1
        # 案例4 空台账无记录 → 返回 None（无基线不硬判缺日）
        d4 = os.path.join(d, u"空"); os.makedirs(d4)
        ok4 = missing_days(d4, today) == (None, None)
        print(u"案例4 无记录不硬判：%s" % (u"过" if ok4 else u"不合格")); bad += 0 if ok4 else 1
        # 案例5 schema 带四通道
        ok5 = len(SCHEMA.get("channels", [])) == 4 and u"extract_prompt" in SCHEMA
        print(u"案例5 schema 含四通道与提取提示：%s" % (u"过" if ok5 else u"不合格")); bad += 0 if ok5 else 1
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print(u"-" * 40)
    print(u"结论：%s" % (u"全部通过（6/6）" if bad == 0 else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        print(u"=== 进度线索 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--schema" in sys.argv:
        print(json.dumps(SCHEMA, ensure_ascii=False, indent=2))
        return 0
    ledger = arg("--ledger", u"")
    if not ledger or ledger is True:
        print(u"缺 --ledger <台账目录>"); return 3
    ap = arg("--append", u"")
    if ap and ap is not True:
        try:
            recs = json.loads(rd(ap))
        except Exception as e:
            print(u"[拒绝] 提取 JSON 读不到或损坏：%s" % e); return 2
        rc, msgs = append_recs(ledger, recs)
        for m in msgs:
            print((u"[拒绝] " if rc else u"") + m)
        return rc
    if "--missing" in sys.argv:
        t = arg("--today", u"")
        try:
            today = datetime.datetime.strptime(t[:10], "%Y-%m-%d").date() if t and t is not True \
                else datetime.date.today()
        except Exception:
            print(u"--today 格式应为 YYYY-MM-DD"); return 3
        gap, last = missing_days(ledger, today)
        if gap is None:
            print(u"无进度记录：新装或尚未开课，不硬判缺日。")
            return 0
        yest = today - datetime.timedelta(days=1)
        need = [x for x in gap if x <= yest]
        if not need:
            print(u"进度线索连续到 %s，无缺日。" % last.strftime("%Y-%m-%d"))
            return 0
        print(u"昨天没有做课堂答疑（最近进度：%s）。请按日期从早到晚逐日补问：" % last.strftime("%Y-%m-%d"))
        for x in need:
            print(u"  %s（%s）：语数英史道生地逐科——哪一课哪一页、讲什么类型、有什么不懂" % (
                x.strftime("%Y-%m-%d"), u"周一周二周三周四周五周六周日"[x.weekday() * 2:x.weekday() * 2 + 2]))
        print(u"一次一问；补完再进当天课堂答疑。")
        return 2
    if "--list" in sys.argv:
        p = os.path.join(ledger, FILE_NAME)
        print(rd(p) if os.path.exists(p) else u"还没有进度线索表：%s" % p)
        return 0
    print(u"参数不完整：--append/--missing/--list/--schema 选一个")
    return 3


if __name__ == "__main__":
    sys.exit(main())