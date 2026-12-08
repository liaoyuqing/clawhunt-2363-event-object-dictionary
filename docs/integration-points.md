## 对接点（依赖其它工单，本单提供接口桩）

| 对接点 | 类型 | 契约 | 责任工单 | 本单桩 | 说明 |
|---|---|---|---|---|---|
| 空间单元目录（`site_unit`） | 外键关联 | `site_unit(id, org_id, name, capacity, status, available_from, available_to)` | S1-SPC 空间单元管理 | `src/event_dict/stubs.py :: SpaceUnitStub` | 活动落位与占用冲突校验依赖它；本单用桩数据，不连真实服务。 |
| 会员企业与成员（`member`） | HTTP 接口 | `GET /internal/members/{id} -> (id, org_id, role, status)` | S1-MBR 会员数据中台 | `src/event_dict/stubs.py :: MemberStub` | 会员专享活动校验报名人资格；owner_id 校验负责人角色。 |
| 嘉宾档案（`speaker`） | HTTP 接口 | `GET /internal/speakers?ids=... -> [{id, name, org_name, title}]` | S1-SPK 嘉宾档案 | `src/event_dict/stubs.py :: SpeakerStub` | 活动录入嘉宾时做重名校验；全部使用虚构数据。 |
| 标签字典（`tag_dictionary`） | HTTP 接口 | `GET /internal/tags?scope=event_topic -> [{code, label, enabled}]` | S1-TAG 标签字典 | `src/event_dict/stubs.py :: TagStub` | 校验 topic_tags 元素合法性。 |
| 媒体资源服务（`media`） | HTTP 接口 | `POST /internal/media/upload -> {url, asset_id, alt}` | S1-MED 媒体服务 | `src/event_dict/stubs.py :: MediaStub` | 封面图上传与地址回填。 |
| 签到记录（`checkin_record`） | 内部事件 | `event: checkin.recorded / checkin.revoked -> (event_id, delta)` | S1-CHK 签到 | `src/event_dict/stubs.py :: CheckinStub` | 到场人数的增量来源。 |
| 资源对接请求（`match_request`） | 内部事件 | `event: match.request.created / match.request.revoked -> (event_id, delta)` | S1-MCH 资源对接 | `src/event_dict/stubs.py :: MatchRequestStub` | 现场对接请求数的增量来源。 |
| CRM 商机（`opportunity`） | 内部事件 | `event: opportunity.attributed -> (event_id, opportunity_id)` | S1-CRM 商机与客户 | `src/event_dict/stubs.py :: OpportunityStub` | 会后商机数的增量来源。 |
