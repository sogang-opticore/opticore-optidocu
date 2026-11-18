# 팀원 서버 워크스페이스 사용안내

2026-11-18 기준입니다. 각자 개인 계정에서 담당 파트를 개발하고, 전체 시스템은 별도 배포 공간에서 실행합니다. 프로젝트 소개는 [README](../README.md), 협업 규칙은 [CONTRIBUTING](../CONTRIBUTING.md)을 따릅니다.

이 문서의 **내 PC**는 본인의 노트북·데스크톱 터미널, **서버**는 SSH 로그인한 뒤의 터미널입니다. 예시 계정은 `jiwoo`이며 본인 계정과 포트로 바꿉니다.

## 1. 계정과 작업 위치

| 팀원 | SSH 계정 | 내 PC에서 접속 | 개인 DB | 개인 앱 포트 |
| --- | --- | --- | --- | --- |
| 양현욱 | `hyunuk` | `ssh hyunuk@43.201.251.51` | `optidocu_dev_hyunuk` | `18100`~`18109` |
| 박유상 | `yusang` | `ssh yusang@43.201.251.51` | `optidocu_dev_yusang` | `18200`~`18209` |
| 최지우 | `jiwoo` | `ssh jiwoo@43.201.251.51` | `optidocu_dev_jiwoo` | `18300`~`18309` |
| 지상원 | `sangwon` | `ssh sangwon@43.201.251.51` | `optidocu_dev_sangwon` | `18400`~`18409` |
| 박찬영 | `chanyoung` | `ssh chanyoung@43.201.251.51` | `optidocu_dev_chanyoung` | `18500`~`18509` |

서버 주소는 `43.201.251.51`입니다. EC2를 중지했다 다시 시작하면 주소가 바뀔 수 있으므로 접속이 안 되면 현재 주소를 서버 담당자에게 확인합니다.

로그인한 계정의 `~`는 `/home/<계정>`입니다.

```text
~/workspace/optidocu/        개인 Git 저장소
  .venv/                    개인 Python 가상환경
  data/                     개인 변환본·색인 등
  artifacts/                개인 실행 결과·로그 등
~/.config/optidocu/dev.env   개인 개발용 환경 변수
~/.config/optidocu/pgpass    개인 DB 인증 파일
~/.ssh/id_ed25519_github    서버에서 GitHub에 접속하는 개인 키
~/.ssh/id_ed25519_github.pub GitHub에 등록할 공개키
~/shared-dataset            고정 공유 데이터로 연결된 바로가기
```

## 2. 내 PC에서 SSH 로그인

**내 PC**에서 실행합니다. 처음 접속할 때 표시되는 서버의 ED25519 지문은 다음 값과 대조합니다.

```text
SHA256:CfWJfNsDa1pAskbTfG5CX0Kh0uaBDtoSFxnbVNEvaaA
```

```bash
ssh jiwoo@43.201.251.51
```

접속 키를 직접 지정해야 한다면 다음처럼 실행합니다. `~/.ssh/본인_접속키`는 **내 PC에 있는 서버 로그인용 개인키 경로**로 바꿉니다.

```bash
ssh -i ~/.ssh/본인_접속키 jiwoo@43.201.251.51
```

서버 로그인용 키와 서버 안의 GitHub용 키는 용도가 다릅니다. 로그인 후 **서버**에서 계정과 경로를 확인합니다.

```bash
whoami
cd ~/workspace/optidocu
pwd
git status --short --branch
```

## 3. 최초 한 번: 본인 GitHub 계정 연결

서버의 개인 계정마다 GitHub용 SSH 키가 준비되어 있습니다. **서버**에서 공개키를 출력합니다.

```bash
cat ~/.ssh/id_ed25519_github.pub
```

출력된 `ssh-ed25519`로 시작하는 한 줄을 복사합니다. `.pub`가 없는 개인키 파일은 출력하거나 전달하지 않습니다.

**내 PC의 브라우저**에서 본인 GitHub 계정으로 [SSH keys 설정](https://github.com/settings/keys)을 열고 다음과 같이 등록합니다.

1. **New SSH key**를 선택합니다.
2. Title에 본인의 OptiDocu 서버 키임을 알 수 있는 이름을 입력합니다.
3. Key type은 **Authentication Key**를 선택합니다.
4. Key에 방금 복사한 공개키 한 줄을 넣고 저장합니다.

다시 **서버**에서 확인합니다.

```bash
ssh -T git@github.com
```

처음 연결할 때 GitHub 호스트 지문을 묻는다면 [GitHub 공식 SSH 지문](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints)과 대조합니다. 성공 시 `Hi <본인 GitHub 사용자명>!`과 인증 성공 문구가 표시됩니다. GitHub는 셸 접속을 제공하지 않으므로 이 명령은 **인증 성공 시에도 종료 코드 1**을 반환합니다.

다른 사람의 GitHub 사용자명이 나오면 작업을 멈추고 서버 담당자에게 확인합니다. 저장소 접근에는 본인 GitHub 계정의 팀 저장소 권한도 필요합니다.

## 4. 최초 한 번: Git 작성자 확인

GitHub 인증 계정과 커밋에 표시되는 작성자는 별도로 설정합니다. **서버의 개인 저장소**에서 확인합니다.

```bash
cd ~/workspace/optidocu
git config --show-origin --get user.name
git config --show-origin --get user.email
```

2026-11-18 초기 설정에서 5명 모두 개인 저장소에 작성자 이름·이메일을 설정했습니다. 위 명령으로 본인 값인지 확인하고, 이후 수정이 필요하면 아래 이름·이메일을 **실제 본인 값으로 바꾼 뒤** 실행합니다.

```bash
git config --local user.name "본인 이름"
git config --local user.email "GitHub에서 확인한 본인 이메일"
```

이메일은 GitHub의 **Settings → Emails**에서 확인한 검증된 이메일 또는 본인의 GitHub 제공 `noreply` 주소를 정확히 사용합니다. 관리자에게 설정을 요청해도 됩니다. 이 설정은 현재 저장소에만 적용되며 개인 이메일을 공유 문서에 기록하지 않습니다.

## 5. 새로 로그인할 때마다: 개발 환경 불러오기

**서버**에서 아래 세 줄을 실행합니다. 환경 변수 로드와 가상환경 활성화는 각각 필요하며, 새 SSH 연결·새 터미널에서도 다시 실행합니다.

```bash
cd ~/workspace/optidocu
source ~/.config/optidocu/dev.env
source .venv/bin/activate
```

다음으로 Python과 개인 DB를 확인합니다.

```bash
python -c 'import sys; print(sys.executable)'
psql -c 'SELECT current_user, current_database();'
```

Python 경로는 본인 저장소의 `.venv/bin/python`이어야 합니다. DB 결과는 본인에 맞는 `dev_<계정>`과 `optidocu_dev_<계정>`입니다. PostgreSQL 접속 주소는 서버 내부 `127.0.0.1:5432`이며 인증 파일은 환경 설정에서 연결됩니다.

자기 DB에서 개발용 테이블·마이그레이션을 작업합니다. DB 인스턴스는 공유하지만 개인 DB는 구분되어 있습니다. 비밀번호·`DATABASE_URL`·인증 파일 내용을 채팅이나 Git에 올리지 않습니다.

## 6. 새 작업 시작과 Git 제출

초기 워크스페이스는 준비 당시의 `dev` 커밋 `962291a`에서 시작했습니다. 이는 초기 설치 상태이며 협업 브랜치 정책을 바꾸는 의미는 아닙니다. 현재 [CONTRIBUTING](../CONTRIBUTING.md)은 최신 **`main`에서 기능 브랜치를 만들고 PR을 제출**하도록 정하고 있습니다. 팀이 작업별 기준 브랜치를 별도로 지정했다면 해당 지시를 따릅니다.

**서버**에서 새 작업을 시작할 때 실행합니다. 먼저 변경 상태를 확인하고, 미커밋 작업이 있으면 본인 작업을 보존한 뒤 브랜치를 전환합니다.

```bash
cd ~/workspace/optidocu
git status --short --branch
git fetch origin
git switch main
git pull --ff-only origin main
git switch -c feature/jiwoo-retrieval
```

마지막 브랜치 이름은 본인 작업 주제로 바꿉니다. 기존 작업을 이어가는 경우에는 기존 기능 브랜치로 돌아갑니다. 기능 작업은 `feature/<topic>`, 오류 수정은 `fix/<topic>`을 사용합니다.

변경한 범위에 맞는 검증을 실행한 뒤 제출합니다. 다음은 `docs/SERVER_WORKSPACE.md`를 수정한 경우의 예시이며 실제 파일 경로와 커밋 설명으로 바꿉니다.

```bash
git status
git diff
git add docs/SERVER_WORKSPACE.md
git diff --cached
git commit -m "docs: clarify server workspace guide"
git push -u origin HEAD
```

추가할 파일을 명시하고 staged diff에 비밀값·실행 결과가 섞이지 않았는지 확인합니다. **내 PC의 브라우저**에서 GitHub PR을 열어 변경 내용·검증 방법·남은 문제를 적습니다. 기본 대상은 `main`이며 팀원 1명 이상 승인 후 병합합니다. `main`에 직접 push하지 않습니다.

## 7. 앱 화면 확인: SSH 포트 전달

각자는 담당 파트만 개인 포트 범위에서 실행합니다. **서버의 앱**은 `127.0.0.1`과 배정된 포트에 바인딩하고, 실제 실행 명령은 해당 모듈의 안내를 따릅니다. 아래는 `jiwoo`가 서버의 `18300`번 포트에 앱을 띄운 경우입니다.

**내 PC의 별도 터미널**에서 실행합니다.

```bash
ssh -L 18300:127.0.0.1:18300 jiwoo@43.201.251.51
```

키 경로를 지정해야 하면 이 명령에도 `-i ~/.ssh/본인_접속키`를 추가합니다. 접속을 유지한 채 **내 PC의 브라우저**에서 `http://127.0.0.1:18300`을 엽니다. 내 PC의 `18300`이 이미 사용 중이면 `-L 19300:127.0.0.1:18300`으로 접속하고 브라우저도 `19300`을 사용합니다.

`-L`의 왼쪽은 내 PC 포트, 오른쪽은 서버에서 실제 실행 중인 앱 포트입니다. 원격 터미널 연결이 끝나면 전달도 종료됩니다.

## 8. 공유 데이터와 배포 공간

고정 공유 데이터는 `/srv/optidocu/shared/datasets/rfq-history-v1`이며 `~/shared-dataset`으로 연결되어 있습니다. 원본 기준 커밋은 `338120e`이고 공유본은 읽기 전용입니다. 개인 실행 결과는 `~/workspace/optidocu/artifacts/`, 변환본·색인 등은 `data/`에 둡니다.

실행할 때는 `$OPTIDOCU_DATASET_ROOT/manifests/stage-input-index.json`에서 사례와 단계를 선택하고, 연결된 패킷·runtime allowlist의 해시와 허용 문서를 확인합니다. 폴더 전체·다른 사례·후속 시점 자료를 자동 입력하지 않습니다. 공유본에 저장되어 있다는 사실은 모델 입력 허용을 뜻하지 않습니다. [자료 관리](DATA_POLICY.md)와 [데이터 사용안내](../datasets/automotive-rfq/README.md)를 함께 따릅니다.

공유 모델 경로 `/srv/optidocu/shared/models`의 추가·갱신은 서버 담당자와 조율합니다. Docker 이미지는 서버의 Docker가 공용으로 관리하며 개인 Git 폴더에 복제하는 대상이 아닙니다.

통합 배포 코드는 `/opt/optidocu/app`에 있습니다. 통합 DB·Docker 이미지·배포 컨테이너의 변경과 전체 시스템 배포는 배포 담당자 작업입니다. 개인 공간의 변경을 GitHub PR로 검토·병합한 뒤 배포에 반영합니다.

## 9. 자주 막히는 부분

| 증상 | 확인할 내용 |
| --- | --- |
| 서버 로그인에서 `Permission denied (publickey)` | 내 PC의 개인키 경로와 SSH 계정이 본인 것인지 확인하고 필요하면 `-i`를 지정합니다. |
| 서버 호스트 지문이 기존 값과 다름 | 서버 담당자에게 주소·지문 변경 여부를 확인합니다. 확인 전 `known_hosts`를 지우거나 검사를 끄지 않습니다. |
| GitHub 인증·저장소 접근 실패 | 서버의 공개키를 본인 GitHub에 등록했는지, `ssh -T`의 사용자명과 저장소 권한을 확인합니다. |
| 커밋에서 이메일 설정 오류 | 개인 저장소에서 `git config --local user.email`을 확인하고 본인 검증 이메일로 설정합니다. |
| DB 연결 실패 | 같은 셸에서 `source ~/.config/optidocu/dev.env`를 실행했는지 확인합니다. 다른 DB 계정을 사용하지 않습니다. |
| 가상환경·패키지를 찾지 못함 | 개인 저장소에서 `.venv/bin/activate`를 실행했는지 확인하고 초기 설치 누락은 담당자에게 알립니다. |
| 브라우저 연결 실패 | 서버 앱이 해당 포트에서 실행 중인지, 내 PC 터널의 오른쪽 포트가 일치하는지 확인합니다. |
| `git pull --ff-only` 실패 | 로컬 변경·브랜치 이력을 확인하고 팀원과 조율합니다. 작업을 지우는 강제 초기화로 해결하지 않습니다. |

추가 참고: [GitHub SSH 키 등록](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/adding-a-new-ssh-key-to-your-github-account) · [SSH 연결 테스트](https://docs.github.com/en/authentication/connecting-to-github-with-ssh/testing-your-ssh-connection) · [커밋 이메일 설정](https://docs.github.com/en/account-and-profile/how-tos/email-preferences/setting-your-commit-email-address)
