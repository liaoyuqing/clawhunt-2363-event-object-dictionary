## 数据库约束

| 名称 | 定义 |
|---|---|
| `PK event_pkey` | `PRIMARY KEY (id)` |
| `UQ event_org_title_active` | `UNIQUE (org_id, title) WHERE deleted_at IS NULL` |
| `CK event_capacity_positive` | `CHECK (capacity >= 1 AND capacity <= 10000)` |
| `CK event_time_order` | `CHECK (ends_at > starts_at)` |
| `CK event_registration_count` | `CHECK (registration_count >= 0 AND registration_count <= capacity)` |
| `CK event_attended_count` | `CHECK (attended_count >= 0 AND attended_count <= capacity)` |
| `CK event_onsite_match_request_count` | `CHECK (onsite_match_request_count >= 0)` |
| `CK event_post_event_opportunity_count` | `CHECK (post_event_opportunity_count >= 0)` |
| `CK event_waitlist_count` | `CHECK (waitlist_count >= 0)` |
| `CK event_status_enum` | `CHECK (status IN ('draft','registration_open','upcoming','ongoing','finished','cancelled'))` |
| `CK event_type_enum` | `CHECK (event_type IN ('public_event','member_exclusive','closed_meeting','bootcamp','roadshow'))` |
| `CK event_approval_waitlist` | `CHECK (NOT require_approval OR allow_waitlist)` |
| `IDX event_org_status_start` | `CREATE INDEX ON event (org_id, status, starts_at)` |
| `IDX event_org_type_start` | `CREATE INDEX ON event (org_id, event_type, starts_at)` |
| `IDX event_site_unit_time` | `CREATE INDEX ON event (site_unit_id, starts_at, ends_at)` |
| `IDX event_topic_tags_gin` | `CREATE INDEX ON event USING GIN (topic_tags)` |
| `TRG event_reject_manual_metric_write` | `CREATE TRIGGER ... 当非 event_compute_writer 成员（pg_has_role(current_user,...,'USAGE') 为假）UPDATE 计算列时 RAISE EXCEPTION 'system_computed field is read-only'；成员资格即授权（被授予该角色的角色可 SET ROLE 进入），故应用角色必须不是其成员` |
