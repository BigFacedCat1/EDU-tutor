# -*- coding: utf-8 -*-
"""edu-tutor 共享层写入器（单一写入器 · 真实文件锁 · 原子写）
VERSION: R2（R2.9.22：写入前身份门经 实例校验.validate 追加槽位表名复核——身份卡里
              槽位登记的契约表名与五表契约不一致时拒绝写入，退 5，防错槽静默污染）

它解决什么：
  六个窗口不共享上下文，只共享文件。原来靠「改 _写入锁.md 那张表」来表示谁在写，
  这是经典 TOCTOU 竞态：两个窗可能同时读到「空闲」，然后同时开始写，谁都没错、
  数据却被吃掉一行。那不是锁，是公告板。

  本脚本把写入收敛成一个入口，锁是操作系统给的真锁，不是文档里的字：
    · 锁       ：Windows 用 msvcrt.locking，Linux/mac 用 fcntl.flock，锁的是
                 目标文件旁边的 .lock 文件，进程退出自动释放（不会留死锁）。
    · 锁内读改写：拿锁 → 读原文件 → 改 → 写临时文件 → os.replace 原子替换 →
                 放锁。检查和使用之间不存在空档。
    · 追加日志：每次成功写入往 _写入日志.jsonl 追一行（时间、窗口、文件、动作、
                 字节数、写入后 sha256 前 12 位），事后能追到是谁改的。
    · 指纹校验：日志里的 sha 与文件实际 sha 不符 → 说明有人在锁外直接改了文件，
                 下次 --status 立刻发现。

诚实的边界（必须一起读）：
  走本脚本的写入＝真互斥、真原子、可审计。
  绕过本脚本、直接用编辑器或对话框写文件＝锁不生效。
  也就是说：这是「单一写入器」而不是「文件系统级权限隔离」；对外定性一律写作
  「协作约定，非技术隔离」。技术拦不住任何一窗直接写盘，能保证的是「按单一入口
  写就绝不丢数据，且写了都留痕」。脚本查不到的绕过写入，用 --status 的指纹比对发现。

用法（在台账所在目录里跑；台账不在当前目录就加 --ledger 指过去）：
  python scripts\\共享层写入.py --file "学情台账/_共享层变更日志.md" --append-line "窗3｜新增 2 行" --who 窗3
  python scripts\\共享层写入.py --ledger "D:\\学情台账根" --file "_共享层变更日志.md" --append-line "…" --who 窗3
  python scripts\\共享层写入.py --file "学情台账/错题轻量层.csv" --read
  python scripts\\共享层写入.py --file "..." --replace-old "旧文本" --new "新文本" --who 窗4
  python scripts\\共享层写入.py --file "..." --append-line "..." --who 窗2 --timeout 10 --dry-run
  python scripts\\共享层写入.py --status            # 看锁占用与指纹是否被绕过改动
  python scripts\\共享层写入.py --rules
  python scripts\\共享层写入.py --selftest

文件放哪：代码在技能目录，数据在包外。写入日志 `_写入日志.jsonl` 落在台账根（--ledger 或当前目录），
不写进技能目录——技能目录会被覆盖升级，日志写在里面等于每次升级清空。

退出码：0 成功／2 锁被占或超时（可重试）／3 参数错／4 目标不存在（--read 除外）／5 身份不符拒绝写入／6 权限拒绝（环境问题，先改目录权限再重试）
"""
import io, os, sys, json, time, hashlib, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

VERSION = "R2"
DEFAULT_TIMEOUT = 8.0      # 等锁秒数，超时即返回「被占」而不是硬等
LOG_NAME = u"_写入日志.jsonl"

RULES = [
    ("W01", "单一写入器：共享层写入一律走本脚本，不直接改文件；这是唯一能保证互斥的入口"),
    ("W02", "锁用操作系统的真锁（msvcrt/fcntl），锁的是 .lock 伴随文件；进程退出自动释放，不留死锁"),
    ("W03", "拿锁后立刻做「读-改-写-原子替换」，检查与写入之间不留空档，杜绝两窗同读「空闲」再同写"),
    ("W04", "原子替换：先写同目录临时文件再 os.replace，断电或异常不会留下半截文件"),
    ("W05", "每次成功写入追加一行到 _写入日志.jsonl，含时间、窗口、文件、动作、字节、写入后 sha256 前 12 位"),
    ("W06", "指纹可比：--status 比对日志里的 sha 与文件实际 sha，不符即报「有人绕过脚本改了文件」"),
    ("W07", "诚实边界：绕过本脚本直接写文件，锁不生效；本机制是单一写入器，不是文件系统权限隔离——定性一律写「协作约定，非技术隔离」"),
    ("W08", "超时不算失败数据：拿不到锁返回退出码 2 并说明谁在写，调用方稍后重试，不许盲写第二遍"),
    ("W09", "写入前身份门：台账根有身份卡就核对实例与路径，不符返回退出码 5 拒绝写入；无卡的旧台账放行"),
    ("W10", "权限异常不裸抛：拿锁/写盘遇 PermissionError，友好提示并返回退出码 6；Linux·mac 真正闸门是目录权限/ACL，文件只读位（chmod 444）挡不住 os.replace"),
    ("W11", "R2：写入前身份门同时核槽位表名——身份卡 feishu.table_names 与五表契约 table_slots 不一致即退 5 拒写（错槽绑定不许静默落数据）"),
]

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
# 台账根：默认当前目录，可用 --ledger 指定。日志与文件解析都挂在这里——
# 技能目录只放代码，数据（含写入日志）一律在包外，覆盖升级冲不掉。
LEDGER = os.getcwd()


def arg(name, default=None):
    for i, a in enumerate(sys.argv):
        if a == name:
            if i + 1 < len(sys.argv):
                return sys.argv[i + 1]
            return ""
    return default


def say(msg=u""):
    print(msg)
    sys.stdout.flush()


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def rd_text(p):
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            with io.open(p, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except FileNotFoundError:
            return ""
    return ""


def sha12(p):
    h = hashlib.sha256()
    try:
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
    except Exception:
        return u""
    return h.hexdigest()[:12]


# ---------------- 真实文件锁 ----------------
class FileLock(object):
    """跨平台排他锁。锁的是 <target>.lock，进程退出由系统释放。"""

    def __init__(self, target, timeout=DEFAULT_TIMEOUT):
        self.path = target + ".lock"
        self.timeout = timeout
        self.fh = None

    def acquire(self):
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        self.fh = open(self.path, "a+b")
        deadline = time.time() + self.timeout
        backoff = 0.05
        while True:
            try:
                self._try_lock()
                return True
            except (IOError, OSError):
                if time.time() >= deadline:
                    return False
                time.sleep(backoff)
                backoff = min(backoff * 2, 0.4)

    def _try_lock(self):
        if os.name == "nt":
            import msvcrt
            self.fh.seek(0)
            msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def release(self):
        if not self.fh:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self.fh.close()
        except Exception:
            pass
        self.fh = None

    def holder(self):
        """尽力读出谁在写（锁文件内容由持有者写入一行说明）。"""
        try:
            with io.open(self.path, "r", encoding="utf-8", errors="replace") as f:
                t = f.read().strip()
            return t.split("\n")[-1] if t else u""
        except Exception:
            return u""


def write_holder(lock, who, what):
    try:
        with open(lock.path, "wb") as f:
            f.write((u"%s｜%s｜%s\n" % (now(), who, what)).encode("utf-8"))
    except Exception:
        pass


def atomic_write(target, text):
    """同目录临时文件 + os.replace，保证不会出现半截文件。"""
    d = os.path.dirname(target) or "."
    tmp = os.path.join(d, u".tmp_%d_%s" % (os.getpid(), os.path.basename(target)))
    with io.open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, target)


def log_write(target, who, action, nbytes, after_sha):
    row = {
        "ts": now(),
        "who": who or u"未署名",
        "file": os.path.relpath(target, LEDGER).replace("\\", "/"),
        "action": action,
        "bytes": nbytes,
        "sha12": after_sha,
        "ver": VERSION,
    }
    p = os.path.join(LEDGER, LOG_NAME)
    try:
        with io.open(p, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ---------------- 动作 ----------------
def instance_gate():
    """写入前身份门（R2.9.0，P0-2）。台账根有身份卡才核对：
    卡内 ledger_dir 与当前 LEDGER 不符即拒绝写入。无卡（R2.9.0 之前的旧台账）放行，
    不强迫老用户先补卡。身份门异常不许变成「硬阻断所有写入」，如实说明并跳过。"""
    try:
        import importlib
        m = importlib.import_module(u"实例校验")
        cp = os.path.join(LEDGER, m.CARD_NAME)
        if not os.path.exists(cp):
            return True, u""
        card = json.loads(rd_text(cp))
        ok, probs = m.validate(card, u"", LEDGER)
        return ok, (u"；".join(probs[:2]))
    except Exception as e:
        return True, u"身份门跳过（%s）" % e


def permission_failed(target, err):
    """权限错误统一收口：不裸抛 Traceback，给可执行提示并返回规范退出码 6。"""
    say(u"[权限拒绝] 系统不让写这个位置：%s" % err)
    say(u"           这不是数据错误、也不是参数错：本进程对目标目录没有写权限，本次没写、原文件完好。")
    say(u"           Linux/mac 上真正的闸门是「目录权限/ACL」——文件只读位（chmod 444）挡不住 os.replace，")
    say(u"           因为替换是目录级操作；要拦写得把目录设为只读（chmod 555）或配 ACL。")
    say(u"           先在系统规则窗核对目录权限、或换到可写目录，改好再重跑；原样重跑不会成功。")
    return 6


def do_read(target):
    if not os.path.exists(target):
        say(u"[停] 目标不存在：%s" % target)
        return 4
    text = rd_text(target)
    sys.stdout.write(text)
    return 0


def do_write(target, who, action, transform, dry):
    _gok, _gmsg = instance_gate()
    if not _gok:
        say(u"[身份不符] 本次写入已拒绝：%s" % _gmsg)
        say(u"           先在系统窗核对实例身份，不许把数据写进别的目录。")
        return 5
    lock = FileLock(target)
    try:
        if not lock.acquire():
            holder = lock.holder()
            say(u"[锁被占] %s 正被写入%s" % (os.path.basename(target),
                                       (u"（%s）" % holder) if holder else u""))
            say(u"         这不是数据错误：本次没写、原文件完好。等一会儿重跑同一条命令即可。")
            say(u"         禁止绕过本脚本直接改文件——那样锁就不生效了（第 33 条）。")
            return 2
        write_holder(lock, who or u"未署名", action)
        before = rd_text(target) if os.path.exists(target) else u""
        before_sha = sha12(target) if os.path.exists(target) else u""
        after = transform(before)
        if after == before:
            say(u"[未改动] 内容与原文相同，没有写盘。")
            return 0
        nbytes = len(after.encode("utf-8"))
        if dry:
            say(u"[预演] 会写 %d 字节到 %s（原 %d 字节），未真写。"
                % (nbytes, os.path.basename(target), len(before.encode("utf-8"))))
            return 0
        atomic_write(target, after)
        after_sha = sha12(target)
        log_write(target, who, action, nbytes, after_sha)
        say(u"[已写] %s｜%s｜%d 字节｜sha12 %s" % (os.path.basename(target), action, nbytes, after_sha))
        say(u"       写前 sha12 %s → 写后 %s" % (before_sha or u"—", after_sha))
        return 0
    except PermissionError as e:
        return permission_failed(target, e)
    finally:
        lock.release()


def status():
    logp = os.path.join(LEDGER, LOG_NAME)
    rows = []
    if os.path.exists(logp):
        for ln in rd_text(logp).split("\n"):
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except Exception:
                continue
    say(u"=== 共享层写入状态（%s）===" % VERSION)
    say(u"写入日志：%s" % (u"有，%d 条" % len(rows) if rows else u"还没有（从未走脚本写过）"))
    if rows:
        last_by_file = {}
        for r in rows:
            last_by_file[r.get("file")] = r
        say(u"")
        say(u"最近一次按文件（含指纹比对）：")
        drift = 0
        for f, r in sorted(last_by_file.items()):
            full = os.path.join(LEDGER, *f.split("/"))
            cur = sha12(full) if os.path.exists(full) else u"（文件已不存在）"
            same = (cur == r.get("sha12"))
            if not same:
                drift += 1
            say(u"  %-40s %s  日志 %s / 现在 %s"
                % (f, u"一致" if same else u"已被绕过脚本改动", r.get("sha12"), cur))
        say(u"")
        if drift:
            say(u"警告：%d 个文件在脚本之外被改过。可能是有人直接编辑，也可能是别的工具写的。" % drift)
            say(u"      这不会损坏数据，但本次改动的「互斥保证」对这几次不成立（第 33 条 W07）。")
        else:
            say(u"结论：所有已记录文件都与日志指纹一致，写入可追溯到具体窗口。")
    # 现存锁文件
    locks = []
    for base, dirs, files in os.walk(LEDGER):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for fn in files:
            if fn.endswith(".lock"):
                locks.append(os.path.join(base, fn))
    say(u"")
    say(u"现存 .lock 文件：%d 个%s" % (len(locks), u"（进程退出会自动释放，残留不影响下次拿锁）" if locks else u""))
    say(u"")
    say(u"提醒：本脚本保证「走它的写入」互斥且原子；绕过脚本直接写文件，锁不生效。")
    return 0


def run_selftest():
    say(u"=== 共享层写入 回归集（%s）===" % VERSION)
    import tempfile
    ok1 = ok2 = ok3 = ok4 = False
    d = tempfile.mkdtemp(prefix="edu_lock_")
    t = os.path.join(d, u"样例.md")

    # 案例1 加锁后内容可写、可读
    lock = FileLock(t, timeout=2)
    if lock.acquire():
        write_holder(lock, u"窗3", u"测试")
        atomic_write(t, u"第一行\n")
        lock.release()
        ok1 = (rd_text(t) == u"第一行\n")
    say(u"案例1 加锁写入并读回一致：%s" % (u"过" if ok1 else u"不合格"))

    # 案例2 原子写不产生临时文件残留
    left = [f for f in os.listdir(d) if f.startswith(".tmp_")]
    ok2 = not left
    say(u"案例2 原子写无临时文件残留：%s%s" % (u"过" if ok2 else u"不合格",
                                        u"" if ok2 else u"（残留 %d）" % len(left)))

    # 案例3 锁互斥：另一把锁在持有期间拿不到
    l1 = FileLock(t, timeout=1)
    got1 = l1.acquire()
    l2 = FileLock(t, timeout=0.4)
    got2 = l2.acquire()
    if got2:
        l2.release()
    ok3 = got1 and (not got2)
    l1.release()
    say(u"案例3 持锁期间第二把锁拿不到（真互斥）：%s" % (u"过" if ok3 else u"不合格"))

    # 案例4 释放后可以再次拿到
    l3 = FileLock(t, timeout=2)
    ok4 = l3.acquire()
    if ok4:
        l3.release()
    say(u"案例4 释放后可再次获取：%s" % (u"过" if ok4 else u"不合格"))

    # 案例5 身份门：无卡放行；卡内路径不符必须拒绝
    global LEDGER
    _old_led = LEDGER
    LEDGER = d
    ok5a, _ = instance_gate()
    import importlib
    _m = importlib.import_module(u"实例校验")
    _card5, _ = _m.ensure_card(d, d)
    _card5["ledger_dir"] = os.path.join(d, u"别的地方")
    with io.open(os.path.join(d, _m.CARD_NAME), "w", encoding="utf-8", newline="") as _f5:
        json.dump(_card5, _f5, ensure_ascii=False)
    ok5b, _msg5 = instance_gate()
    LEDGER = _old_led
    ok5 = ok5a and (not ok5b)
    say(u"案例5 身份门路径不符拒绝写入：%s" % (u"过" if ok5 else u"不合格"))

    # 案例6 权限错误不裸抛：PermissionError 被捕获、返回退出码 6（不出现 Traceback）
    d6 = os.path.join(d, u"权限子目录")
    os.makedirs(d6)
    _old_led6 = LEDGER
    LEDGER = d6
    _modself = sys.modules[__name__]
    _orig_lock_cls = _modself.FileLock

    class _BoomLock(FileLock):
        def acquire(self):
            raise PermissionError(13, u"Permission denied")

        def release(self):
            self.fh = None

    _modself.FileLock = _BoomLock
    rc6 = do_write(os.path.join(d6, u"x.md"), u"窗3", u"测试",
                   lambda b: b + u"一行\n", False)
    _modself.FileLock = _orig_lock_cls
    ok6 = (rc6 == 6)

    # 非 Windows：真实只读目录（chmod 555）端到端验证
    if os.name != "nt":
        ro = os.path.join(d6, u"只读目录")
        os.makedirs(ro)
        os.chmod(ro, 0o555)
        rc_real = do_write(os.path.join(ro, u"y.md"), u"窗3", u"测试",
                           lambda b: b + u"二行\n", False)
        os.chmod(ro, 0o755)
        ok6 = ok6 and (rc_real == 6)
    LEDGER = _old_led6
    say(u"案例6 权限异常优雅捕获返回退出码6：%s" % (u"过" if ok6 else u"不合格"))

    # 案例7（R2 写入侧槽位复核）：身份卡槽位表名与契约不符 → 写入退 5；改回一致 → 退 0
    _old_led7 = LEDGER
    LEDGER = d
    _c7 = json.loads(rd_text(os.path.join(d, _m.CARD_NAME)))
    _c7["ledger_dir"] = os.path.abspath(d)
    for _k in _m.FIVE_TABLE_SLOTS:
        _c7.setdefault("feishu", {}).setdefault("tables", {})[_k] = u"tbl" + _k
    _c7["feishu"]["base_id"] = u"baseX"
    _c7["feishu"]["table_names"] = dict((k, _m.slot_map(_m.load_contract()[0])[0][k]["name"])
                                        for k in _m.FIVE_TABLE_SLOTS)
    _c7["feishu"]["table_names"][u"校考"] = u"错题轻量登记层"
    _c7["bindings_status"] = "complete"
    with io.open(os.path.join(d, _m.CARD_NAME), "w", encoding="utf-8", newline="") as _f7:
        json.dump(_c7, _f7, ensure_ascii=False)
    rc7a = do_write(os.path.join(d, u"slot.md"), u"窗3", u"测试", lambda b: b + u"一\n", False)
    _c7["feishu"]["table_names"][u"校考"] = u"考卷题库"
    with io.open(os.path.join(d, _m.CARD_NAME), "w", encoding="utf-8", newline="") as _f7:
        json.dump(_c7, _f7, ensure_ascii=False)
    rc7b = do_write(os.path.join(d, u"slot.md"), u"窗3", u"测试", lambda b: b + u"一\n", False)
    LEDGER = _old_led7
    ok7 = (rc7a == 5 and rc7b == 0)
    say(u"案例7 写入侧槽位表名不符退5、一致退0：%s（%s/%s）"
        % (u"过" if ok7 else u"不合格", rc7a, rc7b))

    try:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass
    return 0 if (ok1 and ok2 and ok3 and ok4 and ok5 and ok6 and ok7) else 1


def main():
    global LEDGER
    _led = arg("--ledger")
    if _led:
        LEDGER = os.path.abspath(_led)

    if "--rules" in sys.argv:
        say(u"=== 共享层写入器 %s 规则清单 ===" % VERSION)
        for k, v in RULES:
            say(u"%s  %s" % (k, v))
        say(u"")
        say(u"一句话：走本脚本＝真互斥；绕过本脚本＝锁不生效，只能靠协作约定。")
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    if "--status" in sys.argv:
        return status()

    rel = arg("--file")
    if not rel:
        say(u"缺 --file。用法见文件头，或跑 --rules。")
        return 3
    target = rel if os.path.isabs(rel) else os.path.join(LEDGER, *rel.replace("\\", "/").split("/"))

    if "--read" in sys.argv:
        return do_read(target)

    who = arg("--who", u"")
    timeout = arg("--timeout", "")
    dry = "--dry-run" in sys.argv
    append_line = arg("--append-line")
    old = arg("--replace-old")
    new = arg("--new")

    if append_line is None and old is None:
        say(u"要么 --append-line 追加一行，要么 --replace-old/--new 替换，要么 --read。")
        return 3

    lock_timeout = DEFAULT_TIMEOUT
    if timeout:
        try:
            lock_timeout = float(timeout)
        except Exception:
            pass

    if append_line is not None:
        def _tf(before):
            if before and not before.endswith("\n"):
                before += "\n"
            return before + append_line + "\n"
        _gok2, _gmsg2 = instance_gate()
        if not _gok2:
            say(u"[身份不符] 本次写入已拒绝：%s" % _gmsg2)
            return 5
        lock_holder = FileLock(target, timeout=lock_timeout)
        # 复用 do_write 的逻辑，但允许自定义超时
        try:
            if not lock_holder.acquire():
                say(u"[锁被占] %s 正被写入%s" % (os.path.basename(target),
                                           (u"（%s）" % lock_holder.holder()) if lock_holder.holder() else u""))
                say(u"         本次没写、原文件完好。稍后重跑同一条命令即可；禁止绕过脚本直接改。")
                return 2
            write_holder(lock_holder, who or u"未署名", u"追加一行")
            before = rd_text(target) if os.path.exists(target) else u""
            before_sha = sha12(target) if os.path.exists(target) else u""
            after = _tf(before)
            nbytes = len(after.encode("utf-8"))
            if dry:
                say(u"[预演] 会追加到 %s，写入后 %d 字节，未真写。" % (os.path.basename(target), nbytes))
                return 0
            atomic_write(target, after)
            after_sha = sha12(target)
            log_write(target, who, u"追加一行", nbytes, after_sha)
            say(u"[已写] %s｜追加一行｜%d 字节｜sha12 %s" % (os.path.basename(target), nbytes, after_sha))
            say(u"       写前 sha12 %s → 写后 %s" % (before_sha or u"—", after_sha))
            return 0
        except PermissionError as e:
            return permission_failed(target, e)
        finally:
            lock_holder.release()

    if old is None or new is None:
        say(u"--replace-old 与 --new 必须成对给。")
        return 3

    def _tr(before):
        if old not in before:
            return before
        return before.replace(old, new, 1)

    return do_write(target, who, u"替换一处", _tr, dry)


if __name__ == "__main__":
    sys.exit(main())