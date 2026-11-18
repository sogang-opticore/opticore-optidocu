# 통합 테스트

`test_backend_api.py`는 합성 시험 패킷과 SQLite를 사용해 업로드 → 작업 등록 → 별도 워커 → 고정 응답 결과 조회 → 원문 다운로드·사람 수정본 저장을 검증합니다. 저장소 루트에서 실행합니다.

```bash
python -m pip install -e '.[backend,test]'
python -m pytest -q tests/integration
```

FastAPI 테스트 클라이언트와 별도 Python 워커 프로세스로 DB 재접속·세 판단 시점의 순서·동시 워커의 작업 확보·입력 변경·단계 실패·인증·수정 충돌·중단 작업 복구를 확인합니다. 원래 분석 결과와 원문 사본이 수정·재실행으로 덮어써지지 않는지도 검사합니다.

실제 개발 데이터 D01의 세 시점 시연은 `python scripts/demo_backend.py`로 별도 실행합니다. 이 테스트와 시연은 외부 모델을 호출하지 않으며 실제 AI 정확도·웹 화면·Docker/PostgreSQL·TCP 서버 검증을 대신하지 않습니다. 서버의 인증·API·작업 실행 확인 절차는 [AWS 배포 안내](../../deploy/aws/README.md), 기능 범위는 [백엔드 안내](../../docs/BACKEND.md)를 따릅니다.
