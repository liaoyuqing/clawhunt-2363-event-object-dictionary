## 系统计算字段清单（不可手填）

### 到场人数（`attended_count`）

- 数据来源对象：checkin_record（签到记录）
- 计算口径：`COUNT(checkin_record.id) WHERE checkin_record.event_id = event.id AND checkin_record.status = 'valid' AND checkin_record.deleted_at IS NULL`
- 重算触发：签到记录写入 / 撤销成功后增量累加；活动进入 finished 时全量重算
- 对账兜底：定时任务（建议 5 分钟一次）按上述 SQL 全量重算并覆盖字段值
- **是否可人工填写：不允许。字段写策略为 system_computed；写入路径仅保留系统内部计算任务，人工录入请求一律拒绝。**
- 强制点：① API 层：活动更新接口对这三个字段做白名单剥离并返回 422；② 数据库层：写权限只在系统计算任务使用的数据库角色上开放，应用角色仅有 SELECT；③ 触发器层：应用角色 UPDATE 该三列时由触发器抛错阻断。
- 备注：验收标准 2 对应字段之一。

### 现场对接请求数（`onsite_match_request_count`）

- 数据来源对象：match_request（资源对接请求）
- 计算口径：`COUNT(match_request.id) WHERE match_request.event_id = event.id AND match_request.status <> 'revoked' AND match_request.deleted_at IS NULL`
- 重算触发：对接请求创建 / 撤销后增量刷新
- 对账兜底：定时任务（建议 5 分钟一次）按上述 SQL 全量重算并覆盖字段值
- **是否可人工填写：不允许。字段写策略为 system_computed；写入路径仅保留系统内部计算任务，人工录入请求一律拒绝。**
- 强制点：① API 层：活动更新接口对这三个字段做白名单剥离并返回 422；② 数据库层：写权限只在系统计算任务使用的数据库角色上开放，应用角色仅有 SELECT；③ 触发器层：应用角色 UPDATE 该三列时由触发器抛错阻断。
- 备注：验收标准 2 对应字段之二。

### 会后商机数（`post_event_opportunity_count`）

- 数据来源对象：opportunity（CRM 商机）
- 计算口径：`COUNT(opportunity.id) WHERE opportunity.attributed_event_id = event.id AND opportunity.source = 'event' AND opportunity.deleted_at IS NULL`
- 重算触发：商机创建 / 归因变更 / 商机删除后增量刷新；活动结束后进入结算期，改为每小时刷新一次
- 对账兜底：定时任务（建议 15 分钟一次）按上述 SQL 全量重算并覆盖字段值
- **是否可人工填写：不允许。字段写策略为 system_computed；写入路径仅保留系统内部计算任务，人工录入请求一律拒绝。**
- 强制点：① API 层：活动更新接口对这三个字段做白名单剥离并返回 422；② 数据库层：写权限只在系统计算任务使用的数据库角色上开放，应用角色仅有 SELECT；③ 触发器层：应用角色 UPDATE 该三列时由触发器抛错阻断。
- 备注：验收标准 2 对应字段之三。

### 报名人数（`registration_count`）

- 数据来源对象：enrollment（报名记录）
- 计算口径：`COUNT(enrollment.id) WHERE enrollment.event_id = event.id AND enrollment.status IN ('approved', 'attended')`
- 重算触发：报名状态变更后增量刷新
- 对账兜底：定时任务按上述 SQL 全量重算并覆盖字段值
- **是否可人工填写：不允许（system_computed）**
- 强制点：① API 层白名单剥离；② 数据库层应用角色只读；③ 触发器层阻断。
- 备注：容量校验依赖该值，必须与报名表一致。

### 候补人数（`waitlist_count`）

- 数据来源对象：enrollment（报名记录）
- 计算口径：`COUNT(enrollment.id) WHERE enrollment.event_id = event.id AND enrollment.status = 'waitlisted'`
- 重算触发：报名状态变更后增量刷新
- 对账兜底：定时任务按上述 SQL 全量重算并覆盖字段值
- **是否可人工填写：不允许（system_computed）**
- 强制点：① API 层白名单剥离；② 数据库层应用角色只读；③ 触发器层阻断。
- 备注：allow_waitlist=false 时恒为 0。
