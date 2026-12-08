"""跨工单接口桩（mock）。

本单的依赖工单尚未交付，按统一技术约定「用接口桩或 mock 先行，并在 README 写明对接点」。
所有桩数据均为虚构，不含任何真实个人信息或企业信息。
"""

from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional


@dataclass(frozen=True)
class SpaceUnit:
    id: str
    org_id: str
    name: str
    capacity: int
    status: str
    available_from: datetime
    available_to: datetime


@dataclass(frozen=True)
class Member:
    id: str
    org_id: str
    name: str
    role: str
    status: str


@dataclass(frozen=True)
class Speaker:
    id: str
    name: str
    org_name: str
    title: str


@dataclass(frozen=True)
class Tag:
    code: str
    label: str
    enabled: bool


@dataclass(frozen=True)
class MediaAsset:
    url: str
    asset_id: str
    alt: str


class _StubBase:
    """桩基类：记录调用，便于测试断言「对接点确实被调用过」。"""

    def __init__(self) -> None:
        self.calls: List[dict] = []

    def _record(self, **kwargs) -> None:
        self.calls.append(kwargs)


class SpaceUnitStub(_StubBase):
    """空间单元目录桩。"""

    def __init__(self) -> None:
        super().__init__()
        base = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self._units: List[SpaceUnit] = [
            SpaceUnit(
                id="2f8d4c6a-7e15-4b93-8d2f-9c1e3a5b7d8f",
                org_id="9b3d5e77-0c21-4b8e-9f30-11a2b3c4d5e6",
                name="三层多功能厅 B 区",
                capacity=150,
                status="active",
                available_from=base,
                available_to=base + timedelta(days=365),
            ),
            SpaceUnit(
                id="5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
                org_id="9b3d5e77-0c21-4b8e-9f30-11a2b3c4d5e6",
                name="四层训练教室 401",
                capacity=60,
                status="active",
                available_from=base,
                available_to=base + timedelta(days=365),
            ),
        ]

    def get(self, unit_id: str) -> Optional[SpaceUnit]:
        self._record(op="get", unit_id=unit_id)
        for u in self._units:
            if u.id == unit_id:
                return u
        return None

    def list_active(self) -> List[SpaceUnit]:
        self._record(op="list_active")
        return [u for u in self._units if u.status == "active"]

    def is_conflicting(self, unit_id: str, starts_at: datetime, ends_at: datetime) -> bool:
        """桩逻辑：同一场地同时间段被占用则冲突。"""
        self._record(op="is_conflicting", unit_id=unit_id)
        return False


class MemberStub(_StubBase):
    """会员企业与成员桩。"""

    def __init__(self) -> None:
        super().__init__()
        self._members: Dict[str, Member] = {
            "5d4c3b2a-1908-4f7e-8d6c-5b4a3f2e1d09": Member(
                id="5d4c3b2a-1908-4f7e-8d6c-5b4a3f2e1d09",
                org_id="9b3d5e77-0c21-4b8e-9f30-11a2b3c4d5e6",
                name="示例运营甲",
                role="event_operator",
                status="active",
            ),
            "7e6d5c4b-3a29-4818-b7c6-5d4e3f2a1b0c": Member(
                id="7e6d5c4b-3a29-4818-b7c6-5d4e3f2a1b0c",
                org_id="9b3d5e77-0c21-4b8e-9f30-11a2b3c4d5e6",
                name="示例运营乙",
                role="event_operator",
                status="active",
            ),
        }

    def get(self, member_id: str) -> Optional[Member]:
        self._record(op="get", member_id=member_id)
        return self._members.get(member_id)

    def is_active_member(self, member_id: str) -> bool:
        m = self.get(member_id)
        return bool(m and m.status == "active")


class SpeakerStub(_StubBase):
    """嘉宾档案桩（全部虚构人物）。"""

    def __init__(self) -> None:
        super().__init__()
        self._speakers: Dict[str, Speaker] = {
            "示例讲师甲": Speaker(id="sp-001", name="示例讲师甲", org_name="示例智能科技", title="首席技术顾问"),
            "示例嘉宾乙": Speaker(id="sp-002", name="示例嘉宾乙", org_name="示例供应链服务", title="业务负责人"),
            "示例嘉宾丙": Speaker(id="sp-003", name="示例嘉宾丙", org_name="示例精工制造", title="研发总监"),
        }

    def list_by_names(self, names: List[str]) -> List[Speaker]:
        self._record(op="list_by_names", names=list(names))
        return [self._speakers[n] for n in names if n in self._speakers]


class TagStub(_StubBase):
    """标签字典桩。"""

    def __init__(self) -> None:
        super().__init__()
        self._tags = [
            Tag(code="ai", label="人工智能", enabled=True),
            Tag(code="manufacturing", label="智能制造", enabled=True),
            Tag(code="supply_chain", label="供应链协同", enabled=True),
            Tag(code="energy", label="新能源", enabled=True),
        ]

    def list_enabled(self, scope: str = "event_topic") -> List[Tag]:
        self._record(op="list_enabled", scope=scope)
        return list(self._tags)


class MediaStub(_StubBase):
    """媒体资源服务桩。"""

    def upload(self, filename: str, alt: str = "") -> MediaAsset:
        self._record(op="upload", filename=filename, alt=alt)
        slug = filename.rsplit(".", 1)[0].replace(" ", "-").lower()
        return MediaAsset(
            url=f"https://media.example-space.com/events/{slug}.png",
            asset_id=f"media-{slug}",
            alt=alt,
        )


class CheckinStub(_StubBase):
    """签到记录桩：模拟签到流水，维护到场人数。"""

    def __init__(self) -> None:
        super().__init__()
        self._records: List[dict] = []

    def record(self, event_id: str, person_id: str, status: str = "valid") -> int:
        self._record(op="record", event_id=event_id, person_id=person_id)
        self._records.append({"event_id": event_id, "person_id": person_id, "status": status})
        return self.count_valid(event_id)

    def revoke(self, event_id: str, person_id: str) -> int:
        self._record(op="revoke", event_id=event_id, person_id=person_id)
        for r in self._records:
            if r["event_id"] == event_id and r["person_id"] == person_id and r["status"] == "valid":
                r["status"] = "revoked"
                break
        return self.count_valid(event_id)

    def count_valid(self, event_id: str) -> int:
        self._record(op="count_valid", event_id=event_id)
        return sum(1 for r in self._records if r["event_id"] == event_id and r["status"] == "valid")


class MatchRequestStub(_StubBase):
    """资源对接请求桩。"""

    def __init__(self) -> None:
        super().__init__()
        self._requests: List[dict] = []

    def create(self, event_id: str, requester_id: str) -> int:
        self._record(op="create", event_id=event_id, requester_id=requester_id)
        self._requests.append({"event_id": event_id, "requester_id": requester_id, "status": "submitted"})
        return self.count(event_id)

    def revoke(self, event_id: str, request_id: str) -> int:
        self._record(op="revoke", event_id=event_id, request_id=request_id)
        for r in self._requests:
            if r.get("request_id", r["requester_id"]) == request_id and r["event_id"] == event_id:
                r["status"] = "revoked"
                break
        return self.count(event_id)

    def count(self, event_id: str) -> int:
        self._record(op="count", event_id=event_id)
        return sum(1 for r in self._requests
                   if r["event_id"] == event_id and r["status"] != "revoked")


class OpportunityStub(_StubBase):
    """CRM 商机桩。"""

    def __init__(self) -> None:
        super().__init__()
        self._opportunities: List[dict] = []

    def attribute(self, event_id: str, opportunity_id: str, source: str = "event") -> int:
        self._record(op="attribute", event_id=event_id, opportunity_id=opportunity_id)
        self._opportunities.append({"event_id": event_id, "opportunity_id": opportunity_id, "source": source})
        return self.count(event_id)

    def count(self, event_id: str) -> int:
        self._record(op="count", event_id=event_id)
        return sum(1 for o in self._opportunities
                   if o["event_id"] == event_id and o["source"] == "event")


@dataclass
class StubRegistry:
    """一次性组装所有桩，便于测试注入。"""

    site_unit: SpaceUnitStub = dc_field(default_factory=SpaceUnitStub)
    member: MemberStub = dc_field(default_factory=MemberStub)
    speaker: SpeakerStub = dc_field(default_factory=SpeakerStub)
    tag: TagStub = dc_field(default_factory=TagStub)
    media: MediaStub = dc_field(default_factory=MediaStub)
    checkin: CheckinStub = dc_field(default_factory=CheckinStub)
    match_request: MatchRequestStub = dc_field(default_factory=MatchRequestStub)
    opportunity: OpportunityStub = dc_field(default_factory=OpportunityStub)


def build_registry() -> StubRegistry:
    return StubRegistry()
