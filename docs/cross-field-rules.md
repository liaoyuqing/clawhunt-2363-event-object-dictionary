## 跨字段校验规则

| 规则 | 说明 |
|---|---|
| `ends_at > starts_at` | 结束时间必须晚于开始时间；单场时长上限 72 小时。 |
| `registration_deadline < starts_at` | 报名截止时间必须早于开始时间。 |
| `registration_opened_at < registration_deadline` | 报名开放时间必须早于报名截止时间。 |
| `require_approval = true => allow_waitlist = true` | 需要审核的活动必须允许候补，否则审核通过后无处安置。 |
| `event_type = closed_meeting => require_approval = true` | 闭门会为邀请制，默认开启审核。 |
| `registration_count <= capacity` | 已通过报名人数不得超过容量。 |
| `attended_count <= capacity` | 到场人数不得超过容量。 |
| `status IN (registration_open, upcoming) => capacity IS NOT NULL AND site_unit_id IS NOT NULL` | 进入报名后场地与容量必须确定。 |
| `status = finished OR status = cancelled => deleted_at IS NULL` | 终态活动不得被软删除。 |
| `topic_tags 中元素去重后数量 ∈ [1, 10]` | 至少 1 个主题标签，最多 10 个。 |
