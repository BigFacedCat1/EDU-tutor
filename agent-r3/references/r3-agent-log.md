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