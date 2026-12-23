# -*- coding: utf-8 -*-
"""R3 状态模型加载与快照校验（VERSION R2）
只读：读 schemas/state-model-v1.json，对 V1 快照做结构校验。
不写任何文件。
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
R3_ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
if os.path.join(R3_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(R3_ROOT, "src"))

import r3common as C  # noqa: E402

VERSION = "R2"
SCHEMA_PATH = os.path.join(R3_ROOT, "schemas", "state-model-v1.json")

RULES = [
    ("M01", "状态模型 V1 契约只读自 schemas/state-model-v1.json，不在代码里另写一份实体表"),
    ("M02", "每个实体必填字段必须存在（derived 派生字段除外）；字符串不得为空白，数组字段允许空数组（如 daily_plan.tasks=[]）"),
    ("M03", "枚举值必须在契约枚举内；不合规记 warning 不丢数据（兼容 R2 历史值）"),
    ("M04", "主键唯一；重复主键记 error 并列出重复值"),
    ("M05", "记录编号、考卷编号等有 pattern 的字段按正则校验，不合规记 warning"),
    ("M06", "未知字段记 warning，不阻断；快照允许携带 R3 扩展字段"),
]


def load_model(path=None):
    p = path or SCHEMA_PATH
    model = C.read_json(p, None)
    if not isinstance(model, dict):
        raise RuntimeError(u"状态模型契约读不到或不是合法 JSON：%s" % p)
    return model


def entity_names(model):
    return list((model.get("entities") or {}).keys())


def field_meta(model, entity, field):
    ent = (model.get("entities") or {}).get(entity) or {}
    for f in ent.get("fields") or []:
        if f.get("name") == field:
            return f
    return None


def owner_of(model, entity, field):
    f = field_meta(model, entity, field)
    return (f or {}).get("owner")


def _enum_values(model, field):
    spec = field.get("enum")
    if spec is None:
        return None
    if isinstance(spec, list):
        return spec
    return (model.get("enums") or {}).get(spec)


def _is_empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, list) and len(v) == 0:
        return True
    return False


def _is_missing_required(field_meta, v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, list) and len(v) == 0 and field_meta.get("type") != "array":
        return True
    return False


def _pk_tuple(ent, item):
    pk = ent.get("primary_key")
    if isinstance(pk, list):
        return tuple(item.get(k) for k in pk)
    return item.get(pk)


def validate_snapshot(snapshot, model=None):
    model = model or load_model()
    errors = []
    warnings = []
    entities = snapshot.get("entities")
    if not isinstance(entities, dict):
        return {"ok": False, "errors": [u"快照缺少 entities 对象"], "warnings": [],
                "counts": {}}

    counts = {}
    for name, ent in (model.get("entities") or {}).items():
        items = entities.get(name)
        if items is None:
            errors.append(u"缺少实体：%s" % name)
            counts[name] = 0
            continue
        if not isinstance(items, list):
            errors.append(u"实体不是数组：%s" % name)
            counts[name] = 0
            continue
        counts[name] = len(items)
        fields = [f for f in (ent.get("fields") or []) if not f.get("derived")]
        known = set(f.get("name") for f in (ent.get("fields") or []))
        seen = set()
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(u"%s[%d] 不是对象" % (name, idx))
                continue
            pk = _pk_tuple(ent, item)
            if _is_empty(pk) or (isinstance(pk, tuple) and any(_is_empty(x) for x in pk)):
                errors.append(u"%s[%d] 缺主键 %s" % (name, idx, ent.get("primary_key")))
            else:
                if pk in seen:
                    errors.append(u"%s 主键重复：%s" % (name, pk))
                seen.add(pk)
            for f in fields:
                fn = f.get("name")
                v = item.get(fn)
                if f.get("required") and _is_missing_required(f, v):
                    errors.append(u"%s[%s] 缺必填字段 %s" % (name, pk, fn))
                    continue
                if _is_empty(v):
                    continue
                ev = _enum_values(model, f)
                if ev is not None:
                    if f.get("type") == "enum[]":
                        if not isinstance(v, list):
                            warnings.append(u"%s[%s].%s 应为枚举数组" % (name, pk, fn))
                        else:
                            for x in v:
                                if x not in ev:
                                    warnings.append(u"%s[%s].%s 非枚举值：%s" % (name, pk, fn, x))
                    elif v not in ev:
                        warnings.append(u"%s[%s].%s 非枚举值：%s" % (name, pk, fn, v))
                pat = f.get("pattern")
                if pat and isinstance(v, str):
                    try:
                        if not re.match(pat, v):
                            warnings.append(u"%s[%s].%s 不合编号格式：%s" % (name, pk, fn, v))
                    except Exception:
                        pass
            for k in item.keys():
                if k not in known and not k.startswith("_"):
                    warnings.append(u"%s[%s] 未知字段：%s" % (name, pk, k))
    for name in entities.keys():
        if name not in (model.get("entities") or {}):
            warnings.append(u"快照含契约外实体：%s" % name)
    return {"ok": len(errors) == 0, "errors": errors, "warnings": warnings, "counts": counts}


def run_selftest():
    ok = 0
    total = 3
    model = load_model()
    snap_ok = {
        "schema": model.get("schema"),
        "entities": dict((n, []) for n in entity_names(model)),
    }
    r1 = validate_snapshot(snap_ok, model)
    print(u"案例1 空快照结构合法（仅检查实体齐）：%s" % (u"过" if r1["ok"] else u"不合格"))
    ok += 1 if r1["ok"] else 0

    # 学生档案必填缺一
    snap_bad = {
        "schema": model.get("schema"),
        "entities": dict((n, []) for n in entity_names(model)),
    }
    snap_bad["entities"]["student_profile"] = [{"student_id": "EDU-1a2b3c4d"}]
    r2 = validate_snapshot(snap_bad, model)
    hit = any((u"缺必填字段" in e) for e in r2["errors"])
    print(u"案例2 缺必填字段被报错：%s" % (u"过" if (not r2["ok"] and hit) else u"不合格"))
    ok += 1 if (not r2["ok"] and hit) else 0

    # 枚举不合规是 warning 不是 error
    snap_w = {
        "schema": model.get("schema"),
        "entities": dict((n, []) for n in entity_names(model)),
    }
    snap_w["entities"]["subject"] = [
        {"subject_code": "CHN", "name": u"语文", "is_major": True, "sort_order": 1},
    ]
    r3 = validate_snapshot(snap_w, model)
    print(u"案例3 合法科目通过校验：%s" % (u"过" if r3["ok"] else u"不合格"))
    ok += 1 if r3["ok"] else 0

    print(u"-" * 44)
    print(u"结论：%s" % (u"全部通过（%d/%d）" % (total, total) if ok == total else u"有 %d 项不通过" % (total - ok)))
    return 0 if ok == total else 1


def main():
    if "--rules" in sys.argv:
        print(u"=== 状态模型校验 %s · 规则 ===" % VERSION)
        for k, v in RULES:
            print(u"%s  %s" % (k, v))
        return 0
    if "--selftest" in sys.argv:
        return run_selftest()
    print(u"用法：python agent-r3/src/state/model.py --rules | --selftest")
    return 0


if __name__ == "__main__":
    sys.exit(main())