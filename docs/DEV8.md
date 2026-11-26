# 개발 RFQ 8건으로 테스트하기

서버에서 팀 공용 키트는 `~/team-workspaces/dev8-lab`에 있습니다. `cases/D01`부터 `cases/D08`까지 각 폴더에 접수 시점 자료가 준비되어 있습니다.

- `inbox/`에 A2가 읽는 고객 메일과 첨부가 실제 파일로 들어 있습니다. 도면의 SVG와 다른 폴더에 있던 첨부도 포함합니다.
- `README.md`는 메일·첨부와 해당 사례의 업무 문서 목록입니다. `documents/`에는 그 시점에 허용된 회사 자료와 과거 이력까지 원래 상대 경로로 보관합니다.
- `manifest.json`에 판단 시점, 허용 문서, 메일·첨부 순서, 원본 경로와 SHA-256이 있습니다. `baseline/`에는 서버 비교 실행의 사례별 결과가 있습니다.

## 서버에서 시작

`ubuntu`로 SSH 로그인 후 아래 명령을 실행하세요. 서버 접속 방법과 개인 작업 환경은 [서버 사용안내](SERVER_WORKSPACE.md)를 따릅니다. 매번 새 작업 폴더를 만들어 동료의 입력과 기존 결과를 보존합니다.

```bash
lab="$HOME/team-workspaces/dev8-lab"
work=$(mktemp -d "$HOME/dev8-work.XXXXXX")
"$lab/dev8" prepare --case D01 --output "$work/cases"
"$lab/dev8" intake "$work/cases/D01" --output "$work/intake"
```

`intake`는 모델 키 없이 접수·원문 추출을 실행합니다. 생성된 `sources.json`에서 도면 표시와 줄·표 위치를 확인할 수 있습니다. 개인 실험은 `$work/cases/D01/inbox/`의 파일을 수정해 실행합니다. `result.json`에는 실제 사용한 파일 해시와 원본 대비 변경 여부가 남습니다.

모델을 사용하는 A2는 **새 `ubuntu` SSH 접속에서 자동 로드된 DeepSeek 설정**을 사용합니다. 현재 기본 모델은 `deepseek-flash`이며 키를 별도로 복사하거나 `source`할 필요가 없습니다. 준비한 개인 입력으로 다음 명령을 실행합니다.

```bash
"$lab/dev8" a2 "$work/cases/D01" --output "$work/a2"
```

키 설정·교체 전에 열어 둔 터미널은 재접속합니다. `integration/activate.sh`를 실행한 셸은 키를 해제한 상태이므로 본인 `~/team-workspaces/<본인 폴더>/activate.sh`를 실행한 뒤 진행합니다. 키 값을 출력하지 않는 확인 방법과 키 교체 절차는 [서버 사용안내](SERVER_WORKSPACE.md)의 DeepSeek 절에 있습니다. A2는 실제 모델 API를 호출하며, 키가 로드됐다는 사실만으로 생성 성공이나 결과 품질이 검증된 것은 아닙니다.

공유 원본으로 바로 확인하려면 입력 폴더를 `"$lab/cases/D01"`로 바꿉니다. 다른 결과 경로로 반복 실행할 수 있습니다. `requirements`는 검증 및 병합을 마친 요구, `pending_review`는 검토할 후보입니다. 대기 후보는 이유·제안 문장·인용·확인 가능한 출처 위치를 포함합니다. 모델 호출 실패는 실행 오류로 보고됩니다.

## 자료 구성과 시점

`prepare`에서 `--case`를 생략하면 D01~D08 전체를 만듭니다. 기본 시점은 `intake`입니다. 후속 단계 실험에서는 앞 단계 판단을 저장한 뒤 같은 사례의 허용 자료를 별도 출력 경로로 준비하세요.

```bash
"$lab/dev8" prepare --case D01 --stage collection --output "$work/collection"
"$lab/dev8" prepare --case D01 --stage pre_submission --output "$work/pre-submission"
```

A2는 접수 시점의 `inbox/`만 사용합니다. 후속 시점의 문서·정답·다른 신규 RFQ를 모델 입력에 합치지 않습니다. `configs/dev8-intakes.json`은 검증된 개발 8건의 접수 순서입니다. 파일을 꺼낼 때 단계별 패킷·허용목록·개별 해시를 기존 데이터 로더로 대조합니다.

## 로컬 체크아웃

프로젝트의 Python 3.11 이상 환경에서 `python -m pip install -e '.[backend]'`를 실행합니다. 저장소 루트에서 위 명령의 `"$lab/dev8"` 부분을 `PYTHONPATH=src python scripts/dev8.py`로 바꿉니다. 서버의 키 자동 로딩은 내 PC 환경까지 적용되지 않으므로, 내 PC에서 A2를 실행하려면 해당 실행 환경의 모델 인증을 별도로 준비해야 합니다. 키는 Git에 추가하지 않습니다. 별도 공유 데이터를 사용할 때는 `prepare --dataset-root /경로`로 데이터셋의 저장소 루트 또는 그 아래 `datasets/automotive-rfq` 디렉터리를 지정합니다.

