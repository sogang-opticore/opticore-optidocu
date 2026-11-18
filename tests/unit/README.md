# 모듈 단위 테스트

공통 구조·문서 처리와 백엔드·단계 실행기의 동작을 검증합니다. 저장소 루트에서 설치한 뒤 실행합니다.

```bash
python -m pip install -e '.[backend,test]'
python -m pytest -q tests/unit
```

| 테스트 | 확인 범위 |
| --- | --- |
| `test_contracts_*.py` | 공통 구조 0.2, 요구·근거 참조, 효력·원문 위치 검증, JSON Schema 일치 |
| `test_ingestion_*.py` | 패킷 허용목록·해시, Markdown 머리말·문단·목록·표 행 처리, 실패·진단·재현 결과 |
| `test_backend_inputs.py` | 입력 스냅샷·문서 식별·해시·열람 시각, 평가자료와 경로 탈출 차단 |
| `test_backend_storage.py` | 내용 해시 저장·동시 저장·불변 산출물·경로 검증 |
| `test_backend_db.py` | 마이그레이션·DB 제약·연결 재사용·동시 시작 잠금·PostgreSQL DDL 컴파일 |
| `test_backend_schema.py` | API 성공·오류 응답과 선택적 Bearer 인증의 OpenAPI 표현 |
| `test_pipeline_runner.py` | 단계 주입·순서·계약 대조, 입력 변조와 실패 이후 실행 중단 |

데이터를 사용하는 공통 구조 테스트는 72개 입력 패킷과 개발용 D01–D08의 근거답안을 확인합니다. `rubric_convert.py`는 평가용 E 사례의 답안 변환을 거부하며 제품 실행 경로에는 사용하지 않습니다. PostgreSQL DDL 컴파일은 실제 PostgreSQL 연결·처리 검증과 구분합니다. 실제 요구 추출·검색·생성·업무 점검·평가는 해당 기능 구현 후 검증을 추가합니다.

[공통 구조 안내](../../src/optidocu/contracts/README.md) · [문서 처리 안내](../../src/optidocu/ingestion/README.md) · [백엔드 안내](../../docs/BACKEND.md)
