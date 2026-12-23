# R3 agent-r3 成长与变更台账

> 按 `skill-growth-standard` 的要求建档。R3 工具均为**确定性脚本**（读文件→按固定规则计算/校验→输出），不含自由裁量判断，按「开工三问」判定**不自增分账**。理由与判定过程记录如下；若后续出现判断类技能（如答题判断），再为其单独开分账。

## 1. 不自增分账的判定

| 开工三问 | 本案回答 |
|---|---|
| Q1 动作是否含自由裁量（需要模型判断对错/好坏/取舍）？ | 否。`model.py` 按契约校验；`snapshot_builder.py` 按固定映射迁移；`query.py` 按条件筛选；`readonly.py` 透传 R2 确定性脚本输出。 |
| Q2 是否每次都产同类判断结果、需要累计命中率/误判率来转正？ | 否。产出的是一致性可复现的结构化数据；质量由回归测试与对拍差异衡量，不是靠命中率。 |
| Q3 误判是否会改变用户决策？ | 校验与迁移只报错/告警、不替人做决定；真正影响决策的写操作在 P2 权限门与审计中，届时单独立账。 |

结论：**不自增分账**。保留本台账作为变更与测试记录；P2 的权限门/网关/调度均为确定性规则执行，仍属确定性脚本，不另开分账；若后续出现判断类环节（如答题判断），另建 `references/判断类分账-*.md`。

## 2. 变更记录

| 日期 | 版本 | 变更 | 验证 |
|---|---|---|---|
| 2026-12-23 | R1 | 新建 `agent-r3/`：`r3common.py`、`fixtures.py`、`state/model.py`、`state/snapshot_builder.py`、`state/query.py`、`tools/readonly.py`、`tests/test_p1.py`、`schemas/state-model-v1.json` 及三份文档 | `test_p1.py` 27/27；四个脚本 `--selftest` 全过；示例快照 0 error / 0 warning |
| 2026-12-23 | P2/R1 | 新建 `src/runtime/`：`store.py`、`policy.py`、`audit.py`、`session.py`、`gateway.py`、`scheduler.py`、`shadow.py`、`orchestrator.py`；契约升 `1.1.0` 补字段 `writers`；新增 `tests/test_p2.py`；更新 README/决策记录/状态模型说明 | `test_p2.py` 31/31；`test_p1.py` 27/27；四个新脚本 `--selftest` 各 4/4；六角色影子会话全跑通且 R2 文件 sha256 未变 |

## 3. 脚本四件套自检

| 脚本 | `VERSION` | `--rules` | 文本尾三行沉淀模板 | 回归案例数 |
|---|---|---|---|---|
| `src/state/model.py` | R1 | 有（M01–M06） | 由调用方/自测打印；CLI 用法行 | 3（selftest）+ 4（unittest） |
| `src/state/snapshot_builder.py` | R1 | 有（S01–S08） | 有（非 `--json` 时 `print_sediment_footer`） | 4（selftest）+ 7（unittest） |
| `src/state/query.py` | R1 | 有（Q01–Q06） | 有（非 `--json` 时） | 4（selftest）+ 5（unittest） |
| `src/tools/readonly.py` | R1 | 有（T01–T06） | 有（非 `--json` 时） | 5（selftest）+ 9（unittest） |
| `src/runtime/gateway.py` | R1 | 有（P01–P10 + G01–G05） | 有（非 `--json` 时） | 4（selftest）+ 5（unittest） |
| `src/runtime/scheduler.py` | R1 | 有（D01–D06） | 有（非 `--json` 时） | 4（selftest）+ 4（unittest） |
| `src/runtime/orchestrator.py` | R1 | 有（O01–O08） | 有（非 `--json` 时） | 4（selftest）+ 5（unittest） |
| `src/runtime/shadow.py` | R1 | 有（H01–H05） | 有（非 `--json` 时） | 4（selftest）+ 2（unittest） |

## 4. 误判记录（空表）

| 日期 | 场景 | 脚本期望 | 实际/误判 | 处理 | 是否回写规则 |
|---|---|---|---|---|---|
| — | — | — | — | — | — |

## 5. 规则变更记录（空表）

| 日期 | 脚本 | 规则号 | 原规则 | 新规则 | 触发原因 |
|---|---|---|---|---|---|
| — | — | — | — | — | — |

## 6. 转正门槛（记录用）

| 项 | 门槛 | 当前 |
|---|---|---|
| 回归测试 | ≥2 个真实回归案例，全过 | 58 项 unittest（P1 27 + P2 31）+ 32 项脚本自测，全过 |
| 只读约束 | 不改 R2 文件 | 已用 sha256 前后比对验证（P1/P2 均验证） |
| 真实台账试跑 | 在真实台账副本上跑通 | 未做（本机不做真实试跑；等用户给台账副本或上真机） |
| 分账 | 判断类需分账 | 不适用（确定性脚本） |

## 7. P3 变更记录（2026-12-23）

用户回复「A」授权 P3 首期真实写入：AG-DAILY 复测结果回写 `error_item` + AG-INDEX 转交单认领/结案，全部经网关权限门与 R2 共享层。

| 脚本/文件 | VERSION | 规则 | 沉淀尾 | 回归案例 |
|---|---|---|---|---|
| `src/runtime/writer.py` | R1 | 有（R01–R08） | 有（非 `--json` 时） | 4（selftest）+ 7（unittest） |
| `src/runtime/policy.py` | R2 | 有（P01–P12） | —（库模块） | P3 unittest 9 项 real 用例 |
| `src/runtime/gateway.py` | R2 | 有（G01–G08） | 有（非 `--json` 时） | 6（selftest）+ 8（unittest） |
| `src/runtime/orchestrator.py` | R2 | 有（O01–O10） | 有（非 `--json` 时） | 6（selftest）+ 6（unittest） |
| `src/runtime/store.py` | R1 | — | — | 新增 `writes/` 路径 |
| `tests/test_p3.py` | R1 | — | — | 33 项 |

P3 回归结果（2026-12-23，本机 LAPTOP-L90V9JAL）：

- `tests/test_p1.py` 27/27、`tests/test_p2.py` 31/31、`tests/test_p3.py` 33/33 全过。
- 脚本自测：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 6/6｜writer 4/4｜orchestrator 6/6 全过。
- 转正门槛更新：91 项 unittest（P1 27 + P2 31 + P3 33）+ 40 项脚本自测；R2 未改仍以 git 状态与文件指纹核验；真实台账试跑仍不做（本机只做开发/自测，不做真实试跑）。

### P3 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | 新增 writer.py、policy P10/P11/P12 与 REAL_ALLOW、gateway real 分支、orchestrator run_session real、fixtures 合法实例 ID、tests/test_p3.py | 用户选择推荐方案 A |

## 8. P3.1 变更记录（2026-12-23，按 R2 收敛）

用户先指示「进行下一步」推进 P3.1，后明确回复「按 R2」：执行 R2 SKILL 第 30 条「窗口 1 不写教学台账（唯一例外转交单）」，最终只保留 AG-INDEX 转交单建单（`handoff_ticket create`）真实写入；`error_item create` 收回并按 P10 拒绝。R2 文件与脚本未改。

| 脚本/文件 | VERSION | 规则 | 沉淀尾 | 回归案例 |
|---|---|---|---|---|
| `src/runtime/writer.py` | R3 | 有（R01–R09） | 有（非 `--json` 时） | 5（selftest）+ P3.1 writer 6 项 |
| `src/runtime/policy.py` | R4 | 有（P01–P12） | —（库模块） | P3.1 policy boundary 10 项 |
| `src/runtime/gateway.py` | R4 | 有（G01–G09） | 有（非 `--json` 时） | 8（selftest）+ P3.1 gateway 7 项 |
| `src/runtime/orchestrator.py` | R2 | 有（O01–O10） | 有（非 `--json` 时） | 6（selftest）+ P3.1 orchestrator 4 项（无需改代码） |
| `tests/test_p3_1.py` | R1 | — | — | 30 项（含 CLI 3 项） |

P3.1 回归结果（2026-12-23，本机 LAPTOP-L90V9JAL）：

- `tests/test_p1.py` 27/27、`tests/test_p2.py` 31/31、`tests/test_p3.py` 33/33、`tests/test_p3_1.py` 30/30 全过。
- 脚本自测：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 8/8｜writer 5/5｜orchestrator 6/6 全过（共 43 项）。
- 转正门槛更新：121 项 unittest（P1 27 + P2 31 + P3 33 + P3.1 30）+ 43 项脚本自测；R2 未改仍以 git 状态与文件指纹核验；真实台账试跑仍不做。
- 设计/契约同步：`state-model-v1.json` 不变（v1.1.0）；总体设计第 15 节、决策记录、state-model-v1.md 第 11.1 节、README 已同步。

### P3.1 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | writer R3（保留 R09 转交单建单，删除新错题新增；apply 返回 create_not_allowed）、policy R4（仅 AG-INDEX handoff_ticket create/update）、gateway R4（real create 仅建单，其余 P10）、tests/test_p3_1.py 30 项 | 用户回复「按 R2」，执行 R2 第 30 条 |

## 9. P4.0 变更记录（2026-12-23，AG-DAILY 每日计划固化）

用户要求「进行下一步」后，按阶段计划落地本机可独立验证的 P4.0：AG-DAILY 每日计划固化；飞书只读镜像拆为 P4.1 待 Q5 拍板。R2 文件与脚本未改；未提交、未推送。

| 脚本/文件 | VERSION | 规则 | 沉淀尾 | 回归案例 |
|---|---|---|---|---|
| `src/runtime/policy.py` | R5 | 有（P01–P12） | —（库模块） | P4 policy 13 项 + 既有 121 项 |
| `src/runtime/writer.py` | R4 | 有（R01–R10） | 有（非 `--json` 时） | 6（selftest）+ P4 writer 3 项 |
| `src/runtime/gateway.py` | R5 | 有（G01–G10） | 有（非 `--json` 时） | 9（selftest）+ P4 gateway 6 项 |
| `src/runtime/orchestrator.py` | R3 | 有（O01–O11） | 有（非 `--json` 时） | 7（selftest）+ P4 orchestrator 11 项 |
| `src/state/snapshot_builder.py` | R2 | 有（S01–S09） | 有（非 `--json` 时） | 4（selftest）+ P4 快照 2 项 |
| `tests/test_p4.py` | R1 | — | — | 33 项 |

P4.0 回归结果（2026-12-23，本机 LAPTOP-L90V9JAL）：

- `tests/test_p1.py` 27/27、`test_p2.py` 31/31、`test_p3.py` 33/33、`test_p3_1.py` 30/30、`test_p4.py` 33/33 全过（共 154 项）。
- 脚本自测：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 9/9｜writer 6/6｜orchestrator 7/7 全过（共 46 项）。
- 转正门槛更新：154 项 unittest + 46 项脚本自测；R2 未改仍以 git 状态与文件指纹核验；真实台账试跑仍不做；飞书不读不写。
- 契约：`state-model-v1.json` 不变（v1.1.0）；`state-model-v1.md` 增 11.2，总体设计增第 16 节，README/决策记录同步。

### P4.0 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | 新增 daily_plan 固化（policy R5/writer R4/gateway R5/orchestrator R3/snapshot R2）与 tests/test_p4.py 33 项；掌握状态迁移加 `by` 角色校验 | 用户指示「进行下一步」推进 P4；P4.1 飞书镜像待 Q5 |


## 10. P4.1-A 变更记录（2026-12-23，飞书只读镜像本地载荷与对拍）

用户回复「按推介执行」，落地 Q5 的 A 阶段：飞书只读镜像本地载荷与对拍；B 接飞书只读表待授权。不联网、不读不写飞书、不改 R2；未提交、未推送。

| 脚本/文件 | VERSION | 规则 | 沉淀尾 | 回归案例 |
|---|---|---|---|---|
| `src/runtime/mirror.py` | R1 | 有（M01–M08） | 有（非 `--json` 时） | 5（selftest）+ 23（unittest） |
| `src/state/model.py` | R2 | 有（M01–M06，M02 更新） | 由调用方/自测打印；CLI 用法行 | 3（selftest）+ 既有回归 |
| `tests/test_p4_1.py` | R1 | — | — | 23 项 |

P4.1-A 回归结果（2026-12-23）：

- `tests/test_p1.py` 27/27、`test_p2.py` 31/31、`test_p3.py` 33/33、`test_p3_1.py` 30/30、`test_p4.py` 33/33、`test_p4_1.py` 23/23 全过（共 177 项）。
- 脚本自测：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 9/9｜writer 6/6｜orchestrator 7/7｜mirror 5/5 全过（共 51 项）。
- 转正门槛更新：177 项 unittest + 51 项脚本自测；R2 未改以 git 状态与指纹核验；真实台账试跑仍不做；飞书不读不写。
- 契约：`state-model-v1.json` 不变（v1.1.0）；`state-model-v1.md` 增 11.3，总体设计增第 17 节，README/决策记录同步。

### P4.1-A 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | 新增 mirror.py（8 表本地载荷 + 对拍 + 不联网约束）、model R2 必填数组修正、tests/test_p4_1.py 23 项 | 用户回复「按推介执行」，执行 Q5 推荐方案 A 阶段 |


## 11. P4.1-B 变更记录（2026-12-23，接飞书只读归档表）

用户回复「确认，并授权」后，落地 Q5 的 B 阶段：本地镜像载荷同步到独立飞书只读归档表。只写独立「R3镜像归档」表；不写 R2 数据表与 R2 文件；显式 `--push` 才写飞书；未提交、未推送。

| 脚本/文件 | VERSION | 规则 | 沉淀尾 | 回归案例 |
|---|---|---|---|---|
| `src/runtime/feishu_mirror.py` | R1 | 有（F01–F08） | 有（非 `--json` 时） | 5（selftest）+ 32（unittest） |
| `tests/test_p4_1b.py` | R1 | — | — | 32 项 |

授权后真实飞书落地（仅开发样例，非真实台账）：

- 当前用户身份：阿Q的设计自传（`--as user` 可用）。
- 新建独立 Base「大脸猫 R3 镜像归档（只读）」；表「R3镜像归档」（8 字段）；视图「按表分组看板」（kanban，按 `表名` 分组）＋「镜像归档概览」Dashboard（归档记录总数、当前有效记录数、各镜像表当前记录数柱状图，布局 16×7+16×7+32×14）。
- 用 `/tmp` 下 26 条 fixture 开发样例镜像记录执行真实 `--plan`→`--push`：创建 26；随后改 1 行重建→`--push` 更新 1；再还原→`--push` 更新 1；最终 `--plan` 为 0 变更 / unchanged 26。归档表保持 26 条「当前」样例记录。

P4.1-B 回归结果（2026-12-23）：

- `tests/test_p1.py` 27/27、`test_p2.py` 31/31、`test_p3.py` 33/33、`test_p3_1.py` 30/30、`test_p4.py` 33/33、`test_p4_1.py` 23/23、`test_p4_1b.py` 32/32 全过（共 209 项）。
- 脚本自测：model 3/3｜snapshot_builder 4/4｜query 4/4｜readonly 5/5｜scheduler 4/4｜shadow 4/4｜gateway 9/9｜writer 6/6｜orchestrator 7/7｜mirror 5/5｜feishu_mirror 5/5 全过（共 56 项）。
- 转正门槛更新：209 项 unittest + 56 项脚本自测；R2 未改以 `git diff --stat -- . ':!agent-r3'` 为空核验；真实台账试跑仍不做；飞书只写独立归档表。
- 契约：`state-model-v1.json` 不变（v1.1.0）；`state-model-v1.md` 增 11.4，总体设计增第 18 节，README/决策记录同步。

### P4.1-B 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | 新增 feishu_mirror.py（F01–F08）、独立飞书归档 Base/表/看板/Dashboard、tests/test_p4_1b.py 32 项 | 用户回复「确认，并授权」，执行 Q5 推荐方案 B 阶段 |

## 12. P5 分账与自测回归记录（2026-12-23，接管 AG-QA / AG-WEEKLY / AG-EXAM）

本轮改造/新增模块全部按 `skill-growth-standard` 核对脚本四件套，并执行「三问是否全中（是否重复发生主观判断？是否需要经验泛化？是否独立成能力？）」评估。结论：**全部不自增（不自学习、不自我改写规则）**。

- **不自增理由**：R3 运行时的权限门（policy）、写入网关（gateway）、写入适配器（writer）、状态快照（snapshot_builder）、总控（orchestrator）和影子对拍（shadow）均为**确定性契约执行器**，判断标准是 R2.9.39 `SKILL.md` 与字段契约的硬规则，不含需要跨任务积累主观判断的分支。规则若需要变化（例如未来 R2 升版改了窗口属主或 Q 档口径），必须由人工核对 R2 原文后通过版本化契约（`state-model-v1.json`）与代码发版变更，经回归测试与家长审阅生效，绝不允许运行时脚本根据错题样本自行改写权限或状态机阈值。
- **分账归档方式**：沿用既有 `references/r3-agent-log.md` 统一记录，不新建平行分账文件；`AG-RULE` 未开放 real 自修改权限，运行时无任何代码写自身脚本或 `state-model-v1.json`。

### P5 脚本四件套核对表

| 脚本/文件 | VERSION | `--rules`（编号段） | `--selftest` 案例数与结果 | 非 `--json` 沉淀尾 |
|---|---|---|---|---|
| `src/runtime/policy.py` | R6 | 有（P01–P12，补齐 `main`/`--rules`） | 8（原新增 6 + 窗3闭环 2），全部通过 rc=0 | `--rules` 纯文本；默认入口打印提示与 `C.print_sediment_footer()` |
| `src/runtime/writer.py` | R5 | 有（R01–R17，保留 R10） | 8（原 6 + P5 错题新增/考卷全链路 2），全部通过 rc=0 | CLI 默认提示与共享模块风格一致；写入结果供 GW 以 `--json` 信封输出 |
| `src/runtime/gateway.py` | R6 | 有（G01–G14 及继承 P 规则，保留 G10） | 11（原 9 + P5 窗2/窗4网关正反例 2），全部通过 rc=0 | `--json` 纯信封；非 `--json` 调 `C.print_sediment_footer()` |
| `src/runtime/orchestrator.py` | R4 | 有（O01–O14，保留 O01/O11） | 9（原 7 + AG-QA shadow / AG-EXAM Q4 real 对账 2），全部通过 rc=0 | 非 `--json` 末尾 `C.print_sediment_footer()` |
| `src/runtime/shadow.py` | R2 | 有（H01–H07） | 6（原 4 + 多工具对拍一致/篡改检出 2），全部通过 rc=0 | 非 `--json` 末尾 `C.print_sediment_footer()` |
| `src/runtime/store.py` | R2 | 有（S01–S08，本轮补齐） | 5（原子写/JSONL/FileLock/指纹覆盖与排除/差集敏感），全部通过 rc=0（修复原先 `--selftest` 静默无输出问题） | 非 `--selftest`、非 `--json` 调 `C.print_sediment_footer()` |
| `src/state/snapshot_builder.py` | R3 | 有（含原编号段保留） | 4（原有快照/校验/S·D分库/指纹 4 案例在修复 `ID_RE` 后重跑），全部通过 rc=0 | 非 `--json` 带沉淀尾 |
| `src/tools/readonly.py` | R2 | 有（T 系列规则 8 条） | 8（原 5 + 课表缺表业务态/进度缺日无基线不写文件/六维纯函数无数据 3），全部通过 rc=0 | 非 `--json` 带沉淀尾 |
| `src/state/model.py` / `src/state/query.py` / `src/runtime/scheduler.py` / `src/runtime/mirror.py` / `src/runtime/feishu_mirror.py` | 原版本（未改核心逻辑） | 有 | 3 / 4 / 4 / 5 / 5，全部通过 rc=0 | 保持原样 |

### P5 全量测试与自测明细（2026-12-23 实测）

1. **unittest 全量发现（`python3 -m unittest discover -s tests -p "test_*.py"`）**：**248 项全部 OK（0 failure / 0 error）**。
   - `tests/test_p1.py`：27/27
   - `tests/test_p2.py`：31/31（`test_p10_real_mode_denied` 改测 `source` 字段 P10）
   - `tests/test_p3.py`：33/33（2 个原 `AG-QA/AG-WEEKLY` real 拒绝改为 `AG-RULE`；2 个 `AG-DAILY` 转交单旧断言升级为「本窗可认领、跨窗拒且 sha 不变」）
   - `tests/test_p3_1.py`：30/30
   - `tests/test_p4.py`：33/33（版本号断言更新为 policy R6/GW R6/WR R5/O R4/SB R3）
   - `tests/test_p4_1.py`：23/23
   - `tests/test_p4_1b.py`：32/32
   - `tests/test_p5.py`：**39/39**（4 个测试类：`TestP5ContractAndReadonly`、`TestP5PolicyBoundaries`、`TestP5GatewayAndWriter`、`TestP5OrchestratorAndShadow`；含窗2→窗3 全链路「建 HL 错题自动出 B 单 → 窗3 总控多提案认领/补填/结案 → CSV 与已结单与审计链核验」闭环用例）
2. **13 个模块 `--selftest` 逐个独立子进程复验**：`ALL_SELFTESTS_OK=True`，合计 **80 项全过**（policy 8、model 3、snapshot_builder 4、store 5、query 4、readonly 8、scheduler 4、shadow 6、gateway 11、writer 8、orchestrator 9、mirror 5、feishu_mirror 5），退出码全为 0 且 stdout 含「结论：全部通过（n/n）」。
3. **R2 只读核验**：仓库根执行 `git diff --name-only -- . ':!agent-r3'` 为空、`git diff --name-only` 不含 R2 路径；真实会话测试断言 `r2_consistent=True`、`unexpected_changed=[]`、`missing_expected=[]`，影子会话断言 `r2_untouched=True` 且 `audit.verify_chain=True`。
4. **未提交未推送**：`git log` 无新增 commit（HEAD 保持 `ffe1651` 未动），未执行 `git push`；飞书 P4.1-B 归档 Base 未改动。

### P5 变更记录表

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | P5 三窗接管（policy R6、writer R5、gateway R6、orchestrator R4、shadow R2、store R2、snapshot_builder R3、readonly R2）+ state-model 1.2.0 + test_p5 39 项；补齐窗 3 补填/收单闭环；修复 `ID_RE` 捕获组与 `_next_paper_id` 流读取两处缺陷；同步 5 份文档 | 按用户「按R2」原则推进 P5（窗 2 AG-QA / 窗 4 AG-WEEKLY / 窗 5 AG-EXAM），交付审阅稿，不 commit 不 push |
| 2026-12-23 | 仅文档登记 P5 审阅拍板结果（1A 继续本地不 commit/push、2甲 灰度方案甲、3先不动 P6 暂缓），同步 README/总体设计 19.10/决策记录，代码/契约/测试零改动 | 用户回复「1A,2甲，3先不动」；不新开分账、不改运行逻辑、HEAD 保持 `ffe1651` |


## 13. 方案甲灰度门禁（gray_release）分账、转正门槛与回归记录

**转正门槛**：`gray_release.py` 当前状态标为 **「试用」**；须在孩子真实学习设备上完成 **≥2 个完整方案甲灰度周期**（每个周期含 ≥14 个合格影子日的影子对拍、至少 1 次真实窗切换与 1 次回滚演练），期间满足 **灰度锁误拦 = 0、应拦漏拦 = 0、R2/R3 双写事故 = 0**，方可由用户拍板转为「正式」。在此之前不解除门禁硬约束。

### 13.1 开工三问结论：不装自增 + 理由（沿用本文件作唯一项目分账）
1. 每轮是否产出判断：**中**（判定能否切 `r3_real`、某日影子是否合格、某职责当前归 R2 还是 R3）。
2. 判断是否会错且错得起：**部分中**（若门槛参数不合节奏可能误拦，但回滚 `r3_real→r2_only` 无条件立即放行，不产生不可逆损失）。
3. 是否有可记的新东西（开放新情况可积累转正）：**不中**。门禁判定空间是封闭的布尔规则集（G01–G12：模式枚举、天数上下限、间隔天数、参数有无、审计链布尔值），所有拒绝原因都确定落在已列规则内，不存在「换一批新题/新文风就要总结新写法规律」的开放样例空间；若未来业务要求新增切换条件，属于**改规则代码并升 VERSION**，而非记样例自增。
- **结论**：按 `skill-growth-standard`「缺一条就不装增长机制，明确写不自增 + 理由」，本模块**不装自增逻辑**（避免空转）。
- **留痕与分账出口**：运行期每次状态变化/被拒切换/影子日认证自动写入台账内 `<台账>/_r3/gray_events.jsonl` 作审计流水；项目的开发变更、自测回归、历史断言调整分账**统一沿用本文件 `references/r3-agent-log.md`（本节即本模块唯一分账小节，不另开 `gray-release-log.md`）**，符合「一个模块最多一本分账、不与已有台账重复、带分账与转正门槛」。

### 13.2 脚本四件套核对
| 文件 | VERSION | `--rules` | `--selftest`（≥2 案例且扩充后实跑） | 报告头 / 非 JSON 沉淀尾 |
|---|---|---|---|---|
| `src/runtime/gray_release.py`（新增） | `R1` | 有，`G01–G12` 共 12 条 | 4 例（方案甲初始模板与红线 / G09 锁拦截零副作用 / 禁跳级·7日去重·G08·回滚·陈旧 / 职责板与审计链），子进程实跑 `4/4` 通过 | 非 `--json` 输出 `C.print_growth_header(VERSION, ...)`（含 `规则版本 R1`）+ `C.print_sediment_footer()` 三行空模板；`--json` 输出纯 JSON 信封 |
| `src/runtime/orchestrator.py`（改造） | `R4` → **`R5`** | 新增 `O15`（G09 灰度锁），原有 `O01–O14` 保留不改 | 9 → **10** 例（新增案例 10 灰度锁拦截零任务/R2 副作用、shadow 放行），子进程实跑 `10/10` 通过 | 保留原有报告头与非 `--json` 沉淀尾 |

### 13.3 全量 unittest 与 14 模块自测复验（2026-12-23 实测）
- **全量 unittest**：`python3 -m unittest discover -s tests -p "test_*.py"` → **Ran 265 tests ... OK（0 failure / 0 error）**。
  - `test_p1` 27、`test_p2` 31、`test_p3` 33、`test_p3_1` 30、`test_p4` 33、`test_p4_1` 23、`test_p4_1b` 32（小计 209）
  - `test_p5` **39**、`test_gray_release` **17** → 209 + 39 + 17 = **265**。
- **14 模块 `--selftest` 独立子进程复验**：`14 MODULES ALL_OK = True`、`SELFTEST_TOTAL = 85`，全部 `rc=0` 且含 `结论：全部通过（n/n）`：
  - `policy` 8、`model` 3、`query` 4、`snapshot_builder` 4、`store` 5、`readonly` 8、`scheduler` 4、`shadow` 6、`gateway` 11、`writer` 8、`orchestrator` **10**、`mirror` 5、`feishu_mirror` 5、`gray_release` **4**（8+3+4+4+5+8+4+6+11+8+10+5+5+4 = **85**）。
- **`--rules` 复验**：上述 14 个模块 `--rules` 全部 `rc=0` 且非空输出。

### 13.4 历史测试断言调整登记
| 文件 | 调整内容 | 原因 |
|---|---|---|
| `tests/test_p4.py` | `O.VERSION` 断言 `"R4"` → `"R5"`（注释同步改 `orchestrator R5`） | `orchestrator` 新增 `O15` 灰度锁规则，按规范版本号 R4→R5；测试验证的是正确的新版本号 |

- 未改动任何 `policy` / `gateway` / `writer` 业务权限断言，未放宽任何 `P10/P11/P12` 检查。

### 13.5 边界与交付状态
- R2.9.39 零改动：仓库根 `git diff --name-only -- . ':!agent-r3'` 为空。
- 遵守 1A：**未 commit、未 push**，分支 `main`，HEAD 保持 `ffe1651`。
- 遵守 2甲 / 3先不动：灰度工具只在临时 fixture 验证，**未在真实学生台账运行、未在目标设备启动对拍、未建任何系统定时**；P6 三项候选与飞书只读归档 Base 完全未动；全程未读写飞书。

### 13.6 变更登记

| 日期 | 变更 | 原因 |
|---|---|---|
| 2026-12-23 | 新增 `gray_release.py` R1（G01–G12，自测 4 例）与 `test_gray_release.py`（17 项）及《R3-目标设备灰度部署手册-方案甲.md》；`orchestrator` R4→R5 加 O15（自测扩至 10 例）；`test_p4` 同步 O 版本断言；契约保持 1.2.0；登记转正门槛与不自增理由 | 用户拍板 1A/2甲/3先不动后说「下一步」，把方案甲工具化；继续不 commit 不 push |
