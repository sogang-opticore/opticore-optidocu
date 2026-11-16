"""패킷 단위 결과(packet result) — 한 사례 · 한 판단 시점의 요구사항 · 근거 · 초안 · 점검 결과를 한 파일로 묶는다.

머리 칸은 패킷(packet_id · world_id · request_id · request_rev · stage · as_of)과 시점 색인(case_key · split)의 것이다.
단계마다 앞에서부터 채운다 — 요구 추출(1.1.4)이 requirements, 검색(1.1.5)이 evidence, 초안 생성이 drafts, 점검이 checks.
뒤 단계가 비어 있어도 형식 검사는 지나가고, 채운 만큼의 연결(없는 요구 · 근거 · 주장을 가리키지 않는가)을 잰다.
요구가 있으면 근거는 어느 요구의 것인지 밝히고, 초안 · 점검은 자기 요구의 근거(또는 shared_with 로 공유된 근거)만 가리킨다
(팀원 리뷰 2026-11-16 1.1.1 ③). 그 근거가 주장을 실제로 뒷받침하는가 · 승인이 맞는가는 형식 검사가 아니라 업무 점검
단계(validation · checks 를 채우는 단계)가 잰다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from optidocu.contracts.checks import CheckResult
from optidocu.contracts.common import (
    CASE_KEY,
    CONTRACT_VERSION,
    SHA256,
    ContractVersion,
    Frozen,
    KstDatetime,
    Split,
    Stage,
    Text,
    ensure_unique,
    in_effect,
)
from optidocu.contracts.drafts import Draft
from optidocu.contracts.evidence import Evidence
from optidocu.contracts.requirements import Requirement


def _plain(value):
    if isinstance(value, Frozen):
        return value.model_dump()
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _stray(ids, known) -> list[str]:
    return sorted(set(ids) - set(known))


class PacketResult(Frozen):
    """패킷(사례 · 시점) 하나의 결과."""

    contract_version: ContractVersion = CONTRACT_VERSION
    contract_type: Literal["packet_result"] = "packet_result"
    dataset_version: Text
    case_key: str = Field(pattern=CASE_KEY)
    split: Split
    packet_id: Text
    packet_sha256: str = Field(pattern=SHA256)
    world_id: Text
    request_id: Text
    request_rev: Text
    stage: Stage
    as_of: KstDatetime
    chunk_set_sha256: str | None = Field(default=None, pattern=SHA256)
    requirements: list[Requirement] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    drafts: list[Draft] = Field(default_factory=list)
    checks: list[CheckResult] = Field(default_factory=list)

    def draft_for(self, requirement_id: str) -> Draft | None:
        return next((d for d in self.drafts if d.requirement_id == requirement_id), None)

    def replace(self, **fields) -> PacketResult:
        """칸을 바꾼 새 결과 — 다시 검증한다(pydantic 의 model_copy 는 검증하지 않아 쓰지 않는다)."""
        return PacketResult.model_validate({**self.model_dump(), **{k: _plain(v) for k, v in fields.items()}})

    @model_validator(mode="after")
    def _head(self) -> PacketResult:
        # 72패킷 모두 이 꼴이다(시점 색인 · 패킷 실측): D 는 개발 · E 는 평가, packet_id = 사례-시점, world_id = SCN-사례
        if (self.case_key[0] == "D") != (self.split == "development"):
            raise ValueError(f"사례 {self.case_key} 와 분할 {self.split} 이 맞지 않는다(D = development · E = evaluation)")
        if self.packet_id != f"{self.case_key}-{self.stage}":
            raise ValueError(f"packet_id 는 <사례>-<시점> 이다: {self.packet_id!r} ≠ {self.case_key}-{self.stage}")
        if self.world_id != f"SCN-{self.case_key}":
            raise ValueError(f"world_id 는 SCN-<사례> 다: {self.world_id!r}")
        return self

    @model_validator(mode="after")
    def _links(self) -> PacketResult:
        req_ids = [r.requirement_id for r in self.requirements]
        ensure_unique(req_ids, "요구 ID")
        for r in self.requirements:
            if (r.request_id, r.request_rev) != (self.request_id, self.request_rev):
                raise ValueError(f"요구 {r.requirement_id} 가 다른 요청의 것이다: {r.request_id}/{r.request_rev}")
        ev_ids = [e.evidence_id for e in self.evidence]
        ensure_unique(ev_ids, "근거 ID")
        evidence = {e.evidence_id: e for e in self.evidence}
        stray = _stray([e.requirement_id for e in self.evidence if e.requirement_id], req_ids)
        if stray:
            raise ValueError(f"근거가 이 결과에 없는 요구를 가리킨다: {stray[:3]}")
        stray = _stray([x for e in self.evidence for x in e.shared_with], req_ids)
        if stray:
            raise ValueError(f"근거의 공유 요구(shared_with)가 이 결과에 없다: {stray[:3]}")
        orphan = [e.evidence_id for e in self.evidence if e.requirement_id is None]
        if self.requirements and orphan:
            raise ValueError(f"요구가 있는 결과에서 어느 요구의 것인지 밝히지 않은 근거: {orphan[:3]}"
                             " — requirement_id 를 적고, 여러 요구가 함께 쓰면 shared_with 에 밝힌다")
        for e in self.evidence:
            self._effect_agrees(e, e.in_effect, f"근거 {e.evidence_id}")
        ensure_unique([d.requirement_id for d in self.drafts], "초안의 요구 ID")
        stray = _stray([d.requirement_id for d in self.drafts], req_ids)
        if stray:
            raise ValueError(f"초안이 이 결과에 없는 요구를 가리킨다: {stray[:3]}")
        for d in self.drafts:
            cited = [x for c in d.claims for x in c.evidence_ids] + [x for r in d.replies for x in r.evidence_ids]
            stray = _stray(cited, ev_ids)
            if stray:
                raise ValueError(f"초안 {d.requirement_id} 가 없는 근거를 인용한다: {stray[:3]}")
            self._own_evidence(evidence, cited, d.requirement_id, f"초안 {d.requirement_id}")
        ensure_unique([c.requirement_id for c in self.checks], "점검 결과의 요구 ID")
        for c in self.checks:
            if c.requirement_id not in req_ids:
                raise ValueError(f"점검 결과가 이 결과에 없는 요구를 가리킨다: {c.requirement_id}")
            draft = self.draft_for(c.requirement_id)
            if draft is None:
                if c.draft_status is not None:
                    raise ValueError(f"초안이 없는 요구 {c.requirement_id} 의 점검에 초안 상태를 적었다")
                if not any(f.kind == "미응답" for f in c.findings):
                    raise ValueError(f"초안이 없는 요구 {c.requirement_id} 의 점검에는 「미응답」 지적이 있어야 한다")
            elif c.draft_status != draft.review_status:
                raise ValueError(f"점검 {c.requirement_id} 의 초안의 상태가 초안과 다르다: {c.draft_status} ≠ {draft.review_status}")
            claim_ids = [x.claim_id for x in draft.claims] if draft else []
            for f in c.findings:
                stray = _stray(f.claim_ids, claim_ids)
                if stray:
                    raise ValueError(f"지적 {f.finding_id} 가 초안에 없는 주장을 가리킨다: {stray[:3]}")
                stray = _stray(f.evidence_ids, ev_ids)
                if stray:
                    raise ValueError(f"지적 {f.finding_id} 가 없는 근거를 가리킨다: {stray[:3]}")
            for ec in c.evidence_checks:
                if ec.evidence_id not in evidence:
                    raise ValueError(f"근거 대조가 없는 근거를 가리킨다: {ec.evidence_id}")
                self._effect_agrees(evidence[ec.evidence_id], ec.in_effect, f"근거 대조 {ec.evidence_id}")
            pointed = [x for f in c.findings for x in f.evidence_ids] + [ec.evidence_id for ec in c.evidence_checks]
            self._own_evidence(evidence, pointed, c.requirement_id, f"점검 {c.requirement_id}")
        return self

    @staticmethod
    def _own_evidence(evidence: dict[str, Evidence], ids: list[str], requirement_id: str, where: str) -> None:
        """초안 · 점검이 가리킨 근거가 그 요구의 것(또는 그 요구에 공유된 것)인가 — 요구가 정해진 근거만 잰다."""
        for x in dict.fromkeys(ids):
            e = evidence[x]
            if e.requirement_id is not None and not e.serves(requirement_id):
                raise ValueError(f"{where} 가 다른 요구({e.requirement_id})의 근거 {x} 를 가리킨다"
                                 " — 함께 쓰는 근거면 그 근거의 shared_with 에 이 요구를 밝힌다")

    def _effect_agrees(self, e: Evidence, claimed: bool | None, where: str) -> None:
        """효력 판정 ↔ 근거가 적은 효력 칸 · 판단 시각. 문서 정보(조각 묶음) · 패킷과의 대조는 검사 명령의 --chunks · --root 가 한다."""
        if claimed is None:
            return
        if not e.has_effect_basis:
            raise ValueError(f"{where} 의 효력 판정({claimed})을 잴 바탕이 근거 {e.evidence_id} 에 없다 — 효력 날짜나 effective_status")
        want = in_effect(self.as_of, e.effective_from, e.effective_until, e.effective_status)
        if claimed != want:
            raise ValueError(f"{where} 의 효력 판정({claimed})이 효력 기간 · 판단 시각({self.as_of.isoformat()})과 다르다")
