# 요구사항 추출 — 첫 연결

현재 범위는 `ChunkSet → 요구 추출 → PacketResult.requirements`다. 담당 부서 라우터,
검색, 회신 취합, 초안 생성은 포함하지 않는다. LLM 제공사·모델은 미정이며 실제 API
어댑터는 아직 없다. 모의 응답 테스트 통과를 실제 모델 정확도나 1.1.4 완료로 해석하지 않는다.

## 연결 지점

`extraction.RequirementExtractor`는 기존 실행기의 `(PacketResult, ChunkSet) -> PacketResult`
규격을 따른다. 입력을 수정하지 않고 `result.replace(requirements=...)`를 반환한다.
기존 백엔드는 계속 stub 모드다. HTTP API의 실행 모드·DB 제약은 변경하지 않았다.

```python
from pathlib import Path
from optidocu.pipeline import Stage, execute
from optidocu.requirements.extraction import CompletionRequest, RequirementExtractor

class TeamClient:
    def complete(self, request: CompletionRequest) -> str:
        # 제공사 결정 뒤 구현: system/user/response_schema를 API에 전달하고
        # JSON 문자열을 반환한다. 인증·타임아웃·모델명·사용량 기록은 어댑터에서 관리.
        raise NotImplementedError("LLM 제공사와 모델 선택 필요")

# ingestion에서 얻은 chunks와 저장소 root를 사용한다.
# 입력 문서는 호출자가 ChunkSet.documents에서 검토하여 명시적으로 선택한다.
extract = RequirementExtractor(
    TeamClient(), Path("."),
    document_keys=("SCN-D01/REQ-B-2025-9001-REQ-v1/1.0",),
)
result = execute(chunks, stages=[Stage("extraction", extract)])
```

위 문서 한 개는 인터페이스 예시일 뿐이다. 실제 실행에서는 요청서·메일·요구표 중
어디까지 포함해야 요구가 빠지지 않는지 검토하여 선택해야 한다. 응답양식은 고객 요구와
빈 답변 칸을 구별해야 한다. 코드가 파일명만 보고 자동 선택하거나 과거 문서를 추가하지 않는다.

## 입력·출력 경계

- 선택한 문서는 현재 사례의 `datasets/automotive-rfq/rfqs/<case>/` 아래 Markdown이어야 한다.
- 원문 SHA256, 판단 시점의 열람 가능 여부, 실제 경로를 확인한 뒤 모델 입력을 만든다.
- 원문 줄 번호·표 머리·절 제목·문서 헤더를 함께 제공한다. 검색용 변환 text를 원문 인용으로 쓰지 않는다.
- 프롬프트 ID는 `requirements-extraction`, 버전은 `0.1`이다. 프롬프트는 extraction.py에 있다.
- 모델 출력은 requirements 배열이며 각 항목은 requirement_id, text, chunk_id,
  line_start, line_end와 선택적인 category, missing_info만 받는다.
- source의 문서 ID·경로·해시·literal은 모델이 생성하지 않는다. 지정된 조각과 확인한 원문에서 코드가 조립한다.
- 담당 부서 필드는 기본값(null/빈 목록)이다. 기한·요청행·필수 여부 구조화는 이번 첫 구현에 포함하지 않았다.
- 반환 source의 literal은 원문에 있지만, text의 의미가 원문과 일치하는지까지 보장하지는 않는다.

## 실패와 현재 한계

잘못된 JSON, 알 수 없는 조각, 조각 밖 줄 번호, 중복 ID, 원문에 없는 ID,
담당 부서 등 허용하지 않은 필드, 빈 요구 추출, 기존 결과 덮어쓰기는 실패한다.
실패하면 기존 실행기가 뒤 단계를 멈춘다. 오류를 빈 성공 결과로 숨기지 않는다.
API 재시도나 자동 JSON 복구는 아직 없다.

기본 입력·응답 한도는 각각 60,000자다. 입력 한도에는 system과 user를 포함한다.
이 값은 임시 문자 한도이며 모델의 토큰 한도·응답 스키마 크기를 보장하지 않는다.
한도 초과 시 조용히 잘라내지 않고 실패한다. 실제 모델 결정 후 토큰 계산·분할·재시도 정책을 정해야 한다.

원문 위치는 한 조각 안의 연속 범위다. 여러 문서·조각을 하나의 인용으로 합치지 않는다.
같은 요구 ID가 여러 문서에 나타나면 모델이 하나의 대표 출처를 선택해야 한다.
번호 없는 서로 다른 문서의 같은 줄 번호가 ID 충돌을 만들 수 있으며 현재는 오류로 드러낸다.
이 문제를 임의 ID 변경으로 숨기지 않고 기존 계약과 함께 후속 결정한다.

프롬프트의 자료·지시 분리는 모델의 지시 무시나 의미적 환각을 완전히 방지하는 장치가 아니다.
정확도·누락률·원문 의미 보존은 실제 모델 연결 후 별도로 평가한다.

## 확인 방법

```bash
python -m pytest -q tests/unit/test_requirement_extraction.py tests/unit/test_pipeline_runner.py
```

독립 합성 문서와 모의 클라이언트를 사용한다. 실제 API·비밀키·평가 답안은 사용하지 않는다.
원문과 변환 text 차이, 입력 불변성, 출처·ID 오류, 빈 출력, 미래·과거·내부 문서 배제,
문자 한도, 원문 변경, 제공사 실패 후 다음 단계 중단을 확인한다.

다음 결정은 제공사·모델, 실제 입력 문서 선택 기준, 실행 기록과 비용 한도다.
그 뒤 API 어댑터와 개발 사례 평가를 추가하고, 백엔드 실제 실행 모드 연결은 별도 변경으로 진행한다.
