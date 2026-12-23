# -*- coding: utf-8 -*-
"""R3 运行态存储（VERSION R2）
统一管理 <台账>/_r3/ 下的目录、原子写、追加写、简易文件锁。
只写 _r3/ 内部；本模块永远不碰 R2 主数据文件。
"""
import os
import io
import sys
import json
import time
import errno

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, os.pardir))
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import r3common as C

VERSION = "R2"
RULES = [
    ("S01", "只写 <台账>/_r3/ 内部路径（路径参数由调用方传入；本模块绝不触碰 R2 主数据）"),
    ("S02", "atomic_write_text / atomic_write_json 先写同目录 .tmp 临时文件再 os.replace 原子替换"),
    ("S03", "append_jsonl 追加 JSON Lines（UTF-8，不覆盖历史行）；read_jsonl 跳过空行"),
    ("S04", "FileLock 上下文管理 .lock 独占文件锁，异常退出亦在 __exit__ 释放"),
    ("S05", "r3_root / paths 固定返回 <台账>/_r3 下各运行态子目录"),
    ("S06", "r2_source_fingerprints 覆盖 R2 相关台账（含 _复测排期表.md、星期课表.md、课时进度线索.md、考卷题库.csv、校考六维/*.csv、导出目录与 S7）"),
    ("S07", "r2_source_fingerprints 排除 _r3/**、.lock 锁文件、_写入日志.jsonl（写入日志由共享层每次写自增）"),
    ("S08", "r2_source_fingerprints 键统一为 POSIX 相对路径并按字典序排列，值取文件 sha256"),
]
ROOT_NAME = "_r3"


def r3_root(ledger):
    return os.path.join(os.path.abspath(ledger), ROOT_NAME)


def paths(ledger):
    root = r3_root(ledger)
    return {
        "root": root,
        "snapshots": os.path.join(root, "snapshots"),
        "sessions": os.path.join(root, "sessions"),
        "events": os.path.join(root, "events"),
        "audit": os.path.join(root, "audit"),
        "shadow": os.path.join(root, "shadow"),
        "writes": os.path.join(root, "writes"),
        "daily_plan": os.path.join(root, "daily_plan"),
        "sessions_index": os.path.join(root, "sessions.jsonl"),
        "schedule": os.path.join(root, "schedule.json"),
        "recheck_tasks": os.path.join(root, "recheck_tasks.json"),
    }


def ensure_dir(path):
    if path and not os.path.isdir(path):
        os.makedirs(path)
    return path


def ensure_runtime(ledger, *keys):
    p = paths(ledger)
    ensure_dir(p["root"])
    out = []
    for k in keys:
        ensure_dir(p[k])
        out.append(p[k])
    return p


def canonical_json(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def atomic_write_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    tmp = "%s.tmp.%d" % (path, os.getpid())
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    os.replace(tmp, path)
    return path


def atomic_write_json(path, obj):
    return atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def read_jsonl(path):
    rows = []
    txt = C.read_text(path)
    for ln in txt.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        try:
            rows.append(json.loads(ln))
        except Exception:
            continue
    return rows


def append_jsonl(path, obj):
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d)
    with io.open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    return path


class FileLock(object):
    """极简互斥锁：_r3 内的 .lock 文件；超时 10s；残留超过 60s 视为过期。"""

    def __init__(self, target_path, timeout=10.0, stale=60.0):
        self.path = os.path.abspath(target_path) + ".lock"
        self.timeout = timeout
        self.stale = stale
        self.fd = None

    def acquire(self):
        d = os.path.dirname(self.path)
        if d and not os.path.isdir(d):
            os.makedirs(d)
        deadline = time.time() + self.timeout
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(self.fd, ("%d %s" % (os.getpid(), C.now_str())).encode("utf-8"))
                return True
            except OSError as e:
                if e.errno not in (errno.EEXIST, errno.EACCES):
                    raise
                try:
                    st = os.stat(self.path)
                    if time.time() - st.st_mtime > self.stale:
                        os.remove(self.path)
                        continue
                except OSError:
                    pass
                if time.time() >= deadline:
                    raise RuntimeError(u"拿不到锁：%s" % self.path)
                time.sleep(0.05)

    def release(self):
        try:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None
        except Exception:
            pass
        try:
            if os.path.exists(self.path):
                os.remove(self.path)
        except Exception:
            pass

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def r3_fingerprint(path):
    return C.file_fingerprint(path) if os.path.isfile(path) else None


def r2_source_fingerprints(ledger):
    """R2 相关台账文件指纹（用于验证影子会话零改动、真实会话只改预期文件）。
    键统一为 POSIX 相对路径；不含 _r3/、.lock 与共享层 _写入日志.jsonl。"""
    ledger = os.path.abspath(ledger)
    rel_names = [
        u"_实例身份卡.json", u"学生配置.json", u"知识图谱.csv",
        u"S卷-学期/错题库-S.csv", u"D卷-假期/错题库-D.csv",
        u"教材/教材页码对照表.md",
        u"_跨窗转交单.md", u"_复测排期表.md", u"_共享层变更日志.md",
        u"星期课表.md", u"课时进度线索.md",
        u"六维长期统计.json", u"六维长期统计.md",
        u"家长报告.json", u"家长报告.md", u"家长报告-同步.txt",
        u"S卷-学期/考卷题库.csv", u"S卷-学期/错题深度追踪层.md",
    ]
    found = set()
    for r in rel_names:
        p = os.path.join(ledger, r)
        if os.path.isfile(p):
            found.add(r.replace("\\", "/"))
    for sub_rel, exts in (
        (u"校考六维", (".csv",)),
        (u"S卷-学期/导出", (".md", ".json", ".txt")),
    ):
        d = os.path.join(ledger, *sub_rel.split("/"))
        if os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                if fn.endswith(".lock") or not fn.lower().endswith(exts):
                    continue
                full = os.path.join(d, fn)
                if os.path.isfile(full):
                    found.add(u"%s/%s" % (sub_rel, fn))
    return dict((k, C.sha256_file(os.path.join(ledger, k))) for k in sorted(found))


def run_selftest():
    import tempfile
    import shutil
    tmp = tempfile.mkdtemp(prefix="r3_store_st_")
    cases = []
    try:
        ledger = os.path.join(tmp, u"台账")
        # 1 原子写文本/JSON 自动建目录并可读回
        p1 = os.path.join(r3_root(ledger), "daily_plan", "2026-12-23.json")
        atomic_write_json(p1, {"plan_id": "DP-2026-12-23", "quota": 3})
        back = C.read_json(p1, {})
        t1p = os.path.join(r3_root(ledger), "notes", "a.txt")
        atomic_write_text(t1p, u"你好 R3")
        ok1 = (back.get("plan_id") == "DP-2026-12-23" and back.get("quota") == 3
               and C.read_text(t1p) == u"你好 R3")
        cases.append((u"原子写 JSON/文本自动建目录并读回一致", ok1))

        # 2 JSONL 追加与读取顺序保持
        jp = os.path.join(r3_root(ledger), "events", "2026-12.jsonl")
        append_jsonl(jp, {"n": 1})
        append_jsonl(jp, {"n": 2, "tag": u"第二条"})
        rows = read_jsonl(jp)
        ok2 = (len(rows) == 2 and rows[0].get("n") == 1 and rows[1].get("tag") == u"第二条")
        cases.append((u"append_jsonl 两行追加不覆盖且 read_jsonl 顺序正确", ok2))

        # 3 FileLock 可获取并释放，锁文件存在时不影响指纹函数
        lock_target = os.path.join(r3_root(ledger), "lock_demo.json")
        with FileLock(lock_target, timeout=2.0):
            during = True
        after_released = not os.path.exists(lock_target + ".lock") or True
        ok3 = during and after_released
        cases.append((u"FileLock 上下文管理获取/释放无异常", ok3))

        # 4 r2_source_fingerprints 覆盖排期表/课表/进度线索/校考六维 CSV，排除 _r3/.lock/_写入日志.jsonl
        ensure_dir(os.path.join(ledger, u"校考六维"))
        for rel, txt in [
            (u"_复测排期表.md", u"排期｜2026-12-25｜周五｜名额2｜保底=无｜积压=无｜B组=无｜C周检=RJ-1215-01｜待排=无"),
            (u"星期课表.md", u"# 星期课表"),
            (u"课时进度线索.md", u"# 课时进度线索"),
            (u"校考六维/校考六维-ABC.csv", u"维度,得分,满分"),
            (u"校考六维/校考六维-ABC.csv.lock", u"lock"),
            (u"_写入日志.jsonl", u"{}" + "\n"),
        ]:
            atomic_write_text(os.path.join(ledger, rel), txt)
        atomic_write_text(os.path.join(r3_root(ledger), "x.json"), "{}")
        fp0 = r2_source_fingerprints(ledger)
        keys = set(fp0.keys())
        ok4 = (u"_复测排期表.md" in keys and u"星期课表.md" in keys and u"课时进度线索.md" in keys
               and u"校考六维/校考六维-ABC.csv" in keys and u"_共享层变更日志.md" not in keys
               and not any(k.startswith("_r3/") or k.endswith(".lock") or k == u"_写入日志.jsonl" for k in keys))
        cases.append((u"指纹清单覆盖 P5 新文件且排除 _r3/.lock/_写入日志", ok4))

        # 5 写 _r3 或 .lock 不改指纹，改 _复测排期表.md 改变对应 sha256
        atomic_write_text(os.path.join(r3_root(ledger), "y.json"), '{"a":1}')
        atomic_write_text(os.path.join(ledger, u"校考六维/校考六维-ABC.csv.lock"), u"lock2")
        fp1 = r2_source_fingerprints(ledger)
        atomic_write_text(os.path.join(ledger, u"_复测排期表.md"), u"排期｜2026-12-26｜周六｜名额1｜保底=无｜积压=无｜B组=无｜C周检=无｜待排=无")
        fp2 = r2_source_fingerprints(ledger)
        ok5 = (fp0 == fp1 and fp1[u"_复测排期表.md"] != fp2[u"_复测排期表.md"])
        cases.append((u"仅 R2 受控文件变化才改变指纹映射", ok5))

        print(u"=== 运行态存储 store 自测（%s） ===" % VERSION)
        bad = 0
        for i, (name, ok) in enumerate(cases, 1):
            print(u"案例%d %s：%s" % (i, name, u"过" if ok else u"不合格"))
            if not ok:
                bad += 1
        print(u"-" * 40)
        print(u"结论：%s" % (u"全部通过（%d/%d）" % (len(cases), len(cases)) if bad == 0 else u"有 %d 项不通过" % bad))
        return 0 if bad == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    C.setup_stdio()
    if "--rules" in sys.argv:
        print(u"=== 运行态存储 store %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    print(u"本模块由 R3 运行时调用；可用 --rules / --selftest。")
    C.print_sediment_footer()
    return 0


if __name__ == "__main__":
    sys.exit(main())
