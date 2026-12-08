# 活动对象字段字典（会员空间平台 · Stage i 蓝图与命名）

- 工单：2363 /【S1-DD-012】会员空间平台 · 活动对象字段字典
- 所属阶段：Stage i 蓝图与命名 · 模块：数据字典与标签字典初稿
- 对象：`event`（活动）
- 本文档由 `scripts/gen_all.py` 从 `src/event_dict/dictionary.py` 生成，**请勿手工编辑**

---

## 1. 对象概览

「活动」是会员空间平台的核心运营对象：一端连会员空间的空间单元与会员企业，
一端连签到、资源对接与 CRM 商机。字段字典分三层：

| 层 | 内容 | 数量 |
|---|---|---|
| 公共列 | 统一技术约定要求的 id / org_id / site_id / created_at / created_by / updated_at / deleted_at | 7 |
| 业务字段 | 需求原文点名的活动属性 + 支撑字段 | 27 |
| 枚举 | 活动状态、活动类型、嘉宾角色、报名状态 | 4 |

共 **34 个字段**，每个字段带齐 **17 项属性**（见 `export/event-field-table.md`）。

### 1.1 字段属性清单

每个字段必须同时具备下列属性，缺一项即视为属性不完整：

| 属性 | 含义 |
|---|---|
| `name` | 英文标识（snake_case，接口与数据库列名一致） |
| `label` | 中文名称 |
| `type` | 逻辑类型（uuid / string / text / integer / boolean / timestamptz / enum / string[] / jsonb） |
| `sql_type` | 物理类型（PostgreSQL） |
| `nullable` | 是否允许为空 |
| `required` | 是否必填 |
| `default` | 默认值（显式登记，无默认值写「无」） |
| `write_policy` | 写策略：`manual` / `system_default` / `system_computed` / `immutable` |
| `source` | 来源（录入方 / 写入方） |
| `computation` | 计算口径（非计算字段写「不适用」） |
| `validation` | 校验规则 |
| `refs` | 枚举 / 外键 / 接口引用 |
| `index` | 索引与唯一约束 |
| `example` | 虚构示例值 |
| `sensitivity` | 敏感级别 |
| `owner_module` | 责任模块（哪个工单实现） |
| `notes` | 备注 |

### 1.2 写策略

| 取值 | 含义 | 典型字段 |
|---|---|---|
| `manual` | 人工可填写 | `title`、`capacity`、`owner_id` |
| `system_default` | 系统生成默认值，之后人工不可改 | `id`、`created_at`、`status_changed_at` |
| `system_computed` | **系统计算，不可手填** | `attended_count`、`onsite_match_request_count`、`post_event_opportunity_count` |
| `immutable` | 一次性写入，之后任何角色都不可改 | 本单暂无使用，预留 |

---

## 2. 活动状态枚举（6 个）

见 `docs/event-status-enum.md`。

| 取值 | 名称 | 说明 | 是否终态 | 自动流转触发 |
|---|---|---|---|---|
| `draft` | 草稿 | 仅内部可见，不占用场地与容量，可反复编辑 | 否 | 不适用 |
| `registration_open` | 报名中 | 开放报名，可受理报名与候补请求 | 否 | 报名截止时间到达或容量占满 → `upcoming` |
| `upcoming` | 即将开始 | 已停止报名、等待开始，签到通道未开放 | 否 | 到达开始时间 → `ongoing` |
| `ongoing` | 进行中 | 活动进行中，签到通道开放，到场人数实时累计 | 否 | 到达结束时间 → `finished` |
| `finished` | 已结束 | 活动结束，对接请求与商机统计进入结算期 | **是** | 结算期结束后保持终态 |
| `cancelled` | 已取消 | 活动取消，报名记录保留但全部置为失效 | **是** | 不适用 |

允许的人工流转：

```text
draft            → registration_open | cancelled
registration_open→ upcoming | cancelled
upcoming         → ongoing | cancelled
ongoing          → finished | cancelled
finished         → （终态，不可流转）
cancelled        → （终态，不可流转）
```

其中 `upcoming`、`ongoing`、`finished` 由系统按时间自动流转，运营方不需要也不能手工设置。
时钟推进逻辑见 `src/event_dict/validators.py` 的 `next_status_by_clock()`。

---

## 3. 活动类型枚举（5 种）

见 `docs/event-type-enum.md`。

| 取值 | 名称 | 说明 | 默认报名规则 |
|---|---|---|---|
| `public_event` | 公开活动 | 对全体访客开放报名，任何人可自助报名 | 不审核、不候补 |
| `member_exclusive` | 会员专享 | 仅在册会员企业及其授权成员可报名，需校验会员资格 | 不审核、可候补 |
| `closed_meeting` | 闭门会 | 定向邀请制，不开放自助报名，由运营方手工添加参会人 | **必审核** |
| `bootcamp` | 训练营 | 为期多日、连续参加的培训类活动 | **必审核 + 可候补** |
| `roadshow` | 路演 | 面向单一主题的巡回分享，容量小、审核严格 | **必审核** |

「必审核」由跨字段规则强制：`event_type = closed_meeting => require_approval = true`。

---

## 4. 系统计算字段清单（不可手填）

见 `docs/system-computed-fields.md`。

需求原文点名的三个指标，以及两个支撑指标，全部是系统计算字段。
**人工填写一律被拒绝**，强制点分三层：

1. **API 层**：活动更新接口对这三个字段做白名单剥离并返回 422；
2. **列权限层**：应用连接角色 `event_app_role` 对三个计算列只有 SELECT、无 UPDATE 权限；
3. **触发器层**：`BEFORE UPDATE` 触发器用 `pg_has_role(current_user, 'event_compute_writer', 'USAGE')`
   判定，非计算任务成员改动计算列即抛错（`system_computed field is read-only`）。
   这是**角色强制**而非会话开关——应用角色即使自行 SET 任何会话参数也拿不到成员资格。

| 字段 | 中文名 | 数据来源 | 计算口径 |
|---|---|---|---|
| `attended_count` | 到场人数 | 签到记录 | COUNT(有效签到记录) WHERE event_id = 本活动 |
| `onsite_match_request_count` | 现场对接请求数 | 资源对接请求 | COUNT(对接请求) WHERE event_id = 本活动 AND 状态 ≠ 已撤销 |
| `post_event_opportunity_count` | 会后商机数 | CRM 商机 | COUNT(商机) WHERE 归因活动 = 本活动 AND 来源 = 活动 |
| `registration_count` | 报名人数 | 报名记录 | COUNT(报名记录) WHERE 状态 IN (已通过, 已到场) |
| `waitlist_count` | 候补人数 | 报名记录 | COUNT(报名记录) WHERE 状态 = 候补中 |

重算触发与对账兜底见 `docs/system-computed-fields.md` 的完整表格。

---

## 5. 字段属性总表

见 `export/event-field-table.md`（人读）与 `export/event-field-table.csv`（表格导入）、
`export/event-object-dictionary.json`（完整 JSON，含全部 17 项属性）。

---

## 6. 跨字段校验规则

见 `docs/cross-field-rules.md`。共 10 条，例如：

- `ends_at > starts_at`
- `registration_deadline < starts_at`
- `require_approval = true => allow_waitlist = true`
- `event_type = closed_meeting => require_approval = true`
- `registration_count <= capacity`
- `attended_count <= capacity`

## 7. 数据库约束

见 `docs/db-constraints.md` 与 `export/event-schema.sql`（可执行 DDL）。
共 17 条，含枚举 CHECK、非空 CHECK、唯一索引、部分索引与计算列只读触发器。

## 8. 对接点

见 `docs/integration-points.md`。共 8 个依赖工单接口，本单全部以接口桩先行，
桩实现见 `src/event_dict/stubs.py`，数据全部虚构。

## 9. 生成方式

```bash
python scripts/gen_all.py          # 重新生成本文档及全部导出物
python scripts/gen_all.py --check  # 校验导出物与字典一致
```

字典本体在 `src/event_dict/dictionary.py`，是唯一事实源。
