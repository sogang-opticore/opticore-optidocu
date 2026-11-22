# OptiDocu 검토 화면 (`apps/web`)

React + Vite + TypeScript. 백엔드 A 파이프라인 API([docs/A_PIPELINE.md](../../docs/A_PIPELINE.md))를 쓰는 RFQ 검토 화면입니다.

## 실행

Node 20 이상이 필요합니다(개발은 Node 26에서 확인).

```bash
# 1) 백엔드 (저장소 루트)
export OPTIDOCU_A_DIRECTORY=/path/to/directory.json   # 회사·사업부·부서·담당자 키 해시
export OPTIDOCU_API_TOKEN=web                         # 선택
python -m optidocu.backend serve                      # http://127.0.0.1:8000

# 2) 화면 (apps/web)
npm install
npm run dev                                           # http://localhost:5173
```

개발 서버는 `/api`, `/health` 요청을 백엔드로 넘깁니다(Vite 프록시). 그래서 개발 중에는 CORS 설정이 필요 없습니다.

- 다른 백엔드를 쓰려면 `OPTIDOCU_API=http://127.0.0.1:18200 npm run dev`처럼 주소를 지정합니다. 예를 들어 팀 서버에 SSH 터널을 연 경우입니다.
- 빌드한 화면을 API와 다른 주소에서 띄우는 경우에는 두 가지를 설정합니다.
  - 빌드할 때 `VITE_API_BASE=https://api.example`
  - 백엔드에 `OPTIDOCU_CORS_ORIGINS`

로그인 화면에는 다음 두 값을 넣습니다.
- **API 토큰:** 서버의 `OPTIDOCU_API_TOKEN`. 서버에 설정하지 않았으면 비워 둡니다.
- **담당자 키:** 조직 설정의 `actor_tokens`에 해시로 등록한 개인 키

두 값은 브라우저 탭의 sessionStorage에만 두며 탭을 닫으면 지워집니다. 시연용 방식입니다. 공용 API 토큰을 정식으로 어떻게 다룰지는 아직 팀에서 정하지 않았습니다.

## 명령

| 명령 | 내용 |
|---|---|
| `npm run dev` | 개발 서버 |
| `npm run build` | 타입 검사 + 배포용 빌드(`dist/`) |
| `npm test` | Vitest 단위 시험 |
| `npm run lint` | oxlint |

## 구조

```
src/
  api/client.ts      인증 헤더 두 개, 오류 봉투 {"error":{code,stage,message}} → ApiError
  api/endpoints.ts   백엔드 호출 함수 (접수·목록·원본 받기·A 파이프라인)
  api/types.ts       응답 타입
  session.tsx        로그인 상태(/api/v1/a-pipeline/me로 키 확인)
  sessionContext.ts  useSession · useMe
  lib/               표시 형식, 업로드 사전 검사, useLoad(읽기 훅)
  components/        Layout, ErrorBox, StageBadge, StageSteps
  pages/             로그인, RFQ 목록, 새 RFQ 접수, RFQ 상세
```

## 지금 되는 화면

| 화면 | 주관 담당 | 부서 담당 |
|---|---|---|
| 로그인 | 키 확인 후 역할·범위 표시 | 같음 |
| RFQ 목록 | 접수된 RFQ 전체와 진행 단계, 남은 회신 수 | 내 부서에 배정된 RFQ만, 내 남은 회신 수 |
| 새 RFQ 접수 | 원문·첨부 업로드(형식·크기 사전 검사), 고객·요청번호·접수 시각·메모 | 메뉴 없음 |
| RFQ 상세 | 문서 목록·원본 받기, 검토 진행 단계, **검토 시작**(회사·사업부, 도면 선택) | 문서 목록, 진행 단계 |

## 다음 작업

1. A2 요구표: 원문 인용 위치(`origins`)와 상충(`conflict_ids`) 표시
2. A3 배정 제안·확정 폼: `/me`의 `departments`를 부서 선택지로 사용
3. A4 부서 작업함: 초안 생성, 편집·출처 선택, 제출
4. A5 취합 보고서: 고객 요구별 현황, 재질의, 주관 결정
5. 원문 조각 뷰어(`GET /api/v1/rfqs/{id}/chunks`)
