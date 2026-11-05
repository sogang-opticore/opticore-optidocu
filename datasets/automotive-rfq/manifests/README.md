# 공유 파일과 시점별 입력 목록

공유판: `AUTO-RFQ-2026-11-05-r1` · 정리일: 2026-11-05.

| 파일 | 의미 |
| --- | --- |
| [file-inventory.json](file-inventory.json) | 공유 보관 업무1,284개+빈양식27개=1,311파일의 경로·SHA256·바이트 |
| [accepted-business-files.json](accepted-business-files.json) | 채택 업무1,272개와 보관만 유지하는 공통12개를 구분 |
| [document-registry.json](document-registry.json) | 채택 문서1,272개/개정·업무 참조3,741개. 문서 키와 정확 행 연결 |
| [stage-input-index.json](stage-input-index.json) | 신규24요청의 접수/취합/제출전72상태와 업무질문·중립패킷 |
| `runtime-inputs/<case>/<stage>.json` | 각 시점의 정식 허용목록72개. 등록부 해시·사례/세계·시점 연결 |
| `packets/<case>/<stage>.json` | 같은 실제 업무원문과 일반 업무질문만 담은 중립패킷72개 |
| `allowlist-candidates/*.json` | 과거24사례의 제작 당시69개 후보 기록. 현재 신규72목록과 별개 |
| `company-reference/*.json` | 마감724개/이월729개의 문서상 회사 참고목록. 사례별 실행권한이 아님 |
| [release.json](release.json) | 수량·버전·입력분리·미확정/독립성 한계 |
| `schemas/` | FORMS-LINK-1.1 등록부/허용목록 JSON Schema |

경로는 저장소 루트 기준이다. 문서 키는 `world_id + doc_id + doc_revision`이며 타세계 상속은 `to_world_id`를 확인한다. 등록부의 `L행번호: 본문`과 답안의 정확행·인용문을 공유 원문 기준으로 다시 대조했다. 상대 업무링크만 변환하고 수치·문장·시각·개정·행 수는 보존했다.

판단시점의 `documents`만 모델 업무입력으로 사용한다. 전체파일/등록부/이 안내/작성설명/평가자료를 통째 적재하지 않는다. 만료 가격·아직 효력이 시작되지 않은 승인도 당시 열람한 역사기록으로는 존재할 수 있으나 현재 적용값으로 바로 쓰지 않는다. 역할·대상·조건을 확인한다.

공통자료75개 중63개가 채택 회사 라이브러리에 포함된다. 나머지12개와 빈양식은 보관 여부만으로 입력 권한을 얻지 않는다. 현재72패킷의 허용 합집합은1,009개다. D/E는 별도 회사 출발상태의 분기이며 D05/E07의 관련군 한계를 함께 기록한다.
