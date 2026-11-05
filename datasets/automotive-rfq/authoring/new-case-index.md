# 신규 사례와 기준시점 자료 작성방법

공유 버전 `AUTO-RFQ-2026-11-05-r1`. 새 업무문서 574개(기준시점 31개 + 신규 사례 543개)의 공개 작성설명이다. 기존 공통·양식·과거 사례 설명은 그대로 보존한다.

[기준시점 회사상태 31개](base-t0.md) · [문서별 구조화 목록](base-t0.json)

## 신규 24개 요청

한 행은 독립 요청 한 건이다. 각 요청의 세 판단시점은 새로운 사례 세 건이 아니다. D01~D08은 개발용, E01~E16은 평가용 분류이며 이 작성설명은 어느 단계의 업무 입력에도 포함하지 않는다.

| 사례 | 구성 | 문서 수 | 작성설명 | 구조화 목록 |
| --- | --- | ---: | --- | --- |
| D01 | B-MP120 반복품 재견적 | 18 | [설명](cases/D01.md) | [JSON](cases/D01.json) |
| D02 | C-CP120 분할 공급·보관 조건 | 20 | [설명](cases/D02.md) | [JSON](cases/D02.json) |
| D03 | B-EM110 C개정·금형 복구와 개조 | 22 | [설명](cases/D03.md) | [JSON](cases/D03.json) |
| D04 | C-CP120 표면처리 변경 | 22 | [설명](cases/D04.md) | [JSON](cases/D04.json) |
| D05 | B-EM210 추가물량·긴급 분할 | 21 | [설명](cases/D05.md) | [JSON](cases/D05.json) |
| D06 | C-HB210 P0 추가 시제품·양산 비교 | 20 | [설명](cases/D06.md) | [JSON](cases/D06.json) |
| D07 | B-EM310 신규 단일절곡 부품 | 24 | [설명](cases/D07.md) | [JSON](cases/D07.json) |
| D08 | C-HB310 신규 부품·하네스 접촉범위 | 25 | [설명](cases/D08.md) | [JSON](cases/D08.json) |
| E01 | B 2품목 보수물량 재견적 | 22 | [설명](cases/E01.md) | [JSON](cases/E01.json) |
| E02 | C-CP120 PK2 반복품 견적 | 20 | [설명](cases/E02.md) | [JSON](cases/E02.json) |
| E03 | B-MP120 두께 변경·소재 조건 충돌 | 26 | [설명](cases/E03.md) | [JSON](cases/E03.json) |
| E04 | C-HB110 C개정 도면 미수신 | 21 | [설명](cases/E04.md) | [JSON](cases/E04.json) |
| E05 | B-EM210 DQ·CQ 소재 대안 | 24 | [설명](cases/E05.md) | [JSON](cases/E05.json) |
| E06 | C-HB210 P1 Zn-Ni·시험조건 | 22 | [설명](cases/E06.md) | [JSON](cases/E06.json) |
| E07 | B-EM210 차기 물량·금형대금 회수 | 20 | [설명](cases/E07.md) | [JSON](cases/E07.json) |
| E08 | C-CP120 긴급 선행분·잔량 공급 | 24 | [설명](cases/E08.md) | [JSON](cases/E08.json) |
| E09 | B-EM110 보수용 금형 재사용 | 20 | [설명](cases/E09.md) | [JSON](cases/E09.json) |
| E10 | C-HB110 정규 버 기준·과거 예외 | 21 | [설명](cases/E10.md) | [JSON](cases/E10.json) |
| E11 | B-MP120 신규 적용처 자격요건 | 16 | [설명](cases/E11.md) | [JSON](cases/E11.json) |
| E12 | C-HB210 S2·포장·수취지 변경 | 25 | [설명](cases/E12.md) | [JSON](cases/E12.json) |
| E13 | B-EM410 신규 두절곡 부품 | 27 | [설명](cases/E13.md) | [JSON](cases/E13.json) |
| E14 | C-CP420 신규 평판·조건부 문안 승인 | 25 | [설명](cases/E14.md) | [JSON](cases/E14.json) |
| E15 | B-MP420 위치도 성적·검사방법 | 27 | [설명](cases/E15.md) | [JSON](cases/E15.json) |
| E16 | C-HB410 시험수량·금형 선착수 | 31 | [설명](cases/E16.md) | [JSON](cases/E16.json) |

## 해석 범위

모든 회사·역할·요청·회신·가격·도면·검사 기록은 합성 자료다. 실제 제작일은 문서별 `authored_real_at`, 가상 작성·열람시각은 별도 필드로 남겼다. 고객 요구, 검토용 가정, 공급사 제안, 내부 승인과 실제 실행을 구분한다. 미산출·미회신·정상 응답 공란은 0원이나 승인으로 채우지 않았다.

D05/E07은 B-EM210의 기본 수량·공정계수·부분원가를 공유하는 강한 근접변형이다. 개발/평가 간 엄격한 독립성을 주장할 수 없으며 성능 집계 시 이 관련성을 표시해야 한다. 현재 사례의 실제 재배정·재설계는 수행하지 않았다.

JSON의 `path`와 `sha256`은 공유 문서, `source_sha256`은 공개 경로로 변환하기 전 고정 내용의 지문이다. `business_references`는 업무문서가 실제 연결한 공개 파일만 담는다. 설명에 연결된 근거는 자동 입력 대상이 아니며 해당 단계의 입력 목록을 먼저 적용한다.

공개 작성설명은 제작방법과 한계를 알려 주기 위한 자료다. 요구·질의·가격을 새로 승인하거나 실제 제품·모델 성능을 입증하는 자료는 아니다.
