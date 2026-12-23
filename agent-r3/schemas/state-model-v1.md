# R3 状态模型 V1（state-model-v1）

- 契约版本：`edu-state-model/v1`（`version: 1.1.0`，2026-12-23 P2 增补字段 `writers` 可写角色列表，向后兼容）
- 机读契约：[`state-model-v1.json`](state-model-v1.json)（本文件与其同源；字段/枚举/主键以 JSON 为准，改契约先改 JSON 再同步本文件）
- 基线：R2.9.39（`assets/五表字段契约.json`、17 列错题表、五张表模板、`学生配置.json`、`知识图谱.csv`、教材页码对照表.md、`_跨窗转交单.md`、`_复测排期表.md`）
- 日期：2026-12-23

## 1. 用途与约定

V1 状态模型描述 R3 状态库的全部实体：字段、主键、枚举、关系、字段级读写属主、状态机与隐私保留。它服务三件事：快照迁移（R2→V1）、运行时权限门（P2 起）、审计与查询。

约定：

| 项 | 约定 |
|---|---|
| 日期 | `YYYY-MM-DD` |
| 时间 | `YYYY-MM-DD HH:MM:SS`（本地时间 UTC+08:00） |
| 主键 | 大写前缀 + 连字符；`record_id` 前缀 `HL`(答疑)/`RJ`(日检)/`ZY`(周检·作业)/`XK`(校考·预) |
| 追加型 | `event_log`、`audit_record` 只追加，不改写；`audit_record` 带哈希链 |
| 软外键 | `relations[].kind = soft` 为业务语义引用，不强制外键存在，只做格式检查 |
| 派生字段 | 名称 `derived.` 开头或 `derived: true`，由迁移器/查询器计算，任何角色不可直接写 |
| 校验分级 | 缺实体/缺主键/缺必填/主键重复 = **error**；枚举越界/编号 pattern/未知字段 = **warning**（兼容 R2 历史值，不丢数据） |

## 2. 角色码

`ORCH`（总控）｜`AG-INDEX`（窗口 1 今日学习）｜`AG-QA`（窗口 2 课堂答疑）｜`AG-DAILY`（窗口 3 晚间日检）｜`AG-WEEKLY`（窗口 4 周月检）｜`AG-EXAM`（窗口 5 校考分析）｜`AG-RULE`（窗口 6 系统规则）｜`SCHED`（调度器）｜`GW`（网关，唯一写入执行者）｜`PARENT`｜`STUDENT`。

## 3. 枚举

| 枚举名 | 取值 |
|---|---|
| `subject_code` | CHN 语文 / MAT 数学 / ENG 英语 / POL 道法 / HIS 历史 / GEO 地理 / BIO 生物 / PHY 物理 / CHE 化学 |
| `stage` | 小学 / 初中 / 高中 |
| `term` | 上学期 / 下学期 / 暑假 / 寒假 |
| `exam_mode` | 中考 / 高考 / 日常 / 其他 |
| `homework_pressure` | 低 / 中 / 高 |
| `book` | S（学期卷） / D（假期卷） |
| `dimension` | 基础识记 / 概念理解 / 应用能力 / 综合运用 / 词汇概念 / 其他 |
| `source` | 日检 / 答疑 / 周检 / 月检 / 校 / 预 / 作业 / 其他 |
| `error_cause` | 审题 / 计算 / 计算失误 / 概念理解 / 概念混淆 / 注意力 / 词汇概念 / 记忆遗忘 / 方法不当 / 其他 |
| `mastery_status` | 未开始 / 短期通过 / 当堂通过 / 24小时独立通过 / 7天变式通过 / 稳定 / 观察稳定 / 已退出 |
| `q_grade` | Q1 / Q2 / Q3 / Q4 / Q5 |
| `exam_nature` | 真 / 预测 / 小测验 / 作业 / 模考 / 其他 |
| `class_label` | A / B / C |
| `round_type` | 24h / 7天变式 / 15–30天综合 / 当堂确认 / 周检抽检 / 月检抽检 |
| `slot_class` | 保底 / 积压 / 超期 / 7天变式 / B组 / 周检 / 月检 / C周检 |
| `recheck_state` | 待排 / 已排 / 已入队 / 已完成 / 已顺延 / 已跳过 / 已作废 |
| `recheck_result` | 通过 / 未通过 / 部分通过 / 未作答 / 不适用 |
| `priority` | 高 / 中 / 低 |
| `handoff_status` | 待认领 / 已认领 / 已完成 / 已作废 |
| `trigger_type` | A越界指路 / B半成品交接 / C新数据待消费 / D到期待执行 |
| `exam_type` | 月考 / 期中 / 期末 / 周测 / 模拟 / 校考 / 其他 |
| `volume` | 上册 / 下册 / 全一册 |
| `session_status` | 进行中 / 已完成 / 已中止 |
| `session_trigger` | 定时 / 用户 / 转交 / 复测到期 / 手动 |
| `plan_status` | 草稿 / 已发布 / 已归档 |
| `event_type` | 出题 / 复测 / 状态迁移 / 写入 / 转交 / 调度 / 告警 / 人工操作 / 影子对拍 / 其他 |
| `severity` | info / warn / error |
| `event_source` | 网关 / 脚本 / 人工 / 迁移 |
| `roles` | 见第 2 节 |

## 4. 实体（14 个）

> 字段表列：字段（必填标 `*`）｜类型｜属主｜说明。枚举字段写枚举名；完整字段属性（required/pattern/desc）见 JSON。

### 4.1 学生档案 `student_profile`

- 主键：`student_id`（`^EDU-[0-9a-f]{8}$`）
- 存储：`学生配置.json` + `_实例身份卡.json`（快照副本）
- 读：全部；写：`PARENT`、`GW`、`AG-RULE`

| 字段 | 类型 | 属主 | 说明 |
|---|---|---|---|
| `student_id`* | string | GW | 实例 ID，来自身份卡，不存真实姓名 |
| `nickname`* | string | PARENT | 称呼/脱敏昵称 |
| `stage`* / `grade`* / `term`* | enum/string/enum | PARENT | 学段/年级/学期 |
| `region` / `textbook_version` | string | PARENT | 地区、教材版本 |
| `exam_mode`* | enum | PARENT | 升学口径 |
| `subject_codes`* | enum[] | PARENT | 在读科目码 |
| `weekly_available_hours`* | number | PARENT | 每周可用小时 |
| `homework_pressure`* | enum | PARENT | 作业压力 |
| `base_level` / `target_level` | string | PARENT | 当前/目标水平 |
| `weak_subjects` | enum[] | PARENT | 薄弱科目 |
| `parent_support` | string | PARENT | 家长支持方式 |
| `daily_fields` / `stage_fields` / `exam_fields` | object | PARENT | 扩展字段（不固定 schema） |
| `updated_at`* | datetime | GW | 最后更新 |

### 4.2 科目 `subject`

- 主键：`subject_code`；存储：契约内静态实体；读：全部；写：`AG-RULE`
- 字段：`subject_code`*（enum subject_code）、`name`*、`is_major`*（bool，语数英及初中后阶段物化为主科）、`sort_order`*（int 1–9）。

### 4.3 知识点 `knowledge_point`

- 主键：`kp_id`（`^KP-[A-Z]{3}-[0-9]{4}$`）；存储：`知识图谱.csv`；读：全部；写：`AG-DAILY`、`AG-INDEX`、`AG-RULE`

| 字段 | 类型 | 属主 | 说明 |
|---|---|---|---|
| `kp_id`* | string | AG-RULE | `KP-<科目码>-四位流水` |
| `subject_code`* | enum | AG-RULE | 所属科目 |
| `chapter`* / `name`* | string | AG-RULE | 章节/名称 |
| `prerequisite_ids` | string[] | AG-RULE | 前置知识点（同科按名称解析） |
| `common_error_causes` | string[] | AG-QA | 常见错因 |
| `mastery_status`* | enum | AG-DAILY | 掌握状态 |
| `review_refs` | string[] | AG-DAILY | 复测记录引用 |
| `last_reviewed_at` | date | AG-DAILY | 最近复核 |
| `evidence_refs` | string[] | AG-DAILY | 掌握证据 |
| `created_at`* / `updated_at`* | datetime | GW | 时间戳 |

### 4.4 错题 `error_item`

- 主键：`record_id`（`^(HL\|RJ\|ZY\|XK)-[0-9]{4}-[0-9]{2,3}$`）
- 存储：`S卷-学期/错题库-S.csv`、`D卷-假期/错题库-D.csv`（**17 列不增不减、列序不动**）；读：全部；写：`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`

| # | 字段 | R2 列名 | 类型 | 属主 |
|---|---|---|---|---|
| 1 | `record_id`* | 记录编号 | string | AG-INDEX |
| 2 | `subject`* | 科目 | enum subject_code | AG-INDEX |
| 3 | `dimension` | 维度 | enum dimension | AG-QA |
| 4 | `source`* | 来源 | enum source | AG-INDEX |
| 5 | `origin`* | 具体出处 | string | AG-INDEX |
| 6 | `textbook_location` | 教材定位 | string | AG-DAILY |
| 7 | `page` | 页码 | string | AG-DAILY |
| 8 | `textbook_anchor` | 教材锚点 | string | AG-EXAM |
| 9 | `error_cause` | 错因类别 | enum error_cause | AG-QA |
| 10 | `error_summary` | 错因摘要 | string | AG-QA |
| 11 | `mastery_status` | 掌握状态 | enum mastery_status | AG-DAILY |
| 12 | `deep_trace_tags` | 关联深度追踪 | string | AG-QA |
| 13 | `q_grade` | 数据状态(Q档) | enum q_grade | AG-EXAM |
| 14 | `exam_nature` | 数据可信度(考试性质) | enum exam_nature | AG-EXAM |
| 15 | `entered_at`* | 录入时间 | date | AG-INDEX |
| 16 | `recheck_date` | 复测日期 | date | AG-DAILY |
| 17 | `last_action_at` | 最后动作日期 | date | AG-DAILY |
| — | `book`* | （派生自所在文件） | enum S/D | GW |
| — | `derived.is_backlog` | — | bool（派生） | GW |
| — | `derived.is_overdue` | — | bool（派生） | GW |
| — | `derived.class_label` | — | enum class_label（派生：从标签解析 `分流=`） | GW |
| — | `derived.kp_id` | — | string（派生：按科目+文本匹配知识点） | GW |

派生口径：`is_backlog` = 未退出 且 掌握状态为空/短期通过 且 `last_action_at` 距 today > 7 天；`is_overdue` = 未退出 且 `recheck_date <= today`；已退出态含 7天变式通过/稳定/观察稳定/已退出。

### 4.5 深度追踪 `deep_track`

- 主键：`track_id`（`^DT-[0-9A-Za-z-]+$`）；存储：R2 飞书表 3 / R3 运行态 JSON（P2 起）；P1 快照留空
- 读：全部；写：`AG-QA`、`AG-DAILY`
- 字段：`track_id`*、`error_id`*（→ error_item）、`question_id`、`seq_no`*、`error_cause`、`skill_tag`、`half_step_prompt`、`answer_chain`(string[])、`correction_mode`、`mastery_signal`(AG-DAILY)、`teacher_note`、`source_ref`、`created_at`*、`updated_at`*。

### 4.6 复测任务 `recheck_task`

- 主键：`recheck_id`（`^RT-(HL\|RJ\|ZY\|XK)-[0-9]{4}-[0-9]{2,3}-(24H\|W7\|D30\|CLS\|WK\|MK)$`）
- 存储：`_r3/recheck_tasks.json`（运行态）；快照由错题复测日期 + `_复测排期表.md` 派生
- 读：全部；写：`AG-DAILY`（执行结果）、`SCHED`（排期字段）、`GW`

| 字段 | 类型 | 属主 | 说明 |
|---|---|---|---|
| `recheck_id`* | string | AG-DAILY | `RT-<record_id>-<轮次码>` |
| `error_id`* | string | AG-DAILY | 所属错题 |
| `round_type`* | enum round_type | AG-DAILY | 24h / 7天变式 / 15–30天综合 / 当堂确认 / 周检抽检 / 月检抽检 |
| `due_date`* | date | AG-DAILY | 到期日（来自错题复测日期） |
| `scheduled_date` | date | SCHED | 排期日（来自排期行） |
| `slot_class` | enum slot_class | SCHED | 排期槽类型 |
| `priority` | enum priority | SCHED | 优先级 |
| `group_id` | string | AG-DAILY | B 组组号 |
| `state`* | enum recheck_state | AG-DAILY | 任务状态 |
| `result` | enum recheck_result | AG-DAILY | 复测结果 |
| `prompt_count` / `independent` | int / bool | AG-DAILY | 提示次数 / 是否独立 |
| `defer_history` | array | SCHED | 顺延历史 `[{date, reason}]` |
| `executed_in_session` | string | GW | 执行会话 ID |
| `executed_at` | datetime | AG-DAILY | 执行时间 |
| `q_upgrade` | enum q_grade | AG-DAILY | 复测后 Q 档建议 |
| `created_at`* / `updated_at`* | datetime | GW | 时间戳 |

快照派生口径：掌握状态为空/短期通过/当堂通过 → `24h`（码 24H）；24小时独立通过 → `7天变式`（W7）；已退出态不再派生任务；排期表中的日期/槽类型只填 `scheduled_date/slot_class`，不改 `due_date`。

### 4.7 考卷 `exam_paper`

- 主键：`paper_id`（`^KJ-[0-9A-Za-z]+-[一-龥]+-[一-龥]+-[0-9]+$`）；存储：R2 校考档案 / R3 运行态（P3 起）；P1 快照留空；读：全部；写：`AG-EXAM`
- 字段：`paper_id`*、`subject_code`*、`exam_name`*、`exam_date`*、`exam_type`*（enum exam_type）、`full_score`*、`my_score`*、`class_rank`、`grade_rank`、`data_nature`（enum exam_nature）、`entered_by`（enum roles）、`source_file`、`created_at`*、`updated_at`*。

### 4.8 考卷六维明细 `exam_six_dim`

- 主键：联合 `(paper_id, dimension)`；存储同上；P1 快照留空；读：`ORCH/AG-EXAM/AG-WEEKLY/AG-DAILY/AG-RULE/PARENT`；写：`AG-EXAM`
- 字段：`paper_id`*、`dimension`*（enum dimension）、`score`*、`full_score`*、`loss_score`、`rank_in_paper`、`error_count`、`evidence_ref`、`mastery_signal`、`created_at`*。

### 4.9 学习会话 `learning_session`

- 主键：`session_id`（`^LS-[0-9]{8}-(AG-INDEX\|AG-QA\|AG-DAILY\|AG-WEEKLY\|AG-EXAM\|AG-RULE\|ORCH)-[0-9]{2}$`）
- 存储：`_r3/sessions/<session_id>.json` + `sessions.jsonl`；P1 留空；读：全部；写：`GW`、`ORCH`
- 字段：`session_id`*、`student_id`*、`agent_role`*（enum roles）、`window`（1–6）、`date`*、`started_at`*、`ended_at`、`status`*（enum session_status）、`trigger`（enum session_trigger）、`input_refs`(string[])、`output_refs`(string[])、`summary`、`tokens_in`、`tokens_out`、`shadow`(bool)、`created_at`*、`updated_at`*。

### 4.10 每日计划 `daily_plan`

- 主键：`plan_id`（`^DP-[0-9]{4}-[0-9]{2}-[0-9]{2}$`）；存储：`_r3/daily_plan/<plan_date>.json`；P1 留空；读：全部；写：`AG-DAILY`、`SCHED`
- 字段：`plan_id`*、`student_id`*、`plan_date`*、`weekday`、`quota`*（2/3/4 封顶 4）、`backlog`*、`overdue`*、`backlog_mode`*（bool）、`tasks`*（array：slot/type/id/subject/reason/tags）、`budget`（object）、`tail`*（固定尾行）、`generated_by`、`generated_at`*、`session_id`、`status`（enum plan_status）、`created_at`*、`updated_at`*。
- 与 R2 `每日计划.py --json` 输出 schema `edu-daily-plan/v1` 字段一一对应（quota/backlog/overdue/backlog_mode/tasks/budget/tail）。

### 4.11 事件日志 `event_log`（append-only）

- 主键：`event_id`（`^EV-[0-9]{8}-[0-9]{6}$`）；存储：`_r3/events/YYYY-MM.jsonl`；读：全部；写：`GW`、`ORCH`
- 字段：`event_id`*、`occurred_at`*、`event_type`*、`actor_role`*、`entity_type`*、`entity_id`*、`action`*、`before`(object)、`after`(object)、`severity`*、`session_id`、`correlation_id`、`source`（enum event_source）、`payload`(object，仅脱敏信息)。

### 4.12 审计记录 `audit_record`（append-only + 哈希链）

- 主键：`audit_id`（`^AU-[0-9]{8}-[0-9]{6}$`）；存储：`_r3/audit/YYYY-MM.jsonl`；读：`ORCH/AG-RULE/PARENT/GW`；写：`GW`
- 字段：`audit_id`*、`ts`*、`actor_role`*、`actor_id`、`action`*、`entity_type`*、`entity_id`*、`field_changes`（array `[{field,before,after}]`）、`allowed`*、`reason`、`policy_ref`*、`prev_hash`、`record_hash`*、`session_id`、`correlation_id`。

### 4.13 教材册与页码锚点 `textbook_volume`

- 主键：`tb_id`（`^TB-[A-Z]{3}-[0-9]{2}$`）；存储：`教材/教材页码对照表.md`；读：全部；写：`AG-EXAM`、`AG-RULE`
- 字段：`tb_id`*、`subject_code`*、`volume`*（enum volume）、`version`*、`edition`、`print_run`、`unit`、`lesson`、`start_page`、`page_range`、`four_photos_complete`*（bool）、`ebook_file`、`confirmed_date`、`body_page_shot`*（bool）、`progress`（object，AG-DAILY）。

### 4.14 跨窗转交单 `handoff_ticket`

- 主键：`ticket_id`（`^T-[0-9]{4}$`）；存储：`_跨窗转交单.md` 表格行；读：全部；写：六个 AG-* 与 `GW`
- 字段：`ticket_id`*、`created_at`*、`from_agent`*（enum roles）、`to_agent`*、`item`*、`quote`、`trigger_type`*（enum trigger_type）、`status`*（enum handoff_status）、`deadline`（自由文本，如“当晚”）、`claimed_at`、`closed_at`、`result`、`dedupe_key`*（`日期|从|到|事项`，幂等）。
- 窗口号映射：窗口 1→`AG-INDEX`、2→`AG-QA`、3→`AG-DAILY`、4→`AG-WEEKLY`、5→`AG-EXAM`、6→`AG-RULE`。

## 5. 关联关系（19 条）

| # | 从 | 到 | 基数 | 经由 | 类型 | 说明 |
|---|---|---|---|---|---|---|
| 1 | subject | knowledge_point | 1—N | subject_code | fk | 科目下知识点 |
| 2 | subject | textbook_volume | 1—N | subject_code | fk | 科目下教材册 |
| 3 | knowledge_point | knowledge_point | N—N | prerequisite_ids | self | 前置知识点 |
| 4 | knowledge_point | error_item | 1—N | derived.kp_id | soft | 错题挂知识点 |
| 5 | error_item | deep_track | 1—N | error_id | fk | 错题拆步骤 |
| 6 | error_item | recheck_task | 1—N | error_id | fk | 错题派生多轮复测 |
| 7 | recheck_task | learning_session | N—1 | executed_in_session | soft | 任务在某会话执行 |
| 8 | exam_paper | exam_six_dim | 1—N | paper_id | fk | 卷→六维明细 |
| 9 | exam_paper | error_item | 1—N | origin 考卷编号 | soft | 校考错题溯源 |
| 10 | student_profile | learning_session | 1—N | student_id | fk | 会话归属 |
| 11 | student_profile | daily_plan | 1—N | student_id | fk | 计划归属 |
| 12 | learning_session | daily_plan | 1—N | session_id | soft | 生成计划的会话 |
| 13 | learning_session | event_log | 1—N | session_id | soft | 会话事件 |
| 14 | learning_session | audit_record | 1—N | session_id | soft | 会话审计 |
| 15 | recheck_task | event_log | 1—N | entity_id | soft | 任务状态迁移事件 |
| 16 | textbook_volume | error_item | 1—N | textbook_anchor | soft | 教材锚点引用 |
| 17 | student_profile | exam_paper | 1—N | 台账归属 | soft | 校考档案归属 |
| 18 | daily_plan | recheck_task | 1—N | tasks[].id | soft | 计划选入的任务 |
| 19 | event_log | audit_record | 1—0..1 | correlation_id | soft | 写事件与审计成对 |

## 6. 状态机

### 6.1 `error_item.mastery_status`

```
未开始 → 短期通过 / 当堂通过 → 24小时独立通过 → 7天变式通过 → 稳定 → 观察稳定
任意状态 → 已退出（需审计记录）
```

- 迁移执行方：AG-DAILY（日检）、AG-QA 仅可置“短期通过/当堂通过”，AG-WEEKLY 负责稳定/观察稳定，PARENT 可置“已退出”。

### 6.2 `recheck_task.state`

```
待排 → 已排 → 已入队 → 已完成
待排/已排 → 已顺延 → 待排
任意 → 已跳过（记原因） / 已作废（需审计）
```

### 6.3 `handoff_ticket.status`

```
待认领 → 已认领 → 已完成
待认领/已认领 → 已作废（AG-INDEX 或 PARENT）
```

### 6.4 `learning_session.status`

```
进行中 → 已完成 / 已中止（ORCH、GW 或 PARENT 中止）
```

### 6.5 `daily_plan.status`

```
草稿 → 已发布 → 已归档
```

## 7. 读写权限矩阵

| 实体 | 读 | 写 | 备注 |
|---|---|---|---|
| student_profile | 全部 | PARENT、GW、AG-RULE | 档案归家长；AG-RULE 改学习配置 |
| subject | 全部 | AG-RULE | 静态字典 |
| knowledge_point | 全部 | AG-DAILY、AG-INDEX、AG-RULE | 掌握状态归 AG-DAILY |
| error_item | 全部 | AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM | 17 列不增删；写入经 GW+共享层锁 |
| deep_track | 全部 | AG-QA、AG-DAILY | 深度追踪归答疑 |
| recheck_task | 全部 | AG-DAILY、SCHED、GW | 执行 vs 排期分属不同角色 |
| exam_paper | 全部 | AG-EXAM | 校考档案 |
| exam_six_dim | 全部 | AG-EXAM | 同上 |
| learning_session | 全部 | GW、ORCH | 网关落盘 |
| daily_plan | 全部 | AG-DAILY、SCHED | 每日计划脚本产出后固化 |
| event_log | 全部 | GW、ORCH | append-only |
| audit_record | ORCH、AG-RULE、PARENT、GW | GW | append-only + 哈希链 |
| textbook_volume | 全部 | AG-EXAM、AG-RULE | 教材锚点 |
| handoff_ticket | 全部 | 六 AG-*、GW | 建单/认领/结案 |

字段级属主（owner）见 JSON 每个字段的 `owner`；每个字段另带 `writers`（可写角色列表，无则回退到 `owner`）。角色只能写自己出现在 `writers` 内的字段，其余字段只能读；派生字段不可写；只归 GW 写的系统时间戳由网关自动补齐。

## 8. 隐私与保留

- 不存真实姓名/学校/班级：`student_id` 用实例 ID，`nickname` 用称呼。
- 事件与审计只存脱敏摘要，不落原始聊天全文。
- 保留期：`learning_session` 180 天热数据后只留摘要；`event_log` 180 天；`audit_record` 长期随台账备份；`shadow` 14 天后可清明细、留差异摘要。
- 导出默认脱敏；家长显式要求才附明细。

## 9. 与 R2 字段映射

| R2 文件/字段 | V1 实体.字段 | 说明 |
|---|---|---|
| `学生配置.json` | `student_profile.*` | 同名映射；`subjects` 中文名→`subject_codes` 码；缺文件用脱敏默认值 + warning |
| `_实例身份卡.json.instance_id` | `student_profile.student_id` | 不存在则 `EDU-00000000` + warning |
| `知识图谱.csv` | `knowledge_point.*` | 科目名→码；前置知识点同科按名称解析；流水号按科目顺序 |
| `S卷-学期/错题库-S.csv`、`D卷-假期/错题库-D.csv` | `error_item.*` + `book` | 17 列逐字校验表头；两库不合并；`科目` 中文→码 |
| 错题第 12 列标签 | `deep_trace_tags` + `derived.class_label` | 保留原文；解析 `分流=A/B/C` |
| `_复测排期表.md` | `recheck_task.scheduled_date/slot_class` | 排期行/执行行；只填排期字段，不改 `due_date` |
| `教材/教材页码对照表.md` | `textbook_volume.*` | Markdown 表格解析；“齐（4/4）/有”→true |
| `_跨窗转交单.md` | `handoff_ticket.*` | 窗口 N→角色码；`dedupe_key` 派生；`trigger_type` 无原字段时按事项关键词推断并记 note |
| 飞书表 3 / 校考档案 | `deep_track`、`exam_paper`、`exam_six_dim` | P1 不读飞书，快照留空 |

## 10. 版本演进规则

1. 加字段（可选）→ `version` 次版本号 +1，向后兼容；删除/改语义/收紧必填 → 主版本号 +1，另建 `state-model-v2.json`，V1 只读保留。
2. 契约修改必须先改 JSON、跑 `model.py --selftest` 与 `tests/test_p1.py`，再同步本文件，并在 `references/r3-agent-log.md` 记录。
3. 枚举新增值属向后兼容；删除枚举值须先确认历史数据清零。
4. 任何角色不得运行时修改契约；契约变更由 AG-RULE 提案、家长审阅、发版。

## 11. P3 说明（2026-12-23）

P3 真实写入仅启用既有字段的已有取值，不新增实体/字段，契约版本维持 `1.1.0`：

- `error_item.mastery_status`：AG-DAILY 真实写入只允许状态机中既有迁移（如 `短期通过 → 24小时独立通过`）；`recheck_date`、`last_action_at` 为 ISO 日期。
- `handoff_ticket.status`：AG-INDEX 真实写入仅限 `to_agent=AG-INDEX` 的单；认领就地在未结表改状态，完成/作废移入已结表并写 `result` 与结案日期（行永不删）。
- 真实写入的审计/事件字段沿用 `audit_record` 与 `event_log`（事件类型 `状态迁移`/`写入`/`告警`，审计 `policy_ref=OK|W_FAIL|P10|P11|P12`）。

### 11.1 P3.1 补充（2026-12-23，按 R2 收敛）

P3.1 仍不新增实体/字段，契约版本维持 `1.1.0`，仅扩展 AG-INDEX 转交单建单的真实写入：

- `handoff_ticket` create：AG-INDEX 建单 `from_agent=AG-INDEX`、`status=待认领`、事项 ≤20 字、原话 ≤30 字；`ticket_id` 由网关按 `T-####` 自动续号（不接受指定）；同一 `dedupe_key`（`YYYY-MM-DD|from_agent|to_agent|item`）重复拒绝；落 `_跨窗转交单.md` 未结表。
- `error_item` create：按 R2 SKILL 第 30 条「窗口 1 不写教学台账（唯一例外转交单）」，**不开放**；AG-INDEX 对 `error_item` 的任何 create 由 P10 拒绝，`writer.apply` 亦直接返回 `create_not_allowed`。实体与字段定义仍保留，供其他角色/后续阶段使用。
- 权限口径：`policy.py`（R4）真实白名单仅 `AG-DAILY × error_item` update 与 `AG-INDEX × handoff_ticket` create/update；其余仍 P10。