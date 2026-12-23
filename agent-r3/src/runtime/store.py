# -*- coding: utf-8 -*-
"""R3 运行态存储（VERSION R1）
统一管理 <台账>/_r3/ 下的目录、原子写、追加写、简易文件锁。
只写 _r3/ 内部；本模块永远不碰 R2 主数据文件。
"""
import os
import io
import sys
import json
import time
import errno

import r3common as C

VERSION = "R1"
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
    """快照来源文件指纹，用于验证整个 P2 影子会话未改 R2 主数据。"""
    names = [
        u"_实例身份卡.json", u"学生配置.json", u"知识图谱.csv",
        os.path.join(u"S卷-学期", u"错题库-S.csv"),
        os.path.join(u"D卷-假期", u"错题库-D.csv"),
        os.path.join(u"教材", u"教材页码对照表.md"),
        u"_跨窗转交单.md", u"_复测排期表.md", u"_共享层变更日志.md",
    ]
    fp = {}
    for n in names:
        p = os.path.join(ledger, n)
        if os.path.isfile(p):
            fp[n] = C.sha256_file(p)
    return fp