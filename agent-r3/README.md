# R3 智能体线（agent-r3）

> 仓库内独立目录。**只读参考** R2.9.39（`SKILL.md`、`scripts/`、`assets/`、`packs/`），不改动 R2 任何文件；不提交、不推送，待审阅。
>
> 当前阶段：**P3.1（AG-INDEX 转交单建单，按 R2 收敛）+ P3 首期 + P2 影子模式 + P1 只读原型** 均保留并通过回归。

## 1. 这是什么

R2.9.39 是「窗口 1–6 各自执行 + 共享层脚本串行写」的确定性流水线。R3 在不推翻 R2 的前提下，引入**总控（ORCH）+ 六个子 Agent + 状态库 V1 + 受控工具层 + 轻量调度器**：先影子跑、再逐窗接管。

- **P1（已完成）**：状态契约、R2→V1 快照迁移、只读查询、只读工具封装、回归自测。
- **P2（已完成）**：权限门（字段级属主 + 状态机）、网关 GW、影子产物目录 `_r3/shadow/`、学习会话、事件日志、审计哈希链、调度任务表（幂等/优先级/失败重试）、六角色影子会话总控循环、影子对拍。
- **P3（已完成）**：真实写入白名单 —— AG-DAILY 复测结果回写 `error_item`（17 列错题 CSV）与 AG-INDEX 转交单认领/结案；必须经网关权限门（P10/P11/P12）并走 R2 `scripts/共享层写入.py`。
- **P3.1（当前）**：补齐 AG-INDEX 窗口 1 真实写入 —— 仅转交单建单（自动续号 `T-####` 插入未结表、默认待认领、同 `dedupe_key` 防重）。按 R2 SKILL 第 30 条「窗口 1 不写教学台账（唯一例外转交单）」，AG-INDEX 新错题初始录入（`error_item create`）一律 P10 拒绝，不开放。
- **P3/P3.1 硬边界**：真实写入只开放上述白名单，其余仍 P10 拒绝；R2 只读文件在真实会话前后做指纹校验，只允许本次预期目标文件（含 `_共享层变更日志.md`）变化；不改 R2 脚本本身。

## 2. 目录结构

```
agent-r3/
├── README.md
├── docs/
│   ├── R3.0-智能体总体设计.md        设计总稿（含 D1–D10、P0–P6 计划、P2/P3/P3.1 落地对照）
│   └── 决策记录-D1-D10.md            十项决策与 P2/P3/P3.1 落地记录
├── schemas/
│   ├── state-model-v1.json           机读契约（version 1.1.0：14 实体/19 关系/状态机/字段 writers）
│   └── state-model-v1.md             人读说明（含 P3/P3.1 说明）
├── src/
│   ├── r3common.py                   公共工具（科目码、17 列映射、读取、指纹、信封、沉淀尾）
│   ├── fixtures.py                   临时目录脱敏示例台账（合法实例 ID `EDU-a2b3c4d5`）
│   ├── state/
│   │   ├── model.py                  契约加载 + 快照校验
│   │   ├── snapshot_builder.py       R2 台账 → V1 快照（只读，只写 --out）
│   │   └── query.py                  快照只读查询
│   ├── tools/
│   │   └── readonly.py               只读工具封装（复测队列/待办扫描/每日计划 --no-write/共享层 status）
│   └── runtime/
│       ├── store.py                  _r3 路径（含 writes/）、原子写、追加 JSONL、文件锁、R2 指纹
│       ├── policy.py                 权限门 P01–P12（含 REAL_ALLOW 真实写入白名单）
│       ├── audit.py                  事件日志 + 审计哈希链（append-only，verify_chain）
│       ├── session.py                学习会话 LS-YYYYMMDD-<角色>-NN
│       ├── gateway.py                写入网关 GW（shadow / real 两模式；--rules/--selftest/--verify-audit）
│       ├── writer.py                 R2 真实写入适配器（经共享层写错题 CSV / 转交单；R01–R09）
│       ├── scheduler.py              调度器 SCHED（任务表、幂等、优先级、失败重试）
│       ├── shadow.py                 影子对拍（vs R2 直接调用、R2 指纹、审计链）
│       └── orchestrator.py           总控循环 ORCH（六角色影子会话 + AG-DAILY/AG-INDEX 真实会话）
├── tests/
│   ├── test_p1.py                    27 项（P1 契约/快照/查询/只读工具）
│   ├── test_p2.py                    31 项（P2 权限/网关/审计/会话/调度/总控/对拍/CLI）
│   ├── test_p3.py                    33 项（P3 P10/P11/P12/writer/网关 real/总控 real/CLI）
│   └── test_p3_1.py                  30 项（P3.1 AG-INDEX 建单真实写入；新错录入 P10 拒绝）
└── references/
    └── r3-agent-log.md               变更记录、脚本四件套、不自增分账说明
```

## 3. 快速使用

仓库根目录下运行（Windows / PowerShell）：

```powershell
# ---------- P1 只读 ----------
python agent-r3/src/state/snapshot_builder.py --ledger "<学情台账>" --today 2026-12-23
python agent-r3/src/state/query.py --snapshot "<快照.json>" --summary
python agent-r3/src/state/query.py --ledger "<学情台账>" --pending --json
python agent-r3/src/tools/readonly.py --tool recheck_queue --ledger "<学情台账>" --today 2026-12-23 --json

# ---------- P2 影子模式 ----------
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-DAILY --today 2026-12-23 --json
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-INDEX --today 2026-12-23 --idem-key window:2026-12-23:AG-INDEX

# 网关单动作（默认 shadow，只落影子 + 审计）
python agent-r3/src/runtime/gateway.py --ledger "<学情台账>" --role AG-DAILY --op update `
  --entity handoff_ticket --entity-id T-0001 `
  --payload '{"status":"已认领","claimed_at":"2026-12-23 20:30:00"}' `
  --existing '{"status":"待认领","to_agent":"AG-DAILY"}' --json

# 审计链校验
python agent-r3/src/runtime/gateway.py --ledger "<学情台账>" --verify-audit --json

# 影子对拍
python agent-r3/src/runtime/shadow.py --ledger "<学情台账>" --today 2026-12-23 --json

# 调度任务表
python agent-r3/src/runtime/scheduler.py --ledger "<学情台账>" --add --role AG-DAILY --kind 窗口任务 --idem-key window:2026-12-23:AG-DAILY --at "2026-12-23 20:00:00"
python agent-r3/src/runtime/scheduler.py --ledger "<学情台账>" --list

# ---------- P3 真实写入（首期白名单，仅在台账副本/测试目录用） ----------
# AG-DAILY：复测结果回写 error_item（需显式 idem-key；动作由 --actions-file 给）
python agent-r3/src/runtime/orchestrator.py --ledger "<台账副本>" --mode real --role AG-DAILY `
  --today 2026-12-23 --idem-key real:2026-12-23:AG-DAILY --actions-file "<回写动作.json>" --json

# AG-INDEX：自动认领 to_agent=AG-INDEX 且状态为待认领的转交单（同上需显式 idem-key）
python agent-r3/src/runtime/orchestrator.py --ledger "<台账副本>" --mode real --role AG-INDEX `
  --today 2026-12-23 --idem-key real:2026-12-23:AG-INDEX --json

# 网关单动作 real（必须 --mode real；单次仅 1 个动作）
python agent-r3/src/runtime/gateway.py --ledger "<台账副本>" --mode real --role AG-DAILY `
  --op update --entity error_item --entity-id RJ-1215-01 `
  --payload '{"mastery_status":"24小时独立通过","recheck_date":"2026-12-30","last_action_at":"2026-12-23"}' --json

# ---------- P3.1 AG-INDEX 建单（仍仅在台账副本/测试目录用） ----------
# 建转交单：ticket_id 由网关自动续号；同 dedupe_key 拒绝；新错题录入按 R2 第30条 P10 拒绝
python agent-r3/src/runtime/gateway.py --ledger "<台账副本>" --mode real --role AG-INDEX `
  --op create --entity handoff_ticket `
  --payload '{"from_agent":"AG-INDEX","to_agent":"AG-DAILY","item":"补填线索待确认","quote":"刚才说过","created_at":"2026-12-23 14:00:00","deadline":"当晚"}' --json

# 总控 real：AG-INDEX 给 --actions-file 时按动作执行（不给动作时仍自动认领本窗待认领单）
python agent-r3/src/runtime/orchestrator.py --ledger "<台账副本>" --mode real --role AG-INDEX `
  --today 2026-12-23 --idem-key p31:cli:ticket --actions-file "<建单动作.json>" --json

# ---------- 自测 ----------
python agent-r3/tests/test_p1.py -v
python agent-r3/tests/test_p2.py -v
python agent-r3/tests/test_p3.py -v
python agent-r3/tests/test_p3_1.py -v
python agent-r3/src/runtime/writer.py --selftest
python agent-r3/src/runtime/gateway.py --selftest
python agent-r3/src/runtime/scheduler.py --selftest
python agent-r3/src/runtime/shadow.py --selftest
python agent-r3/src/runtime/orchestrator.py --selftest
```

所有可执行脚本支持 `--rules`；文本模式（非 `--json`）末尾带三行「本次沉淀」空模板，`--json` 模式输出纯 JSON 信封。

## 4. 运行态布局（全部在 `<台账>/_r3/`）

```
<台账>/_r3/
├── snapshots/STATE-v1-YYYYMMDD-HHMMSS.json      # P1 快照
├── sessions/<session_id>.json                   # P2/P3 学习会话（shadow=false 表示真实写入会话）
├── sessions.jsonl                               # 会话索引
├── shadow/<date>/<session_id>/                  # P2 影子产物
│   ├── source_fingerprints.json
│   ├── snapshot_summary.json
│   ├── tool_*.json
│   ├── proposals_result.json
│   └── NN-<entity>-<id>.json
├── writes/<date>/<session_id>/                  # P3 真实会话产物（source_fingerprints / snapshot_summary / tool_* / proposals_result）
├── schedule.json                                # 任务表
├── events/YYYY-MM.jsonl                         # 事件日志 append-only
└── audit/YYYY-MM.jsonl                          # 审计记录 append-only + sha256 哈希链
```

真实写入还会由 R2 共享层更新 `<台账>/_写入日志.jsonl`，并由 R3 追加一行写者戳到 `<台账>/_共享层变更日志.md`。

## 5. 核心规则速览

| 模块 | 规则 |
|---|---|
| 权限门 `policy.py` | P01 角色已登记｜P02 实体存在｜P03 在实体 write_roles 内｜P04 派生字段不可写｜P05 字段 writers/owner 校验｜P06 追加型只能 append｜P07 student_id 不可改｜P08 转交单建单/认领/结案与状态机｜P09 写入值校验｜P10 运行模式门（shadow 全影子，real 仅白名单）｜P11 真实写入实时读现网 existing（create 查重）｜P12 真实业务校验（掌握状态机/ISO 日期/仅本人转交单/状态须变化/结案须 result；建单 from/status/事项≤20/原话≤30；新错题仅初始字段） |
| 真实白名单 | AG-DAILY×`error_item`：update `mastery_status/recheck_date/last_action_at`；AG-INDEX×`handoff_ticket`：create + update `status/claimed_at/closed_at/result/ticket_id/created_at/from_agent/to_agent/item/quote/trigger_type/deadline/dedupe_key`；其余（含 AG-INDEX×`error_item` create）一律 P10 |
| 写入适配器 `writer.py` | R01 只经 R2 共享层写盘｜R02 固定目标文件｜R03 实时读 existing｜R04 最小差异段+写后全文校验｜R05 CSV 17 列其他行不动｜R06 转交单行永不删、结案移入已结｜R07 追加 S7 写者戳｜R08 共享层非 0 原样带出｜R09 转交单自动续号 `T-####` 插入未结表、默认待认领、dedupe 防重 |
| 网关 `gateway.py` | shadow：写影子草稿+审计+事件；real：单次 1 动作，P10 预检→P11 读 existing→G08 补系统字段（update 时间戳；create 转交单自动 `ticket_id/created_at/status/dedupe_key/trigger_type`）→policy→writer；成功审计 `OK`+事件 `real_write`，写失败审计 `W_FAIL`+告警 |
| 会话/调度 | `LS-YYYYMMDD-<角色码>-NN`；`idem_key` 幂等；优先级 1–6；失败最多 2 次；real 模式必须显式 `idem_key` 或 `task_id` |
| 总控 `orchestrator.py` | shadow 六角色可跑、R2 指纹必须完全一致；real 仅 AG-DAILY/AG-INDEX，两者动作均可由 `--actions-file` 给；AG-INDEX 未给动作时自动认领待认领单；R2 只允许预期目标文件变化 |
| 对拍 `shadow.py` | 影子复测队列 vs R2 直接调用 14 键逐字段；指纹；审计链；任一不一致即失败 |

## 6. 只读 / 写入边界

| 对象 | P1 | P2 影子 | P3 真实白名单 |
|---|---|---|---|
| R2 脚本 `scripts/*.py` | 子进程只读调用 | 同左 | 只通过 `共享层写入.py` 写；不改脚本 |
| R2 主数据 CSV/JSON/md | 只读 | 只读；前后 sha256 比对 | 仅 `错题库-S.csv` / `错题库-D.csv` 的指定字段，`_跨窗转交单.md` 建单/认领/结案；另共享层自写 `_写入日志.jsonl`、R3 追加 `_共享层变更日志.md` |
| 飞书表 | 不读不写 | 不读不写 | 不读不写 |
| `<台账>/_r3/**` | 只写 `--out` 快照 | 写 sessions/shadow/events/audit/schedule | 额外写 `writes/` |
| Git | 不提交不推送 | 不提交不推送 | 不提交不推送 |

> 定性不变：权限门是运行时强制，本地文件仍可被绕过脚本编辑；R3 以 R2 指纹、审计哈希链、共享层身份门/锁/写入日志发现并限制真实写入。

## 7. 自测结果（2026-12-23，本机 LAPTOP-L90V9JAL）

- `tests/test_p1.py`：**27 项通过**
- `tests/test_p2.py`：**31 项通过**
- `tests/test_p3.py`：**33 项通过**
- `tests/test_p3_1.py`：**30 项通过**
- 脚本 `--selftest`：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 8/8｜writer 5/5｜orchestrator 6/6
- 示例台账快照校验：0 error / 0 warning

## 8. 当前边界 / 后续

- P3.1 后真实写入覆盖：AG-DAILY 复测回写、AG-INDEX 转交单建单/认领/结案；按 R2 第 30 条，AG-INDEX 新错题初始录入不开放（P10 拒绝）；错题其他写入、每日计划固化、考卷/知识点写入等仍未开放（后续 P4）。
- 真实会话的 CLI 必须显式带 `--idem-key`；真实写入前请只对台账副本或测试目录执行，本机不跑真实台账、不建定时。
- 飞书镜像（P4）、AG-RULE 契约变更流程、客户端定时触发配置（D8）未实现。
- 所有新脚本按 skill-growth-standard 保持 VERSION / `--rules` / 沉淀尾 / ≥2 回归用例；均为确定性脚本，仍按「不自增分账」处理（理由见 `references/r3-agent-log.md`）。

## 9. 文档索引

- 设计总稿：`docs/R3.0-智能体总体设计.md`（第 14 节 P3、第 15 节 P3.1 落地对照）
- 状态模型（人读）：`schemas/state-model-v1.md`
- 状态模型（机读）：`schemas/state-model-v1.json`（v1.1.0）
- 决策记录：`docs/决策记录-D1-D10.md`（含 P3/P3.1 落地记录）
- 成长/变更台账：`references/r3-agent-log.md`