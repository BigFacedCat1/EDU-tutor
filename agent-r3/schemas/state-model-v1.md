# R3 状态模型 V1（state-model-v1）

- 契约版本：`edu-state-model/v1`（`version: 1.2.0`，2026-12-23 P5 同步三窗接管字段 `writers`、S1 阶段/校考字段与 `recheck_task` 排期扩展字段，向后兼容；第 3–7 节由 JSON 同源生成）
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
| `subject_code` | `CHN` / `MAT` / `ENG` / `POL` / `HIS` / `GEO` / `BIO` / `PHY` / `CHE` |
| `stage` | `小学` / `初中` / `高中` |
| `term` | `上学期` / `下学期` / `暑假` / `寒假` |
| `exam_mode` | `中考` / `高考` / `日常` / `其他` |
| `homework_pressure` | `低` / `中` / `高` |
| `book` | `S` / `D` |
| `dimension` | `基础识记` / `术语辨析` / `概念理解` / `应用能力` / `答题规范` / `应试策略` |
| `source` | `日检` / `答疑` / `周检` / `月检` / `校` / `预` / `作业` / `其他` |
| `error_cause` | `审题` / `计算` / `计算失误` / `概念理解` / `概念混淆` / `注意力` / `词汇概念` / `记忆遗忘` / `方法不当` / `其他` |
| `mastery_status` | `未开始` / `短期通过` / `当堂通过` / `24小时独立通过` / `7天变式通过` / `稳定` / `观察稳定` / `已退出` / `15—30天综合复测` |
| `q_grade` | `Q1` / `Q2` / `Q3` / `Q4` |
| `exam_nature` | `真` / `预测` / `小测验` / `作业` / `模考` / `其他` |
| `class_label` | `A` / `B` / `C` |
| `round_type` | `24h` / `7天变式` / `15–30天综合` / `当堂确认` / `周检抽检` / `月检抽检` |
| `slot_class` | `保底` / `积压` / `超期` / `7天变式` / `B组` / `周检` / `月检` / `C周检` |
| `recheck_state` | `待排` / `已排` / `已入队` / `已完成` / `已顺延` / `已跳过` / `已作废` |
| `recheck_result` | `通过` / `未通过` / `部分通过` / `未作答` / `不适用` |
| `priority` | `高` / `中` / `低` |
| `handoff_status` | `待认领` / `已认领` / `已完成` / `已作废` |
| `trigger_type` | `A越界指路` / `B半成品交接` / `C新数据待消费` / `D到期待执行` |
| `exam_type` | `月考` / `期中` / `期末` / `周测` / `模拟` / `校考` / `其他` / `校考月考` / `校考期中` / `校考期末` / `小测验` / `周测验` |
| `volume` | `上册` / `下册` / `全一册` |
| `session_status` | `进行中` / `已完成` / `已中止` |
| `session_trigger` | `定时` / `用户` / `转交` / `复测到期` / `手动` |
| `plan_status` | `草稿` / `已发布` / `已归档` |
| `event_type` | `出题` / `复测` / `状态迁移` / `写入` / `转交` / `调度` / `告警` / `人工操作` / `影子对拍` / `其他` |
| `severity` | `info` / `warn` / `error` |
| `event_source` | `网关` / `脚本` / `人工` / `迁移` |
| `roles` | `ORCH` / `AG-INDEX` / `AG-QA` / `AG-DAILY` / `AG-WEEKLY` / `AG-EXAM` / `AG-RULE` / `SCHED` / `GW` / `PARENT` / `STUDENT` |
| `roles` | 见第 2 节 |

> 注：`error_item.dimension` 在 `error_item` 字段上为开放学科维度文本（如 `词汇概念`、`计算` 等学科分类），不锁死枚举；`exam_six_dim.dimension` 严格取 `dimension` 六维枚举。
## 4. 实体（14 个）

> 本节字段表由 `state-model-v1.json` 同源生成：字段（`*` 为必填，`[派生]` 为不可写派生字段）｜类型/枚举｜属主 owner｜字段级 `writers`（无显式 `writers` 时回退 `owner`）｜说明。

### 4.1 学生档案 `student_profile`

- 主键：`student_id`；存储：建档字段：台账/学生配置.json + _实例身份卡.json；阶段字段：_r3/s1_stage_fields.json（窗口4）；校考字段：_r3/s1_exam_fields.json（窗口5）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`PARENT`、`GW`、`AG-RULE`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `student_id`* | `string`<br>pattern | `GW` | `GW` | 实例 ID，来自 _实例身份卡.instance_id，不存真实姓名 |
| `nickname`* | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 称呼（脱敏昵称） |
| `stage`* | enum(`stage`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 学段 |
| `grade`* | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 年级 |
| `term`* | enum(`term`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 学期 |
| `region` | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 地区（中考政策口径） |
| `textbook_version` | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 教材版本 |
| `exam_mode`* | enum(`exam_mode`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 升学口径 |
| `subject_codes`* | enum(`subject_code`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 在读科目码列表 |
| `weekly_available_hours`* | `number` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 每周可用学习小时数 |
| `homework_pressure`* | enum(`homework_pressure`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 学校作业压力 |
| `base_level` | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 当前水平描述 |
| `target_level` | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 目标水平描述 |
| `weak_subjects` | enum(`subject_code`) | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 薄弱科目码 |
| `parent_support` | `string` | `PARENT` | `PARENT`、`AG-RULE`、`GW` | 家长可提供的支持 |
| `daily_fields` | `object` | `PARENT` | `AG-DAILY`、`GW` | 日检相关扩展字段（不固定 schema） |
| `stage_fields` | `object` | `PARENT` | `AG-WEEKLY`、`GW` | 阶段字段对象（周/月检结论、完成率阶段值、盘点日期与记录等，归窗口4 AG-WEEKLY；存 _r3/s1_stage_fields.json） |
| `exam_fields` | `object` | `PARENT` | `AG-EXAM`、`GW` | 校考字段对象（正式校考汇总与六维结论，归窗口5 AG-EXAM；仅正式校考真题写，存 _r3/s1_exam_fields.json） |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |

### 4.2 科目 `subject`

- 主键：`subject_code`；存储：契约内静态实体（快照副本）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`AG-RULE`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `subject_code`* | enum(`subject_code`) | `AG-RULE` | `AG-RULE`、`GW` | 科目码 |
| `name`* | `string` | `AG-RULE` | `AG-RULE`、`GW` | 中文科目名 |
| `is_major`* | `boolean` | `AG-RULE` | `AG-RULE`、`GW` | 是否主科（语数英，及初中后阶段的物理/化学） |
| `sort_order`* | `integer` | `AG-RULE` | `AG-RULE`、`GW` | 展示顺序 |

### 4.3 知识点 `knowledge_point`

- 主键：`kp_id`；存储：台账/知识图谱.csv（快照副本）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`AG-DAILY`、`AG-INDEX`、`AG-RULE`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `kp_id`* | `string`<br>pattern | `AG-RULE` | `AG-RULE`、`GW` | 知识点 ID：KP-<科目码>-四位流水 |
| `subject_code`* | enum(`subject_code`) | `AG-RULE` | `AG-RULE`、`GW` | 所属科目 |
| `chapter`* | `string` | `AG-RULE` | `AG-RULE`、`GW` | 章节 |
| `name`* | `string` | `AG-RULE` | `AG-RULE`、`GW` | 知识点名称 |
| `prerequisite_ids` | `string[]` | `AG-RULE` | `AG-RULE`、`GW` | 前置知识点 kp_id 列表 |
| `common_error_causes` | `string[]` | `AG-QA` | `AG-QA`、`GW` | 常见错因 |
| `mastery_status`* | enum(`mastery_status`) | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 掌握状态 |
| `review_refs` | `string[]` | `AG-DAILY` | `AG-DAILY`、`GW` | 复测记录编号引用 |
| `last_reviewed_at` | `date` | `AG-DAILY` | `AG-DAILY`、`GW` | 最近复核日期 |
| `evidence_refs` | `string[]` | `AG-DAILY` | `AG-DAILY`、`GW` | 掌握证据记录编号 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |

### 4.4 错题 `error_item`

- 主键：`record_id`；存储：台账/S卷-学期/错题库-S.csv 与 D卷-假期/错题库-D.csv（17 列不增不减；快照副本）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `record_id`* | `string`<br>pattern | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 记录编号（第1列） |
| `subject`* | enum(`subject_code`) | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 科目（第2列，存科目码） |
| `dimension` | `enum` | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 维度（第3列） |
| `source`* | enum(`source`) | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 来源（第4列） |
| `origin`* | `string` | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 具体出处（第5列） |
| `textbook_location` | `string` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 教材定位（第6列） |
| `page` | `string` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 页码（第7列） |
| `textbook_anchor` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 教材锚点（第8列）：册次｜版本｜版次｜偏移 |
| `error_cause` | enum(`error_cause`) | `AG-DAILY` | `AG-DAILY`、`GW` | 错因类别（第9列） |
| `error_summary` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 错因摘要（第10列） |
| `mastery_status` | enum(`mastery_status`) | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 掌握状态（第11列） |
| `deep_trace_tags` | `string` | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 关联深度追踪（第12列，含分流/组/补填/排期等标签原文） |
| `q_grade` | enum(`q_grade`) | `AG-EXAM` | `AG-QA`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 数据状态 Q 档（第13列） |
| `exam_nature` | enum(`exam_nature`) | `AG-EXAM` | `AG-QA`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 数据可信度/考试性质（第14列） |
| `entered_at`* | `date` | `GW` | `AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`GW` | 录入时间（第15列） |
| `recheck_date` | `date` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 复测日期（第16列） |
| `last_action_at` | `date` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW`、`AG-EXAM` | 最后动作日期（第17列） |
| `book`* | enum(`book`) | `GW` | `GW` | 所属错题库：S 学期卷 / D 假期卷 |
| `derived.is_backlog`[派生] | `boolean` | `GW` | （回退属主） | 派生：非退出且掌握状态为空/短期通过且最后动作超 7 天 |
| `derived.is_overdue`[派生] | `boolean` | `GW` | （回退属主） | 派生：未退出且复测日期 <= today |
| `derived.class_label`[派生] | enum(`class_label`) | `GW` | （回退属主） | 派生：从 deep_trace_tags 解析 分流=A/B/C |
| `derived.kp_id`[派生] | `string`<br>pattern | `GW` | （回退属主） | 派生：按科目+文本匹配到的知识点 ID |

### 4.5 深度追踪 `deep_track`

- 主键：`track_id`；存储：飞书表3（R2）/ 运行态 JSON（R3 P2 起）；P1 快照留空
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`；实体级写角色：`AG-DAILY`、`AG-EXAM`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `track_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-EXAM` | 追踪记录 ID |
| `error_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-EXAM` | 所属错题 record_id |
| `question_id` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 题号/小题号 |
| `seq_no`* | `integer` | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-EXAM` | 同错题内序号 |
| `error_cause` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 错因 |
| `skill_tag` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 能力/技巧标签 |
| `half_step_prompt` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 半步提示 |
| `answer_chain` | `string[]` | `AG-DAILY` | `AG-DAILY`、`GW` | 正确推理链 |
| `correction_mode` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 纠错方式 |
| `mastery_signal` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | 掌握信号 |
| `teacher_note` | `string` | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-EXAM` | 讲评备注 |
| `source_ref` | `string` | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-EXAM` | 来源引用 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |

### 4.6 复测任务 `recheck_task`

- 主键：`recheck_id`；存储：台账/_r3/recheck_tasks.json（运行态）；快照由错题复测日期+_复测排期表.md 派生
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`AG-DAILY`、`SCHED`、`GW`、`AG-WEEKLY`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `recheck_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-WEEKLY` | 复测任务 ID：RT-<record_id>-<轮次码> |
| `error_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-WEEKLY` | 所属错题 record_id |
| `round_type`* | enum(`round_type`) | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-WEEKLY` | 复测轮次类型 |
| `due_date`* | `date` | `AG-DAILY` | `AG-DAILY`、`GW`、`AG-WEEKLY` | 到期日，来自错题复测日期 |
| `scheduled_date` | `date` | `SCHED` | `SCHED`、`AG-DAILY`、`GW`、`AG-WEEKLY` | 排期日，来自 _复测排期表.md 排期行 |
| `slot_class` | enum(`slot_class`) | `SCHED` | `SCHED`、`AG-DAILY`、`GW`、`AG-WEEKLY` | 排期槽类型：保底/积压/超期/7天变式/B组/周检/月检/C周检 |
| `priority` | enum(`priority`) | `SCHED` | `SCHED`、`AG-DAILY`、`GW` | 优先级 |
| `group_id` | `string` | `AG-DAILY` | `AG-DAILY`、`GW` | B 组组号 |
| `state`* | enum(`recheck_state`) | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`SCHED`、`GW` | 任务状态 |
| `result` | enum(`recheck_result`) | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 复测结果 |
| `prompt_count` | `integer` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 提示次数 |
| `independent` | `boolean` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 是否独立完成 |
| `defer_history` | `array` | `SCHED` | `SCHED`、`AG-DAILY`、`GW` | 顺延记录 [{date, reason}] |
| `executed_in_session` | `string`<br>pattern | `GW` | `GW` | 执行该任务的会话 ID |
| `executed_at` | `datetime` | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 执行时间 |
| `q_upgrade` | enum(`q_grade`) | `AG-DAILY` | `AG-DAILY`、`AG-WEEKLY`、`GW` | 复测后 Q 档升级建议 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |
| `error_ids` | `string[]` | `AG-WEEKLY` | `AG-WEEKLY`、`AG-DAILY`、`GW` | 本次排期包含的错题编号清单 |
| `quota` | `integer` | `AG-WEEKLY` | `AG-WEEKLY`、`AG-DAILY`、`GW` | 本次排期名额（0–4，封顶4） |

### 4.7 考卷 `exam_paper`

- 主键：`paper_id`；存储：R2 S4 本地兜底 S卷-学期/考卷题库.csv（严格15列）+ R3 完整档案 _r3/exam_paper/<paper_id>.json
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`；实体级写角色：`AG-EXAM`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `paper_id`* | `string`<br>pattern | `AG-EXAM` | `AG-EXAM`、`GW` | 考卷编号：KJ-<学年学期>-<科目>-<考试名>-<序号> |
| `subject_code`* | enum(`subject_code`) | `AG-EXAM` | `AG-EXAM`、`GW` | 科目 |
| `exam_name`* | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 考试名称 |
| `exam_date`* | `date` | `AG-EXAM` | `AG-EXAM`、`GW` | 考试日期 |
| `exam_type`* | enum(`exam_type`) | `AG-EXAM` | `AG-EXAM`、`GW` | 考试类型 |
| `full_score`* | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 满分 |
| `my_score`* | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 得分 |
| `class_rank` | `integer` | `AG-EXAM` | `AG-EXAM`、`GW` | 班级排名 |
| `grade_rank` | `integer` | `AG-EXAM` | `AG-EXAM`、`GW` | 年级排名 |
| `data_nature` | enum(`exam_nature`) | `AG-EXAM` | `AG-EXAM`、`GW` | 数据性质（真/预测/作业等） |
| `entered_by` | enum(`roles`) | `GW` | `GW` | 录入角色 |
| `source_file` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 原始成绩单/试卷文件引用 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |
| `q_grade` | enum(`q_grade`) | `AG-EXAM` | `AG-EXAM`、`GW` | 数据质量 Q1–Q4（S4 考卷题库列） |
| `exam_scope` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 考试范围/单元 |
| `paper_form` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 考卷形式 |
| `evidence_level` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 证据来源 P1–P5 |
| `school` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 学校/班级 |
| `unattributed_loss` | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 未归因失分分值 |
| `six_dims` | `object` | `AG-EXAM` | `AG-EXAM`、`GW` | 六维得分载荷：dimension -> {score, full_score?, reason?, action?, evidence?}；Q4 考卷禁止非空 |

### 4.8 考卷六维 `exam_six_dim`

- 主键：`paper_id + dimension`；存储：校考六维/校考六维-*.csv（R2 本地六维 CSV，供六维统计.py 聚合）
- 实体级读角色：`ORCH`、`AG-EXAM`、`AG-WEEKLY`、`AG-DAILY`、`AG-RULE`、`PARENT`；实体级写角色：`AG-EXAM`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `paper_id`* | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 考卷编号（联合主键1） |
| `dimension`* | enum(`dimension`) | `AG-EXAM` | `AG-EXAM`、`GW` | 维度（联合主键2） |
| `score`* | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 该维度得分 |
| `full_score`* | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 该维度满分 |
| `loss_score` | `number` | `AG-EXAM` | `AG-EXAM`、`GW` | 失分 |
| `rank_in_paper` | `integer` | `AG-EXAM` | `AG-EXAM`、`GW` | 卷内该维度排名 |
| `error_count` | `integer` | `AG-EXAM` | `AG-EXAM`、`GW` | 对应错题数 |
| `evidence_ref` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 证据/错题编号引用 |
| `mastery_signal` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 掌握信号 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `subject` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 科目中文名 |
| `q_grade` | enum(`q_grade`) | `AG-EXAM` | `AG-EXAM`、`GW` | 数据质量 Q 档 |
| `exam_date` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 考试日期 |
| `reason` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 失分原因 |
| `action` | `string` | `AG-EXAM` | `AG-EXAM`、`GW` | 训练动作 |

### 4.9 学习会话 `learning_session`

- 主键：`session_id`；存储：会话运行句柄：_r3/sessions/<session_id>.json + _r3/sessions.jsonl（session.py，P2 起）；进度线索详情档案：_r3/learning_session/<session_id>.json（P5 writer 写入）。运行态快照不装载 learning_session（沿用 P2 口径）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`GW`、`ORCH`、`AG-QA`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `session_id`* | `string`<br>pattern | `GW` | `GW`、`ORCH`、`AG-QA` | 会话 ID：LS-YYYYMMDD-<角色码>-两位序号 |
| `student_id`* | `string`<br>pattern | `GW` | `GW`、`ORCH`、`AG-QA` | 学生档案 ID |
| `agent_role`* | enum(`roles`) | `ORCH` | `GW`、`ORCH`、`AG-QA` | 本会话的执行角色 |
| `window` | `integer` | `ORCH` | `GW`、`ORCH`、`AG-QA` | 窗口号 1-6（ORCH/SCHED/GW 为空） |
| `date`* | `date` | `GW` | `GW`、`ORCH`、`AG-QA` | 会话日期 |
| `started_at`* | `datetime` | `GW` | `GW`、`ORCH`、`AG-QA` | 开始时间 |
| `ended_at` | `datetime` | `GW` | `GW`、`ORCH`、`AG-QA` | 结束时间 |
| `status`* | enum(`session_status`) | `GW` | `GW`、`ORCH`、`AG-QA` | 会话状态 |
| `trigger` | enum(`session_trigger`) | `ORCH` | `GW`、`ORCH`、`AG-QA` | 触发来源 |
| `input_refs` | `string[]` | `ORCH` | `GW`、`ORCH`、`AG-QA` | 输入引用（快照/转交单/任务 ID） |
| `output_refs` | `string[]` | `ORCH` | `GW`、`ORCH`、`AG-QA` | 输出引用（事件/转交单/已写文件） |
| `summary` | `string` | `ORCH` | `GW`、`ORCH`、`AG-QA` | 会话摘要 |
| `tokens_in` | `integer` | `GW` | `GW`、`ORCH` | 输入 token（若可得，否则空） |
| `tokens_out` | `integer` | `GW` | `GW`、`ORCH` | 输出 token（若可得，否则空） |
| `shadow` | `boolean` | `ORCH` | `GW`、`ORCH`、`AG-QA` | 是否影子模式会话 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |
| `progress_clue` | `object` | `AG-QA` | `AG-QA`、`AG-DAILY`、`GW` | 课时进度线索（S7 进度线索行字段：subject/volume/unit/lesson/grade/basis） |

### 4.10 每日计划 `daily_plan`

- 主键：`plan_id`；存储：台账/_r3/daily_plan/<plan_date>.json（运行态）；权威字段与 每日计划.py --json 输出一致
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`SCHED`、`PARENT`、`STUDENT`；实体级写角色：`AG-DAILY`、`SCHED`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `plan_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 计划 ID：DP-YYYY-MM-DD |
| `student_id`* | `string`<br>pattern | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 学生档案 ID |
| `plan_date`* | `date` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 计划日期 |
| `weekday` | `string` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 星期（周一…周日） |
| `quota`* | `integer` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 每日复测名额（2/3/4，封顶 4） |
| `backlog`* | `integer` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 积压数 |
| `overdue`* | `integer` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 到期未复测数 |
| `backlog_mode`* | `boolean` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 是否积压模式 |
| `tasks`* | `array` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 当日任务清单（slot/type/id/subject/reason/tags） |
| `budget` | `object` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 时间预算分配 |
| `tail`* | `string` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 固定尾行：到期未复测 X｜积压 Y（｜积压模式） |
| `generated_by` | `string` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 生成器版本（如 每日计划.py R2.9.39） |
| `generated_at`* | `datetime` | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 生成时间 |
| `session_id` | `string` | `GW` | `GW`、`ORCH` | 生成该计划的会话 ID |
| `status` | enum(`plan_status`) | `AG-DAILY` | `AG-DAILY`、`SCHED`、`GW` | 计划状态 |
| `created_at`* | `datetime` | `GW` | `GW` | 创建时间 |
| `updated_at`* | `datetime` | `GW` | `GW` | 最后更新时间 |

### 4.11 事件日志 `event_log`

- 主键：`event_id`；存储：台账/_r3/events/YYYY-MM.jsonl（append-only）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`；实体级写角色：`GW`、`ORCH`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `event_id`* | `string`<br>pattern | `GW` | `GW`、`ORCH` | 事件 ID：EV-YYYYMMDD-六位序号 |
| `occurred_at`* | `datetime` | `GW` | `GW`、`ORCH` | 发生时间 |
| `event_type`* | enum(`event_type`) | `GW` | `GW`、`ORCH` | 事件类型 |
| `actor_role`* | enum(`roles`) | `GW` | `GW`、`ORCH` | 触发角色 |
| `entity_type`* | `string` | `GW` | `GW`、`ORCH` | 目标实体名（须在契约 entities 内） |
| `entity_id`* | `string` | `GW` | `GW`、`ORCH` | 目标实体主键 |
| `action`* | `string` | `GW` | `GW`、`ORCH` | 动作：create/update/transition/claim/close/… |
| `before` | `object` | `GW` | `GW`、`ORCH` | 变更前快照（仅变更字段） |
| `after` | `object` | `GW` | `GW`、`ORCH` | 变更后值（仅变更字段） |
| `severity`* | enum(`severity`) | `GW` | `GW`、`ORCH` | 级别 |
| `session_id` | `string` | `GW` | `GW`、`ORCH` | 所属会话 ID |
| `correlation_id` | `string` | `GW` | `GW`、`ORCH` | 关联 ID（串联同一业务动作的事件/审计/转交） |
| `source` | enum(`event_source`) | `GW` | `GW`、`ORCH` | 来源：网关/脚本/人工/迁移 |
| `payload` | `object` | `GW` | `GW`、`ORCH` | 附加载荷（只放脱敏信息） |

### 4.12 审计记录 `audit_record`

- 主键：`audit_id`；存储：台账/_r3/audit/YYYY-MM.jsonl（append-only，哈希链）
- 实体级读角色：`ORCH`、`AG-RULE`、`PARENT`、`GW`；实体级写角色：`GW`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `audit_id`* | `string`<br>pattern | `GW` | `GW` | 审计 ID：AU-YYYYMMDD-六位序号 |
| `ts`* | `datetime` | `GW` | `GW` | 记录时间 |
| `actor_role`* | enum(`roles`) | `GW` | `GW` | 操作角色 |
| `actor_id` | `string` | `GW` | `GW` | 操作者标识（实例/窗口/家长） |
| `action`* | `string` | `GW` | `GW` | 受审计动作 |
| `entity_type`* | `string` | `GW` | `GW` | 目标实体 |
| `entity_id`* | `string` | `GW` | `GW` | 目标主键 |
| `field_changes` | `array` | `GW` | `GW` | [{field, before, after}]，值脱敏 |
| `allowed`* | `boolean` | `GW` | `GW` | 是否被权限门放行 |
| `reason` | `string` | `GW` | `GW` | 拒绝/告警原因 |
| `policy_ref`* | `string` | `GW` | `GW` | 命中的权限/规则条目编号 |
| `prev_hash` | `string` | `GW` | `GW` | 上一条记录哈希 |
| `record_hash`* | `string` | `GW` | `GW` | 本条记录哈希（含 prev_hash） |
| `session_id` | `string` | `GW` | `GW` | 所属会话 ID |
| `correlation_id` | `string` | `GW` | `GW` | 关联 ID |

### 4.13 教材册次 `textbook_volume`

- 主键：`tb_id`；存储：台账/教材/教材页码对照表.md（快照副本）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`PARENT`；实体级写角色：`AG-RULE`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `tb_id`* | `string`<br>pattern | `AG-EXAM` | `AG-RULE`、`GW` | 教材册 ID：TB-<科目码>-两位序号 |
| `subject_code`* | enum(`subject_code`) | `AG-EXAM` | `AG-RULE`、`GW` | 科目 |
| `volume`* | enum(`volume`) | `AG-EXAM` | `AG-RULE`、`GW` | 册次 |
| `version`* | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 版本（人教/北师大/…） |
| `edition` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 版次 |
| `print_run` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 印次 |
| `unit` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 单元 |
| `lesson` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 课 |
| `start_page` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 起始页 |
| `page_range` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 页码范围 |
| `four_photos_complete`* | `boolean` | `AG-EXAM` | `AG-RULE`、`GW` | 四张照是否齐 |
| `ebook_file` | `string` | `AG-EXAM` | `AG-RULE`、`GW` | 电子版文件路径 |
| `confirmed_date` | `date` | `AG-EXAM` | `AG-RULE`、`GW` | 确认日期 |
| `body_page_shot`* | `boolean` | `AG-EXAM` | `AG-RULE`、`GW` | 是否已拍正文页 |
| `progress` | `object` | `AG-DAILY` | `AG-RULE`、`GW` | 进度台账进度快照 |

### 4.14 转交单 `handoff_ticket`

- 主键：`ticket_id`；存储：台账/_跨窗转交单.md（表格行；快照副本）
- 实体级读角色：`ORCH`、`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`SCHED`、`GW`、`PARENT`；实体级写角色：`AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW`

| 字段 | 类型/枚举 | 属主 | 字段 writers | 说明 |
|---|---|---|---|---|
| `ticket_id`* | `string`<br>pattern | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 转交单号：T-四位序号 |
| `created_at`* | `datetime` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 发起时间 |
| `from_agent`* | enum(`roles`) | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 发起方（窗口 N 映射为 AG-*） |
| `to_agent`* | enum(`roles`) | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 接收方 |
| `item`* | `string` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 事项 |
| `quote` | `string` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 原话摘要 |
| `trigger_type`* | enum(`trigger_type`) | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 四类转交：A越界指路/B半成品交接/C新数据待消费/D到期待执行 |
| `status`* | enum(`handoff_status`) | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`PARENT`、`GW` | 状态 |
| `deadline` | `string` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 期限（自由文本，如“当晚”） |
| `claimed_at` | `datetime` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 认领时间 |
| `closed_at` | `datetime` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`PARENT`、`GW` | 结案时间 |
| `result` | `string` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 处理结果 |
| `dedupe_key`* | `string` | `AG-INDEX` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE`、`GW` | 幂等键：日期\|从\|到\|事项 |
## 5. 关系

| # | from | to | 类型 | 关联字段 via | 种类 | 说明 |
|---|---|---|---|---|---|---|
| 1 | subject | knowledge_point | 1—N | subject_code | fk | 一个科目下多个知识点 |
| 2 | subject | textbook_volume | 1—N | subject_code | fk | 一个科目有多册教材 |
| 3 | knowledge_point | knowledge_point | N—N | prerequisite_ids | self | 前置知识点（同科内按名称解析） |
| 4 | knowledge_point | error_item | 1—N | derived.kp_id | soft | 错题按科目+文本挂到知识点 |
| 5 | error_item | deep_track | 1—N | error_id | fk | 一道错题可拆分多个深度追踪步骤 |
| 6 | error_item | recheck_task | 1—N | error_id | fk | 一道错题派生多个轮次的复测任务 |
| 7 | recheck_task | learning_session | N—1 | executed_in_session | soft | 复测任务在某次会话中执行 |
| 8 | exam_paper | exam_six_dim | 1—N | paper_id | fk | 一张考卷有多个维度明细 |
| 9 | exam_paper | error_item | 1—N | origin 内考卷编号 | soft | 校考错题追溯所属考卷 |
| 10 | student_profile | learning_session | 1—N | student_id | fk | 学生档案下全部学习会话 |
| 11 | student_profile | daily_plan | 1—N | student_id | fk | 学生档案下每日计划 |
| 12 | learning_session | daily_plan | 1—N | session_id | soft | 生成每日计划的会话 |
| 13 | learning_session | event_log | 1—N | session_id | soft | 会话产生的事件 |
| 14 | learning_session | audit_record | 1—N | session_id | soft | 会话触发的审计 |
| 15 | recheck_task | event_log | 1—N | entity_id | soft | 复测任务的状态迁移事件 |
| 16 | textbook_volume | error_item | 1—N | textbook_anchor | soft | 教材锚点引用册次+版本+页偏移 |
| 17 | student_profile | exam_paper | 1—N | 台账归属 | soft | 学生档案下校考档案 |
| 18 | daily_plan | recheck_task | 1—N | tasks[].id | soft | 当日计划选入的复测任务 |
| 19 | event_log | audit_record | 1—0..1 | correlation_id | soft | 写操作事件与审计记录成对 |
## 6. 状态机

### 6.1 `error_item.mastery_status`

- 初始状态：`未开始`
- 状态集合：`未开始` / `短期通过` / `当堂通过` / `24小时独立通过` / `7天变式通过` / `15—30天综合复测` / `稳定` / `观察稳定` / `已退出`

| from | to | 允许执行角色 by | 备注 |
|---|---|---|---|
| `未开始` | `短期通过` | `AG-DAILY` |  |
| `短期通过` | `24小时独立通过` | `AG-DAILY` |  |
| `当堂通过` | `24小时独立通过` | `AG-DAILY` |  |
| `24小时独立通过` | `7天变式通过` | `AG-DAILY` |  |
| `7天变式通过` | `稳定` | `AG-DAILY`、`AG-WEEKLY` |  |
| `稳定` | `观察稳定` | `AG-WEEKLY` |  |
| `*` | `已退出` | `AG-DAILY`、`PARENT`、`AG-WEEKLY` | 需审计记录 |
| `7天变式通过` | `24小时独立通过` | `AG-WEEKLY` |  |
| `15—30天综合复测` | `7天变式通过` | `AG-WEEKLY` |  |
| `稳定` | `7天变式通过` | `AG-WEEKLY` |  |
| `观察稳定` | `7天变式通过` | `AG-WEEKLY` |  |

### 6.2 `recheck_task.state`

- 初始状态：`待排`
- 状态集合：`待排` / `已排` / `已入队` / `已完成` / `已顺延` / `已跳过` / `已作废`

| from | to | 允许执行角色 by | 备注 |
|---|---|---|---|
| `待排` | `已排` | `SCHED`、`AG-DAILY`、`AG-WEEKLY` |  |
| `已排` | `已入队` | `AG-DAILY` |  |
| `已入队` | `已完成` | `AG-DAILY` |  |
| `待排` | `已顺延` | `SCHED` |  |
| `已排` | `已顺延` | `SCHED` |  |
| `已顺延` | `待排` | `SCHED` |  |
| `*` | `已跳过` | `AG-DAILY` | 需记录原因 |
| `*` | `已作废` | `SCHED`、`PARENT` | 需审计记录 |

### 6.3 `handoff_ticket.status`

- 初始状态：`待认领`
- 状态集合：`待认领` / `已认领` / `已完成` / `已作废`

| from | to | 允许执行角色 by | 备注 |
|---|---|---|---|
| `待认领` | `已认领` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE` |  |
| `已认领` | `已完成` | `AG-INDEX`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE` |  |
| `待认领` | `已作废` | `AG-INDEX`、`PARENT`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE` |  |
| `已认领` | `已作废` | `AG-INDEX`、`PARENT`、`AG-QA`、`AG-DAILY`、`AG-WEEKLY`、`AG-EXAM`、`AG-RULE` |  |

### 6.4 `learning_session.status`

- 初始状态：`进行中`
- 状态集合：`进行中` / `已完成` / `已中止`

| from | to | 允许执行角色 by | 备注 |
|---|---|---|---|
| `进行中` | `已完成` | `ORCH`、`GW` |  |
| `进行中` | `已中止` | `ORCH`、`GW`、`PARENT` |  |

### 6.5 `daily_plan.status`

- 初始状态：`草稿`
- 状态集合：`草稿` / `已发布` / `已归档`

| from | to | 允许执行角色 by | 备注 |
|---|---|---|---|
| `草稿` | `已发布` | `AG-DAILY`、`SCHED` |  |
| `已发布` | `已归档` | `AG-DAILY`、`GW` |  |
## 7. 读写权限矩阵（实体级 + 生效口径）

| 实体 | 读角色 | 实体级写角色 write_roles | 主键 |
|---|---|---|---|
| `student_profile` | 全部 | PARENT、GW、AG-RULE、AG-DAILY、AG-WEEKLY、AG-EXAM | `student_id` |
| `subject` | 全部 | AG-RULE | `subject_code` |
| `knowledge_point` | 全部 | AG-DAILY、AG-INDEX、AG-RULE | `kp_id` |
| `error_item` | 全部 | AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM | `record_id` |
| `deep_track` | ORCH、AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM、AG-RULE、SCHED、PARENT | AG-DAILY、AG-EXAM | `track_id` |
| `recheck_task` | 全部 | AG-DAILY、SCHED、GW、AG-WEEKLY | `recheck_id` |
| `exam_paper` | ORCH、AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM、AG-RULE、SCHED、PARENT | AG-EXAM | `paper_id` |
| `exam_six_dim` | ORCH、AG-EXAM、AG-WEEKLY、AG-DAILY、AG-RULE、PARENT | AG-EXAM | `paper_id + dimension` |
| `learning_session` | 全部 | GW、ORCH、AG-QA | `session_id` |
| `daily_plan` | ORCH、AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、SCHED、PARENT、STUDENT | AG-DAILY、SCHED | `plan_id` |
| `event_log` | ORCH、AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM、AG-RULE、SCHED、PARENT | GW、ORCH | `event_id` |
| `audit_record` | ORCH、AG-RULE、PARENT、GW | GW | `audit_id` |
| `textbook_volume` | ORCH、AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM、AG-RULE、SCHED、PARENT | AG-RULE | `tb_id` |
| `handoff_ticket` | 全部 | AG-INDEX、AG-QA、AG-DAILY、AG-WEEKLY、AG-EXAM、AG-RULE、GW | `ticket_id` |

**生效权限取三者交集（最窄者生效）**：

1. **字段级 `writers`**（无 `writers` 回退 `owner`；`derived` 派生字段禁写）：决定某角色在契约层面是否有资格碰该字段；
2. **`policy.REAL_ALLOW` 真实白名单**（`ops` + `fields` / `create_fields` / `update_fields`）：决定 `mode=real` 下该角色对哪个实体、哪种操作、哪些字段开放真实落盘（P10 拦截白名单外一切请求）；
3. **P12 业务规则与状态机 `by` 校验**：在通过上两层后，校验取值范围、起号前缀、来源/Q档映射、补填标签、排期条件与状态迁移方向。

字段属主（`owner`）优先以显式 `writers` 为准；只归 `GW` 写的系统时间戳与网关派生编号由网关自动补齐。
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

### 11.2 P4.0 补充（2026-12-23）

P4.0 仍不新增实体/字段，契约版本维持 `1.1.0`，仅落地 `daily_plan` 写权限、存储与读取：

- `daily_plan` 存储：`<台账>/_r3/daily_plan/<plan_date>.json`（R3 运行态，文件锁+原子写+读回校验）；不写 R2 `_每日学习计划.*`。
- `plan_id`：由网关强制派生 `DP-<plan_date>`，不接受调用方指定；同日期重复 create 按 P11 拒绝。
- `daily_plan.status`：创建默认 `已发布`（也允许 `草稿`）；固化后 update 仅允许 `status` 按状态机迁移 `草稿 → 已发布 → 已归档`，其余字段不可改。
- `daily_plan.tasks`：任务数 ≤ `quota`，`quota` 0–4 且封顶 4；有任务时名额为 2/3/4；`slot` 从 1 连续；任务 `id` 非空、`minutes` 为正整数；`tail` 非空。
- `daily_plan` 权限：`AG-DAILY` 可写（writers 已含），网关自动补 `session_id/created_at/updated_at`；其他角色真实写入按 P10 拒绝。
- 掌握状态迁移：`error_item.mastery_status` 迁移增加 `by` 角色校验，迁移角色必须在状态机该条 `by` 列表中。
- 快照：`snapshot_builder` 读取 `_r3/daily_plan/*.json` 到 `daily_plan` 实体；非法 JSON 记 warning，不阻断快照。


### 11.3 P4.1-A 补充（2026-12-23）

P4.1-A 不新增实体/字段，契约版本维持 `1.1.0`，仅做飞书只读镜像的本地投影与对拍：

- 镜像载荷 schema `edu-mirror/v1`，固定投影 8 表：`student_profile`、`subject`、`knowledge_point`、`error_item`、`recheck_task`、`daily_plan`、`handoff_ticket`、`textbook_volume`；按契约主键排序，主键缺失/重复拒绝构建。
- 载荷写 `<台账>/_r3/mirror/<date>/payload.json`；不写 R2、不联网、不读不写飞书。
- 对拍忽略易变字段 `generated_at/created_at/updated_at/last_synced_at`；`content_sha256` 由 8 表规范化内容计算，业务状态不变时跨次构建稳定。
- `model.py` R2 补充：`required` 的数组字段允许空数组（`daily_plan.tasks=[]` 为合法空计划），主键空值仍按缺失拒绝。

### 11.4 P4.1-B 补充（2026-12-23）

P4.1-B 不新增本地实体/字段，契约版本维持 `1.1.0`；本地 V1 仍是唯一源，飞书归档表是只读投影：

- 目标：独立飞书 Base 的「R3镜像归档」表（非 R2 五张业务表）；R2 身份卡 `feishu.base_id` / `feishu.tables` 命中即拒绝绑定或同步。
- 归档表 8 字段：`记录标识`（主键，`表名|主键`）、`表名`（8 张镜像表单选）、`主键`、`内容JSON`、`内容哈希`（规范化内容 SHA-256，忽略易变时间戳）、`同步批次`、`状态`（当前/已删除）、`同步时间`。
- 写入语义：只对 `state=当前` 的镜像投影做 upsert；本地消失的行在归档表只迁移为「已删除」；不物理删除记录；不改本地状态库。
- 同步边界：必须已有 P4.1-A 本地 `payload.json` 且与当前快照对拍一致；`--plan` 只读飞书，`--push` 才写飞书并追加 `_r3/mirror/feishu_sync.jsonl`。
- 运行态：`<台账>/_r3/mirror/feishu_target.json`（绑定目标，不入库）、`_r3/mirror/feishu_sync.jsonl`（append-only 批次日志）。

### 11.5 P5 补充（2026-12-23，接管 AG-QA / AG-WEEKLY / AG-EXAM · 「按R2」收敛）

P5 契约版本由 `1.1.0` 升至 `1.2.0`（次版本向后兼容升级：不删实体、不改字段名/类型，只调整 `writers`/`write_roles` 并给 `recheck_task` 增两个可选字段 `error_ids`、`quota`）。第 3–7 节已全部由 JSON 重新生成。核心口径如下：

1. **字段属主按 R2 SKILL 第 29 条①②③④⑤与 `assets/六窗共享层与写权限.md` 收敛**：
   - `student_profile.daily_fields`：窗口 3（AG-DAILY）+ GW；`stage_fields`：窗口 4（AG-WEEKLY）+ GW（存 `_r3/s1_stage_fields.json`，history 只增）；`exam_fields`：窗口 5（AG-EXAM）+ GW（存 `_r3/s1_exam_fields.json`，仅正式校考真题写）。
   - 补填四字段 `error_cause / error_summary / mastery_status / recheck_date`：schema `writers` 保持 AG-DAILY/AG-WEEKLY 契约上限，**真实写入（`REAL_ALLOW` + P12）仅窗口 3 可写补填四字段**（AG-WEEKLY 仅允许写 `mastery_status` 做规定的回退/阶段迁移且禁改 `recheck_date` 与错因；窗 2、窗 5 完全禁写这四字段）。同时窗 3 的 `REAL_ALLOW` 补齐 `error_cause/error_summary` 更新与 `handoff_ticket` create/update（`REAL_ALLOW` 共 14 组），确保窗 2/4 的 B 类交接单、窗 5 的 C 类交接单在 R3 内由接收方窗 3 完成「认领→补填→结案」闭环（SKILL 29①/37）；窗 3 空掌握首填仅限 `未开始/短期通过/当堂通过` 起点档（禁跳级），非空走状态机，且窗 3 替别窗认领/结案仍被 P08/P12 拒绝。
   - `textbook_volume`（S5 教材册次）与 `student_profile` 主档/学习配置字段：`write_roles` 收归 `AG-RULE`/`PARENT`/`GW`（清理原契约中窗 2/4/5 或窗 5 的残留可写标记）；三窗在 R2 均不建档、不改教材册次（R2 SKILL 29⑤：教材册次归窗 6）。
2. **起号前缀与来源（SKILL 29①②③、第 39 条）**：
   - 窗 2 `HL-`（`source=答疑`）、窗 4 `ZY-`（`source ∈ 周检/月检`）、窗 5 `XK-`（`source=校`）；窗 1 不起号（`AG-INDEX` create 错题仍 P10）。显式传入非空前缀 `record_id` 若不符合本窗前缀由 P12 拒绝；缺省/空串由网关按角色前缀续当天最大流水。
   - 窗 2、窗 4 新增错题四字段强制留空、`deep_trace_tags` 必含 `补填=待窗3`（网关自动补齐，直调 policy 不带则 P12 拒）；写入后自动建 B 类转交单交 `AG-DAILY`。
   - 窗 5 新增校考错题 `deep_trace_tags` 含 `复测排期=待窗3`，自动建 C 类转交单交 `AG-DAILY`（日常掌握状态与校考 Q 档分开，日常掌握仍待窗 3 判定）。
3. **非校考窗 Q 档映射与窗 5 Q 档（SKILL 9、29、契约）**：
   - 非校考窗 `Q_INIT_MAP = {"": "", "真": "Q1", "小测验": "Q3", "预测": "Q4"}`：窗 2/窗 4 禁写 `exam_nature=真` 且禁判 `Q1/Q2`，`q_grade` 须等于映射值（缺省由网关按映射补）。
   - 窗 5 可判 `Q1`（须 `exam_nature="真"`）/`Q2`/`Q3`/`Q4`；考卷 `Q1` 另须 `data_nature="真"` 且 `exam_type ∈ {校考月考, 校考期中, 校考期末, 月考, 期中, 期末, 校考}`（`FORMAL_EXAM_TYPES` 精确枚举，不设 `paper_form` 兜底，完全对齐 R2 SKILL 第 7 条「Q1 只认正式校考真题」）；`Q4` 只记总分、`six_dims` 必须为空，且不刷新六维长期统计、不写 S1 校考字段。
4. **掌握状态机与窗 4 回退（schema `state_machines` 与 P12 完全对齐）**：
   - `AG-QA` 从 `mastery_status` 迁移 `by` 列表中全部移除（窗 2 不判日常掌握状态，SKILL 29①）；原 P1 描述中「AG-QA 可置短期通过/当堂通过」的旧文字口径自本版起废止，以 JSON `by` 列表为准。
   - `AG-WEEKLY` 保留 `by` 的迁移：`7天变式通过→稳定`、`稳定→观察稳定`（巩固观察阶段晋级）及 4 条巩固池回退边（`7天变式通过→24小时独立通过`、`15—30天综合复测→7天变式通过`、`稳定→7天变式通过`、`观察稳定→7天变式通过`），外加 `*→已退出`（需审计）。
   - 日常掌握阶梯晋级（如 `短期通过→24小时独立通过`、`24小时独立通过→7天变式通过`）仅归 `AG-DAILY`（P12 拒绝窗 4）；回退写入由 writer 自动打 `复出` 标签且不改原复查日期/错因。
5. **`recheck_task` 新增可选字段与周排期（SKILL 40⑩）**：新增 `error_ids`（string[]，本次排期错题清单）与 `quota`（integer，名额 0–4 封顶 4），`writers` 均含 `AG-WEEKLY/AG-DAILY/GW`。真实落盘写官方 `台账/_复测排期表.md` 一行一天格式：`排期｜YYYY-MM-DD｜星期｜名额N｜保底=…｜积压=…｜B组=…｜C周检=…｜待排=…`（`slot_class` 传 `周检` 归一写 `C周检` 段；星期用官方简写 `周一`–`周日`）；被排期错题须存在、未 `已退出`、原 `recheck_date` 为 ISO 非空、且尚未在排期表中出现。快照 `recheck_task` 由错题 `recheck_date` + `_复测排期表.md` 派生（`build_recheck_tasks`），`parse_schedule` 用非捕获提取完整错题编号。
6. **进度线索与转交单（SKILL 36、37）**：
   - `learning_session.progress_clue` 字段（`subject/volume/unit/lesson/grade/basis`）：证据档 `grade` 仅收 `A`（学生明说/家长确认）或 `B`（教材页码对照可定位待核），`C` 档（定位不到课）拒绝落 S7（P12 拦截）；写入走共享层向 `_共享层变更日志.md` 追加标准 11 段行 `进度线索｜#L<MMDD>-<序号>｜日期｜窗口2｜中文科目｜册次｜单元｜课｜A或B｜依据=<basis>｜状态=待落表`，详情存 `_r3/learning_session/<ls_id>.json`，自动挂 B 类转交单给窗 3；绝不调用会直写的 `进度线索.py --append`。证据档 A/B 与 R2 `进度线索.py --schema` 的来源标注含义不同，按 SKILL 36 正文执行。
   - `handoff_ticket`：字段 writers 覆盖六 `AG-*` 与 `GW`/`PARENT`（视字段）；真实规则 `from_agent==actor_role`（建单，网关补齐缺省值，显式冒用不覆盖交 P12 拒）、`to_agent != actor_role`（建单不给自己）、认领/结案仅允许发往本窗（`to_agent==actor_role`）的单，`已完成` 必须带非空 `result`；`item` ≤20 字、`quote` ≤30 字；`dedupe_key` 同日同 from/to/item 防重。
7. **运行态实体快照口径**：`learning_session`（含 `_r3/sessions/` 句柄与 `_r3/learning_session/` 进度线索档案）、`event_log`、`audit_record` 为 R3 运行态记录，**快照暂不装载到实体列表**（沿用 P2 既定口径，通过 `_r3` 文件、S7 与审计哈希链核验）；`daily_plan` 从 `_r3/daily_plan/*.json` 读入快照；其余业务实体（含 `exam_paper`、`exam_six_dim`）均读入快照并过 `model.validate_snapshot`。
