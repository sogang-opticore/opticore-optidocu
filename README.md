# OptiDocu

**근거로 쓰고, 빠짐없이 답한다.**
Every Answer, With Evidence

OptiCore 팀의 2026학년도 2학기 산학 캡스톤 프로젝트입니다. 현재 이해하는 목표는 **제조기업이 RFQ를 받은 뒤 요구사항 검토·부서별 답변 취합·응답문서 작성에 겪는 병목을 줄이는 PoC**입니다. 과거 문서와 업무 이력을 활용한 초안 작성, 근거 확인, 누락·위험 점검을 검토하고 있습니다.

## 현재 상태와 읽는 순서

- 문서 정리 기준일: **2026-10-23**. 요구 해석의 근거는 10월 15일 기업 미팅과 10월 17일 후속 정리이며, 이후 합의를 새로 확인한 것은 아닙니다.
- 저장소에는 초기 패키지 구조와 설계·분석 문서가 있습니다. 파이프라인, API, 웹 화면은 아직 구현되지 않았습니다.
- 실제 시연 문서종·언어, 응답서 작성 수준, 부서 전달 범위, PMS 활용·연동 수준과 평가 기준은 미확정입니다. 시연된 PMS를 반드시 사용하기로 정한 상태도 아닙니다.
- 업무 이력 더미 데이터는 제공 예정으로 기록돼 있습니다. 실제 RFQ·더미 이력·응답서 예시의 수령 여부와 구성은 추가 확인이 필요합니다.
- 10월 22일 수집한 [공개 자동차 부품 참고 자료 14종](data/public-reference/automotive/README.md)은 설계·시험용 자료입니다. 기업 제공 데이터나 동일 RFQ의 실제 응답 정답 쌍을 대신하지 않습니다.

처음 읽는 순서는 다음과 같습니다.

1. [한눈에 보기](docs/VISUAL_OVERVIEW_2026-10-17.md): 업무 흐름과 핵심 구분
2. [요청·선택지·한계](docs/REQUESTS_OPTIONS_LIMITS_2026-10-17.md): 현재 요구 해석의 기준
3. [미해결 질문](docs/OPEN_QUESTIONS.md): 확인할 내용과 답변 상태
4. [문서 안내](docs/README.md): 설계 문서, 과거 기록과 상세 출처

## 초기 제안과 현재 범위의 관계

9월 30일 착수 문서에 기반한 초기안은 한국어 RFP 1종, 과거 문서 30~50건, PDF·XLSX 입력과 HWP 텍스트 변환, 근거 인용 초안과 누락·위험 점검 웹 시연을 제안했습니다. 다국어 RFQ·견적 금액 산정·OCR·PMS 실연동·운영 배포는 당시 제외안이었습니다.

**이 초기 선택과 제외안을 최신 기업 합의로 읽지 않습니다.** RFQ 중심의 미팅 내용과 연결해 최종 범위를 정해야 합니다. 기존 [요구사항 ID](docs/REQUIREMENTS.md), [아키텍처](docs/ARCHITECTURE.md), [평가 목표](docs/EVALUATION.md)는 설계 초안으로 유지하며, 확정된 변경은 [결정 기록](docs/DECISIONS.md)에 근거와 함께 남깁니다.

## 디렉터리 구조

```text
apps/
  api/                  웹 API와 작업 상태 관리
  web/                  업로드·요구사항·초안·근거 확인 화면
src/optidocu/
  contracts/            모듈 간 문서·조항·요구사항·근거 계약
  ingestion/            파싱·정제·조항 분할·색인 입력
  requirements/         요청서 요구사항 추출과 체크리스트
  retrieval/            키워드·임베딩·하이브리드 근거 검색
  generation/           근거 인용을 포함한 초안 생성
  validation/           누락·모호 응답·위험 문구 점검
  evaluation/           정량·정성 평가 집계
configs/                비밀값 없는 실행·실험 설정
prompts/                추출·생성·점검 프롬프트
scripts/                실행·색인·평가 보조 명령
experiments/            실험 설정과 재현 방법
artifacts/              로컬 생성 결과, README 외 Git 추적 제외
data/                   로컬 데이터·공개 참고자료, 설명용 Markdown만 추적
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

## 초기 구조의 출처

[프로젝트 착수 문서 및 킥오프 회의록](https://docs.google.com/document/d/1svYmLZ2dlCQsKx3e27QojTLFXGoIicoP/edit) — 2026-09-30 작성본을 기준으로 초기 구조를 정리했습니다. 원문과 서명·학번은 저장소에 복제하지 않습니다.
