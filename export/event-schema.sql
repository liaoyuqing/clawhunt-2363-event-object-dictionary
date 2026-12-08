-- 由 scripts/gen_all.py 从字段字典自动生成，请勿手工编辑。
-- 对象：活动（event）
-- 阶段：Stage i 蓝图与命名 / 数据字典与标签字典初稿
CREATE TABLE IF NOT EXISTS event (
    "id" uuid NOT NULL PRIMARY KEY,
    "org_id" uuid NOT NULL,
    "site_id" uuid NOT NULL,
    "created_at" timestamptz NOT NULL,
    "created_by" uuid NOT NULL,
    "updated_at" timestamptz NOT NULL,
    "deleted_at" timestamptz,
    "title" varchar(120) NOT NULL,
    "subtitle" varchar(200),
    "event_type" text NOT NULL,
    "topic_tags" text[] NOT NULL,
    "starts_at" timestamptz NOT NULL,
    "ends_at" timestamptz NOT NULL,
    "timezone" varchar(64) NOT NULL,
    "site_unit_id" uuid NOT NULL,
    "venue_note" varchar(200),
    "capacity" integer NOT NULL,
    "require_approval" boolean NOT NULL,
    "allow_waitlist" boolean NOT NULL,
    "registration_deadline" timestamptz,
    "registration_opened_at" timestamptz,
    "speakers" jsonb NOT NULL,
    "cover_image_url" varchar(500),
    "cover_image_alt" varchar(120),
    "status" text NOT NULL,
    "status_changed_at" timestamptz NOT NULL,
    "owner_id" uuid NOT NULL,
    "attended_count" integer NOT NULL,
    "onsite_match_request_count" integer NOT NULL,
    "post_event_opportunity_count" integer NOT NULL,
    "registration_count" integer NOT NULL,
    "waitlist_count" integer NOT NULL,
    "attendee_remark" text,
    "publish_at" timestamptz
    CONSTRAINT ck_event_status_enum CHECK (status IN ('draft','registration_open','upcoming','ongoing','finished','cancelled')),
    CONSTRAINT ck_event_type_enum CHECK (event_type IN ('public_event','member_exclusive','closed_meeting','bootcamp','roadshow')),
    CONSTRAINT ck_event_capacity_positive CHECK (capacity >= 1 AND capacity <= 10000),
    CONSTRAINT ck_event_time_order CHECK (ends_at > starts_at),
    CONSTRAINT ck_event_counts CHECK (registration_count >= 0 AND registration_count <= capacity AND attended_count >= 0 AND attended_count <= capacity AND onsite_match_request_count >= 0 AND post_event_opportunity_count >= 0 AND waitlist_count >= 0),
    CONSTRAINT ck_event_approval_waitlist CHECK (NOT require_approval OR allow_waitlist)
);

-- 索引（由 scripts/gen_all.py 生成）
CREATE UNIQUE INDEX IF NOT EXISTS uq_event_org_title_active ON event (org_id, title) WHERE deleted_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_event_org_status_start ON event (org_id, status, starts_at);
CREATE INDEX IF NOT EXISTS idx_event_org_type_start ON event (org_id, event_type, starts_at);
CREATE INDEX IF NOT EXISTS idx_event_site_unit_time ON event (site_unit_id, starts_at, ends_at);
CREATE INDEX IF NOT EXISTS idx_event_topic_tags_gin ON event USING GIN (topic_tags);
CREATE INDEX IF NOT EXISTS idx_event_owner ON event (owner_id);

-- 系统计算字段只读触发器：应用角色尝试修改 attended_count, onsite_match_request_count, post_event_opportunity_count 时直接报错。
-- 系统计算任务写入时先执行 SET LOCAL event.allow_computed_write = 'on'，
-- 应用角色的会话没有这个设置，因此改不动计算列。
CREATE OR REPLACE FUNCTION event_reject_computed_write() RETURNS trigger AS $$
DECLARE
    allow boolean := false;
BEGIN
    BEGIN
        allow := current_setting('event.allow_computed_write', true) = 'on';
    EXCEPTION WHEN OTHERS THEN
        allow := false;
    END;
    IF allow THEN
        RETURN NEW;
    END IF;
    IF NEW."attended_count" IS DISTINCT FROM OLD."attended_count" OR NEW."onsite_match_request_count" IS DISTINCT FROM OLD."onsite_match_request_count" OR NEW."post_event_opportunity_count" IS DISTINCT FROM OLD."post_event_opportunity_count" THEN
        RAISE EXCEPTION 'system_computed field is read-only: attended_count, onsite_match_request_count, post_event_opportunity_count'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_event_reject_computed_write ON event;
CREATE TRIGGER trg_event_reject_computed_write
    BEFORE UPDATE ON event
    FOR EACH ROW
    EXECUTE FUNCTION event_reject_computed_write();
