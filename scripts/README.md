# 실행 보조 명령

`demo_backend.py`는 개발 사례 D01의 접수 → 회신 취합 → 제출 전을 로컬 SQLite와 고정 응답 실행기로 처리합니다. 실제 LLM 호출이나 AWS 계정 없이 업로드·DB 작업·단계 산출물·사람 수정본의 연결을 확인합니다.

저장소 루트에서 실행합니다.

```bash
python -m pip install -e '.[backend,test]'
python scripts/demo_backend.py
```

실행마다 `artifacts/backend-demo/run-*/`에 DB·원문 사본·단계 산출물·`demo-report.json`을 새로 저장합니다. 고정 응답 성공은 요구 추출·검색·생성 모델의 성능평가 결과가 아닙니다. API·별도 워커의 실행과 설정은 [백엔드 안내](../docs/BACKEND.md), 개발 서버 배포 명령은 [AWS 안내](../deploy/aws/README.md)를 따릅니다.

`dev_local.sh`는 화면 시연용 A 파이프라인 백엔드를 실제 모델(DeepSeek)로 띄웁니다. 저장소 루트의 `.env`를 명시적으로 읽고(백엔드는 스스로 읽지 않음), 비어 있는 설정은 `artifacts/demo` · `artifacts/models` 아래 로컬 기본값으로 채운 뒤 키 · 조직 설정 · E5 모델 · 이력 색인을 검사합니다. 값은 출력하지 않습니다. 사용법은 [화면 안내](../apps/web/README.md)에 있습니다.

```bash
scripts/dev_local.sh --check   # 검사만
scripts/dev_local.sh           # 검사 후 http://127.0.0.1:8000 에서 실행
```

| 용도 | 향후 명령에서 확인할 것 |
| --- | --- |
| 데이터 준비 보조 | 문서·링크·개정·단위·시점 검사, 원본/변환본 연결, 허용 입력 목록과 정답 분리 |
| 형식 변환 | 작성 원본의 버전·식별값과 출력의 페이지·시트/셀 근거 대응 |
| 실제 AI 실행·평가 | 명시적인 허용 목록으로 색인·생성·평가하고 실행 ID·설정·결과를 연결. 현재 모델 평가 명령은 미구현 |

경로는 설정으로 받고 기업 원문·비밀값을 명령이나 로그에 고정하지 않습니다. 데이터 준비 명령과 제품 실행 명령의 용도를 명시하며, 파일 생성 성공만으로 내용 검수 완료를 표시하지 않습니다. 원시 결과·색인·변환본은 정해진 로컬 경로에 둡니다.

[데이터 제작 안내](../datasets/README.md) · [설정 안내](../configs/README.md) · [자료 관리](../docs/DATA_POLICY.md)

개발 RFQ 8건의 입력 준비와 A1·A2 실행은 [팀 개발 환경 안내](../docs/DEV8.md)를 따릅니다.
