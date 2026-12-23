# R3 智能体线（agent-r3）

> 仓库内独立目录。**只读参考** R2.9.39（`SKILL.md`、`scripts/`、`assets/`、`packs/`），不改动 R2 任何文件；不提交、不推送，待审阅。
>
> 当前阶段：**P5（接管 AG-QA 窗口 2 / AG-WEEKLY 窗口 4 / AG-EXAM 窗口 5，按 R2 收敛）+ 方案甲灰度工具包（`gray_release` R1 + 总控 R5 `O15` 灰度锁）**，以及 P4.1-B～P1 均保留并通过全量回归（**265 项 unittest + 14 模块 85 项脚本自测**）。全部仅在临时脱敏 fixture 台账完成开发与自测，未提交、未推送、未触碰真实学生台账、未建任何系统定时。

## 1. 这是什么

R2.9.39 是「窗口 1–6 各自执行 + 共享层脚本串行写」的确定性流水线。R3 在不推翻 R2 的前提下，引入**总控（ORCH）+ 六个子 Agent + 状态库 V1 + 受控工具层 + 轻量调度器**：先影子跑、再逐窗接管。

- **P1（已完成）**：状态契约、R2→V1 快照迁移、只读查询、只读工具封装、回归自测。
- **P2（已完成）**：权限门（字段级属主 + 状态机）、网关 GW、影子产物目录 `_r3/shadow/`、学习会话、事件日志、审计哈希链、调度任务表（幂等/优先级/失败重试）、六角色影子会话总控循环、影子对拍。
- **P3（已完成）**：真实写入白名单 —— AG-DAILY 复测结果回写 `error_item`（17 列错题 CSV）与 AG-INDEX 转交单认领/结案；必须经网关权限门（P10/P11/P12）并走 R2 `scripts/共享层写入.py`。
- **P3.1（已完成）**：补齐 AG-INDEX 窗口 1 真实写入 —— 仅转交单建单（自动续号 `T-####` 插入未结表、默认待认领、同 `dedupe_key` 防重）。按 R2 SKILL 第 30 条「窗口 1 不写教学台账（唯一例外转交单）」，AG-INDEX 新错题初始录入（`error_item create`）一律 P10 拒绝，不开放。
- **P4.0（已完成）**：AG-DAILY 每日计划固化 —— `daily_plan` create/update 经网关（`plan_id=DP-<plan_date>` 自动派生、默认 `已发布`、同日期重复 P11 拒绝、固化后仅允许 `status` 按状态机迁移）；目标只写 `<台账>/_r3/daily_plan/<plan_date>.json`（原子写+读回校验）并经共享层追加 S7 写者戳，不改 R2 主数据；AG-DAILY real 未给 actions 时自动从 `t_daily_plan` 输出生成固化提案；快照可读已固化计划；复测掌握状态迁移增加 `by` 角色校验。
- **P4.1-A（已完成）**：飞书只读镜像本地载荷与对拍 —— 新增 `src/runtime/mirror.py`：从本地快照构建 8 张只读镜像表的载荷，写 `_r3/mirror/<date>/payload.json`；`--diff` 用当前实时状态与已保存镜像载荷逐表逐行对拍（忽略易变时间戳）；不联网、不读不写飞书、不写 R2。
- **P4.1-B（已完成，需显式授权/绑定）**：接飞书只读归档表 —— 新增 `src/runtime/feishu_mirror.py`：`--bind` 绑定独立飞书 Base 的「R3镜像归档」表；`--plan` 只读飞书算差异；`--push` 才执行批量创建/更新并追加 `_r3/mirror/feishu_sync.jsonl`。只写独立镜像归档表，不写 R2 数据表；归档表记录标识=`表名|主键`，内容变化按哈希更新，行消失只标「已删除」不物理删除；目标 Base/表命中 R2 身份卡即安全拒绝。已在独立 Base「大脸猫 R3 镜像归档（只读）」用 26 条开发样例记录完成真实 create/update/幂等验证（样例数据，可直接清理）。
- **P5（已完成开发与 fixture 自测，待审阅）**：接管三个教学窗口的受控真实写入（全部「按 R2」以 SKILL 与契约原文为准）：
  - **AG-QA（窗 2 课堂答疑）**：新增 `HL-` 错题（`source=答疑`、CSV 写中文科目名、补填四字段强制留空、`补填=待窗3` 标签、自动挂 B 类交接单给窗 3，不判掌握状态）；登记 A/B 档课时进度线索（写 S7 标准 `进度线索｜#L…` 行 + `_r3/learning_session/<ls_id>.json` 详情 + 自动 B 类交接单给窗 3；C 档拒落 S7）；本窗转交单建单/认领/结案。只读采集新增当日课表（`星期课表.py` 只读模式）与课时缺日/未落表进度扫描。
  - **AG-WEEKLY（窗 4 周·月检）**：S1 阶段字段 `stage_fields`（存 `_r3/s1_stage_fields.json` 且 history 只增、快照合并 `current`、S7 周盘点/积压治理标准行、`S卷-学期/导出/` 只新增不覆盖导出副本）；错题巩固池回退/阶段迁移（4 条回退边自动打 `复出` 标签且不改原复查日与错因 + `7天变式通过→稳定`/`稳定→观察稳定`/`已退出`，日常阶梯晋级仍拒绝）与 `ZY-` 错题新增（`source=周检/月检`）；官方 `_复测排期表.md` 周排期（`recheck_task` create，官方 8 段一行一天格式，名额 ≤4 且校验错题可排状态）；周月检 `ZY-` 来源区分与转交单闭环。只读采集新增复测队列工具与六维统计（纯函数内存计算）及进度缺日。
  - **AG-EXAM（窗 5 校考分析）**：S4 `考卷题库.csv`（严格 15 列，`KJ-学期-科目-类型-NNN` 自动编号）与 `_r3/exam_paper/<paper_id>.json` 完整档案；`Q1` 正式校考真题（`data_nature=真` 且 `exam_type` 属正式校考类型）写六维 `校考六维-*.csv`（12 列，含 `未归因` 行）并经共享层刷新 `六维长期统计.json/.md` 与 `家长报告.*`（R2 纯函数内存计算结果），且才写 S1 `exam_fields`（`_r3/s1_exam_fields.json`）；`Q4` 只记总分（`six_dims` 必须为空，不写六维/统计/S1 校考字段）；`XK-` 校考错题新增（`source=校`、`复测排期=待窗3` 标签、自动 C 类交接单给窗 3）与 `Q档改判` 标签/S7 行；本窗转交单。只读采集六维统计工具。
  - **不变边界**：窗 6（AG-RULE）仍只读影子，不开教学台账 real 写入（CLI real 退出码 2）；S5 教材册次/教材对照表写权限收归窗 6；所有 R2 落盘仍只经 R2 `scripts/共享层写入.py` 子进程，严禁调用绕过共享层的写盘模式（`进度线索.py --append`、`六维统计.py` 写盘、`家长报告.py` 写盘、`星期课表.py --init`）。
- **P3/P3.1/P4.0/P4.1-B/P5 硬边界**：真实写入只开放上述白名单与镜像归档表；R2 只读文件在真实会话前后做指纹校验，只允许本次预期 R2 文件（含 `_共享层变更日志.md`）变化；不改 R2 脚本本身；飞书业务表只读不写。

## 2. 目录结构

```
agent-r3/
├── README.md
├── docs/
│   ├── R3.0-智能体总体设计.md        设计总稿（含 D1–D10、P0–P6 计划、P2/P3/P3.1/P4.0 落地对照）
│   └── 决策记录-D1-D10.md            十项决策与 P2/P3/P3.1/P4.0 落地记录
├── schemas/
│   ├── state-model-v1.json           机读契约（version 1.2.0：14 实体/19 关系/状态机/字段 writers）
│   └── state-model-v1.md             人读说明（第 3–7 节由 JSON 同源生成，含 11.5 P5 补充）
├── src/
│   ├── r3common.py                   公共工具（科目码、17 列映射、读取、指纹、信封、沉淀尾）
│   ├── fixtures.py                   临时目录脱敏示例台账（合法实例 ID `EDU-a2b3c4d5`）
│   ├── state/
│   │   ├── model.py                  契约加载 + 快照校验
│   │   ├── snapshot_builder.py       R2 台账 + 排期表/六维/考卷/S1 current/_r3 计划 → V1 快照（R3）
│   │   └── query.py                  快照只读查询
│   ├── tools/
│   │       └── readonly.py           只读工具封装 R2（新增 t_timetable/t_progress_missing/t_progress_schema/t_six_dim_stats）
│   └── runtime/
│       ├── store.py                  运行态存储 R2（原子写、JSONL、FileLock、R2 指纹覆盖 P5 新文件）
│       ├── policy.py                 权限门 R6（P01–P12 + REAL_ALLOW 14 组白名单 + P12 按R2规则）
│       ├── audit.py                  事件日志 + 审计哈希链（append-only，verify_chain）
│       ├── session.py                学习会话 LS-YYYYMMDD-<角色>-NN
│       ├── gateway.py                写入网关 GW R6（shadow/real；多实体默认字段补齐与预检；单次提交仍限 1 动作）
│       ├── writer.py                 真实写入适配器 R5（R01–R17；全部 R2 落盘经共享层；S1/S2/S4/六维/排期/线索）
│       ├── scheduler.py              调度器 SCHED（任务表、幂等、优先级、失败重试）
│       ├── shadow.py                 影子对拍 R2（H01–H07：复测对拍 + 影子多工具 tool_*.json 全量对拍）
│       ├── mirror.py                 飞书只读镜像本地载荷与对拍（P4.1-A；不联网）
│       ├── feishu_mirror.py          飞书只读镜像归档表同步（P4.1-B；独立归档表 upsert）
│       ├── orchestrator.py           总控循环 ORCH R5（六角色 shadow；五角色 real 多提案逐笔+汇总对账；O15 灰度锁）
│       └── gray_release.py           灰度门禁 GR R1（G01–G12：方案甲三态、合格影子日认证、职责归属表、一键回滚）
├── tests/
│   ├── test_p1.py                    27 项（P1 契约/快照/查询/只读工具）
│   ├── test_p2.py                    31 项（P2 权限/网关/审计/会话/调度/总控/对拍/CLI）
│   ├── test_p3.py                    33 项（P3 P10/P11/P12/writer/网关 real/总控 real/CLI）
│   ├── test_p3_1.py                  30 项（P3.1 AG-INDEX 建单真实写入；新错录入 P10 拒绝）
│   ├── test_p4.py                    33 项（P4.0 每日计划固化/权限/网关/总控/快照/CLI）
│   ├── test_p4_1.py                  23 项（P4.1-A 本地镜像载荷/对拍/CLI/不联网边界）
│   ├── test_p4_1b.py                 32 项（P4.1-B 绑定护栏/载荷转归档行/差异计划/plan/push/幂等）
│   ├── test_p5.py                    39 项（P5 契约/只读工具/P10-P12边界/三窗网关与writer/总控多提案/多工具影子对拍）
│   └── test_gray_release.py          17 项（灰度门禁/合格影子日/禁跳级与回滚/O15锁零副作用/窗5禁定时/职责板/CLI）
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

# ---------- P4.0 AG-DAILY 每日计划固化（仍仅在台账副本/测试目录用） ----------
# 总控 real：不给 --actions-file 时，自动由只读 t_daily_plan 结果生成 daily_plan 固化提案
python agent-r3/src/runtime/orchestrator.py --ledger "<台账副本>" --mode real --role AG-DAILY `
  --today 2026-12-23 --idem-key real:2026-12-23:AG-DAILY:plan --json

# 网关单动作 real：直接固化每日计划（plan_id 由网关按 plan_date 派生，重复日期 P11 拒绝）
python agent-r3/src/runtime/gateway.py --ledger "<台账副本>" --mode real --role AG-DAILY `
  --op create --entity daily_plan `
  --payload '{"student_id":"EDU-a2b3c4d5","plan_date":"2026-12-23","quota":2,"backlog":0,"overdue":1,"backlog_mode":false,"tasks":[{"slot":1,"type":"单题","id":"RJ-1215-01","subject":"数学","reason":"到期复测","minutes":8}],"budget":{},"tail":"到期未复测 1｜积压 0","generated_by":"每日计划.py R1"}' --json

# 草稿→已发布（固化后仅允许 status 迁移）
python agent-r3/src/runtime/gateway.py --ledger "<台账副本>" --mode real --role AG-DAILY `
  --op update --entity daily_plan --entity-id DP-2026-12-23 `
  --payload '{"status":"已发布"}' --json

# ---------- P4.1-A 飞书只读镜像本地载荷与对拍（不联网，仅在台账副本/测试目录用） ----------
# 构建本地镜像载荷：写 <台账>/_r3/mirror/<today>/payload.json（不联网、不写 R2）
python agent-r3/src/runtime/mirror.py --ledger "<台账副本>" --today 2026-12-23 --build --json

# 对拍：当前实时状态 vs 已保存镜像载荷（忽略时间戳）；一致 exit 0，有差异 exit 3
python agent-r3/src/runtime/mirror.py --ledger "<台账副本>" --today 2026-12-23 --diff --json

# ---------- P4.1-B 飞书只读镜像归档表同步（仅在授权后、且先 --build/--diff 一致时用） ----------
# 绑定独立飞书 Base 的归档表（只写配置，不联网）
python agent-r3/src/runtime/feishu_mirror.py --ledger "<台账副本>" --bind `
  --base-token "<独立BaseToken>" --table-id "<R3镜像归档表ID>" --json
# 只读飞书算差异计划（不写飞书）
python agent-r3/src/runtime/feishu_mirror.py --ledger "<台账副本>" --today 2026-12-23 --plan --json
# 执行 upsert 并写同步日志（只写独立「R3镜像归档」表）
python agent-r3/src/runtime/feishu_mirror.py --ledger "<台账副本>" --today 2026-12-23 --push --json

# ---------- P5 三窗接管：AG-QA（窗2）/ AG-WEEKLY（窗4）/ AG-EXAM（窗5）（仅在台账副本/fixture 上运行） ----------
# 跨平台环境变量（Linux/macOS bash；Windows PowerShell 用：$env:PYTHONPATH="agent-r3/src;agent-r3/src/state;agent-r3/src/runtime;agent-r3/src/tools"）
export PYTHONPATH="agent-r3/src:agent-r3/src/state:agent-r3/src/runtime:agent-r3/src/tools"

# P5 影子会话（三窗默认 fixture/台账均可 shadow；会采集只读工具并落 _r3/shadow/<date>/<ls_id>/）
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-QA --mode shadow --today 2026-12-23 --json
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-WEEKLY --mode shadow --today 2026-12-23 --json
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-EXAM --mode shadow --today 2026-12-23 --json

# 影子多工具对拍（必须与影子会话使用同一个 --today；可用 --group 指定产物目录，或 --role 自动找该角色最近影子会话）
python agent-r3/src/runtime/shadow.py --tools --ledger "<学情台账>" --today 2026-12-23 --role AG-QA --json

# P5 真实会话（必须 --idem-key；AG-RULE 仍不开放 real，传 --mode real --role AG-RULE 退出码为 2）
# 窗 2：答疑新增 HL 错题（自动起号 HL-、中文科目写入 17 列 CSV、四字段留空 + 补填=待窗3、自动挂 B 类转交单给窗3）+ 多提案逐笔执行
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-QA --mode real --today 2026-12-23 --idem-key real:qa:20261223:01 --actions '[{"op":"create","entity":"error_item","payload":{"subject":"MAT","source":"答疑","origin":"一元一次方程 第5题","dimension":"应用能力","q_grade":"Q4","exam_nature":"预测"}}]' --json

# 窗 4：周检阶段结论写入 S1 stage_fields + S卷-学期/导出/ 只新增副本 + S7 周盘点行
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-WEEKLY --mode real --today 2026-12-23 --idem-key real:wk:20261223:01 --actions '[{"op":"update","entity":"student_profile","entity_id":"student_profile","payload":{"stage_fields":{"period_type":"周检","review_date":"2026-12-23","conclusion":"本周复测完成率稳定，1题回退观察"}}}]' --json

# 窗 4：周排期（写官方 _复测排期表.md 一行一天；被排错题须原复测日期非空、未已退出且未重复排期）
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-WEEKLY --mode real --today 2026-12-23 --idem-key real:wk:20261223:02 --actions '[{"op":"create","entity":"recheck_task","payload":{"error_ids":["RJ-1215-01"],"due_date":"2026-12-25","round_type":"周检抽检","slot_class":"周检","quota":1}}]' --json

# 窗 5：校考 Q4 只记总分（写 S4 15 列考卷题库.csv + _r3/exam_paper 档案 + S7；不写六维、不刷新六维长期统计、不写 S1 校考字段）
python agent-r3/src/runtime/orchestrator.py --ledger "<学情台账>" --role AG-EXAM --mode real --today 2026-12-23 --idem-key real:ex:20261223:01 --actions '[{"op":"create","entity":"exam_paper","payload":{"subject_code":"ENG","exam_name":"英语小测","exam_date":"2026-12-20","exam_type":"周测","full_score":100,"my_score":86,"data_nature":"小测验","q_grade":"Q4"}}]' --json

# ---------- 方案甲灰度门禁（只写 _r3/，不碰 R2 文件、不建系统定时；详见 docs/R3-目标设备灰度部署手册-方案甲.md） ----------
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --init --shadow-days 14 --json
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --run-shadow-day --role AG-QA --today 2026-12-23 --json
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --progress --role AG-QA --json
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --duty --json
# 注：下一条切 r3_real 示例在跑满合格影子日（默认14天）前按 G06 门禁预期返回 rc=1
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --set-mode --role AG-QA --to r3_real --confirm-r2-disabled --r2-disabled-note "已停用R2窗2错题直写提示词与旧定时" --json
python agent-r3/src/runtime/gray_release.py --ledger "<学情台账>" --set-mode --role AG-QA --to r2_only --r2-disabled-note "回滚R2" --json

# ---------- 自测 ----------
# 全量发现（265 项）或单跑 test_p5（39 项）/ test_gray_release（17 项）；运行 unittest 前先设置上方 PYTHONPATH
python3 -m unittest discover -s agent-r3/tests -p "test_*.py"
python agent-r3/tests/test_p1.py -v
python agent-r3/tests/test_p2.py -v
python agent-r3/tests/test_p3.py -v
python agent-r3/tests/test_p3_1.py -v
python agent-r3/tests/test_p4.py -v
python agent-r3/tests/test_p4_1.py -v
python agent-r3/tests/test_p4_1b.py -v
python agent-r3/src/runtime/writer.py --selftest
python agent-r3/src/runtime/gateway.py --selftest
python agent-r3/src/runtime/scheduler.py --selftest
python agent-r3/src/runtime/shadow.py --selftest
python agent-r3/src/runtime/orchestrator.py --selftest
python agent-r3/src/runtime/mirror.py --selftest
python agent-r3/src/runtime/feishu_mirror.py --selftest
python agent-r3/src/runtime/policy.py --selftest
python agent-r3/src/runtime/store.py --selftest
python agent-r3/src/state/snapshot_builder.py --selftest
python agent-r3/src/state/model.py --selftest
python agent-r3/src/state/query.py --selftest
python agent-r3/src/tools/readonly.py --selftest
python agent-r3/src/runtime/gray_release.py --selftest
python agent-r3/tests/test_p5.py -v
python agent-r3/tests/test_gray_release.py -v
```

以上 14 个模块（`policy`/`model`/`query`/`snapshot_builder`/`store`/`readonly`/`scheduler`/`shadow`/`gateway`/`writer`/`orchestrator`/`mirror`/`feishu_mirror`/`gray_release`）均支持 `--rules` 与 `--selftest`（`--selftest` 打印 `结论：全部通过（n/n）` 且退出码 0，均不少于 2 个案例）；CLI 任务类脚本在非 `--json` 模式末尾带三行「本次沉淀」模板，`--json` 模式输出纯 JSON 信封。运行 unittest 或跨包脚本需带 `PYTHONPATH=agent-r3/src:agent-r3/src/state:agent-r3/src/runtime:agent-r3/src/tools`（PowerShell 分隔符用 `;`）。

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
├── writes/<date>/<session_id>/                  # P3/P4 真实会话产物（source_fingerprints / snapshot_summary / tool_* / proposals_result）
├── daily_plan/YYYY-MM-DD.json                   # P4.0 已固化每日计划（DP-YYYY-MM-DD，原子写+读回校验）
├── s1_stage_fields.json                         # P5 窗4阶段字段（current + 只增 history）
├── s1_exam_fields.json                          # P5 窗5校考字段（current + 只增 history，仅正式校考真题写）
├── exam_paper/<paper_id>.json                   # P5 窗5考卷完整档案（R3 元数据与六维原文）
├── learning_session/<session_id>.json           # P5 窗2课时进度线索详情（与 S7 #L 行对应）
├── mirror/YYYY-MM-DD/payload.json               # P4.1-A 飞书只读镜像本地载荷（不联网、不写飞书）
├── mirror/feishu_target.json                    # P4.1-B 绑定的独立归档 Base/表（运行态，不入库）
├── mirror/feishu_sync.jsonl                     # P4.1-B 飞书归档同步批次日志（append-only）
├── schedule.json                                # 任务表
├── events/YYYY-MM.jsonl                         # 事件日志 append-only
└── audit/YYYY-MM.jsonl                          # 审计记录 append-only + sha256 哈希链
```

真实写入 R2 文件时还会由 R2 共享层更新 `<台账>/_写入日志.jsonl`（不计入 R2 预期指纹差集）；真实写入经 R3 追加写者戳/标准业务行（如 `进度线索｜…`、`周盘点｜…`、`Q档改判｜…`）到 `<台账>/_共享层变更日志.md`（计入预期变化文件 S7）。

## 5. 核心规则速览

| 模块 | 规则 |
|---|---|
| 权限门 `policy.py` | P01 角色已登记｜P02 实体存在｜P03 在实体 write_roles 内｜P04 派生字段不可写｜P05 字段 writers/owner 校验｜P06 追加型只能 append｜P07 student_id 不可改｜P08 转交单建单/认领/结案与状态机｜P09 写入值校验｜P10 运行模式门（shadow 全影子，real 仅白名单）｜P11 实时读现网 existing（create 查重；daily_plan 同日期重复拒绝）｜P12 真实业务校验（掌握状态机含 `by` 角色校验/ISO 日期；转交单规则；每日计划 plan_id=DP-日期、名额≤4、任务数≤名额、slot 连续、尾行非空、有任务时名额 2/3/4、固化后仅允许 status 迁移） |
| 真实白名单 `REAL_ALLOW`（共 14 组 `(角色,实体)`，其余一律 P10） | ① AG-DAILY×`error_item` update（补填四字段 `mastery_status/error_cause/error_summary/recheck_date` + `last_action_at`）、×`daily_plan` create/update、×`handoff_ticket` create/update（接收本窗交接单）；② AG-INDEX×`handoff_ticket` create/update（窗1仍不可写 `error_item`）；③ **AG-QA**：`error_item` create（HL/答疑/补填标签）、`learning_session` create（含 `progress_clue` A/B 档）、`handoff_ticket` create/update；④ **AG-WEEKLY**：`student_profile` update（仅 `stage_fields`）、`error_item` create（ZY/周检或月检）与 update（仅 `mastery_status` 回退或阶段边 + 网关补 `last_action_at/deep_trace_tags`）、`recheck_task` create（周排期，含 `error_ids/quota`）、`handoff_ticket` create/update；⑤ **AG-EXAM**：`exam_paper` create（Q1/Q4 六维门槛）、`error_item` create（XK/校）与 update（仅 `q_grade/exam_nature/deep_trace_tags/last_action_at` Q档改判）、`handoff_ticket` create/update。AG-RULE 不在 real 白名单 |
| 写入适配器 `writer.py` | R01 R2 文件只经共享层写盘｜R02 固定目标｜R03 实时读 existing｜R04 最小差异段+写后全文校验｜R05 CSV 17 列其他行不动｜R06 转交单行永不删、结案移入已结｜R07 追加 S7 写者戳｜R08 共享层非 0 原样带出｜R09 转交单自动续号 `T-####` 插入未结表、默认待认领、dedupe 防重｜R10 daily_plan 只写 `_r3/daily_plan/<date>.json`（文件锁+原子写+读回校验）并追加 S7 |
| 网关 `gateway.py` R6 | shadow：写影子草稿+审计+事件；real：**单次 submit 仅 1 动作**（多动作按 P10 拒，由总控逐笔调用），P10 预检（含 `create_fields`/`update_fields`）→默认补齐（错题按角色前缀续号、考卷 `KJ-` 续号、排期 `recheck_id`、转交单 `from_agent/dedupe_key` 等）→P11 读 existing 查重→policy→writer；`changed_files` 取 writer 实测 sha 差集；成功审计 `OK`+事件 `real_write`，写失败审计 `W_FAIL`+告警 |
| 会话/调度 | `LS-YYYYMMDD-<角色码>-NN`；`idem_key` 幂等；优先级 1–6；失败最多 2 次；real 模式必须显式 `idem_key` 或 `task_id` |
| 总控 `orchestrator.py` R5 | shadow 六角色可跑、R2 指纹必须完全一致；`O15` 灰度锁（台账启用 `gray_release.json` 且 `enforce=true` 时，real 在创建任务/会话前拦截非 `r3_real` 角色，`code=3`、`gray_blocked=true`、零任务与 R2 副作用）；real 开放 5 角色 `AG-DAILY/AG-INDEX/AG-QA/AG-WEEKLY/AG-EXAM`（`AG-RULE` 仍拒，`code=2`）；real 多提案时**逐笔调用网关 submit** 后合并 `proposals` 汇总（index 重排、`ok=all`）并统一做 R2 指纹差集对账（`r2_consistent`、`missing_expected`、`unexpected_changed`）与 `runtime_targets` 存在性校验；未给 `actions` 时 AG-INDEX 自动认领、AG-DAILY 自动固化计划，三新窗不捏造业务写提案 |
| 灰度门禁 `gray_release.py` R1 | 方案甲灰度状态账本（`r2_only`/`r3_shadow`/`r3_real`），只写 `<台账>/_r3/gray_*.json(jsonl)`；`run_shadow_day` 真跑 shadow 会话 + 当场 `shadow.compare_shadow_tools` 全绿才记 1 个合格影子日（同日去重）；切 `r3_real` 门禁 `G06`（默认 ≥14 天且最近合格日 ≤2 天）+ `G08`（`--confirm-r2-disabled` 与非空说明 + 审计链完整）；禁止 `r2_only→r3_real` 跳级、`AG-RULE` real、`AG-EXAM` 固定定时（`G03`/`G04`/`G05`）；`r3_real→r2_only` 回滚无条件放行；`duty_board` 输出各项职责当前归 R2 还是 R3 |
| 对拍 `shadow.py` R2 | H01–H05 原复测队列对拍/指纹/审计链保留；新增 H06/H07：`--tools` 对指定影子会话目录全部 `tool_*.json` 重新调用同名只读函数做规范化深比较（须传相同 `--today`），并核对 R2 指纹与审计哈希链；任一不一致 `code=1` |
| 镜像 `mirror.py` | M01 不联网/不读不写飞书｜M02 固定 8 表按主键排序｜M03 主键缺失/重复拒绝｜M04 对比与哈希忽略易变时间戳｜M05 `--build` 只写 `_r3/mirror/<date>/payload.json`｜M06 `--diff` 对拍一致 exit 0、差异/缺失 exit 3｜M07 manifest 记行数与 content_sha256｜M08 `--diff` 只读、快照校验有 error 拒绝 |
| 飞书归档 `feishu_mirror.py` | F01 只写独立「R3镜像归档」表、不写 R2｜F02 目标 Base 不得等于 R2 base_id、表不得是 R2 槽位表｜F03 同步前要求本地载荷存在且与当前快照一致｜F04 固定 8 字段、记录标识=表名\|主键｜F05 忽略易变时间戳使同状态计划为 0 变更｜F06 只 upsert + 标「已删除」不物理删｜F07 `--plan` 只读飞书、`--push` 才写并追加同步日志｜F08 固定 `--as user` 走 lark-cli 类型化命令 |

## 6. 只读 / 写入边界

| 对象 | P1 | P2 影子 | P3 真实白名单 |
|---|---|---|---|
| R2 脚本 `scripts/*.py` | 子进程只读调用 | 同左 | 只通过 `共享层写入.py` 写；不改脚本 |
| R2 主数据 CSV/JSON/md | 只读 | 只读；前后 sha256 比对 | 除 P3/P4 已有目标外，P5 新增允许且仅限：`S卷-学期/错题库-S.csv`（HL/ZY/XK 新增与白名单字段更新）、`_复测排期表.md`（窗4排期行）、`S卷-学期/考卷题库.csv`（窗5严格15列）、`校考六维/校考六维-*.csv`（窗5 Q1六维）、`六维长期统计.json/.md`、`家长报告.json/.md`、`家长报告-同步.txt`（窗5非Q4六维刷新）、`S卷-学期/导出/*.md`（窗4只新增阶段导出副本）、`_跨窗转交单.md`（白名单四窗建单/认领/结案）；**全部经 R2 `共享层写入.py` 写入**，共享层自写 `_写入日志.jsonl`，R3 经共享层追加 `_共享层变更日志.md` |
| 飞书表 | 不读不写 | 不读不写 | P4.1-A 不读不写；P4.1-B 仅在显式 `--plan/--push` 时读独立归档表、`--push` 只写独立「R3镜像归档」表；R2 五张业务表不读不写 |
| `<台账>/_r3/**` | 只写 `--out` 快照 | 写 sessions/shadow/events/audit/schedule | 额外写 `writes/`、`daily_plan/`、`mirror/`、`s1_stage_fields.json`、`s1_exam_fields.json`、`exam_paper/`、`learning_session/` |
| Git | 不提交不推送 | 不提交不推送 | 不提交不推送 |

> 定性不变：权限门是运行时强制，本地文件仍可被绕过脚本编辑；R3 以 R2 指纹、审计哈希链、共享层身份门/锁/写入日志发现并限制真实写入。

## 7. 自测结果（2026-12-23，开发环境临时脱敏 fixture 台账）

- **全量 unittest 共 265 项全部通过**（`unittest discover` 80s 左右）：
  - `test_p1.py` 27/27、`test_p2.py` 31/31、`test_p3.py` 33/33、`test_p3_1.py` 30/30、`test_p4.py` 33/33、`test_p4_1.py` 23/23、`test_p4_1b.py` 32/32（原 209 项保留全过；仅 `test_p4.py` 中 orchestrator 版本断言随规则新增从 R4 同步为 R5）
  - `test_p5.py` **39/39**（1.2.0 契约与指纹覆盖、只读工具、三窗 P10/P11/P12 正反边界、网关默认补齐、B/C 自动转交单、窗 3 补填收单闭环、周排期官方模板与缺表初始化、考卷 Q1/Q4 全链路、总控多提案隔离、多工具影子对拍等）
  - `test_gray_release.py` **17/17**（方案甲初始化与幂等、天数上下限、窗 5 禁固定定时 G04、AG-RULE 禁 real G03、状态机禁跳级 G05、一键回滚无条件放行、合格影子日认证与同日去重、14 天默认门槛与陈旧拦截、确认门与审计链门 G08、orchestrator O15 灰度锁 code=3 零任务/R2 副作用及 CLI 退出码、切后 real 放行他窗仍拦、职责归属表过渡文案、事件流水 JSONL 与 R2 零改动）
- **14 个模块 `--selftest` 共 85 项全部通过（全部 `rc=0` 且含 `结论：全部通过`），14 个模块 `--rules` 均正常输出**：
  - `policy` 8/8｜`model` 3/3｜`snapshot_builder` 4/4｜`store` 5/5｜`query` 4/4｜`readonly` 8/8｜`scheduler` 4/4｜`shadow` 6/6｜`gateway` 11/11｜`writer` 8/8｜`orchestrator` 10/10｜`mirror` 5/5｜`feishu_mirror` 5/5｜`gray_release` 4/4
- **R2.9.39 零改动**：`git diff --name-only -- . ':!agent-r3'` 为空、`git status` 中无 R2 目录/文件变更；影子会话前后 R2 指纹完全一致；真实会话 `r2_consistent=True` 且 `unexpected_changed=[]`、`missing_expected=[]`。
- 顺带修复历史潜伏 bug：`snapshot_builder.ID_RE` 原含捕获组 `(HL|RJ|…)`，`findall` 只返回前缀 `'RJ'`，导致 `_复测排期表.md` 中的排期编号无法匹配错题；改为 `_full_ids` 用 `finditer` 取 `group(0)` 完整编号（排期与执行记录两处同修）。

## 8. 当前边界 / 后续

- **R3 权限定性**：权限门、`REAL_ALLOW`、字段 `writers` 是 **R3 进程内的运行时强制（协作约定，非技术隔离）**。同一操作系统用户仍可用外部脚本或手工编辑文件绕过网关；R3 依靠「写入必经 GW + R2 共享层写入（锁/身份门/`_写入日志.jsonl`）+ 会话前后 R2 文件 sha256 指纹对账 + 审计哈希链 + 影子对拍」发现并拦截越界结果，不宣称 OS 级沙箱隔离。
- **六窗口 real 接管现状**：AG-INDEX（窗1，转交单/每日学习非错题部分按白名单）、AG-DAILY（窗3，复测回写/独占补填四字段/本窗转交单/每日计划固化）、AG-QA（窗2，P5）、AG-WEEKLY（窗4，P5）、AG-EXAM（窗5，P5）已在 **fixture/台账副本** 具备受控 real 能力；**AG-RULE（窗6）仍未开放教学台账 real 写入**（契约/教材册次变更提案流程未实现）。
- **真实设备使用前提**：当前 P5 所有 real 验证均在临时脱敏 fixture 台账上完成，未在任何真实学生台账上执行过。按项目约定，本开发机只做开发/打包/安装自检与 fixture 测试，不跑真实学生流程、不建定时任务。灰度节奏用户已于 2026-12-23 拍板选定 **方案甲（2甲）**（详见总体设计 19.10）：目标设备先跑 **1–2 周全窗影子对拍** → 切 **窗 2 real**（同步停 R2 窗 2 错题写入与旧触发）→ 切 **窗 4 real**（同步停 R2 窗 4 写入与旧定时）→ **窗 5 按需手动触发（不设固定定时）**；交接单与排期表坚持「同一写入职责同一时刻只归一边」防双写。**当前仍不执行真实设备切换**。
- **窗 5 特殊约定**：按 R2，窗口 5 不设固定定时任务；日常掌握状态（含 `error_item.mastery_status` 首次四字段补填）仍归窗口 3，窗 5 的校考 Q 档与日常掌握分开，窗 5 新增校考错题由自动 C 类交接单交窗 3 排日常复测。
- **飞书**：P4.1-B 独立飞书只读归档 Base 保持原样（26 条开发样例记录），P5 不读不写飞书、不改 R2 五张飞书业务表。未提交、未推送任何 git commit。
- **2026-12-23 用户审阅拍板（1A / 2甲 / 3先不动）**：**1A** 继续留本地审阅，不 commit、不 push；**2甲** 未来目标设备灰度按方案甲（如上）；**3先不动** P6（AG-RULE 受控提案、窗 1 补全、P5 实体扩入飞书归档表）全部暂缓。详见《决策记录-D1-D10》「P5 审阅拍板记录」。

- **方案甲灰度锁（已交付工具，尚未在真实设备启用）**：`gray_release.py --init` 默认 `enforce=true` 开启灰度锁；开启后 `orchestrator` 的所有 `real` 调用（含此前 P3/P4 已支持 real 的 `AG-DAILY`/`AG-INDEX`）都会被要求对应角色处于 `r3_real` 否则 `code=3` 拦截（未 `init` 或 `--no-enforce` 时不拦截，完全兼容旧行为）。灰度锁只约束 R3 `orchestrator`（协作约定，非技术隔离），停 R2 提示词写入与旧定时仍需家长在目标设备手动完成。

## 9. 文档索引

- 设计总稿：`docs/R3.0-智能体总体设计.md`（第 14–18 节为 P3–P4.1-B 落地对照，**第 19 节为 P5 三窗接管落地对照**）
- 状态模型（人读）：`schemas/state-model-v1.md`（`version: 1.2.0`，第 3–7 节由 JSON 同源生成，含 11.5 P5 补充）
- 状态模型（机读）：`schemas/state-model-v1.json`（`v1.2.0`）
- 方案甲目标设备操作手册：`docs/R3-目标设备灰度部署手册-方案甲.md`（安装自检、1–2 周对拍、逐窗切 real 停 R2 清单、防双写衔接、一键回滚、报错速查）
- 决策记录：`docs/决策记录-D1-D10.md`（含 P3–P4.1-B 及 **P5「按R2」收敛决策与变更记录**）
- 分账与脚本四件套台账：`references/r3-agent-log.md`（第 12 节 P5 分账、自测与全量回归记录）
