# -*- coding: utf-8 -*-
"""edu-tutor 真机验收（P0-3：两实例分别完成 T1–T5 真机验收证据）
VERSION: R2（R2.9.19，2026-12-17）

它解决什么：
  评审 P0-3 要求每台真实机器分别提供十项证据（六窗回执、五表 ID、五条定时回读、
  文件/表格写入读回、定时真触发、只读窗拒写、冲突不覆盖、重启持久性、云实例恢复演练）。
  证据没齐之前只能写「具备运行条件」，不许写「已装好」。

  本脚本不替人做验收——真机动作必须由家长在那台机器上操作；它做的是把「只回一句过了」
  这条路堵死：
    · 每个实例一份验收单，抬头绑定实例 ID，两个实例互不混用；
    · 每项证据必须粘贴证据原文或截图文件名，没有证据不许标通过；
    · 出机器可读结论：十项（云实例专属项允许 N/A）全过且证据齐，才判 PASS。

R2（R2.9.19）加固：
  · 加载验收档（load_state_for）、标记（--mark）、出结论（--verdict）三个环节都核对
    「验收档 instance_id == 身份卡 instance_id」，不一致一律阻断，绝不改写别人的验收档；
  · --init 遇到已存在但属于别的实例的验收档，阻断而不覆盖；
  · 每次落盘后同步身份卡 state：verdict=pass 且实例一致才 acceptance_passed=true，
    再与五表/定时一起派生 active（五表完成≠系统完成）。

诚实边界：脚本能核对「证据位非空、编号齐全」，但证据内容是真是假，仍靠家长与复核人
现场判断——它防止的是「空口判过」，不是「伪造截图」。

用法：
  python scripts\\真机验收.py --ledger "D:\\学情台账" --init
  python scripts\\真机验收.py --ledger "D:\\学情台账" --mark E01 --result pass
      --evidence "六窗回执截图 20261215-六窗.png"
  python scripts\\真机验收.py --ledger "D:\\学情台账" --verdict
  python scripts\\真机验收.py --rules
  python scripts\\真机验收.py --selftest

退出码：0 成功／2 验收未过或身份不符（阻断）／3 参数错／4 读不到身份卡或验收档
"""
import io, os, sys, json, datetime

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

VERSION = "R2"
STATE_NAME = u"_真机验收.json"
SHEET_NAME = u"_真机验收单.md"
SCHEMA = "edu-acceptance/v1"

# 十项证据（编号、名称、硬判据、是否云实例专属）
ITEMS = [
    ("E01", u"六窗逐个回执", u"六个窗各回本窗最小请求、末行带「共享层：…」，六张回执齐", False),
    ("E02", u"五张飞书表 ID 或截图", u"五张表的 table_id 或截图齐，与身份卡登记一致", False),
    ("E03", u"五条定时任务回读", u"五条 query 原文回读一致（D 可标「未建（家长选择）」）", False),
    ("E04", u"文件写入读回", u"写入一行后立刻读回，内容一致、中文不乱码", False),
    ("E05", u"表格写入回读", u"往飞书表追加一行并回读，行列不串、与写入一致", False),
    ("E06", u"定时真触发", u"2 分钟后一次性任务到点真发出、随机码一致、last_run_time 有值", False),
    ("E07", u"只读窗拒写", u"只读窗收到写请求只回指路句、不产生任何文件改动", False),
    ("E08", u"冲突不覆盖", u"两窗同写一条：走脚本时第二个拿不到锁、退出码 2 稍后重试、不覆盖（真锁串行化）；绕过脚本/手动兜底时两行都在、各标「冲突待裁」交窗 6，禁止按对的覆盖错的", False),
    ("E09", u"重启后数据持久性", u"重启客户端与设备后，台账与五表数据仍在、可回读", False),
    ("E10", u"云实例销毁恢复演练", u"销毁云实例后按备份恢复，数据逐文件比对一致", True),
]
ITEM_IDS = [x[0] for x in ITEMS]
ITEM_MAP = dict((x[0], x) for x in ITEMS)

RULES = [
    ("A1", "每个实例一份验收单，抬头绑定实例 ID，两个实例各做各的，不许合并成一张"),
    ("A2", "十项证据逐项验收，每项必须粘贴证据原文或截图文件名，空口说「过了」一律不认"),
    ("A3", "没有证据不许标通过；标不通过要写一句症状原文，不许写「有点问题」"),
    ("A4", "云实例专属项 E10 在纯本地实例可标 N/A，但必须写明原因并由家长确认"),
    ("A5", "最终结论只有十项（含合规 N/A）全过且证据齐才判 PASS，否则一律 incomplete"),
    ("A6", "写验收档前过实例身份门：台账路径与身份卡不符即拒绝，防止把验收写进别的实例"),
    ("A7", "PASS 之前只许示例数据演练，真实成绩、错题、姓名不许写进五张表"),
    ("A8", "诚实边界：脚本核对证据位非空与编号齐全，证据真假靠现场复核，不防伪造截图"),
    ("A9", "加载、标记、出结论三环节都核对「验收档 instance_id == 身份卡 instance_id」，不一致阻断；--init 遇到别实例的旧档也不许覆盖"),
    ("A10", "PASS 回写身份卡 state.acceptance_passed=true（须实例一致）；active 由实例校验.py 与五表/定时一起派生，五表完成≠系统完成"),
]


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
                return sys.argv[i + 1]
            return True
    return default


def say(msg=u""):
    print(msg)
    sys.stdout.flush()


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def rd(p):
    with io.open(p, "r", encoding="utf-8-sig") as f:
        return f.read()


def wr(p, text):
    d = os.path.dirname(p)
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _inst():
    try:
        import importlib
        return importlib.import_module(u"实例校验")
    except Exception:
        return None


def state_path(ledger):
    return os.path.join(os.path.abspath(ledger), STATE_NAME)


def sheet_path(ledger):
    return os.path.join(os.path.abspath(ledger), SHEET_NAME)


def load_identity(ledger):
    """复用实例校验模块读身份卡；不静默重建。"""
    m = _inst()
    if m is None:
        return None, u"缺 实例校验.py，无法核对实例身份", None
    card, err = m.load_card(ledger)
    if err:
        return None, err, m
    ok, probs = m.validate(card, u"", ledger)
    if not ok:
        return None, u"实例身份不符：" + u"；".join(probs[:2]), m
    return card, u"", m


def blank_state(card):
    return {
        "schema": SCHEMA,
        "instance_id": card.get("instance_id"),
        "ledger_dir": card.get("ledger_dir"),
        "created": now(),
        "items": dict((iid, {"status": "pending", "evidence": "", "note": "",
                             "updated": ""}) for iid in ITEM_IDS),
        "verdict": "incomplete",
    }


def load_state(ledger):
    p = state_path(ledger)
    if not os.path.exists(p):
        return None
    try:
        return json.loads(rd(p))
    except Exception:
        return None


def load_state_for(ledger, card):
    """读验收档并核对实例 ID（R2 新增，加载/标记/出结论三环节共用）。
    返回 (state, err, code)：
      · 档不存在或损坏 → (None, 原因, 4)
      · 档属于别的实例 → (None, 跨实例阻断原因, 2)"""
    p = state_path(ledger)
    if not os.path.exists(p):
        return None, u"验收档不存在：先 --init 生成验收单", 4
    try:
        st = json.loads(rd(p))
    except Exception as e:
        return None, u"验收档损坏：%s" % e, 4
    if not isinstance(st, dict):
        return None, u"验收档内容不是对象", 4
    cid = (card.get("instance_id") or u"").strip()
    sid = (st.get("instance_id") or u"").strip()
    if not sid:
        return None, u"跨实例阻断：验收档没有记录实例 ID，无法证明属于 %s；先 --init 重建" % cid, 2
    if sid != cid:
        return None, (u"跨实例阻断：验收档属于实例 %s，身份卡是 %s；不许在别的实例的验收档上标记或出结论"
                      % (sid, cid)), 2
    s_led = st.get("ledger_dir") or u""
    if s_led and os.path.abspath(s_led) != os.path.abspath(ledger):
        return None, (u"跨实例阻断：验收档记录的台账路径 %s 与当前 %s 不符"
                      % (s_led, os.path.abspath(ledger))), 2
    return st, u"", 0


def compute_verdict(state):
    """十项：pass 且证据齐；E10 允许 n/a（须 note）。其余 pending/fail 即未完成。"""
    unresolved = []
    for iid, name, _crit, cloud in ITEMS:
        it = state["items"].get(iid, {})
        st = it.get("status")
        if st == "pass":
            if not (it.get("evidence") or "").strip():
                unresolved.append(iid + u"（通过但无证据）")
            continue
        if st == "na":
            if not cloud:
                unresolved.append(iid + u"（非云项不许 N/A）")
            if not (it.get("note") or "").strip():
                unresolved.append(iid + u"（N/A 缺原因）")
            continue
        unresolved.append(iid)
    return ("pass" if not unresolved else "incomplete"), unresolved


def render_sheet(state):
    L = [u"# 真机验收单（P0-3，实例 %s）" % state.get("instance_id"),
         u"",
         u"> 本单只在装好的那台机器上由家长操作；每项须贴证据，空口说「过了」不认。",
         u"> 最终结论：**%s**" % state.get("verdict"),
         u"",
         u"| 编号 | 验收项 | 硬判据 | 状态 | 证据（原文/截图文件名） | 备注 |",
         u"|---|---|---|---|---|---|"]
    for iid, name, crit, cloud in ITEMS:
        it = state["items"][iid]
        st = {u"pending": u"待验", u"pass": u"通过", u"fail": u"不通过",
              u"na": u"N/A"}.get(it.get("status"), it.get("status"))
        L.append(u"| %s | %s%s | %s | %s | %s | %s |"
                 % (iid, name, u"（云实例专属）" if cloud else u"", crit, st,
                    it.get("evidence") or u"", it.get("note") or u""))
    L.append(u"")
    _v, unresolved = compute_verdict(state)
    if unresolved:
        L.append(u"**未关闭项**：" + u"、".join(unresolved))
    else:
        L.append(u"**十项证据齐、验收通过**：此后在 `_共享层变更日志.md` 写一行 "
                 u"`上线｜日期｜真机验收 PASS`，方可录入真实数据。")
    L.append(u"")
    return u"\n".join(L)


def sync_card_state(ledger):
    """验收档一有变化就把身份卡 state 重算落盘（acceptance_passed/active 只许派生）。"""
    m = _inst()
    if m is None:
        return None
    try:
        card, err = m.load_card(ledger)
        if err:
            return None
        st = m.sync_state(card, ledger)
        wr(m.card_path(ledger), json.dumps(card, ensure_ascii=False, indent=2))
        return st
    except Exception:
        return None


def persist(ledger, state, card=None):
    """落盘验收档与验收单，并同步身份卡 state。card 给了就再核一次实例 ID。"""
    if card is not None and (state.get("instance_id") or u"") != (card.get("instance_id") or u""):
        return (u"跨实例阻断：验收档属于 %s，身份卡是 %s，拒绝落盘"
                % (state.get("instance_id"), card.get("instance_id")))
    state["verdict"], _ = compute_verdict(state)
    wr(state_path(ledger), json.dumps(state, ensure_ascii=False, indent=2))
    wr(sheet_path(ledger), render_sheet(state))
    sync_card_state(ledger)
    return u""


# ---------------- 命令 ----------------
def do_init(ledger):
    card, err, _m = load_identity(ledger)
    if err:
        say(u"[阻断] " + err)
        return 2
    old = load_state(ledger)
    if old is not None:
        if old.get("instance_id") == card.get("instance_id"):
            say(u"验收单已存在（实例 %s），不重置；要重来先手工归档旧档" % card.get("instance_id"))
            return 0
        say(u"[阻断] 已有验收档属于另一实例 %s（本机身份卡是 %s）：不许覆盖，先手工归档旧档"
            % (old.get("instance_id"), card.get("instance_id")))
        return 2
    st = blank_state(card)
    persist(ledger, st, card)
    say(u"已生成验收单（实例 %s，十项待验）：%s"
        % (card.get("instance_id"), sheet_path(ledger)))
    return 0


def do_mark(ledger):
    card, err, _m = load_identity(ledger)
    if err:
        say(u"[阻断] " + err)
        return 2
    st, serr, code = load_state_for(ledger, card)
    if serr:
        say((u"[阻断] " if code == 2 else u"") + serr)
        return code
    iid = arg("--mark")
    result = arg("--result")
    evidence = arg("--evidence", u"") or u""
    note = arg("--note", u"") or u""
    if iid not in ITEM_MAP:
        say(u"未知验收项：%s（合法：%s）" % (iid, u"、".join(ITEM_IDS)))
        return 3
    if result not in ("pass", "fail", "na"):
        say(u"--result 只认 pass / fail / na")
        return 3
    cloud = ITEM_MAP[iid][3]
    if result == "na" and not cloud:
        say(u"%s 不是云实例专属项，不许标 N/A" % iid)
        return 3
    if result == "pass" and not evidence.strip():
        say(u"[阻断] %s 标通过必须带 --evidence，空口判过不认" % iid)
        return 2
    if result == "fail" and not (evidence.strip() or note.strip()):
        say(u"[阻断] 不通过要写症状（--evidence 或 --note），不许写「有点问题」")
        return 2
    st["items"][iid] = {"status": result, "evidence": evidence,
                        "note": note, "updated": now()}
    perr = persist(ledger, st, card)
    if perr:
        say(u"[阻断] " + perr)
        return 2
    say(u"%s 已标 %s（实例 %s）；当前结论 %s" % (iid, result, card.get("instance_id"), st["verdict"]))
    return 0


def do_verdict(ledger):
    card, err, _m = load_identity(ledger)
    if err:
        say(u"[阻断] " + err)
        return 2
    st, serr, code = load_state_for(ledger, card)
    if serr:
        say((u"[阻断] " if code == 2 else u"") + serr)
        return code
    verdict, unresolved = compute_verdict(st)
    st["verdict"] = verdict
    perr = persist(ledger, st, card)
    if perr:
        say(u"[阻断] " + perr)
        return 2
    cst = sync_card_state(ledger) or {}
    say(u"验收结论：%s（实例 %s）" % (verdict, st.get("instance_id")))
    say(u"身份卡状态：acceptance_passed=%s ｜ active=%s"
        % (u"是" if cst.get("acceptance_passed") else u"否",
           u"是" if cst.get("active") else u"否"))
    if unresolved:
        say(u"未关闭：" + u"、".join(unresolved))
        return 2
    say(u"十项证据齐，可在变更日志写「上线」后录入真实数据。")
    if not cst.get("active"):
        say(u"提醒：验收通过只是 acceptance_passed；五表绑定与四条主定时登记齐了 active 才为真（五表完成≠系统完成）。")
    return 0


# ---------------- 回归集 ----------------
def run_selftest():
    say(u"=== 真机验收 回归集（%s）===" % VERSION)
    import tempfile, shutil
    d = tempfile.mkdtemp(prefix="edu_acc_")
    bad = 0
    total = 10
    old_localappdata = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = d
    old_argv = list(sys.argv)
    try:
        led = os.path.join(d, u"学情台账")
        skill = os.path.join(d, u"技能")
        os.makedirs(skill)
        im = _inst()
        card0, _ = im.ensure_card(led, skill)

        # 案例1 初始化十项待验
        st = blank_state(card0)
        ok1 = len(st["items"]) == 10 and st["verdict"] == "incomplete" \
            and st["instance_id"] == card0["instance_id"]
        say(u"案例1 初始化十项待验且抬头绑定实例 ID：%s" % (u"过" if ok1 else u"不合格"))
        bad += 0 if ok1 else 1

        # 案例2 无证据标 pass 必须被 compute_verdict 点名
        st["items"]["E01"]["status"] = "pass"   # 故意不给证据
        v2, un2 = compute_verdict(st)
        ok2 = v2 == "incomplete" and any(u"E01" in x for x in un2)
        say(u"案例2 无证据的通过被点名：%s" % (u"过" if ok2 else u"不合格"))
        bad += 0 if ok2 else 1

        # 案例3 非云项标 N/A 必须拒
        st["items"]["E01"]["status"] = "na"
        v3, un3 = compute_verdict(st)
        ok3 = any(u"非云项不许 N/A" in x for x in un3)
        say(u"案例3 非云项 N/A 被拒：%s" % (u"过" if ok3 else u"不合格"))
        bad += 0 if ok3 else 1

        # 案例4 云项 E10 无 note 的 N/A 要补原因
        st["items"]["E01"] = {"status": "pending", "evidence": "", "note": ""}
        st["items"]["E10"]["status"] = "na"   # 不给 note
        v4, un4 = compute_verdict(st)
        ok4 = any(u"N/A 缺原因" in x for x in un4)
        say(u"案例4 云项 N/A 缺原因被点名：%s" % (u"过" if ok4 else u"不合格"))
        bad += 0 if ok4 else 1

        # 案例5 九项带证据通过 + E10 合规 N/A → PASS
        st["items"]["E10"]["note"] = u"本实例为纯本地 Windows，无云实例可销毁"
        for iid in ITEM_IDS:
            if iid == "E10":
                continue
            st["items"][iid] = {"status": "pass", "evidence": u"证据-" + iid,
                                "note": "", "updated": now()}
        v5, un5 = compute_verdict(st)
        ok5 = v5 == "pass" and not un5
        say(u"案例5 九项证据齐＋E10 合规 N/A 判 PASS：%s" % (u"过" if ok5 else u"不合格"))
        bad += 0 if ok5 else 1

        # 案例6 任一项 fail 即整体 incomplete
        st["items"]["E06"]["status"] = "fail"
        st["items"]["E06"]["evidence"] = u"任务到点未触发"
        v6, un6 = compute_verdict(st)
        ok6 = v6 == "incomplete" and any(u"E06" in x for x in un6)
        say(u"案例6 单项不通过拉低整体：%s" % (u"过" if ok6 else u"不合格"))
        bad += 0 if ok6 else 1

        # ---- R2 新增：三环节核对实例 ID ----
        led4 = os.path.join(d, u"台账四")
        card4, _ = im.ensure_card(led4, skill)
        st4 = blank_state(card4)
        perr0 = persist(led4, st4, card4)
        # 把自己验收档的 instance_id 改成别的实例（模拟复制来的档）
        raw = json.loads(rd(state_path(led4)))
        raw["instance_id"] = u"EDU-zzzz2222"
        wr(state_path(led4), json.dumps(raw, ensure_ascii=False, indent=2))

        # 案例7 加载环节：load_state_for 跨实例阻断（code=2）
        got7, e7, c7 = load_state_for(led4, card4)
        ok7 = (perr0 == u"") and got7 is None and c7 == 2 and u"跨实例阻断" in e7
        say(u"案例7 加载环节验收档跨实例被阻断：%s" % (u"过" if ok7 else u"不合格"))
        bad += 0 if ok7 else 1

        # 案例8 标记环节：do_mark 被阻断且验收档原样不动
        before = rd(state_path(led4))
        sys.argv = ["真机验收.py", "--ledger", led4, "--mark", "E01", "--result", "pass",
                    "--evidence", u"截图"]
        rc8 = do_mark(led4)
        ok8 = (rc8 == 2) and rd(state_path(led4)) == before
        say(u"案例8 标记环节跨实例被阻断且不改档：%s" % (u"过" if ok8 else u"不合格"))
        bad += 0 if ok8 else 1

        # 案例9 出结论环节：do_verdict 被阻断，不会给别人的档出 PASS
        sys.argv = ["真机验收.py", "--ledger", led4, "--verdict"]
        rc9 = do_verdict(led4)
        ok9 = (rc9 == 2) and json.loads(rd(state_path(led4))).get("verdict") == "incomplete"
        say(u"案例9 出结论环节跨实例被阻断：%s" % (u"过" if ok9 else u"不合格"))
        bad += 0 if ok9 else 1

        # 案例10 改回本实例→十项齐→do_verdict 0 且身份卡 acceptance_passed=true；
        # 五表/定时未齐 active 仍 false；补齐后 refresh_state → active=true（闭环）
        raw = json.loads(rd(state_path(led4)))
        raw["instance_id"] = card4["instance_id"]
        raw["ledger_dir"] = os.path.abspath(led4)
        for iid in ITEM_IDS:
            if iid == "E10":
                raw["items"][iid] = {"status": "na", "evidence": "",
                                     "note": u"纯本地实例", "updated": now()}
            else:
                raw["items"][iid] = {"status": "pass", "evidence": u"证据-" + iid,
                                     "note": "", "updated": now()}
        wr(state_path(led4), json.dumps(raw, ensure_ascii=False, indent=2))
        rc10 = do_verdict(led4)
        c10 = json.loads(rd(im.card_path(led4)))
        ok10a = (rc10 == 0 and c10["state"]["acceptance_passed"] is True
                 and c10["state"]["active"] is False)
        c10["feishu"]["base_id"] = "bascnDEMO"
        for k in im.FIVE_TABLE_SLOTS:
            c10["feishu"]["tables"][k] = "tbl" + k
        c10["bindings_status"] = "complete"
        for k in im.REQUIRED_CRON_SLOTS:
            c10["cron"][k] = "job" + k
        wr(im.card_path(led4), json.dumps(c10, ensure_ascii=False, indent=2))
        _c, st10, _e = im.refresh_state(led4)
        ok10 = ok10a and st10["active"] is True
        say(u"案例10 本实例 PASS 写回身份卡→补五表定时后 active=true：%s"
            % (u"过" if ok10 else u"不合格"))
        bad += 0 if ok10 else 1
    finally:
        sys.argv = old_argv
        shutil.rmtree(d, ignore_errors=True)
        if old_localappdata is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old_localappdata

    say(u"-" * 48)
    say(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if bad == 0
                      else u"有 %d 项不通过" % bad))
    return 0 if bad == 0 else 2


def main():
    if "--rules" in sys.argv:
        say(u"=== 真机验收 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            say(u"%s  %s" % (k, v))
        say(u"")
        say(u"一句话：真机动作家长做，脚本只保证「没证据不能判过、不是本实例的档不认」。")
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()

    ledger = arg("--ledger", u"")
    if not ledger:
        say(u"缺 --ledger <台账目录>")
        return 3
    if "--init" in sys.argv:
        return do_init(ledger)
    if "--mark" in sys.argv:
        return do_mark(ledger)
    if "--verdict" in sys.argv:
        return do_verdict(ledger)
    say(u"没给动作：--init / --mark / --verdict")
    return 3


if __name__ == "__main__":
    sys.exit(main())