#!/usr/bin/env bash
# 로컬 시연을 한 줄로 띄운다 — Docker(Compose v2)와 curl 만 있으면 된다. 파이썬 · Node 를 따로 깔지 않는다.
#
#   scripts/demo_up.sh           준비(처음 한 번) → 빌드 → 실행. 끝나면 http://127.0.0.1:8000 (화면 + API)
#   scripts/demo_up.sh down      내리기(DB · 문서 · 이력 색인 볼륨은 남는다. 지우려면: scripts/demo_up.sh down -v)
#   scripts/demo_up.sh logs -f   그 밖의 인자는 docker compose 에 그대로 넘긴다
#
# 준비 단계는 이미 있는 것을 건드리지 않는다.
#   ① .env — 없으면 .env.example 에서 만든다. DB 비밀번호가 비어 있으면 무작위 값으로 채운다(값은 출력하지 않는다).
#   ② 조직 설정 artifacts/config/directory.json — 없으면 시연용(회사 A · 사업부 금속부품 · 담당자 키 다섯)을 만든다.
#   ③ 검색 모델 artifacts/models/multilingual-e5-small — 없으면 Hugging Face 에서 두 파일(약 120MB)을 받는다.
#   ④ 이미지 빌드(백엔드 + 화면)  ⑤ 과거 이력 등록(색인이 없을 때 한 번 · 몇 분)  ⑥ 실행.
# LLM: .env 에 공급자 · 키(또는 OpenAI 호환 주소 OPTIDOCU_LLM_BASE_URL)가 있으면 그것을 쓰고,
#      없으면 자가 모델을 함께 띄운다(--profile local-llm · 첫 실행에 모델을 받는다 · docs/LLM.md).
# 다른 Compose 조합을 쓰려면 COMPOSE_FILE 을 준다(주지 않으면 compose.yaml + compose.demo.yaml).
set -euo pipefail
cd "$(dirname "$0")/.."

command -v docker > /dev/null || { echo "Docker 가 필요합니다: https://docs.docker.com/get-docker/" >&2; exit 1; }
docker compose version > /dev/null 2>&1 || { echo "Docker Compose v2 가 필요합니다(docker compose)." >&2; exit 1; }

compose=(docker compose)
[ -n "${COMPOSE_FILE:-}" ] || compose+=(-f compose.yaml -f compose.demo.yaml)

setting() {      # setting <이름> — 환경 변수가 먼저, 없으면 .env 의 마지막 값(따옴표는 벗긴다). 값은 출력용이 아니다.
  local name=$1 value="${!1:-}"
  if [ -z "$value" ] && [ -f .env ]; then
    value=$(sed -n "s/^[[:space:]]*$name=//p" .env | tail -n 1 | sed -e 's/[[:space:]]*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/")
  fi
  printf %s "$value"
}

profile=()       # 자가 모델을 함께 띄울지(빈 배열 펼침은 bash 3.2 에서도 안전한 꼴로 쓴다)
if [ -z "$(setting OPTIDOCU_LLM_API_KEY)$(setting DEEPSEEK_API_KEY)$(setting OPTIDOCU_LLM_BASE_URL)" ]; then
  case "$(setting OPTIDOCU_LLM_PROVIDER)" in "" | local) profile=(--profile local-llm) ;; esac
fi

if [ $# -gt 0 ]; then
  [ -f .env ] || { echo ".env 가 없습니다 — 먼저 scripts/demo_up.sh 로 한 번 띄우세요." >&2; exit 1; }
  exec "${compose[@]}" --profile local-llm "$@"
fi

echo "① 설정 파일"
if [ ! -f .env ]; then
  cp .env.example .env
  echo "   .env 를 .env.example 에서 만들었습니다."
fi
if [ -z "$(setting OPTIDOCU_POSTGRES_PASSWORD)" ]; then
  secret=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
  if grep -q '^OPTIDOCU_POSTGRES_PASSWORD=' .env; then
    sed -i.bak "s/^OPTIDOCU_POSTGRES_PASSWORD=.*/OPTIDOCU_POSTGRES_PASSWORD=$secret/" .env && rm -f .env.bak
  else
    printf '\nOPTIDOCU_POSTGRES_PASSWORD=%s\n' "$secret" >> .env
  fi
  echo "   DB 비밀번호를 무작위 값으로 .env 에 채웠습니다(값은 출력하지 않습니다)."
fi

echo "② 조직 설정"
config=artifacts/config/directory.json
if [ ! -f "$config" ]; then
  digest() {
    if command -v sha256sum > /dev/null; then printf %s "$1" | sha256sum | cut -d' ' -f1; else printf %s "$1" | shasum -a 256 | cut -d' ' -f1; fi
  }
  mkdir -p artifacts/config
  cat > "$config" <<JSON
{
  "scopes": [
    {
      "company": "A",
      "division": "금속부품",
      "owner": "sales-01",
      "departments": {"A-ENG": ["eng-01"], "A-QA": ["qa-01"], "A-BUY": ["buy-01"], "A-PLAN": ["plan-01"]}
    }
  ],
  "actor_tokens": {
    "$(digest sales-demo)": "sales-01",
    "$(digest eng-demo)": "eng-01",
    "$(digest qa-demo)": "qa-01",
    "$(digest buy-demo)": "buy-01",
    "$(digest plan-demo)": "plan-01"
  }
}
JSON
  echo "   시연용 조직 설정을 만들었습니다: $config"
else
  echo "   있는 것을 씁니다: $config"
fi

echo "③ 검색 모델(E5)"
model=artifacts/models/multilingual-e5-small
source=https://huggingface.co/Xenova/multilingual-e5-small/resolve/main
mkdir -p "$model"
fetch() {        # fetch <받을 이름> <주소 꼬리>
  [ -s "$model/$1" ] && return 0
  command -v curl > /dev/null || { echo "curl 이 필요합니다(또는 $model/$1 을 직접 두세요)." >&2; exit 1; }
  echo "   받는 중: $1"
  curl -fL --retry 3 --progress-bar -o "$model/$1.part" "$source/$2"
  mv "$model/$1.part" "$model/$1"
}
fetch model_quantized.onnx onnx/model_quantized.onnx
fetch tokenizer.json tokenizer.json

echo "④ 이미지 빌드(처음에는 몇 분 걸립니다)"
"${compose[@]}" ${profile[@]+"${profile[@]}"} build

echo "⑤ 과거 이력 색인"
if "${compose[@]}" run --rm --no-deps -T api test -s /var/lib/optidocu/a-history.sqlite3; then
  echo "   있는 것을 씁니다."
else
  echo "   시연 데이터셋(회사 A · 금속부품)의 과거 사례 · 사내 문서를 등록합니다."
  "${compose[@]}" run --rm --no-deps -T api python -m optidocu.a_pipeline register-history \
    --company A --division 금속부품 --dataset-root datasets/automotive-rfq
fi

echo "⑥ 실행"
if [ ${#profile[@]} -gt 0 ]; then
  echo "   LLM 키가 없어 자가 모델을 함께 띄웁니다(첫 실행에 모델을 받습니다)."
fi
"${compose[@]}" ${profile[@]+"${profile[@]}"} up -d
port=$(setting OPTIDOCU_API_PORT)
url="http://127.0.0.1:${port:-8000}"
for _ in $(seq 1 60); do
  if curl -fsS -m 2 "$url/health" > /dev/null 2>&1; then
    cat <<DONE

OptiDocu 가 떴습니다: $url
  로그인 — API 토큰: $([ -n "$(setting OPTIDOCU_API_TOKEN)" ] && echo ".env 의 OPTIDOCU_API_TOKEN" || echo "web")
           담당자 키: sales-demo(주관 담당) · eng-demo · qa-demo · buy-demo · plan-demo(부서 담당)
           ※ 조직 설정을 직접 만든 경우에는 그 파일의 키를 씁니다.
  시연 RFQ: datasets/automotive-rfq/rfqs/D01 (rfq.md 가 본문, 나머지가 첨부)
  API 명세: $url/docs      내리기: scripts/demo_up.sh down
DONE
    exit 0
  fi
  sleep 2
done
echo "API 가 아직 응답하지 않습니다. 로그를 확인하세요: scripts/demo_up.sh logs api" >&2
exit 1
