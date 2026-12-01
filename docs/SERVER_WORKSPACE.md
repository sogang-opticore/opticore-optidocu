# 팀원 서버 워크스페이스 사용안내

**공동 개발 작업은 `ubuntu` 계정의 개인별 저장소에서 합니다. 운영 웹에는 개인 SSH 계정으로 접속합니다.** 기존 서버 접속키와 서버의 개인별 GitHub 키는 유지했습니다. 저장소·Git 작성자·GitHub 인증키·443 포트 설정과 개인 개발 환경은 준비돼 있으므로 `git init`이나 `clone`을 다시 할 필요가 없습니다. **새 SSH 접속에서는 DeepSeek 키가 자동으로 로드됩니다.**

이 문서의 **내 PC**는 본인의 노트북·데스크톱 터미널, **서버**는 SSH 로그인한 뒤의 터미널입니다. 예시 폴더는 `jiwoo`이며 아래 표에서 본인 폴더와 포트를 찾아 바꿉니다. 프로젝트 소개는 [README](../README.md), 협업 규칙은 [CONTRIBUTING](../CONTRIBUTING.md)을 따릅니다.

## 1. 매번 작업을 시작하는 방법

**내 PC**에서 기존 서버 접속키로 로그인합니다.

```bash
ssh ubuntu@43.201.251.51
```

키를 직접 지정해야 한다면 다음 명령을 사용합니다. `~/.ssh/본인_접속키`는 내 PC에 있는 기존 서버 접속용 개인키 경로입니다.

```bash
ssh -i ~/.ssh/본인_접속키 ubuntu@43.201.251.51
```

로그인한 뒤 **서버**에서 본인 작업 환경을 불러옵니다. 아래 명령은 개인 저장소·DB·가상환경을 선택하는 절차입니다. DeepSeek 키만 사용하려면 별도 `source` 명령은 필요하지 않습니다.

```bash
source ~/team-workspaces/jiwoo/activate.sh
pwd
git status --short --branch
```

`activate.sh`는 본인 저장소로 이동하고 개인 DB·모델 환경 변수와 Python 가상환경을 불러옵니다. 이전 셸에 남은 Git 작성자·SSH 환경변수 덮어쓰기도 해제해 해당 저장소의 설정을 사용합니다. `pwd`가 `/home/ubuntu/team-workspaces/jiwoo/optidocu`처럼 본인 경로인지 확인합니다. **새 SSH 연결이나 새 터미널에서 개인 DB·가상환경을 사용하려면 이 명령을 다시 실행합니다.**

단순히 다른 폴더로 `cd`하면 DB·Python 환경은 전환되지 않습니다. 본인 작업을 시작할 때는 `activate.sh`를 사용합니다.

서버 주소는 `43.201.251.51`입니다. EC2를 중지했다 다시 시작하면 주소가 바뀔 수 있으므로 연결되지 않으면 서버 담당자에게 현재 주소를 확인합니다. 처음 접속할 때 표시되는 서버의 ED25519 지문은 다음 값과 대조합니다.

```text
SHA256:CfWJfNsDa1pAskbTfG5CX0Kh0uaBDtoSFxnbVNEvaaA
```

## 2. 본인 폴더와 설정 위치

| 팀원 | 개인 폴더 이름 | 개인 DB | 개인 앱 포트 |
| --- | --- | --- | --- |
| 양현욱 | `hyunuk` | `optidocu_dev_hyunuk` | `18100`~`18109` |
| 박유상 | `yusang` | `optidocu_dev_yusang` | `18200`~`18209` |
| 최지우 | `jiwoo` | `optidocu_dev_jiwoo` | `18300`~`18309` |
| 지상원 | `sangwon` | `optidocu_dev_sangwon` | `18400`~`18409` |
| 박찬영 | `chanyoung` | `optidocu_dev_chanyoung` | `18500`~`18509` |

공동 개발 작업 계정에서 `~`는 `/home/ubuntu`입니다. 위 폴더 이름은 서버 안에서 본인의 작업 공간을 구분하는 이름입니다.

```text
/home/ubuntu/team-workspaces/
  config/model.env              새 ubuntu 접속에서 읽는 공용 모델 설정
  configure-deepseek.py          서버 담당자의 키 교체 도구
  jiwoo/
    activate.sh                 개인 작업 환경 진입
    optidocu/                   개인 Git 저장소
      .git/                     독립 브랜치·staging·Git 설정
      .venv/                    개인 Python 가상환경
      data/                     개인 변환본·색인 등
      artifacts/                개인 실행 결과·로그 등
    config/dev.env              개인 개발용 환경 변수
    config/model.env            개인 모델 설정·DeepSeek 키
    config/pgpass               개인 DB 인증 파일
    ssh/config                  개인 GitHub 키·443 연결 설정
    ssh/id_ed25519_github        기존 GitHub 개인키
    ssh/id_ed25519_github.pub    기존 GitHub 공개키
    ssh/known_hosts             GitHub 호스트 검증 정보
    shared-dataset              고정 공유 데이터로 연결된 바로가기
  github-public-keys/            이름별 공개키 사본과 안내
```

각 저장소는 브랜치·수정 파일·staging·가상환경이 독립적입니다. 같은 `ubuntu` 계정을 쓰므로 파일·키·DB 설정과 기존 sudo 권한에는 함께 접근할 수 있습니다. 본인 폴더에서 작업하고 다른 사람의 설정이나 공용 계정의 전역 Git 설정을 변경하지 않습니다. `config/`와 `ssh/`는 저장소 밖에 두며 API 키·개인키·비밀번호·인증 파일을 Git에 추가하지 않습니다.

### 운영 웹에 개인 SSH 키로 접속하기

내 PC에서 최신 `dev` 저장소 폴더를 열고 본인의 계정명으로 실행합니다. 아래는 지우의 예입니다.

```bash
python3 scripts/team_web.py jiwoo
```

Windows에서는 `py scripts/team_web.py jiwoo`를 사용합니다. 저장소가 없는 PC에서는 [실행 파일](https://github.com/sogang-opticore/opticore-optidocu/blob/dev/scripts/team_web.py)을 한 번 내려받아 해당 폴더에서 `python3 team_web.py jiwoo`를 실행해도 됩니다. Python 3과 OpenSSH 클라이언트가 필요합니다. SSH 키를 직접 지정하는 경우 명령 끝에 `-i ~/.ssh/본인_접속키`를 붙입니다. 첫 접속 때에는 1절의 호스트 지문을 확인합니다.

기본 브라우저에서 본인의 RFQ 화면이 열립니다. 조직은 `회사 A / 금속부품`이며, 웹 오른쪽 위에 본인의 담당자 ID가 표시됩니다. 이 터미널을 열어 둔 채 사용하고 끝나면 `Ctrl+C`를 누릅니다. 세션은 최대 4시간이며 같은 명령으로 다시 접속할 수 있습니다. SSH에는 위 표의 영어 이름을 사용합니다. 운영 웹 접속은 개인 계정에 등록된 기존 서버 접속키로 인증합니다.

### 수동 로그인용 담당자 키 받기

`회사 A / 금속부품`에 발급된 담당자 키는 위 표의 **개인 Linux 계정**에 암호화해 둡니다. 각자 PC에서 자신의 서버 접속용 SSH 키로 암호문을 받고 `age`로 엽니다. 아래 예에서 계정과 SSH 키 경로를 본인 것으로 바꾸세요.

```bash
scp -i ~/.ssh/id_ed25519 jiwoo@43.201.251.51:.config/optidocu/actor-key.age ./actor-key.age
age -d -i ~/.ssh/id_ed25519 ./actor-key.age | pbcopy
```

두 번째 명령은 macOS에서 복호화한 값을 클립보드에 넣습니다. Linux에서 Wayland를 사용하면 `pbcopy`를 `wl-copy`로 바꾸세요. 웹 로그인 화면의 **담당자 키**에 붙여넣고 **API 토큰**에는 기존 팀 운영 API 토큰을 입력합니다. 키 교체 또는 분실 처리는 해당 개인 ID를 기준으로 요청합니다.

## 3. Git 작성자와 코드 작업

각 저장소에는 본인의 Git 작성자 이름·이메일과 GitHub 인증키가 이미 설정돼 있습니다. Git 명령은 저장소별 `core.sshCommand`를 통해 본인의 `ssh/config`를 읽고 `ssh.github.com:443`에 연결합니다. 서버 로그인은 공용 계정으로 하지만, GitHub 인증은 개인 계정으로 하며 코드를 주고받는 대상은 [팀 저장소](https://github.com/sogang-opticore/opticore-optidocu)입니다.

**서버의 본인 저장소**에서 설정을 확인할 수 있습니다.

```bash
git config --local --get user.name
git config --local --get user.email
git config --local --get core.sshCommand
```

작성자 이름·이메일은 본인 값이어야 하며 SSH 명령은 `/home/ubuntu/team-workspaces/jiwoo/ssh/config`처럼 본인 폴더를 가리켜야 합니다. 값이 다르면 서버 담당자에게 확인합니다. 공용 계정의 `git config --global`로 작성자를 바꾸지 않습니다.

### 코드 갱신과 작업 브랜치

2026-11-19 공용 작업 공간을 만들 때 기존 개인 저장소의 `dev/d7a6059`를 그대로 복사했습니다. 이후의 GitHub 커밋이 서버의 개인 저장소에 자동 반영되지는 않습니다. 아래 명령은 **미커밋 작업이 없는 상태에서 `dev` 코드를 갱신할 때** 사용합니다.

```bash
git status --short --branch
git fetch origin
git switch dev
git pull --ff-only origin dev
```

기존 기능 작업을 이어간다면 해당 기능 브랜치에서 작업합니다. 미커밋 작업이 있거나 `--ff-only`가 실패하면 작업을 보존하고 원인을 확인합니다. 강제 초기화나 파일 삭제로 해결하지 않습니다.

새 기능의 기준 브랜치와 PR 대상은 [CONTRIBUTING](../CONTRIBUTING.md) 또는 작업별로 지정된 지시를 따릅니다. 현재 공식 규칙은 최신 `main`에서 `feature/<topic>`·`fix/<topic>`을 만들고 PR을 제출하는 것입니다. 서버가 `dev`에서 출발한 사실만으로 이 규칙이 바뀌지는 않습니다. 다음은 공식 규칙에 따른 새 작업 예시입니다.

```bash
git fetch origin
git switch main
git pull --ff-only origin main
git switch -c feature/jiwoo-retrieval
```

작업 브랜치에서 변경한 범위에 맞는 검증을 실행한 뒤 제출합니다. 아래 파일 경로와 커밋 설명은 실제 작업 내용으로 바꿉니다.

```bash
git status
git diff
git add docs/SERVER_WORKSPACE.md
git diff --cached
git commit -m "docs: clarify server workspace guide"
git push -u origin HEAD
```

추가할 파일을 명시하고 staged diff에 비밀값·개인 실행 결과가 섞이지 않았는지 확인합니다. **내 PC의 브라우저**에서 PR을 열어 변경 내용·검증 방법·남은 문제를 적습니다. 기본 대상은 `main`이며 팀원 1명 이상 승인 후 병합합니다. `main`에 직접 push하지 않습니다.

## 4. Python·DB와 앱 화면 확인

`activate.sh` 실행 후 **서버**에서 현재 환경을 확인합니다.

```bash
python -c 'import sys; print(sys.executable)'
psql -c 'SELECT current_user, current_database();'
```

Python 경로는 본인 저장소의 `.venv/bin/python`, DB 결과는 본인에 맞는 `dev_jiwoo`·`optidocu_dev_jiwoo`여야 합니다. PostgreSQL 접속 주소는 서버 내부 `127.0.0.1:5432`이며 인증 파일 경로는 개인 환경 설정에서 지정합니다. 자기 DB에서 개발용 테이블·마이그레이션을 작업하고 비밀번호·`DATABASE_URL`·인증 파일 내용을 공유하지 않습니다.

기존 개인 가상환경의 패키지 버전은 새 작업 공간에도 유지했습니다. 코드를 갱신한 뒤 필요한 의존성이나 실행 명령이 달라졌다면 [백엔드 안내](BACKEND.md)와 해당 모듈의 안내를 따릅니다. 개인 앱은 `127.0.0.1`과 위 표의 본인 포트 범위에서 실행합니다.

예를 들어 `jiwoo`의 앱이 서버의 `18300`번 포트에서 실행 중이라면 **내 PC의 별도 터미널**에서 다음 명령을 실행합니다.

```bash
ssh -N -L 18300:127.0.0.1:18300 ubuntu@43.201.251.51
```

키 경로를 지정해야 하면 `-i ~/.ssh/본인_접속키`를 추가합니다. 접속을 유지한 채 **내 PC의 브라우저**에서 `http://127.0.0.1:18300`을 엽니다. `-L`의 왼쪽은 내 PC 포트, 오른쪽은 서버 앱 포트입니다. 내 PC의 `18300`이 이미 사용 중이면 `-L 19300:127.0.0.1:18300`으로 연결하고 브라우저에서도 `19300`을 사용합니다. 터널이 종료되면 화면 연결도 끝납니다.

## 5. DeepSeek 키와 모델 실행

### 자동 적용과 확인

`ubuntu`의 Bash 시작 설정이 `~/team-workspaces/config/model.env`를 읽습니다. 일반 SSH 명령과 대화형 로그인에서 자동 로딩을 확인했으며, 다섯 명의 개인 `config/model.env`에도 같은 키가 적용돼 있습니다. 모델 설정 파일의 권한은 `0600`입니다. 이 설정은 **서버 환경**에 적용되며 내 PC에서 직접 실행하는 프로그램에는 전달되지 않습니다.

현재 공용 기본값은 공급자 `deepseek`, 모델 `deepseek-flash`, API 주소 `https://api.deepseek.com`, JSON 모드 `object`입니다. 사용 변수는 `DEEPSEEK_API_KEY`, `OPTIDOCU_LLM_PROVIDER`, `OPTIDOCU_LLM_BASE_URL`, `OPTIDOCU_LLM_MODEL`, `OPTIDOCU_LLM_JSON_MODE`이며 이전 코드용 `OPTIDOCU_CHAT_MODEL`도 함께 설정돼 있습니다.

**서버**에서 키 값을 출력하지 않고 현재 셸의 로딩 상태만 확인합니다.

```bash
python3 - <<'PY'
import os
print("key_configured:", bool(os.environ.get("DEEPSEEK_API_KEY")))
print("provider:", os.environ.get("OPTIDOCU_LLM_PROVIDER"))
print("model:", os.environ.get("OPTIDOCU_LLM_MODEL"))
PY
```

정상 기본값은 `key_configured: True`, `provider: deepseek`, `model: deepseek-flash`입니다. 이 명령은 외부 API를 호출하지 않습니다. 키 원문을 확인하려고 환경 전체를 출력하거나 `model.env`를 화면·채팅·커밋에 복사하지 않습니다.

키 설정 전에 열어 둔 터미널은 재접속합니다. 이미 실행 중인 앱·워커는 변경된 셸 환경을 자동으로 받지 않으므로 본인 개발 프로세스를 새 환경에서 다시 시작해야 합니다. Docker·systemd 등 별도 환경으로 실행되는 서비스의 설정은 해당 실행 안내를 따릅니다.

### 실제 모델을 사용하는 작업

개발 RFQ의 A2 실행 방법은 [개발 8건 테스트 안내](DEV8.md)를 따릅니다. 새 SSH 세션에서는 준비된 키를 그대로 사용합니다. 개인 코드 작업은 먼저 본인 `activate.sh`로 DB·가상환경을 선택합니다.

키 설정만으로 개인 저장소의 코드·패키지나 기존 배포가 갱신되지는 않습니다. 2026-11-26 적용 확인 범위는 키 인증·모델 목록 조회(`HTTP 200`)와 다섯 개발 환경의 로딩입니다. 실제 생성 결과와 파이프라인 동작은 실행한 코드·입력에 맞춰 별도로 검증합니다. 외부 모델에 넣을 자료는 [자료 관리 기준](DATA_POLICY.md)을 따릅니다.

공용 `~/team-workspaces/integration`은 키 없이 고정 응답(stub) 검증을 하는 공간입니다. 자동 테스트 실행기는 최소 환경을 사용하고, `integration/activate.sh`도 모델 인증·공급자 설정을 해제합니다. 이 환경에서 `key_configured: False`는 의도된 상태입니다. 개인 개발로 돌아갈 때는 본인 `activate.sh`를 다시 실행합니다.

### 서버 담당자: 키 교체

공용 키를 교체할 때는 **서버 터미널**에서 다음 도구를 실행합니다. 새 키는 화면에 표시되지 않는 입력란에 붙여넣습니다.

```bash
python3 ~/team-workspaces/configure-deepseek.py
```

도구는 새 키 인증과 모델 지원을 확인하고 기존 설정을 서버 내부에 백업한 뒤, 공용 설정과 다섯 개인 설정을 함께 갱신합니다. 개인 환경과 새 로그인 환경을 검사하며 적용·검증 실패 시 변경을 되돌립니다. 완료 후 팀원은 새로 접속하고, 실행 중인 본인 개발 프로세스도 새 환경에서 다시 시작합니다. `model.env` 한 곳만 수동으로 바꾸면 공용·개인 설정이 달라질 수 있으므로 이 도구로 갱신합니다.

## 6. 공유 데이터와 기존 배포

고정 공유 데이터는 `/srv/optidocu/shared/datasets/rfq-history-v1`이며 본인 폴더의 `~/team-workspaces/jiwoo/shared-dataset`으로도 접근할 수 있습니다. 원본 기준 커밋은 `338120e`이고 공유본은 읽기 전용입니다. 개인 실행 결과는 본인 저장소의 `artifacts/`, 변환본·색인 등은 `data/`에 둡니다.

실행할 때는 `$OPTIDOCU_DATASET_ROOT/manifests/stage-input-index.json`에서 사례와 단계를 선택하고 연결된 패킷·runtime allowlist의 해시와 허용 문서를 확인합니다. 폴더 전체·다른 사례·후속 시점 자료를 자동 입력하지 않습니다. [자료 관리](DATA_POLICY.md)와 [데이터 사용안내](../datasets/automotive-rfq/README.md)를 따릅니다.

공유 모델 경로 `/srv/optidocu/shared/models`의 추가·갱신은 서버 담당자와 조율합니다. Docker 이미지는 서버에서 공용으로 관리합니다.

기존 다섯 Linux 계정과 `/home/<개인계정>/workspace/optidocu`는 보존돼 있습니다. 앞으로의 작업은 이 문서의 `ubuntu` 아래 본인 폴더에서 진행합니다. 통합 배포는 `/opt/optidocu/app`에서 기존대로 실행하며 개인 폴더의 코드 변경·GitHub push가 재배포를 뜻하지는 않습니다. 통합 DB·배포 컨테이너·전체 시스템 배포는 배포 담당자가 관리합니다.

## 7. 연결 문제가 있을 때

| 증상 | 확인할 내용 |
| --- | --- |
| 서버 로그인에서 `Permission denied (publickey)` | 접속 계정이 `ubuntu`인지, 내 PC의 기존 서버 접속키 경로가 맞는지 확인하고 필요하면 `-i`를 지정합니다. |
| 서버 호스트 지문이 기존 값과 다름 | 서버 담당자에게 주소·지문을 확인합니다. 확인 전 `known_hosts`를 지우거나 검사를 끄지 않습니다. |
| GitHub 연결 시간 초과·인증 실패 | 본인 `activate.sh`로 진입한 뒤 아래 명령으로 선택된 설정과 실제 인증 계정을 확인합니다. |
| 커밋 작성자·이메일이 다름 | 본인 저장소인지 확인하고 `git config --local --get user.name`·`user.email`을 확인합니다. |
| DB·Python 환경이 다르거나 패키지를 찾지 못함 | 같은 터미널에서 본인 `activate.sh`를 다시 실행하고 Python·DB 결과를 확인합니다. |
| DeepSeek 키가 없다고 나옴 | `ubuntu`로 재접속한 뒤 5절의 키 존재 여부만 확인합니다. 공용 integration에서는 키가 없는 것이 정상이며 개인 개발로 돌아갈 때는 본인 `activate.sh`를 실행합니다. |
| 키가 있는데 모델 인증이 실패함 | 키 존재 여부와 API 인증은 다릅니다. 키 값 없이 오류 코드·사용 모델·실행 경로를 서버 담당자에게 전달합니다. |
| 키 교체 뒤 실행 중인 앱이 이전 설정을 사용함 | 앱을 띄운 환경이 유지된 상태입니다. 본인 개발 프로세스를 새 SSH 환경에서 다시 시작하고 별도 서비스 환경은 해당 실행 안내를 확인합니다. |
| 브라우저 연결 실패 | 서버 앱이 본인 포트에서 실행 중인지, SSH 터널의 오른쪽 포트가 일치하는지 확인합니다. |
| `git pull --ff-only` 실패 | 로컬 변경·브랜치 이력을 확인하고 작업을 보존한 채 조율합니다. |

GitHub 연결 확인은 **서버의 본인 저장소 루트**에서 실행합니다.

```bash
git config --local --get core.sshCommand
ssh -F ../ssh/config -T git@github.com
git ls-remote origin refs/heads/dev
```

직접 SSH를 시험할 때는 `-F ../ssh/config`를 지정해야 본인 키와 443 설정을 사용합니다. 인증에 성공하면 `Hi <본인 GitHub 사용자명>!`이 표시되며 GitHub가 셸을 제공하지 않아 종료 코드는 1입니다. `git ls-remote`가 원격 SHA와 `refs/heads/dev`를 출력하면 저장소 읽기 접근도 확인된 것입니다.

`Permission denied (publickey)`가 나오면 새 키를 만들기 전에 현재 서버가 선택하는 공개키와 본인 GitHub에 등록된 공개키가 같은지 확인합니다. 본인 공개키는 `../ssh/id_ed25519_github.pub` 또는 `~/team-workspaces/github-public-keys/jiwoo.pub`에서 확인할 수 있습니다. 인증은 성공했는데 저장소에 접근하지 못하면 해당 GitHub 계정의 팀 저장소 권한을 확인합니다. 키·비밀번호를 보내지 말고 실행한 명령과 오류 문구를 서버 담당자에게 전달합니다.

추가 참고: [GitHub SSH 443 연결](https://docs.github.com/en/authentication/troubleshooting-ssh/using-ssh-over-the-https-port) · [GitHub SSH 키 설정](https://github.com/settings/keys) · [SSH 연결 테스트](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/testing-your-ssh-connection)

