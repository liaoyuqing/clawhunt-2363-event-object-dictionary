-- ── 角色与最小授权（幂等）──────────────────────────────────────
-- 系统计算任务专用角色：不可登录，只能由计算任务以 SET ROLE 或成员身份使用。
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'event_compute_writer')
THEN CREATE ROLE event_compute_writer NOLOGIN; END IF; END $$;
-- 应用连接专用角色：不可登录，由真实应用登录角色继承。
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'event_app_role')
THEN CREATE ROLE event_app_role NOLOGIN; END IF; END $$;
-- 部署时由 DBA 执行（示例，把 <应用登录角色> 换成真实登录角色）：
--   GRANT event_app_role TO <应用登录角色>;
--   -- 应用登录角色只授予 event_app_role，绝不授予 event_compute_writer
-- 计算任务连接后以 SET ROLE event_compute_writer 运行；应用连接以 SET ROLE event_app_role 运行。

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
    "publish_at" timestamptz,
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

-- 系统计算字段只读触发器：非 event_compute_writer 成员修改 attended_count, onsite_match_request_count, post_event_opportunity_count 时直接报错。
-- 判定基于角色隶属（pg_has_role），不是会话级开关，应用角色无法自行开启。
CREATE OR REPLACE FUNCTION event_reject_computed_write() RETURNS trigger AS $$
BEGIN
    IF pg_has_role(current_user, 'event_compute_writer', 'USAGE') THEN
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

-- ── 表级授权（最小权限）──────────────────────────────────────────
-- PG 15+ 起 public schema 默认不向 PUBLIC 授予 USAGE/CREATE，需显式授予。
-- 部署时把 public 换成实际 schema。
GRANT USAGE ON SCHEMA public TO event_app_role;
GRANT USAGE ON SCHEMA public TO event_compute_writer;
-- 应用角色：业务列可读写；计算列只读（无 UPDATE 权限）。
GRANT SELECT, INSERT ON event TO event_app_role;
GRANT UPDATE ("id", "org_id", "site_id", "created_at", "created_by", "updated_at", "deleted_at", "title", "subtitle", "event_type", "topic_tags", "starts_at", "ends_at", "timezone", "site_unit_id", "venue_note", "capacity", "require_approval", "allow_waitlist", "registration_deadline", "registration_opened_at", "speakers", "cover_image_url", "cover_image_alt", "status", "status_changed_at", "owner_id", "registration_count", "waitlist_count", "attendee_remark", "publish_at") ON event TO event_app_role;
GRANT SELECT ("attended_count", "onsite_match_request_count", "post_event_opportunity_count") ON event TO event_app_role;
-- 计算任务角色：可 UPDATE 全部列（含计算列）。
GRANT SELECT, INSERT, UPDATE, DELETE ON event TO event_compute_writer;

-- ── 安全控制（角色强制，非会话开关）────────────────────────────
-- 1) event_compute_writer / event_app_role 均为 NOLOGIN，无法直接登录；
-- 2) 真实登录角色只被 GRANT event_app_role，绝不被 GRANT event_compute_writer；
-- 3) 触发器以 pg_has_role(current_user, 'event_compute_writer', 'USAGE') 判定，
--    应用角色即使 SET 任何 GUC / 会话参数也拿不到成员资格；
-- 4) 列级授权再加一层：应用角色对计算列无 UPDATE 权限。
