# 活动对象字段字典（会员空间平台 · Stage i）

工单 2363 /【S1-DD-012】会员空间平台 · 活动对象字段字典。

本仓库是「活动」对象的**字段字典、状态枚举与系统计算字段清单**的可执行版本：
字典不是一份静态 Word/Markdown，而是 Python 代码里唯一的事实源，
文档、JSON 导出、CSV 字段表、PostgreSQL DDL 全部由它生成，
所以「文档写的」和「库里建的」不会漂移。

## 交付物对应关系

| 需求原文要求的交付物 | 本仓库对应物 |
|---|---|
| 活动字段字典 | `export/event-object-dictionary.json`（完整字段属性）、`export/event-field-table.md`（人读表）、`export/event-field-table.csv`（表格导入） |
| 状态枚举 | `docs/event-status-enum.md`（6 个）、`docs/event-type-enum.md`（5 种）、`docs/event-speaker-role-enum.md`、`docs/event-enrollment-status-enum.md` |
| 系统计算字段清单 | `docs/system-computed-fields.md`（口径 + 强制点）、`src/event_dict/metrics.py`（计算引擎） |
| 附带：跨字段规则 | `docs/cross-field-rules.md` |
| 附带：数据库约束 | `docs/db-constraints.md`、`export/event-schema.sql` |
| 附带：对接点 | `docs/integration-points.md`、`src/event_dict/stubs.py` |

## 运行环境

- Python 3.11 或更高（字典与校验器**只用标准库**，零第三方运行时依赖）
- 测试需要 pytest 8 或更高
- 可选：PostgreSQL 16 + psycopg 3，用于验证数据库层的强制点
- 可选：本机 Edge/Chrome（headless）**与** Pillow，用于渲染预览页出图取证

**前置条件与降级行为（重要）**：出图链路（渲染预览页 + 无头浏览器截图）依赖本机
Edge/Chrome headless 与 Pillow。二者缺失时，对应步骤**不会静默 PASS**：
脚本打印 `WARN` 并把该步标记为 `SKIP`（截图脚本退出码 2），一键复跑整体仍能完成其余步骤。
没有浏览器/Pillow 也能跑的最小复跑见下节 `--minimal`。

安装测试依赖：

```bash
python -m pip install -r requirements.txt
```

`requirements.txt` 是**纯 ASCII**（无中文注释、无 BOM）：中文 Windows 的默认代码页是 GBK，
pip 按 locale 解码该文件，文件里只要有一个非 ASCII 字节就会 `UnicodeDecodeError` 直接失败
（`tests/` 里有专门用例锁死这一点）。

## 一键复跑

```bash
python scripts/run_all.py
```

等价的其它入口（挑一个顺手的）：

```bash
make all          # GNU make（装了 make 即可）
.\run.ps1        # PowerShell
```

这条命令依次跑 **8 个步骤**（编号 1/8 … 8/8），任何一步 **FAIL** 即整体失败（退出码非 0），
并把完整输出写到 `docs/checks/run-all-<UTC 时间戳>.log`：

1. **1/8 单元测试**：`python -m pytest -v` —— 逐条验收标准的用例；
2. **2/8 生成导出物**：`python scripts/gen_all.py` —— 字典 → JSON / CSV / MD / SQL；
3. **3/8 导出物一致性**：`python scripts/gen_all.py --check` —— 用 `read_bytes()` 与期望字节比对，磁盘上的导出物必须与字典当前状态**逐字节一致**（CRLF 会被判为不一致，见下节「行尾与跨平台字节可复现」）；
4. **4/8 数据库层验证**（可选，需 `PG16_URL`）：先跑 `pg16_verify.py` 验证计算列强制点，
   再跑 `pg16_fault_cleanup.py` 用「只能建角色、不能建表」的临时身份**故意制造一次真实失败**，
   证明异常路径同样零残留；两步都通过本步才算 `PASS`；
5. **5/8 渲染 HTML 预览页**（出图用）；
6. **6/8 无头浏览器出图并校验 PNG**（需 Edge/Chrome + Pillow）；
7. **7/8 逐条 AC 对照日志**；
8. **8/8 禁词扫描** —— 只扫**交付源码**（有 `.git` 时取 `git ls-files` 的受控文件 +
未忽略的新增文件；解包 tarball 无 `.git` 时回退到 `scripts/ docs/ tests/ src/ evidence/`
白名单目录），并跳过任何 `site-packages`/`lib/python`/`.dist-info` 路径，两种模式都会打印
实际扫描的文件数。因此把虚拟环境建在仓库内（哪怕名字不叫 `.venv`、不在忽略表里）也不会
扫进第三方依赖造成假失败。

可选步骤缺依赖时一律显式标记 `SKIP`（并打印 `WARN`），**绝不当成静默 PASS**；
只有真正的执行失败才记 `FAIL`。未设置 `PG16_URL` 时 4/8 数据库层验证 `SKIP`；
无浏览器/Pillow 时 6/8 出图 `SKIP`。带上数据库跑：

```bash
PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db> python scripts/run_all.py
```

**无浏览器/Pillow 的最小复跑**（单测 + 生成 + 一致性 + 数据库层 + AC + 禁词，跳过 5/8、6/8）：

```bash
python scripts/run_all.py --minimal
```

> 连接串只从环境变量读，**不写进仓库、不写进日志、不写进截图**。
> 脚本只在自建的临时表上操作，跑完自动删除。

## 单独跑某一步

```bash
python -m pytest -v                              # 只跑用例
python scripts/gen_all.py                        # 重新生成导出物
python scripts/gen_all.py --check                # 只校验一致性
python scripts/gen_ac_states.py                 # 生成逐条 AC 对照日志
python scripts/pg16_verify.py                    # 只跑数据库层验证
python -c "import sys; sys.path.insert(0,'src'); \
from event_dict.sql import render_full_ddl; print(render_full_ddl())"   # 打印 DDL
```

## 行尾与跨平台字节可复现

仓库里的导出物是**逐字节**可复现的，前提有两条，都写进了代码与 `.gitattributes`：

1. **行尾固定 LF**：`.gitattributes` 声明 `* text=auto eol=lf`，并逐类声明
   `*.py/*.md/*.json/*.csv/*.sql/*.txt/*.log text eol=lf`；PNG/PDF 等声明 `binary`，
   禁止任何行尾或编码转换（PNG 里的 `0x0d0a` 是压缩流自然字节，不是换行）。
   没有这条声明时，Windows 的 `core.autocrlf=true` 会让入库与检出的文本变成 CRLF，
   同一份字典在 Linux 上重生成就与仓库字节不同。
2. **写入与校验都不走平台换行翻译**：`gen_all.py` 用 `write_bytes(content.encode("utf-8"))`
   写盘，`--check` 用 `read_bytes()` 与 `expected.encode("utf-8")` 比对。
   旧实现用 `write_text` + `read_text`：写盘在 Windows 上产出 CRLF，而 `read_text` 的
   universal newlines 又把 CRLF 归一成 LF，于是 **`--check` 在 Windows 上恒绿**，
   真实字节差异被掩盖。现在把任一导出物整体换成 CRLF，`--check` 会直接非 0：

```
[gen_all][check] 不一致：export/summary.json（磁盘 557 字节 / CRLF 22 个，期望 535 字节 / CRLF 0 个）
```

跨平台自查（Windows PowerShell / Linux 各跑一遍，期望 13 个导出物 CRLF 计数全为 0）：

```powershell
$f = "export/event-object-dictionary.json"
$b = [System.IO.File]::ReadAllBytes((Join-Path (Get-Location) $f))
($b | Where-Object { $_ -eq 13 }).Count      # 期望 0
```

```bash
grep -c 

```
src/event_dict/
  model.py       字段属性的数据模型（17 项属性清单、写策略枚举）
  dictionary.py  活动对象的字段、枚举、计算口径、跨字段规则、数据库约束（唯一事实源）
  validators.py  把字典里的约束变成可执行的校验函数 + 状态机
  metrics.py     系统计算字段的计算引擎 + 人工写入拦截
  stubs.py       跨工单接口桩（全部虚构数据）
  sql.py         由字典生成 PostgreSQL DDL（含计算列只读触发器）
  exporter.py    导出 JSON / Markdown / CSV
tests/
  test_event_dictionary.py   74 个用例，按 AC1 / AC2 / AC3 / 边界分组命名
scripts/
  run_all.py        一键复跑入口
  gen_all.py        生成导出物 + 一致性校验
  gen_ac_states.py  生成逐条 AC 对照日志
  pg16_verify.py    PostgreSQL 16 数据库层验证（含异常路径 finally 清理与残留检查）
  pg16_fault_cleanup.py  负向验证：中途失败后是否零残留（半权身份制造真实失败）
.gitattributes      行尾固定 LF、二进制声明（跨平台字节可复现的前提）
export/             生成物：JSON / CSV / MD / SQL
docs/               生成物：枚举、计算字段清单、规则、约束、对接点
docs/checks/        证据：复跑日志、逐条 AC 对照日志
```

## 验收标准与判据

### AC1 状态 6 个、类型 5 种都有定义

- 活动状态：`draft`（草稿）、`registration_open`（报名中）、`upcoming`（即将开始）、
  `ongoing`（进行中）、`finished`（已结束）、`cancelled`（已取消），共 6 个。
  每个取值都带 code、中文名、说明、是否终态、自动流转触发条件。
- 活动类型：`public_event`（公开活动）、`member_exclusive`（会员专享）、
  `closed_meeting`（闭门会）、`bootcamp`（训练营）、`roadshow`（路演），共 5 种。
- 判据命令：`python -m pytest -k "ac1" -v`
- 证据：`docs/event-status-enum.md`、`docs/event-type-enum.md`

### AC2 三个指标由系统计算、不可手填

到场人数 `attended_count`、现场对接请求数 `onsite_match_request_count`、
会后商机数 `post_event_opportunity_count` 三个字段：

- 写策略一律 `system_computed`；
- 登记来源对象、计算口径 SQL、重算触发时机、对账兜底方式；
- 强制点三层：**API 层**（校验器对人工填写抛 `WritingSystemComputedFieldError`）、
  **列权限层**（应用角色 `event_app_role` 对计算列只有 SELECT、无 UPDATE 权限）、
  **触发器层**（非 `event_compute_writer` 成员 UPDATE 计算列时由触发器报
  `system_computed field is read-only`）。三层都不是会话级开关，见下节「安全控制」。
- 判据命令：`python -m pytest -k "ac2" -v`；数据库层见 `python scripts/pg16_verify.py`
- 证据：`docs/system-computed-fields.md`、`docs/security-roles.md`、`evidence/pg16-verify.log`

### AC3 字段属性完整

每个字段都带齐 17 项属性：name、label、type、sql_type、nullable、required、default、
write_policy、source、computation、validation、refs、index、example、sensitivity、
owner_module、notes。字典完整性自检（`check_dictionary_integrity()`）逐字段逐属性查空。

- 判据命令：`python -m pytest -k "ac3" -v`
- 证据：`export/event-field-table.md`、`export/event-field-table.csv`

## 安全控制（角色强制，非会话开关）

系统计算字段（到场人数、现场对接请求数、会后商机数等）**只允许系统计算任务写入**，
任何人工/应用请求都写不进去。这道防线落在数据库引擎的角色上，而不是某个可以被
应用会话自行打开的开关：

- **两个专用角色**（DDL 幂等创建）：`event_compute_writer`——系统计算任务专用；
  `event_app_role`——应用连接专用。两者都是 `NOLOGIN`，不能直接登录。
- **登录角色继承**：部署时由 DBA 把 `event_app_role` 授予真实的应用登录角色，
  **绝不授予 `event_compute_writer`**：
  `GRANT event_app_role TO <应用登录角色>;`
- **触发器判定**：`BEFORE UPDATE` 触发器用
  `pg_has_role(current_user, 'event_compute_writer', 'USAGE')` 判断当前有效角色是否为
  计算任务成员；是则放行，否则若三个计算列任一被改动就 `RAISE EXCEPTION`。
  `current_user` 反映 `SET ROLE` 后的有效角色，`pg_has_role` 是数据库引擎级的角色隶属
  检查——**应用角色即使自己 `SET` 任何会话参数（例如旧版用过的自定义 GUC）也无法获得
  成员资格**，因此不存在旧方案「会话开关被打开即绕过」的竞态与提权面。
- **列级授权再加一层**：应用角色对三个计算列只有 `SELECT`，没有 `UPDATE`；
  裸写会在权限层直接被拒（`permission denied`）。
- **SET ROLE 语义（授权模型本身）**：触发器判 `current_user`，所以**任何被授予
  `event_compute_writer` 成员资格的角色都可以 `SET ROLE` 进入并写计算列**——这是设计本意
  （计算任务专用），不是漏洞。因此关键不变量是：**应用角色/应用登录角色都不是
  `event_compute_writer` 的成员**，无法靠 `SET ROLE` 自提权。脚本用真实负向用例证明：
  应用登录角色 `SET ROLE` 应用角色（合法继承）成功，再 `SET ROLE` 计算角色
  → `permission denied to set role`。
- **信任边界**：拥有 `superuser` / `CREATEROLE` 的 DBA 可以随意建角色、改触发器，
  属运维信任边界，不在本单的应用层防护范围内（验证脚本本身即以超级用户建临时角色演示）。
- **临时角色随机化**：验证脚本的临时角色名带 `secrets.token_hex(4)` 随机后缀，
  建前查 `pg_roles`，同名残留则按 `REVOKE → DROP` 清理后重建；清理顺序固定为
  `DROP TABLE → REVOKE → DROP 登录角色 → DROP 业务角色`。
- **负向用例实证**：`scripts/pg16_verify.py` 在真实 PostgreSQL 16 上验证——
  应用角色先 `SET event.allow_computed_write = 'on'`（模拟旧开关被打开）再 UPDATE 计算列，
  **仍然被拒**；应用登录角色 `SET ROLE` 计算角色被 `permission denied`；
  `SET ROLE event_compute_writer` 后写入成功；应用角色写业务字段 `title` 成功。
  输出见 `docs/checks/pg16-verify.log`。


### 数据库验证脚本自身的边界（如实说明）

- **连接串校验**：`PG16_URL` 必须以 `postgresql://` 或 `postgres://` 开头、带主机与库名，
  否则脚本打印明确原因并非 0 退出（不静默跳过）；任何输出里的口令都被替换成 `***`。
- **版本硬断言**：连上后读 `server_version_num`，低于 160000 直接中止——本单判据只在
  PostgreSQL 16 及以上成立，连到 PG14 不会「照样跑并宣称 PG16 通过」。
- **异常路径清理**：测试表与三个临时角色的清理统一放在 `finally`（`DROP TABLE IF EXISTS`
  + 按序 `REVOKE`/`DROP ROLE`），角色名可能仍是 `None` 时一律跳过；清理后立刻查 `pg_roles`
  打印残留结论。清理自身出错只记日志，不掩盖原始失败。
- **负向自证**：`scripts/pg16_fault_cleanup.py` 建一个「能建角色、不能建表」的临时登录身份，
  用它跑 `pg16_verify.py` 制造真实失败，再用管理员连接统计三个前缀的残留角色，期望 0。
- **信任边界**：跑数据库验证的账号需要 `superuser` 或 `CREATEROLE`，属运维前提；
  拥有该权限者可以改触发器本身，这是角色强制模型的固有边界，不是本单能消除的风险。

## 与其它工单的接口

依赖的工单尚未交付，本单按约定**用接口桩先行**，对接点在
`docs/integration-points.md` 登记（8 个），桩实现见 `src/event_dict/stubs.py`：

空间单元目录、会员企业与成员、嘉宾档案、标签字典、媒体资源服务、
签到记录、资源对接请求、CRM 商机。

所有桩数据均为虚构（示例讲师甲、示例智能科技等），不含任何真实个人信息或企业信息。

## 与 Alembic / FastAPI 的对接点

本单只产出字典与口径，不实现服务层。接入时的对接点：

- **Alembic**：`export/event-schema.sql` 是等价的 DDL，迁移里照抄即可；
  需要 `pgcrypto` 或 `uuid-ossp` 提供 `gen_random_uuid()`；
  连接串从环境变量读（如 `PG16_URL`），不要硬编码。
- **FastAPI / SQLAlchemy 2**：`src/event_dict/model.py` 的字段定义可 1:1 映射为
  SQLAlchemy `Column`；写策略 `system_computed` 的字段在 ORM 层应排除出
  `Column` 的可写集合或用 `server_onupdate` 处理。
- **配置与密钥**：一律从环境变量读取，仓库里没有任何凭据。

## 数据与保密

- 全部示例数据为虚构内容，不含真实个人信息或企业信息；
- 交付物中不出现客户名称；
- 本单信息仅用于完成本单。
\r' export/event-object-dictionary.json   # 期望 0（grep 无匹配时退出码 1）
```

## 目录结构

```
src/event_dict/
  model.py       字段属性的数据模型（17 项属性清单、写策略枚举）
  dictionary.py  活动对象的字段、枚举、计算口径、跨字段规则、数据库约束（唯一事实源）
  validators.py  把字典里的约束变成可执行的校验函数 + 状态机
  metrics.py     系统计算字段的计算引擎 + 人工写入拦截
  stubs.py       跨工单接口桩（全部虚构数据）
  sql.py         由字典生成 PostgreSQL DDL（含计算列只读触发器）
  exporter.py    导出 JSON / Markdown / CSV
tests/
  test_event_dictionary.py   67 个用例，按 AC1 / AC2 / AC3 / 边界分组命名
scripts/
  run_all.py        一键复跑入口
  gen_all.py        生成导出物 + 一致性校验
  gen_ac_states.py  生成逐条 AC 对照日志
  pg16_verify.py    PostgreSQL 16 数据库层验证
export/             生成物：JSON / CSV / MD / SQL
docs/               生成物：枚举、计算字段清单、规则、约束、对接点
docs/checks/        证据：复跑日志、逐条 AC 对照日志
```

## 验收标准与判据

### AC1 状态 6 个、类型 5 种都有定义

- 活动状态：`draft`（草稿）、`registration_open`（报名中）、`upcoming`（即将开始）、
  `ongoing`（进行中）、`finished`（已结束）、`cancelled`（已取消），共 6 个。
  每个取值都带 code、中文名、说明、是否终态、自动流转触发条件。
- 活动类型：`public_event`（公开活动）、`member_exclusive`（会员专享）、
  `closed_meeting`（闭门会）、`bootcamp`（训练营）、`roadshow`（路演），共 5 种。
- 判据命令：`python -m pytest -k "ac1" -v`
- 证据：`docs/event-status-enum.md`、`docs/event-type-enum.md`

### AC2 三个指标由系统计算、不可手填

到场人数 `attended_count`、现场对接请求数 `onsite_match_request_count`、
会后商机数 `post_event_opportunity_count` 三个字段：

- 写策略一律 `system_computed`；
- 登记来源对象、计算口径 SQL、重算触发时机、对账兜底方式；
- 强制点三层：**API 层**（校验器对人工填写抛 `WritingSystemComputedFieldError`）、
  **列权限层**（应用角色 `event_app_role` 对计算列只有 SELECT、无 UPDATE 权限）、
  **触发器层**（非 `event_compute_writer` 成员 UPDATE 计算列时由触发器报
  `system_computed field is read-only`）。三层都不是会话级开关，见下节「安全控制」。
- 判据命令：`python -m pytest -k "ac2" -v`；数据库层见 `python scripts/pg16_verify.py`
- 证据：`docs/system-computed-fields.md`、`docs/security-roles.md`、`evidence/pg16-verify.log`

### AC3 字段属性完整

每个字段都带齐 17 项属性：name、label、type、sql_type、nullable、required、default、
write_policy、source、computation、validation、refs、index、example、sensitivity、
owner_module、notes。字典完整性自检（`check_dictionary_integrity()`）逐字段逐属性查空。

- 判据命令：`python -m pytest -k "ac3" -v`
- 证据：`export/event-field-table.md`、`export/event-field-table.csv`

## 安全控制（角色强制，非会话开关）

系统计算字段（到场人数、现场对接请求数、会后商机数等）**只允许系统计算任务写入**，
任何人工/应用请求都写不进去。这道防线落在数据库引擎的角色上，而不是某个可以被
应用会话自行打开的开关：

- **两个专用角色**（DDL 幂等创建）：`event_compute_writer`——系统计算任务专用；
  `event_app_role`——应用连接专用。两者都是 `NOLOGIN`，不能直接登录。
- **登录角色继承**：部署时由 DBA 把 `event_app_role` 授予真实的应用登录角色，
  **绝不授予 `event_compute_writer`**：
  `GRANT event_app_role TO <应用登录角色>;`
- **触发器判定**：`BEFORE UPDATE` 触发器用
  `pg_has_role(current_user, 'event_compute_writer', 'USAGE')` 判断当前有效角色是否为
  计算任务成员；是则放行，否则若三个计算列任一被改动就 `RAISE EXCEPTION`。
  `current_user` 反映 `SET ROLE` 后的有效角色，`pg_has_role` 是数据库引擎级的角色隶属
  检查——**应用角色即使自己 `SET` 任何会话参数（例如旧版用过的自定义 GUC）也无法获得
  成员资格**，因此不存在旧方案「会话开关被打开即绕过」的竞态与提权面。
- **列级授权再加一层**：应用角色对三个计算列只有 `SELECT`，没有 `UPDATE`；
  裸写会在权限层直接被拒（`permission denied`）。
- **SET ROLE 语义（授权模型本身）**：触发器判 `current_user`，所以**任何被授予
  `event_compute_writer` 成员资格的角色都可以 `SET ROLE` 进入并写计算列**——这是设计本意
  （计算任务专用），不是漏洞。因此关键不变量是：**应用角色/应用登录角色都不是
  `event_compute_writer` 的成员**，无法靠 `SET ROLE` 自提权。脚本用真实负向用例证明：
  应用登录角色 `SET ROLE` 应用角色（合法继承）成功，再 `SET ROLE` 计算角色
  → `permission denied to set role`。
- **信任边界**：拥有 `superuser` / `CREATEROLE` 的 DBA 可以随意建角色、改触发器，
  属运维信任边界，不在本单的应用层防护范围内（验证脚本本身即以超级用户建临时角色演示）。
- **临时角色随机化**：验证脚本的临时角色名带 `secrets.token_hex(4)` 随机后缀，
  建前查 `pg_roles`，同名残留则按 `REVOKE → DROP` 清理后重建；清理顺序固定为
  `DROP TABLE → REVOKE → DROP 登录角色 → DROP 业务角色`。
- **负向用例实证**：`scripts/pg16_verify.py` 在真实 PostgreSQL 16 上验证——
  应用角色先 `SET event.allow_computed_write = 'on'`（模拟旧开关被打开）再 UPDATE 计算列，
  **仍然被拒**；应用登录角色 `SET ROLE` 计算角色被 `permission denied`；
  `SET ROLE event_compute_writer` 后写入成功；应用角色写业务字段 `title` 成功。
  输出见 `docs/checks/pg16-verify.log`。

## 与其它工单的接口

依赖的工单尚未交付，本单按约定**用接口桩先行**，对接点在
`docs/integration-points.md` 登记（8 个），桩实现见 `src/event_dict/stubs.py`：

空间单元目录、会员企业与成员、嘉宾档案、标签字典、媒体资源服务、
签到记录、资源对接请求、CRM 商机。

所有桩数据均为虚构（示例讲师甲、示例智能科技等），不含任何真实个人信息或企业信息。

## 与 Alembic / FastAPI 的对接点

本单只产出字典与口径，不实现服务层。接入时的对接点：

- **Alembic**：`export/event-schema.sql` 是等价的 DDL，迁移里照抄即可；
  需要 `pgcrypto` 或 `uuid-ossp` 提供 `gen_random_uuid()`；
  连接串从环境变量读（如 `PG16_URL`），不要硬编码。
- **FastAPI / SQLAlchemy 2**：`src/event_dict/model.py` 的字段定义可 1:1 映射为
  SQLAlchemy `Column`；写策略 `system_computed` 的字段在 ORM 层应排除出
  `Column` 的可写集合或用 `server_onupdate` 处理。
- **配置与密钥**：一律从环境变量读取，仓库里没有任何凭据。

## 数据与保密

- 全部示例数据为虚构内容，不含真实个人信息或企业信息；
- 交付物中不出现客户名称；
- 本单信息仅用于完成本单。
