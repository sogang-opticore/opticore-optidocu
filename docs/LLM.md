# LLM 공급자 — 자가 모델과 외부 API

A 파이프라인(A2 요구 추출 · A3 배정 · A4 부서 초안 · A5 취합)과 B 파이프라인(질의응답 — 검색어 해석 · 답)은 같은
호출부 `optidocu.llm.ModelClient` 로 모델을 부른다. 어느 모델로 갈지는 환경 변수로만 정한다. 키가 없으면 서버에서 도는
자가 모델로 끝까지 동작한다.

## 갈래

| `OPTIDOCU_LLM_PROVIDER` | 통신 | 기본 주소 | 키 | 출력 고정 |
|---|---|---|---|---|
| 비움 · `local` | OpenAI 호환 `/chat/completions` | compose 안 `http://llm:11434/v1`, 그 밖 `http://127.0.0.1:11434/v1` | 없음 | JSON Schema |
| `openai` | OpenAI 호환(OpenAI · vLLM · OpenRouter · 사내 게이트웨이 등) | `https://api.openai.com/v1` | `OPTIDOCU_LLM_API_KEY` | JSON Schema |
| `anthropic` | Messages API | `https://api.anthropic.com` | `OPTIDOCU_LLM_API_KEY` | 도구 호출(`respond`) |
| `deepseek` | OpenAI 호환 | `https://api.deepseek.com` | `DEEPSEEK_API_KEY` | `json_object` |

- 공급자를 비워 두고 `DEEPSEEK_API_KEY` 만 있으면 예전처럼 DeepSeek 로 간다(기존 서버 설정 그대로).
- `OPTIDOCU_LLM_MODEL` 로 모델 이름, `OPTIDOCU_LLM_BASE_URL` 로 주소를 바꾼다. 자가 모델은
  `OPTIDOCU_LOCAL_MODEL`(compose 가 받아 둘 모델) · `OPTIDOCU_LOCAL_LLM_URL` 을 따로 받는다 — 외부 설정과 섞이지 않게.
- 그 밖: `OPTIDOCU_LLM_TIMEOUT`(초, 자가 모델 기본 900 · 외부 120), `OPTIDOCU_LLM_MAX_TOKENS`, `OPTIDOCU_LLM_JSON_MODE`
  (`schema` · `object` — 자가 모델 서버가 JSON Schema 를 못 받으면 `object`).
- 추론 모델(OpenAI gpt-5 · gpt-6 계열 등)은 `max_tokens` 와 `temperature` 0 을 거절한다(HTTP 400): `OPTIDOCU_LLM_TOKEN_FIELD=max_completion_tokens`, `OPTIDOCU_LLM_TEMPERATURE=default`(보내지 않음). 추론에도 토큰을 쓰므로 `OPTIDOCU_LLM_MAX_TOKENS` 를 넉넉히 둔다. 온도를 0 으로 못 두면 같은 입력에도 답이 조금씩 달라진다.
- 결과는 언제나 단계별 Pydantic 스키마로 검증하고, 어긋나면 한 번 더 부른 뒤 `model_error`(502)로 멈춘다.
- 호출 기록(`trace`)에는 단계 · 공급자 · 모델 · 시간 · 토큰 수 · 프롬프트 해시만 남는다. 키는 오류 · 기록 어디에도 없다.

## 외부 API 키 넣는 법

키는 저장소에 넣지 않는다. `.env`(Git 제외)에 적고 compose 가 컨테이너에 넘긴다.

```bash
# .env
OPTIDOCU_LLM_PROVIDER=openai          # 또는 anthropic
OPTIDOCU_LLM_MODEL=<모델 이름>
OPTIDOCU_LLM_API_KEY=<키>
# OPTIDOCU_LLM_BASE_URL=https://<OpenAI 호환 주소>/v1   # OpenAI 가 아닌 호환 서비스일 때
docker compose up -d                   # 자가 모델 프로필 없이
```

외부 API 로 보내는 것은 프롬프트에 담긴 RFQ · 사내 문서 조각이다. 실제 기업 자료는 기업과 합의한 범위만
보낸다([자료 관리](DATA_POLICY.md)). 그런 자료에는 자가 모델 갈래를 쓴다.

## 자가 모델

```bash
docker compose --profile local-llm up -d      # db · api · worker · llm(Ollama) · llm-pull(모델 받기)
```

- 서버: Ollama `0.12.6`(OpenAI 호환 · JSON Schema 고정 출력 · CPU). 호스트로 포트를 열지 않는다.
- 기본 모델 `qwen2.5:3b`(Qwen2.5-3B-Instruct · Q4_K_M · 약 1.9 GB). `OPTIDOCU_LOCAL_MODEL` 로 바꾼다.

고른 근거 — ARM 4코어 · 24 GB · GPU 없음 서버에서 같은 입력(프롬프트 약 840토큰)으로 잰 값(2026-11-25):

| 모델 | 프롬프트 처리 | 생성 | 근거 인용 시험(시행일이 지난 기준 거르기 · 영어 질문) | 사용 조건 |
|---|---|---|---|---|
| **qwen2.5:3b** | 25.4 tok/s | 7.0 tok/s | 유효한 개정만 인용 · 영어 질문도 같은 근거 | Qwen Research License(비상업) |
| exaone3.5:2.4b | 43.3 tok/s | 8.9 tok/s | 만료된 개정까지 함께 인용 | EXAONE 라이선스(비상업) |
| qwen2.5:1.5b | 44.6 tok/s | 12.1 tok/s | 답이 있는 질문에도 근거 부족 | Apache-2.0 |
| qwen3:4b-instruct-2507 | 6.6 tok/s | 3.9 tok/s | (너무 느려 제외) | Apache-2.0 |

- 연구 · 시연 범위라 비상업 라이선스 모델을 기본으로 둔다. 상업 배포에서는 Apache-2.0 모델(qwen2.5:1.5b · Qwen3 계열)
  이나 기업이 정한 모델로 `OPTIDOCU_LOCAL_MODEL` 을 바꾼다.
- CPU 라 호출 하나에 수십 초가 걸린다(A2 처럼 원문이 길면 몇 분). A3 질문 묶음(고객 요구 12개를 한 번에)은 이 서버에서 40분을
  넘겼다 — A 파이프라인 전체를 실제로 돌릴 때는 외부 API 키나 GPU 서버를 권하고, 자가 모델이면 `OPTIDOCU_LLM_TIMEOUT` 을 크게 둔다.
  질의응답의 상한은 따로 `OPTIDOCU_QA_TIMEOUT` — 넘으면 질의응답은 찾은 근거만 보인다.
- 서버의 다른 작업과 CPU 를 나눠 쓰면 Ollama(llama.cpp)가 코어 수만큼 띄운 스레드가 서로 기다려 크게 느려진다
  (2026-11-25 실측: 호출 하나 5 ~ 9분 → 스레드 3 으로 1분 45초 ~ 3분). 그럴 때는 같은 모델에 스레드 수만 얹어
  다시 만든다 — 가중치 · 이름은 그대로다.
  `docker compose exec llm sh -c 'ollama show qwen2.5:3b --modelfile > /tmp/mf && echo "PARAMETER num_thread 3" >> /tmp/mf && ollama create qwen2.5:3b -f /tmp/mf'`
- 작은 모델은 영어 질문을 다른 언어(예: 중국어)로 옮기기도 한다 — 질의응답은 번역이 문서 언어인지 보고, 아니면 낱말 대조
  꼴로 한 번 더 부른다(같은 꼴로 다시 부르면 같은 중국어가 나왔다)([B 파이프라인](B_PIPELINE.md)).
- 작은 모델의 약점(긴 지시 · 전제 판단)은 모델 밖에서 막는다 — 근거 선택 · 효력 기간 · 인용 대조 · 근거 부족 판정은
  프로그램이 한다([B 파이프라인](B_PIPELINE.md)).

## 시험

- `tests/unit/test_a_model_provider.py`: 가짜 서버로 자가 모델(키 없음) · OpenAI 호환(키 머리 · 재시도 · 401) ·
  Anthropic(도구 호출 · 토큰 수) 배선, 설정 선택 규칙, 키가 기록 · 오류에 없는지.
- `tests/integration/test_a_pipeline_end_to_end.py`: 가짜 OpenAI 호환 서버로 A1 → A5 → 승인 → 내보내기.
- 외부 갈래는 실제 외부 키로 시험하지 않았다(배선만 — 가짜 서버와, 자가 모델 서버를 「외부 OpenAI 호환」으로 겨눈 실행).
