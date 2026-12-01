# AWS 단일 서버 배포

Ubuntu 24.04 amd64 · m7i.xlarge(4 vCPU, 16 GiB)에서 현재 개발 백엔드를 실행한다. PostgreSQL 16, FastAPI, 별도 워커를 설치한다. 실제 임베딩·모델 라우터·LLM·웹 UI는 아직 구현되지 않았으며 이 배포는 `stub` 모드다.

저장소에는 백엔드·파이프라인과 이 배포 구성이 함께 들어 있다. Git 코드 공유와 서버 배포는 별도 작업이다. 코드를 가져오는 것만으로 실행 중인 서버의 소스·컨테이너·DB가 갱신되지는 않으며, 아래 `deploy.sh`를 실행하면 API·worker를 정지하고 다시 시작한다.

## 배포 범위

| 항목 | 설정 |
| --- | --- |
| API | 호스트 `127.0.0.1:8000`, Bearer 토큰 필수, `/health`·Swagger는 로컬 접근 가능 |
| PostgreSQL | Compose 내부 `db:5432`, 이 구성에서는 호스트 포트 미공개 |
| 데이터 | `optidocu_database`, `optidocu_documents` Docker 볼륨 |
| 컨테이너 복구 | `unless-stopped`, Docker 데몬 부팅 시 시작 |
| 로그 | 컨테이너별 최대 10 MiB × 3개, Docker `local` 드라이버 |
| 자원 상한 | DB 1 CPU/2 GiB, API 1 CPU/2 GiB, worker 2 CPU/6 GiB |
| 모델 추가 | 실제 구현과 메모리 측정 후 별도 서비스 또는 워커 구성으로 연결 |

API healthcheck는 DB 연결까지 확인한다. 워커의 실제 처리 여부는 `smoke.py --run`으로 확인하며, 단순 프로세스 실행 상태를 작업 성공으로 취급하지 않는다. 중간에 죽은 `running` 작업은 자동 재실행하지 않는다.

배포 스크립트는 AWS 계정·IAM·보안 그룹·DNS·TLS를 만들지 않는다. 접속은 승인한 SSH 또는 SSM 터널로 연결한다. API 8000과 PostgreSQL 5432를 인터넷에 개방하지 않는다. 공개 웹 제공은 도메인·TLS·사용자 인증이 준비된 다음 단계다.

팀 개발 환경의 `optidocu-dev-db-proxy`는 이 구성 밖에서 관리하며, 호스트 `127.0.0.1:5432`를 같은 DB에 연결한다. 배포 네트워크를 재생성할 때는 프록시의 네트워크 연결과 개인 DB 접속도 함께 확인한다. 개인 계정·DB 사용법은 [서버 작업 공간 안내](../../docs/SERVER_WORKSPACE.md)를 따른다.

## 최초 실행

**새 EC2를 만드는 경우** [CloudFormation 템플릿](infrastructure.yaml)을 서울 리전(`ap-northeast-2`)에서 사용한다. 기존 VPC와 인터넷 게이트웨이 경로가 있는 퍼블릭 서브넷, SSM Agent가 설치된 Ubuntu 24.04 amd64 AMI를 지정한다. `RootDeviceName`은 선택한 AMI의 루트 장치 이름에 맞춘다. 스택이 EC2 역할과 인스턴스 프로파일을 생성하므로 생성 시 `CAPABILITY_IAM`을 지정한다. 새 인스턴스에는 인바운드 규칙이 없으며 운영자는 SSM으로 접속한다.

`SourceBucket`과 `SourceKey`에는 SSE-S3를 사용하는 비공개 버킷의 검토된 소스 묶음(`.tar.gz`)을, `SourceSha256`에는 그 파일의 SHA-256 해시를 지정한다. 묶음의 최상위에 `Dockerfile`, `compose.yaml`, `deploy/aws/` 및 앱 실행에 필요한 소스를 둔다. 일반 파일과 디렉터리만 포함하며 개인 설정·비밀값·로컬 산출물은 제외한다. 인스턴스는 지정한 S3 객체를 받아 해시를 확인한 뒤 아래 두 스크립트를 자동 실행한다.

SSM으로 `sudo cat /var/lib/optidocu-bootstrap/status`를 실행해 `ready`를 확인한다. 이 값은 배포와 D01 스모크 검사가 끝나면 기록된다. 실패 원인은 `/var/log/optidocu-bootstrap.log`에서 확인한다. 스택을 삭제하면 루트 볼륨의 DB와 문서도 삭제된다.

**기존 호스트에서 수동으로 실행하는 경우** 배포할 Git 커밋을 고정하고 검토한 소스를 서버 `/opt/optidocu/app`에 놓는다. 실행 중인 배포를 유지하는 코드 통합 작업에서는 서버 소스를 교체하거나 아래 명령을 실행하지 않는다. 실제 배포 시에는 소스와 해시를 확인하고, `.env`, 개인 키, 개인 작업 메모리, 로컬 산출물, 실제 기업 원문을 전송 묶음에서 제외한다.

```bash
cd /opt/optidocu/app
sudo bash deploy/aws/bootstrap-ubuntu.sh
sudo bash deploy/aws/deploy.sh
```

`bootstrap-ubuntu.sh`는 AWS Ubuntu AMI에 사전 설치된 SSM Agent(Snap 또는 deb)를 확인·시작한 뒤 Docker 공식 apt 저장소로 Engine·Compose를 설치한다. SSM이 없거나 두 종류가 중복 설치됐으면 중단한다. 이미 충돌하는 Docker 패키지가 있으면 삭제하지 않고 중단한다. 기존 사용자를 Docker 그룹에 자동 추가하지 않는다.

`deploy.sh`는 최초 실행에서만 `/etc/optidocu/backend.env`에 DB 암호와 API 토큰을 생성한다(root 소유, 0600). 값은 출력하지 않는다. 파일은 Git·Docker 빌드 컨텍스트 밖에 둔다. 이후 배포는 같은 값을 사용한다. **기존 DB 볼륨이 있는 상태에서 암호 파일을 지우거나 새 암호를 생성하면 DB 인증이 어긋나므로 함께 보존한다.**

배포 순서는 구성 검사 → 이미지 빌드 → DB 시작·health 대기 → API·worker 정지 → 기존 `python -m optidocu.backend migrate` → API·worker 시작 → 인증·개발 사례·D01 세 시점 검증이다. 스모크 실행은 정상 DB에 합성 D01 실행 3개와 해당 원문 사본을 남긴다.

## 상태와 접속

```bash
sudo bash deploy/aws/compose.sh ps
sudo bash deploy/aws/compose.sh logs --tail=100 api worker
sudo bash deploy/aws/compose.sh exec -T api python /app/deploy/aws/smoke.py
```

SSM 접속을 사용하는 경우 로컬 컴퓨터의 AWS CLI·Session Manager plugin과 해당 계정 인증을 준비한 뒤 실행한다. `INSTANCE_ID`와 리전은 실제 배포 값으로 바꾼다. 이 방법은 SSH 키나 인바운드 22 포트를 요구하지 않는다.

```bash
aws ssm start-session --region ap-northeast-2 \
  --target INSTANCE_ID \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["8000"],"localPortNumber":["8000"]}'
```

별도로 승인된 SSH 접속을 사용하는 환경에서는 다음 터널도 사용할 수 있다.

```bash
ssh -N -L 8000:127.0.0.1:8000 ubuntu@SERVER_HOST
```

로컬 브라우저의 `http://127.0.0.1:8000/docs`로 접속한다. SSH의 키·포트·ProxyJump는 실제 발급된 접속 설정을 사용한다. API 토큰은 서버의 비밀 파일에서 사용자가 직접 확인하고 Swagger Authorize에 입력한다. 채팅·스크린샷·명령 로그에 토큰을 복사하지 않는다. `compose config`는 비밀 값이 출력될 수 있으므로 검사에는 `config --quiet`를 사용한다.

## 운영 웹의 개인 SSH 로그인

팀원의 실행 명령과 계정은 [서버 작업 안내](../../docs/SERVER_WORKSPACE.md#운영-웹에-개인-ssh-키로-접속하기)에 있습니다. API가 배포된 웹 빌드를 제공하고 개인 SSH 로컬 포워딩을 통해 접속합니다. 운영 API의 바인딩은 `127.0.0.1:8000`입니다.

운영 서버의 개인 Linux 계정과 제품의 담당자 ID가 일치해야 합니다. SSH 서버는 해당 계정에 공개키 인증을 요구하며 로컬 포워딩을 허용해야 합니다. 호스트 서비스는 Unix 소켓의 커널 UID를 허용 목록과 대조합니다. 상시 관리자 권한을 가진 서버 운영자는 이 인증 경계 안에 있습니다.

릴리스에는 `apps/web`에서 `npm ci && npm run build`로 생성한 `apps/web/dist/`를 포함합니다. 운영 서버에서 다음 파일과 디렉터리를 준비합니다.

| 경로 | 내용 |
| --- | --- |
| `/usr/local/lib/optidocu/ssh_sessions.py` | 릴리스의 `src/optidocu/backend/ssh_sessions.py`, root 소유 0644 |
| `/usr/local/bin/optidocu-web` | `deploy/aws/optidocu-web`, root 소유 0755 |
| `/etc/systemd/system/optidocu-ssh-web.service` | 같은 이름의 배포 unit |
| `/etc/optidocu/ssh-web.env` | root 소유 0600. `OPTIDOCU_SSH_WEB_USERS="hyunuk yusang jiwoo sangwon chanyoung"` |
| `/opt/optidocu/runtime/artifacts/ssh-sessions/` | root 소유 0700. API와 서비스가 공유하는 로컬 디렉터리 |

릴리스의 `artifacts`는 `/opt/optidocu/runtime/artifacts`를 가리킵니다. 기존 `/etc/optidocu/backend.env`에 `OPTIDOCU_WEB_DIST=/optidocu-web`, `OPTIDOCU_SSH_SESSION_DB=/optidocu-ssh-sessions/state.sqlite`를 지정합니다. `systemctl daemon-reload` 후 `systemctl enable --now optidocu-ssh-web.service`로 브로커를 시작하고 API를 배포합니다. 이후 브로커 코드 변경 시 호스트에 설치한 사본을 갱신하고 서비스를 재시작합니다. 배포 검증은 개인 SSH로 웹을 열어 담당자를 확인한 후 SSH 연결 종료와 함께 접근이 만료되는지 확인합니다.

## 운영과 복구

```bash
# 컨테이너만 정지; 볼륨 유지
sudo bash deploy/aws/compose.sh stop

# 다시 시작하고 API/DB health 확인
sudo bash deploy/aws/compose.sh up -d --wait

# 워커가 멈춘 것이 확인된 작업만 실패로 정리한 뒤 새 실행 요청
sudo bash deploy/aws/compose.sh run --rm --no-deps api python -m optidocu.backend recover RUN_ID
```

`docker compose down -v`는 DB와 원문·결과 볼륨을 삭제하므로 일반 정리나 재배포에 사용하지 않는다. EC2 중지는 컴퓨팅 비용을 멈추지만 EBS 등 남은 리소스 요금과 다르다.

단일 EC2/EBS의 볼륨은 백업이 아니다. 실제 팀 데이터를 받기 전 DB 덤프·문서 볼륨의 일관된 백업과 복원 검증을 마련한다. 백업 시 worker/API를 먼저 정지해 DB와 파일을 같은 상태로 묶는다. 장애 복구 시 해당 백업과 비밀 설정, 배포 소스 버전을 함께 복원한다. 스크립트는 외부 백업 서비스·주기 작업·추가 AWS 비용을 자동 생성하지 않는다.

현재 Python 이미지 태그와 Python 패키지는 버전 범위를 사용한다. 재현성이 필요한 릴리스에서는 검증한 이미지 digest·의존성 lock을 고정하고, 앱 컨테이너의 비루트 실행·데이터 권한을 함께 적용한다. 배포 스크립트는 서버에 준비된 소스를 사용하며 Git 코드를 자동으로 가져오지 않는다.

## 참고

- [Docker Engine on Ubuntu](https://docs.docker.com/engine/install/ubuntu/)
- [Compose services](https://docs.docker.com/reference/compose-file/services/)
- [Docker local logging driver](https://docs.docker.com/engine/logging/drivers/local/)
- [AWS Ubuntu SSM Agent](https://docs.aws.amazon.com/systems-manager/latest/userguide/agent-install-ubuntu-64-snap.html)
- [AWS Session Manager 포트 포워딩](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html)
- [기존 백엔드 실행 안내](../../docs/BACKEND.md)
