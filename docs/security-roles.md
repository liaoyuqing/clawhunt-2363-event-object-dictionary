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
- `pg_has_role(..., 'USAGE')` 是数据库引擎级的角色隶属检查，等价于「是该角色成员或可
  `SET ROLE` 进入」。**这正是授权模型的边界**：任何被授予 `event_compute_writer` 成员资格的
  角色都可以 `SET ROLE` 进入并写计算列——这是设计本意（计算任务专用），不是漏洞。
- 因此关键不变量是：**应用角色 / 应用登录角色都不是 `event_compute_writer` 的成员**，
  它们无法靠 `SET ROLE` 自提权。第 4 节用例 2 用真实 `permission denied` 证明这一点。
- 应用角色即使自行 `SET` 任何 GUC / 会话参数，也拿不到 `event_compute_writer` 的成员资格，
  无从绕过；这消除了旧式「会话开关被打开即放行」的竞态与提权面。
- 列级授权再加一层：应用角色对计算列没有 UPDATE 权限，裸写会在权限层直接被拒。
- **信任边界**：拥有 `superuser` / `CREATEROLE` 的 DBA 可任意建角色、改触发器，
  属运维信任边界，不在本单应用层防护范围（验证脚本本身即以超级用户建临时角色演示）。

## 4. 实证

`scripts/pg16_verify.py` 在真实 PostgreSQL 16 上跑负向安全用例。临时**表名与角色名**都带
`secrets.token_hex(4)` 随机后缀，取名前分别用 `to_regclass` 与 `pg_roles` **探测**：
撞名只换下一个后缀重试，**绝不删除、绝不覆盖既有对象**，三次都撞则明确报错退出：

1. 断言不变量：应用角色不是计算角色成员、应用登录角色对计算角色无 USAGE（均 False）；
2. 应用角色裸写计算列 → 权限层 `permission denied`；
3. 先给应用角色临时授予计算列 UPDATE（最坏误配），应用角色
   `SET event.allow_computed_write='on'`（旧开关能 SET 成功）后写计算列 → 仍被触发器拒绝；
4. 应用登录角色 `SET ROLE` 应用角色（合法继承）成功，再 `SET ROLE` 计算角色
   → `permission denied to set role`（未授权成员无法自提权）；
5. `SET ROLE event_compute_writer` 后写入成功（86 / 34 / 12）；
6. 应用角色写业务字段 `title` 成功；非法枚举被 CHECK 拒绝；
7. 清理只针对「本次自己创建的」：`created` 标记守住，没建过就不发 `DROP`；顺序为
   `DROP TABLE（仅本次自建）→ REVOKE → DROP 登录角色 → DROP 业务角色`，之后立刻查
   `pg_roles` 打印零残留结论。

输出见 `docs/checks/pg16-verify.log`。脚本自身的安全边界另由
`scripts/pg16_safety_cases.py` 复跑证明（输出见 `docs/checks/pg16-safety-cases.log`）：

- 预置同名表 `event_dict_verify_event_<固定后缀>` 并插入两行可辨认数据 → 脚本非 0 退出，
  表仍在、行数仍为 2、内容一字不差；
- 预置旧固定表名 `event_dict_verify_event`（上一版脚本会无条件 DROP 的名字）→ 正常跑一遍
  后该表与数据原样保留；
- 用假的 `psycopg` 让版本闸门看到 `150008` → 中止路径实际发出的 SQL 只有
  `show server_version_num` 与 `select version()`，**没有任何 DDL/DCL**。
