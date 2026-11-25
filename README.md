# OptiDocu

**근거로 쓰고, 빠짐없이 답한다.**

Every Answer, With Evidence

OptiCore 팀의 2026학년도 2학기 산학 캡스톤 프로젝트입니다. 자동차 부품 공급사가 고객 RFQ를 검토하고 부서별 근거를 모아 응답 초안을 작성하며 누락·상충을 확인하도록 돕는 PoC를 준비합니다.

첫 가상 업무 데이터의 제작·검수를 마쳤고, **공통 구조·문서 처리에 API·DB·단계 실행기를 연결한 개발 버전**을 제공합니다. 회사·과거 거래·기준시점 상태와 신규 RFQ 24건의 72개 시점별 입력·근거답안/채점후보를 공유합니다. 현재 실행기의 AI 단계는 고정 응답(stub)이며 실제 요구 추출·검색·생성·업무 점검, 웹 화면과 모델 성능평가는 남아 있습니다. [데이터 사용안내](datasets/automotive-rfq/README.md)와 [백엔드 실행 안내](docs/BACKEND.md)를 따릅니다.

## 업무 환경과 현재 상태

가상 회사 A는 고객 도면에 따라 소형 금속 브래킷·장착판을 생산하는 2차 협력사입니다. 고객 B는 전장모듈, C는 하네스·연결 어셈블리를 공급합니다. A의 영업은 생산기술·품질·구매·생산계획의 검토를 취합하고 승인된 조건을 고객에게 회신합니다. 일반 역량과 개별 거래에서 확인한 가격·납기·승인을 구분합니다.

데이터는 2026-11-05 공유판 `AUTO-RFQ-2026-11-05-r1`, 구현 상태는 2026-11-18 기준입니다.

| 구분 | 현재 상태 |
| --- | --- |
| [회사 A 공통기준](datasets/automotive-rfq/company-a/README.md) | 기준6문서와 업무자료75개, 추가 기준시점 기록31개 공유 |
| [과거 RFQ·처리 이력](datasets/automotive-rfq/authoring/case-index.md) | H01~H24의24사례·635파일 검토·공유. 업무상 미완 유지 |
| [신규 RFQ](datasets/automotive-rfq/authoring/new-case-index.md) | 개발8·평가16의24요청·543파일, 각3시점의72입력 고정 |
| [평가자료](datasets/automotive-rfq/evaluation/README.md) | 근거답안72세트·채점후보525항목 공유. 가중치·합격선 미합의 |
| [현재 회사 상태](datasets/automotive-rfq/authoring/base-t0.md) | 9/30 문서관측·10/1 이월을 연결한 BASE-T0 검토 완료. 현물·승인 등 미확인 유지 |
| 제품 구현 | 공통 구조 0.2·Markdown 문서 처리, API·저장·DB 작업 큐·워커·고정 응답 실행기. 실제 AI 연결·웹·모델 성능평가는 미완 |

공유 보관은 업무1,284개+양식27개, 총1,311파일입니다. 채택된 업무원문은1,272개이며 현재72패킷의 허용 합집합은1,009개입니다. 폴더 전체를 모델에 넣지 않습니다. **D05/E07은 계산 기반이 겹치는 관련군이므로 엄격한 독립 일반화 평가로 해석하지 않습니다.**

공개 RFQ·매뉴얼·빈 양식의 보유 수는 완성된 거래 사례 수가 아닙니다. 합성 자료의 검증 결과는 실제 기업의 제조능력이나 업무 효과와 구분합니다.

## 지원할 흐름

RFQ와 첨부 확인 → 요구사항·담당 기능 정리 → 적용 가능한 회사 기준·과거 이력 검색 → 부서 회신과 미확인 사항 취합 → 근거가 연결된 응답 초안 → 누락·상충·개정·승인 상태 검토를 목표로 합니다.

승인된 산출표의 금액·조건을 인용할 수 있지만 모델이 공정시간·수율·마진을 정해 판매가격이나 납기를 확약하지 않습니다. 자동 견적 결정·생산 스케줄러·OCR·PMS 실연동·운영 배포는 현재 구현 범위에 넣지 않습니다. PMS 설계안은 보류하며 최종 기능·입출력 형식·평가 수치는 [요구사항](docs/REQUIREMENTS.md)과 [설계 결정](docs/DECISIONS.md)의 상태를 따릅니다.

## 저장소 안내

| 위치 | 역할 |
| --- | --- |
| [datasets/](datasets/README.md) | 직접 작성·검토한 가상 회사·RFQ·이력·평가자료의 공유 원본 |
| [data/](data/README.md) | 공개 참고 원본과 로컬 변환본. 원본 파일은 Git 제외 |
| [artifacts/](artifacts/README.md) | 임시 초안·색인·실행 결과와 발표자료 등 로컬 산출물 |
| `src/optidocu/` | 공통 구조·문서 처리, `backend` API·저장·워커, `pipeline` 단계 실행기와 고정 응답 |
| [configs/](configs/README.md) · [prompts/](prompts/README.md) · [scripts/](scripts/README.md) | 설정·프롬프트 관리 기준과 `demo_backend.py` 개발 시연 |
| [experiments/](experiments/README.md) · `tests/` | 실험 재현과 기능 검증의 관리 기준 |
| [docs/](docs/ARCHITECTURE.md) · `.github/` | 프로젝트 기준 문서와 협업 양식 |

API는 `src/optidocu/backend/`에서 실행합니다. Swagger로 API를 확인할 수 있습니다. 검토 화면은 `apps/web/`에서 개발 중입니다([화면 안내](apps/web/README.md)). [백엔드 안내](docs/BACKEND.md)에 입력 범위와 실행 방법, [AWS 배포 안내](deploy/aws/README.md)에 개발 서버 운영 절차를 정리했습니다. 현재 API는 D01–D08의 고정 개발 패킷을 실행합니다. 신규 RFQ는 접수 기록으로 저장만 하며 분석은 아직 지원하지 않습니다.

## 개발 환경 준비

- [AI팀 인계 · A2 개발 8건 결과와 후속 작업](docs/AI_HANDOFF.md)
- [개발 RFQ 8건 개인 복사·테스트](docs/DEV8.md)

Python 3.11 이상과 `src` 패키징을 사용합니다. 코어만 설치하려면 아래 절차를 사용합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env
```

백엔드와 테스트 의존성을 추가하면 로컬 SQLite로 고정 응답 시연과 테스트를 실행할 수 있습니다.

```bash
python -m pip install -e '.[backend,test]'
python scripts/demo_backend.py
python -m pytest -q tests/unit tests/integration
```

시연은 D01의 세 판단 시점을 실행하고 `artifacts/backend-demo/run-*/`에 결과를 남깁니다. 실제 LLM 호출은 없습니다. API·워커와 PostgreSQL 설정은 [백엔드 안내](docs/BACKEND.md)를 참고합니다. `.env`는 Git에서 제외하며 백엔드는 환경변수를 직접 읽고 `.env`를 자동 로드하지 않습니다.

## 협업과 기준 문서

`main`을 통합 기준으로 기능은 `feature/<topic>`, 수정은 `fix/<topic>`에서 진행합니다. 직접 push 대신 PR을 작성하고 팀원 1명 이상 승인 후 병합합니다. 커밋은 `feat:`, `fix:`, `docs:`, `refactor:`, `test:` 형식을 사용하며 이슈에 담당·완료 조건·기한을 기록합니다.

[서버 작업 공간·접속 안내](docs/SERVER_WORKSPACE.md) · [기여 방법](CONTRIBUTING.md) · [자료 관리](docs/DATA_POLICY.md) · [평가 계획](docs/EVALUATION.md) · [진행 단계](docs/ROADMAP.md) · [공개 참고자료](data/public-reference/automotive/README.md)

2026-09-30의 [프로젝트 착수 문서 및 킥오프 회의록](https://docs.google.com/document/d/1svYmLZ2dlCQsKx3e27QojTLFXGoIicoP/edit)은 초기 제안의 출처입니다. 당시 RFP 1종·과거 문서 30~50건과 일정은 현재 데이터 제작 범위나 진척을 뜻하지 않습니다. 원문과 서명·학번은 저장소에 복제하지 않습니다.
