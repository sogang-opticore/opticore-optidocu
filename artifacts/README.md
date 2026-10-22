# 생성 산출물

로컬 가공 데이터의 임시 초안·색인·평가 결과를 둡니다. README 외에는 Git에서 제외합니다. 기업 자료에서 만든 결과는 승인된 기업 환경에서 관리합니다.

발표자료 관련 로컬 파일은 `presentation-work/`에 모아 둡니다.

- `presentation-work/output/presentations/`: 완성된 발표자료(PPTX)
- `presentation-work/.tmp/`: 발표자료 제작용 보조 스크립트, 중간 파일, 미리보기 이미지와 검증 결과

기존 루트의 `output/`과 `.tmp/`를 위 경로로 이동했습니다. 발표자료 제작용 스크립트의 상대 경로를 유지하기 위해, 재사용 시 작업 디렉터리를 `artifacts/presentation-work/`로 지정합니다. 외부 원본 파일과 도구 경로는 실행 환경에 맞게 확인해야 합니다.

프로젝트 소스 코드는 `src/`, `apps/`, `scripts/` 등에, 설명용 Markdown은 `docs/` 등에 보관합니다.
