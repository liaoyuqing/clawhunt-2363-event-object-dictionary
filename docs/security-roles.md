# 数据库角色与安全控制（系统计算字段只读）

系统计算字段（`attended_count` / `onsite_match_request_count` / `post_event_opportunity_count` 等）
只允许系统计算任务写入，任何人工/应用请求都写不进去。防线落在数据库引擎的角色隶属上，
而不是某个可被应用会话自行打开的参数。

## 1. 两个专用角色

DDL（`export/event-schema.sql` 的 roles 段，由 `scripts/gen_all.py` 生成）幂等创建：

| 角色 | 用途 | 可否登录 | 权限 |
|---|---|---|---|
| `event_compute_writer` | 系统计算任务专用 | 否（NOLOGIN） | 对 event 表整表 SELECT/INSERT/UPDATE/DELETE（含计算列） |
| `event_app_role` | 应用连接专用 | 否（NOLOGIN） | 对业务列 SELECT/INSERT/UPDATE；对计算列仅 SELECT |

两者都是 `NOLOGIN`，不能直接登录；真实应用以「登录角色」登录，再继承 `event_app_role`。

## 2. 部署时由 DBA 执行的授权

```sql
-- 把应用连接角色授予真实的应用登录角色（示例，替换 <应用登录角色>）
GRANT event_app_role TO <应用登录角色>;

-- 计算任务连接后以该角色运行
GRANT event_compute_writer TO <计算任务登录角色>;

-- 切勿把 event_compute_writer 授予任何面向用户的登录角色
```

## 3. 触发器如何判定

`BEFORE UPDATE` 触发器 `trg_event_reject_computed_write` 调用
`event_reject_computed_write()`，核心判定：

```sql
IF pg_has_role(current_user, 'event_compute_writer', 'USAGE') THEN
    RETURN NEW;
END IF;
-- 否则：只要三个计算列任一被改动就报错
RAISE EXCEPTION 'system_computed field is read-only: ...';
```

- `current_user` 是当前**有效角色**，随 `SET ROLE` 变化（`session_user` 才是登录角色）。
- `pg_has_role(..., 'USAGE')` 是数据库引擎级的角色隶属检查——应用角色即使自行
  `SET` 任何 GUC / 会话参数，也拿不到 `event_compute_writer` 的成员资格，无从绕过。
  这消除了旧式「会话开关被打开即放行」的竞态与提权面。
- 列级授权再加一层：应用角色对计算列没有 UPDATE 权限，裸写会在权限层直接被拒。

## 4. 实证

`scripts/pg16_verify.py` 在真实 PostgreSQL 16 上跑负向安全用例：

1. 应用角色裸写计算列 → 权限层 `permission denied`；
2. 先给应用角色临时授予计算列 UPDATE（最坏误配），应用角色
   `SET event.allow_computed_write='on'`（旧开关能 SET 成功）后写计算列 → 仍被触发器拒绝；
3. `SET ROLE event_compute_writer` 后写入成功（86 / 34 / 12）；
4. 应用角色写业务字段 `title` 成功。

输出见 `docs/checks/pg16-verify.log`。
