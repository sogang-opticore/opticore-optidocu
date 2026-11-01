# OptiDocu

**근거로 쓰고, 빠짐없이 답한다.**
Every Answer, With Evidence

OptiCore 팀의 2026학년도 2학기 산학 캡스톤 프로젝트입니다. 제조기업의 RFQ 요구사항 검토와 응답문서 작성을 돕고, 근거·누락·위험 문구를 확인하는 PoC를 개발합니다.

현재는 **착수 및 설계 단계**입니다. 이 저장소에는 초기 구조와 개발·평가 기준을 정리했습니다. 파이프라인, API, 웹 화면은 아직 구현되지 않았습니다.

## 초기 제안 범위

- 한국어 RFP 1종, 과거 문서 30~50건을 대상으로 합니다.
- PDF·XLSX를 입력으로 다루며 HWP는 텍스트 변환 후 처리합니다.
- 문서 업로드 → 요구사항 표 → 응답 초안 → 문서·페이지 근거 확인을 시연합니다.
- 요구사항 누락·모호 응답과 납기·보증·위약 관련 위험 문구를 표시합니다.
- 다국어 RFQ, 견적 금액 산정, OCR, PMS 실연동과 운영 배포는 초기 범위에서 제외합니다. PMS는 연동 설계안까지 작성합니다.

기업 미팅에서는 RFQ 분석과 응답 작성이 중심으로 논의됐습니다. 위 범위는 착수 당시 제안이며, 대상 언어·출력 양식·PMS 연동 수준과 평가 기준은 협의 중입니다.

## 디렉터리 구조

```text
apps/
  api/                  웹 API와 작업 상태 관리
  web/                  업로드·요구사항·초안·근거 확인 화면
src/optidocu/
  contracts/            모듈 간 문서·조항·요구사항·근거 계약
  ingestion/            파싱·정제·조항 분할·색인 입력
  requirements/         RFP 요구사항 추출과 체크리스트
  retrieval/            키워드·임베딩·하이브리드 근거 검색
  generation/           근거 인용을 포함한 초안 생성
  validation/           누락·모호 응답·위험 문구 점검
  evaluation/           정량·정성 평가 집계
configs/                비밀값 없는 실행·실험 설정
prompts/                추출·생성·점검 프롬프트
scripts/                실행·색인·평가 보조 명령
experiments/            실험 설정과 재현 방법
artifacts/              로컬 생성 결과, README 외 Git 추적 제외
data/                   로컬 데이터·공개 참고자료, 원본은 Git 추적 제외
datasets/               직접 작성한 가상 회사·RFQ·처리 이력과 평가자료
tests/
  unit/                 모듈 단위 검증
  integration/          파이프라인·API 통합 검증
  fixtures/synthetic/   직접 만든 가공 테스트 데이터
docs/
  meetings/             회의록 템플릿
  progress/             주간 진척 템플릿
.github/                이슈·PR 템플릿
```

기업 자료는 위 `data/`를 포함한 개인 PC 디렉터리에 복사하지 않습니다. 기업이 지정한 환경의 경로를 설정으로 연결합니다. 구조·의존성은 [아키텍처 초안](docs/ARCHITECTURE.md)을 참고합니다.

설계·시험에 사용할 공개 문서는 [자동차 부품 RFQ 참고자료](data/public-reference/automotive/README.md)에 정리했습니다.

직접 작성한 가상 자료는 [자동차 부품 RFQ 데이터셋](datasets/automotive-rfq/README.md)에서 관리합니다. 회사 배경·RFQ·처리 이력·참고자료·평가자료를 용도에 따라 구분합니다.

## 개발 시작

Python 코어는 `src/optidocu`에 둡니다. Python 3.11 이상을 초기 제안으로 사용하며, 웹/API 프레임워크와 검색·LLM 라이브러리는 설계 후 확정합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env
```

현재 설치되는 것은 패키지 구조뿐입니다. 실행 가능한 시연 명령과 모델 의존성은 구현 PR에서 추가합니다. `.env`는 Git에서 제외됩니다.

## 협업

- `main`은 통합 기준 브랜치입니다. 기능은 `feature/<topic>`, 수정은 `fix/<topic>`에서 진행합니다.
- `main`에 직접 push하지 않고 PR을 올려 팀원 1명 이상 승인 후 병합합니다.
- 커밋은 `feat:`, `fix:`, `docs:`, `refactor:`, `test:` 형식을 사용합니다.
- 이슈마다 담당자·완료 조건·마감일을 기록하고 주간 진척을 MD 문서로 정리합니다.

[기여 방법](CONTRIBUTING.md) · [자료 관리](docs/DATA_POLICY.md) · [요구사항](docs/REQUIREMENTS.md) · [평가 계획](docs/EVALUATION.md) · [일정](docs/ROADMAP.md) · [설계 결정](docs/DECISIONS.md)

## 기준 문서

[프로젝트 착수 문서 및 킥오프 회의록](https://docs.google.com/document/d/1svYmLZ2dlCQsKx3e27QojTLFXGoIicoP/edit) — 2026-09-30 작성본을 기준으로 초기 구조를 정리했습니다. 원문과 서명·학번은 저장소에 복제하지 않습니다.
