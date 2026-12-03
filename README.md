# OptiDocu

**제조업 RFQ 검토·회신 지원 시스템** · 서강대학교 2026학년도 2학기 산학 캡스톤디자인 · OptiCore

자동차 부품 공급사가 고객의 견적요청서(RFQ)를 받으면 영업 담당자는 메일·요구표·도면을 대조하고, 생산기술·품질·구매·생산계획 부서의 답을 모아 고객에게 회신합니다. OptiDocu는 이 업무를 **RFQ 검토·회신(A)** 과 **문서·업무 이력 질의응답(B)** 두 파이프라인으로 지원합니다. 담당자는 검토 화면에서 고객 요구와 부서 회신을 원문까지 추적하고, 같은 RFQ를 열어 둔 채 챗봇에서 관련 문서를 찾아볼 수 있습니다.

## A · RFQ 검토와 회신

| 단계 | 담당자가 화면에서 하는 일 |
| --- | --- |
| A1 · 접수 | 메일(EML), 요구표(XLSX), 도면(SVG) 등 고객 원문을 등록합니다. 파일 형식에 따라 줄·쪽·셀·문단 위치를 보존하고, 읽을 수 없는 원문은 경고로 표시합니다. |
| A2 · 요구 추출 | 회신이 필요한 요구와 원문 인용을 함께 확인합니다. 도면에 적힌 치수와 고객이 검사를 요청한 치수를 구별하고, 근거가 불분명한 항목은 검토 대기 목록에서 확인합니다. |
| A3 · 부서 배정 | 과거 배정 사례를 참고해 제안된 질문과 주관·협조 부서를 검토합니다. 주관 담당자가 질문과 담당 부서를 수정·확정합니다. |
| A4 · 부서 회신 | 각 부서가 배정된 질문에 대해 고객 원문, 적용할 사내 기준, 참고할 과거 회신을 확인하고 초안을 수정해 제출합니다. |
| A5 · 취합과 승인 | 요구사항 대응표에서 미회신·상충 항목을 확인합니다. 해당 부서에 다시 묻거나 확인된 항목만 중간 회신에 담을 수 있습니다. 주관 담당자가 최종 회신을 승인하고 대응표와 회신을 Excel·Word로 내려받습니다. |

예를 들어 고객이 적은 **도착 희망일**과 공급자가 확인한 **납기 확약일**은 별도로 다룹니다. 같은 시제품에 대해 두 부서가 서로 다른 수량을 확약하면 해당 답을 보류하고 양쪽에 재확인을 요청합니다. 고객에게 최종 회신을 보내는 일은 담당자가 수행합니다. [A 파이프라인 사양과 검증 사례](docs/A_PIPELINE_SPEC.md)

## B · 문서와 업무 이력에 묻기

| 검색 범위 | 질문 예시 | 답변 근거 |
| --- | --- | --- |
| 현재 RFQ | 이번 RFQ에서 고객이 요청한 포장 조건은 무엇인가요? | 선택한 RFQ의 고객 메일과 첨부. 부서 담당자는 자기 부서에 배정된 요구와 연결된 원문을 조회합니다. |
| 과거 업무 이력 | 지난 5월에 고객 B가 보낸 RFQ는 어떤 건이었나요? | 등록된 접수·배정 기록, 부서 회신, 사내 기준. 고객·품번·기간별 사례 목록에는 해당 원문 줄을 연결합니다. |
| 둘 다 | 이번 포장 요구는 과거 회신에서 합의한 조건과 어떻게 다른가요? | 두 검색기가 각각 근거를 찾습니다. 이번 요구와 과거 조건의 출처를 구분해 비교합니다. |

검색은 다국어 E5 임베딩, BM25 키워드 검색, 품번·도면번호 일치 순위를 RRF로 결합합니다. 선별한 문장을 바탕으로 답을 생성한 뒤 수치·식별번호를 인용과 대조합니다. 화면에서 답 문장에 붙은 번호를 누르면 근거 문장과 주변 문맥을 읽을 수 있습니다. 뒷받침할 문장이 없으면 ‘근거 부족’으로 표시합니다. [B 파이프라인과 검색 설정](docs/B_PIPELINE.md)

## 데이터와 평가

자동차 부품 공급사 한 곳과 고객사 두 곳의 업무를 가정해 팀이 작성한 합성 데이터입니다. 각 판단 시점에 열람할 수 있는 문서만 입력에 포함하며, 참고답안은 채점에 사용합니다. [데이터 구성과 사용 범위](datasets/automotive-rfq/README.md)

| 평가 대상 | 구성과 확인 결과 |
| --- | --- |
| A · RFQ 검토·회신 | 과거 이력 24건과 별도로 신규 RFQ 24건(개발 8건·평가 16건)을 구성했습니다. 신규 건마다 접수·부서 회신 취합·고객 제출 직전의 세 시점에 대해 참고답안 **72세트**, 채점 후보 **525항목**을 마련했습니다. [평가 기준](datasets/automotive-rfq/evaluation/README.md) |
| A · 부서 회신 상충 | 합성 회신 24쌍을 재생한 실험에서 같은 조건의 수량 충돌 **9쌍 중 8쌍**을 검출했습니다. 충돌이 없는 15쌍에서는 오탐이 없었습니다. [사례와 채점 방법](experiments/a-pipeline/a5/README.md) |
| B · 근거 기반 답변 | 개발·검증 각 150문항이며, 각 세트에 현재 RFQ·과거 이력·혼합 질문이 50개씩 있습니다. 검색 설정을 조정한 **개발셋**에서 DeepSeek Flash가 모든 필수 사실을 맞힌 답은 **120/150**이었습니다. 현재 RFQ 48/50, 과거 이력 41/50, 혼합 31/50입니다. [개발셋 측정 기록](https://github.com/sogang-opticore/opticore-optidocu/blob/f57a4932f9e7766bfec8a477280bf5efd9c65952/experiments/b-retrieval/results/final-fix/development.md) · [검증셋 실험](experiments/b-retrieval/README.md) |

## 로컬 실행

### 모델 키 없이 백엔드 확인

저장소 루트에서 Python 3.11 이상으로 실행합니다. D01 샘플의 접수·취합·제출 전 세 시점을 고정 응답으로 실행해 SQLite 저장과 담당자 수정본 기록을 확인합니다.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[backend,test]'
python scripts/demo_backend.py
```

완료되면 터미널에 `"status": "succeeded"`와 `"stages": 3`이 표시됩니다. 함께 출력되는 `demo-report.json` 경로에서 단계별 결과를 확인할 수 있습니다.

### 한 줄로 실행 (Docker)

Docker(Compose v2)와 curl 만 있으면 됩니다. 저장소 루트에서 아래 한 줄을 실행하면 화면과 API 가 함께 뜹니다.

```bash
scripts/demo_up.sh
```

끝나면 [http://127.0.0.1:8000](http://127.0.0.1:8000) 을 엽니다. 로그인 값은 **API 토큰 `web`**, **담당자 키 `sales-demo`**(주관 담당)입니다. 부서 담당은 `eng-demo` · `qa-demo` · `buy-demo` · `plan-demo` 로 로그인합니다. 시연에는 [D01 고객 요청서](datasets/automotive-rfq/rfqs/D01/rfq.md)를 본문으로, 같은 폴더의 나머지 파일을 첨부로 올립니다.

스크립트는 처음 한 번 아래를 준비하고, 이미 있는 것은 건드리지 않습니다.

| 준비 | 위치 | 내용 |
|---|---|---|
| 설정 | `.env` | `.env.example` 에서 만들고 DB 비밀번호를 무작위 값으로 채웁니다 |
| 조직 설정 | `artifacts/config/directory.json` | 시연용 회사 `A` · 사업부 `금속부품` · 부서 넷 · 담당자 키 다섯 |
| 검색 모델 | `artifacts/models/multilingual-e5-small` | Hugging Face 에서 두 파일(약 120MB) |
| 과거 이력 | Docker 볼륨 | 시연 데이터셋의 과거 사례 24건 · 사내 문서를 색인에 등록(몇 분) |

- **LLM:** `.env` 에 공급자와 키(`OPTIDOCU_LLM_PROVIDER` · `OPTIDOCU_LLM_API_KEY` · `OPTIDOCU_LLM_MODEL`)나 OpenAI 호환 주소(`OPTIDOCU_LLM_BASE_URL`)를 넣으면 그 모델을 씁니다. 비워 두면 자가 모델(Ollama)을 함께 띄우며 첫 실행에 모델을 받습니다. 요구 추출 · 배정 · 취합은 모델 품질에 따라 결과가 달라지므로 시연에는 외부 모델을 권합니다. [LLM 연결](docs/LLM.md)
- **포트:** `.env` 의 `OPTIDOCU_API_PORT` 로 바꿉니다(기본 8000 · `127.0.0.1` 에만 엽니다).
- **내리기:** `scripts/demo_up.sh down` (데이터는 남습니다. 지우려면 `scripts/demo_up.sh down -v`). 로그는 `scripts/demo_up.sh logs -f api`.
- 화면은 이미지 안에서 빌드해 API 가 같은 주소로 내줍니다([compose.demo.yaml](compose.demo.yaml)). 운영 배포는 이 조합을 쓰지 않습니다([AWS 배포](deploy/aws/README.md)).

### 개발용으로 따로 실행 (백엔드 + 화면 개발 서버)

코드를 고치며 볼 때는 백엔드와 화면 개발 서버를 따로 띄웁니다. 위 가상환경에 검색 런타임을 추가합니다. 저장소 루트의 `.env`는 처음 설정할 때 예시 파일에서 복사합니다.

```bash
python -m pip install -r requirements-a-search.txt
cp -n .env.example .env
```

1. 조직 설정에 회사·사업부·담당자 키를 등록하고, 다국어 E5 모델 파일을 준비합니다. 시연 데이터는 회사 `A`, 사업부 `금속부품`을 사용합니다. [조직 설정 예시](docs/A_PIPELINE.md) · [모델 파일과 기본 경로](apps/web/README.md)
2. 로컬에서 실행 중인 Ollama 모델을 연결하거나, `.env`에 외부 API 공급자와 키를 설정합니다. B의 로컬 리랭커를 추가하면 후보 문장을 다시 정렬합니다. 리랭커가 없을 때는 결합 순위를 사용합니다. [LLM 연결](docs/LLM.md) · [검색 설정](docs/B_PIPELINE.md)
3. 아래 명령으로 준비 상태를 확인합니다. 이력 색인이 없으면 스크립트가 출력하는 `register-history` 명령으로 시연 이력을 등록한 뒤 API를 시작합니다.

```bash
scripts/dev_local.sh --check
scripts/dev_local.sh
```

별도 터미널에서 Node.js 22.12 이상으로 웹을 실행합니다.

```bash
cd apps/web
npm ci
npm run dev
```

[검토 화면](http://localhost:5173)에서 주관 담당자로 로그인한 뒤 **새 RFQ 접수**로 시작합니다. 시연에는 [D01 고객 요청서](datasets/automotive-rfq/rfqs/D01/rfq.md)를 사용할 수 있습니다. API 명세는 백엔드의 [Swagger UI](http://127.0.0.1:8000/docs)에서 확인할 수 있습니다.

## 개발 문서

- [개발 RFQ 8건으로 테스트하기](docs/DEV8.md) · [실험 재현 안내](experiments/README.md)
- [웹 화면과 역할별 기능](apps/web/README.md) · [고정 패킷 실행기와 DB 워커](docs/BACKEND.md)
- [AWS 배포](deploy/aws/README.md) · [서버 작업 공간](docs/SERVER_WORKSPACE.md) · [자료 관리 기준](docs/DATA_POLICY.md)
