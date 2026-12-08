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

安装测试依赖：

```bash
python -m pip install -r requirements.txt
```

## 一键复跑

```bash
python scripts/run_all.py
```

等价的其它入口（挑一个顺手的）：

```bash
make all          # GNU make（装了 make 即可）
.\run.ps1        # PowerShell
```

这条命令依次跑四步，任何一步失败整体失败（退出码非 0），并把完整输出写到
`docs/checks/run-all-<UTC 时间戳>.log`：

1. **单元测试**：`python -m pytest -v` —— 逐条验收标准的用例；
2. **生成导出物**：`python scripts/gen_all.py` —— 字典 → JSON / CSV / MD / SQL；
3. **导出物一致性**：`python scripts/gen_all.py --check` —— 磁盘上的导出物必须与字典当前状态逐字节一致；
4. **数据库层验证**（可选）与**禁词扫描**。

未设置 `PG16_URL` 时第 4 步的数据库层验证会**跳过并在输出里写明已跳过**，不算失败。
带上数据库跑：

```bash
PG16_URL=postgresql://<user>:<password>@<host>:<port>/<db> python scripts/run_all.py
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
  test_event_dictionary.py   57 个用例，按 AC1 / AC2 / AC3 / 边界分组命名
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
  **数据库层**（触发器拦人工 UPDATE，计算任务用会话开关放行）、
  **应用角色权限层**（数据库角色只读）。
- 判据命令：`python -m pytest -k "ac2" -v`；数据库层见 `python scripts/pg16_verify.py`
- 证据：`docs/system-computed-fields.md`、`docs/checks/pg16-verify.log`

### AC3 字段属性完整

每个字段都带齐 17 项属性：name、label、type、sql_type、nullable、required、default、
write_policy、source、computation、validation、refs、index、example、sensitivity、
owner_module、notes。字典完整性自检（`check_dictionary_integrity()`）逐字段逐属性查空。

- 判据命令：`python -m pytest -k "ac3" -v`
- 证据：`export/event-field-table.md`、`export/event-field-table.csv`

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
