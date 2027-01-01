# CCE의 AWS 배포와 검증

기존 VPC에 단일 호스트용 CCE 웹 서비스를 새로 구성한다. 웹은 Flask와 Gunicorn으로 실행하고 [Rust 운영 앱](../CCE-OPS.md)은 로컬에서 내보낸 집계를 분석한다. 이 디렉터리의 테스트는 AWS 자격증명 없이 실행한다. 실제 AWS 생성·변경, 이미지 게시와 Helm 배포는 별도 승인 후 진행한다.

[저장소 운영 가이드](../docs/REPOSITORIES.md)의 서버 프로필을 확인한다. 기존 Helm 값을 직접 사용하는 경우 새 차트에 맞춰 `env.CCE_SERVER_PROFILE`을 `managed`로 지정한다.

## 실행 환경 선택

| 구성 | 설정 | 운영자가 관리할 부분 |
|---|---|---|
| EKS 관리형 노드 그룹 | `runtime = "eks"`, `eks.mode` 생략 또는 `"managed"` | AL2023 x86_64 온디맨드 2대, 상한 4대. AMI 업데이트, AWS Load Balancer Controller와 필요 시 노드 자동 확장 도구를 관리한다. |
| EKS Auto Mode | 같은 EKS 설정에 `mode = "auto"` 추가 | AWS가 기본 노드 풀과 ALB 컨트롤러를 운영한다. 팀은 Pod 요청량, 중단 허용 범위와 비용을 관리한다. |
| ECS Fargate | `runtime = "ecs"`, `eks` 블록 제거 | 전용 태스크·실행 역할을 생성한다. 클러스터·내부 ALB·DB는 [기존 자원](#ecs-기존-자원-재사용)을 선택할 수 있다. 초기 태스크 수는 0이며 DB 준비 후 `ecs_start = true`로 시작한다. |

[관리형 노드 그룹](https://docs.aws.amazon.com/eks/latest/userguide/managed-node-groups.html)의 최대 노드 수 설정만으로 부하에 따라 노드가 늘어나지는 않는다. [Auto Mode 요금](https://aws.amazon.com/eks/pricing/)은 EC2 비용에 추가된다. EKS 제어 영역, Fargate 실행 시간, ALB, Multi-AZ RDS, EFS 또는 S3, 백업, 로그, KMS, VPC 엔드포인트 및 전송 비용도 검토한다. 태스크가 0개여도 새로 만든 RDS와 ALB는 과금된다. 공유 환경은 ALB 처리량, Aurora 부하·스토리지·백업과 전송량 증가분을 확인한다.

**환경별로 별도 이름과 state를 쓴다.** 공유 자원의 소유권 이전과 데이터 복사는 자동화하지 않는다. 동일 state에서 런타임 또는 EKS 모드를 바꾸면 `terraform_data.guard` 교체가 차단된다. 전환 시 별도 환경을 검증하고 DB와 보고서를 같은 시점에 이관한 뒤 DNS를 전환한다. 두 환경의 동시 쓰기를 막는다.

## ECS 기존 자원 재사용

[ECS 설정 예시](aws/ecs-reuse.tfvars.example)를 저장소 밖에 복사하고 가상 값을 교체한다. 세 입력은 독립적으로 선택할 수 있다. 생략한 자원은 CCE 전용으로 생성한다. EKS에는 이 입력을 지정할 수 없다.

| 구성 | 입력 | 새로 생성하는 주요 자원 |
|---|---|---|
| A안 · 기존 Aurora 활용 | 예시의 `existing_ecs_cluster_name`, `existing_alb`, `existing_aurora` 모두 유지 | ECS 서비스·태스크 정의, 태스크 SG, IAM 역할, 로그 그룹, 대상 그룹과 리스너 규칙 |
| B안 · DB 격리 | 예시에서 `existing_aurora` 블록만 삭제 | A안의 공통 자원과 전용 Multi-AZ RDS PostgreSQL |
| 전용 환경 · 기본값 | 세 입력을 모두 생략하고 `certificate_arn` 지정 | 전용 ECS 클러스터, 내부 ALB·리스너와 Multi-AZ RDS PostgreSQL 등 |

세 구성 모두 기본 보고서 저장소는 새 EFS다. 기존 전용 S3 버킷을 사용하려면 `report_bucket`을 지정한다.

1. **클러스터** — 동일 계정·리전의 ACTIVE 클러스터 이름과 기존 서비스와 겹치지 않는 `name`을 지정한다. 사설 서브넷에서 Fargate를 실행할 수 있어야 한다.
2. **내부 ALB** — 같은 VPC의 HTTPS 443 리스너에 `host`를 포함한 인증서가 연결되어 있는지 확인하고 `certificate_arn`을 생략한다. 기존 규칙과 겹치지 않는 호스트와 빈 `priority`를 선택한다. 새 규칙은 호스트와 ALB가 본 출발지 IP(`client_cidr`)가 모두 일치할 때만 CCE로 전달한다. 프록시 경유 시 실제 출발지와 선순위 규칙을 확인한다. 나머지 요청에는 기존 규칙과 기본 동작이 적용된다.
3. **기존 Aurora** — 같은 VPC의 암호화된 Aurora PostgreSQL 또는 MySQL에 CCE 전용 DB와 마스터가 아닌 전용 사용자를 준비한다. MySQL은 `utf8mb4_0900_bin`을 사용한다. Terraform은 Writer 주소와 포트를 조회해 `db_host`, `db_port`로 출력한다. `maintenance_sg`는 생략한다. DB 소유자가 초기화 권한, 백업, 복구와 용량을 관리한다.
4. **보안 그룹** — 기존 SG 규칙은 소유자가 관리한다. ALB SG에서 `ecs_task_sg`로 TCP 8443 송신, Aurora SG에서 `ecs_task_sg`로부터 TCP `db_port` 수신을 허용한다. 엔드포인트 SG의 TCP 443 수신도 확인한다. 각 입력에는 해당 자원에만 연결된 전용 SG를 사용한다.
5. **트래픽 전환** — `ecs_start = false`에서도 공유 리스너에 규칙이 추가된다. 대상이 비어 있으면 503이 발생할 수 있다. 새 호스트를 사용하고 초기화 후 태스크와 대상 그룹이 정상일 때 DNS를 연결한다.

공유 클러스터·ALB·Aurora를 CCE state로 import하지 않는다. 기존 전용 환경은 `moved` 블록으로 DB와 서브넷 그룹 주소를 `app[0]`으로 옮긴다. 업그레이드 계획에서 삭제·교체가 없는지 확인한다. 공유 대상이나 DB를 바꿀 때는 별도 state와 고유한 이름으로 환경을 준비하고 데이터 이관과 복구를 검증한다.

## 보고서 저장소

ECS Fargate, EKS 관리형 노드 그룹, Auto Mode에서 동일하게 선택한다. 선택한 DB에 점검 결과와 파일 이름을 저장한다.

| 선택 | Terraform 입력 | 실행 방식 |
|---|---|---|
| EFS 기본 | `report_bucket` 생략 | TLS로 EFS 액세스 포인트를 마운트한다. EKS는 EFS CSI와 정적 PV·PVC를 사용한다. |
| S3 | `report_bucket = "example-cce-private-reports"` | 기존 전용 버킷의 `reports/` 아래에 암호화된 XML을 저장한다. EFS·NFS 보안 그룹·CSI·PV·PVC는 생성하지 않는다. 임시 파일은 `/run/cce`에 둔다. |

S3 선택 시 같은 계정과 리전의 **전용 범용 버킷**을 미리 준비한다. 버킷 이름은 소문자·숫자·하이픈만 사용한다. 버전 관리와 버킷 단위 퍼블릭 액세스 차단 4개 항목을 모두 활성화한다. 앱은 최초 S3 요청에서 해당 설정을 확인하고 각 요청에 소유 계정 ID를 지정한다. 앱 암호화 후 SSE-S3를 요청한다. SSE-KMS 전용 버킷 정책과는 호환되지 않는다.

- 사설 서브넷의 S3 게이트웨이 엔드포인트 라우팅과 정책에서 전용 버킷을 허용한다. [IAM 정책](aws/reports_s3.tf)은 버전 관리·공개 차단 설정 조회와 `reports/` 목록 조회, `reports/report_*.xml.enc` 읽기·쓰기·삭제만 허용한다. 이전 버전 삭제 권한은 부여하지 않는다.
- ECS는 태스크 역할을 사용한다. EKS는 `cce` 네임스페이스의 `cce-reports` 서비스 계정과 [Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/pod-id-role.html)를 연결한다. 이 네임스페이스의 Pod 생성 권한을 제한한다. 전용 클러스터와 단일 Helm 릴리스를 전제한다.
- Terraform이 `CCE_REPORT_STORAGE=s3`, `CCE_REPORT_BUCKET`, `CCE_REPORT_REGION`, `CCE_REPORT_BUCKET_OWNER`를 전달한다. 직접 실행 시 `requirements-aws.txt`도 설치한다. 기본값은 `filesystem`이다. AWS 배포 예제는 단일 호스트용이다. 별도 다중 테넌트 환경은 `tenants/<조직.부서>/reports/`마다 권한을 분리한다.
- [조건부 쓰기](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes.html)로 신규 객체 덮어쓰기를 막는다. 키 교체와 [삭제](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-deletes.html)는 조회한 ETag와 일치할 때만 실행한다. 보존 기간과 이전 버전 정리는 [백업 및 복구](../BACKUP.md#s3-보고서-복구)를 따른다.

기존 EFS 환경을 전환할 때는 별도 state와 버킷을 준비한다. 쓰기를 중지하고 같은 시점의 DB와 암호화 파일을 백업한다. 파일명을 유지해 빈 `reports/`에 복사하고 신규 환경에서 `rotate-reports` 미리보기와 백업 검증으로 DB 목록과 복호화 결과를 확인한다. 확인 전까지 기존 환경을 보존한다. 자동 이관과 두 저장소 동시 쓰기는 지원하지 않는다.

## 로컬 검증

저장소 루트에서 Terraform, Helm, Python 3, Docker로 실행한다. 최초 초기화에는 잠금 파일에 기록된 AWS provider 다운로드가 필요하다.

AWS provider 버전을 변경한 뒤에는 `terraform -chdir=infra/aws providers lock -platform=linux_amd64 -platform=darwin_arm64`를 실행한다. GitHub Actions의 Linux AMD64와 개발 장비의 macOS ARM64 패키지가 모두 HashiCorp 서명으로 검증됐는지 확인하고 `.terraform.lock.hcl` 변경을 함께 커밋한다. CI는 잠금 파일을 읽기 전용으로 사용한다.

```bash
set -o pipefail
terraform -chdir=infra/aws fmt -check -recursive
terraform -chdir=infra/aws init -backend=false -lockfile=readonly
terraform -chdir=infra/aws validate
terraform -chdir=infra/aws test -json -verbose | python3 infra/tests/check_chart.py
docker build -t cce-platform:check .
docker run --rm -i --network none --read-only --cap-drop ALL \
  --tmpfs /var/lib/cce:uid=10001,gid=10001,mode=0700 \
  cce-platform:check python - < infra/tests/container_smoke.py
```

[런타임 테스트](aws/tests/runtime.tftest.hcl)와 [공유 자원 테스트](aws/tests/reuse.tftest.hcl)는 mock provider와 plan만 쓴다. [Helm 검사](tests/check_chart.py)는 그 plan의 EFS·S3와 관리형·Auto Mode를 조합한 네 가지 `helm_values` 출력을 직접 사용한다. [컨테이너 검사](tests/container_smoke.py)는 임시 SQLite와 합성 인증서로 Gunicorn, 파일 권한, TLS와 Host 제한을 확인한다. 실제 IAM, 네트워크, CSI 마운트, ALB 프로비저닝, RDS 장애 전환은 테스트 계정에서 검증해야 한다.

## 승인 전 준비

1. [EKS 예제](aws/eks.tfvars.example) 또는 [ECS 예제](aws/ecs-reuse.tfvars.example)의 가상 값을 환경에 맞게 바꾼다. 운영용 state는 접근 제어, 암호화, 버전 관리와 잠금이 설정된 전용 원격 backend를 별도로 구성한다. 저장소에는 backend와 계정 접속 정보가 없다. state, plan, 실제 tfvars와 렌더링 결과를 Git이나 로그에 남기지 않는다.
2. VPC DNS와 서로 다른 AZ의 사설 서브넷을 준비한다. AZ당 하나를 선택한다. Terraform은 VPC, AZ와 공인 IP 자동 할당 여부를 검사한다. 라우팅 테이블, NACL, 여유 IP와 프라이빗 DNS는 별도로 확인한다. `client_cidr`는 VPN 등 승인된 최소 IPv4 대역으로 제한한다.
3. 같은 계정·리전의 ECR에 linux/amd64 이미지가 포함된 digest와 `host`에 맞는 ACM 인증서를 준비한다. ALB와 별도로 Gunicorn도 해당 DNS 이름의 인증서와 개인 키를 사용한다. 사설 DNS 레코드 생성과 인증서 발급은 외부에서 관리한다.
4. 비밀 값은 Terraform과 Helm에 넣지 않는다. 비밀을 사용하는 관리 명령에는 저장소 외부의 `op://` 참조와 `op run --env-file`을 쓴다. 두 복제본에 같은 독립 키를 공급하고 [키 관리 및 MFA 절차](../SECURITY.md)를 따른다.

### EKS

- `eks.version`은 예시다. 리전별 지원 버전과 애드온 호환성을 확인한다. `operator_sg`에서 사설 Kubernetes API의 TCP 443에 접근해야 한다. 클러스터 생성자 자동 관리자 권한을 끈다. `admin_role_arn`에 클러스터 전체 관리자 권한이 부여되므로 전용 관리 역할을 지정한다.
- `kms_key_arn`은 같은 계정·리전 내 기존 대칭 고객 관리형 키다. 생성 주체의 키 설명·grant 생성 권한과 키 정책을 확인한다. [EKS 암호화](https://docs.aws.amazon.com/eks/latest/userguide/envelope-encryption.html)에 사용하는 키를 비활성화하거나 삭제하면 클러스터 가용성에 영향을 준다.
- [사설 클러스터 연결](https://docs.aws.amazon.com/eks/latest/userguide/private-clusters.html)을 확인한다. 워커와 애드온이 ECR, S3, EC2, EKS Auth 등 필요한 API에 도달해야 한다. EFS를 선택하면 CSI 애드온은 두 모드 모두 [Pod Identity](https://docs.aws.amazon.com/eks/latest/userguide/efs-csi.html)를 사용한다.
- 관리형 노드 그룹은 `alb` IngressClass를 제공하는 [AWS Load Balancer Controller](https://docs.aws.amazon.com/eks/latest/userguide/lbc-helm.html)를 별도 IAM 역할로 설치한다. IMDS 조회에 의존하지 않도록 리전과 VPC ID를 지정한다. 관리형 노드 역할에는 VPC CNI 정책이 포함된다.
- [Auto Mode](https://docs.aws.amazon.com/eks/latest/userguide/auto-configure-alb.html)는 사설 서브넷의 `kubernetes.io/role/internal-elb=1` 태그와 기본 노드 풀을 사용한다. 차트가 전용 IngressClass와 IngressClassParams를 생성한다. 별도 ALB 컨트롤러를 중복 설치하지 않는다.
- 전용 클러스터를 가정한다. EFS 정적 볼륨은 TLS와 지정 액세스 포인트를 사용한다. 마운트 클라이언트의 IAM 인증 없이 클러스터 SG에서 NFS 접근을 허용하므로 다른 워크로드와 공유하기 전 격리 정책을 검토한다. PV의 5Gi는 바인딩 값이며 사용량 제한은 별도로 관리한다.

### ECS

`eks` 블록을 제거하고 아래와 같이 바꾼다. 기존 Secrets Manager 비밀은 AWS 관리형 키를 사용하는 JSON 객체로 준비한다.

```hcl
runtime         = "ecs"
ecs_endpoint_sg = "sg-0123456789abcdef1"
ecs_secret_arn  = "arn:aws:secretsmanager:ap-northeast-2:123456789012:secret:cce-dev-abc123"
ecs_start       = false
```

[ECR API와 DKR, S3 게이트웨이](https://docs.aws.amazon.com/AmazonECR/latest/userguide/vpc-endpoints.html), Secrets Manager와 Logs 엔드포인트가 필요하다. 인터페이스 엔드포인트에 프라이빗 DNS와 전용 공통 SG를 설정한다. `ecs_task_sg` 출력의 SG에서 해당 엔드포인트 SG로 TCP 443 수신을 허용하고 S3 라우팅과 정책을 검증한다. EFS 선택 시 ECS는 태스크 역할과 EFS 액세스 포인트로 마운트한다.

## 초기화와 서비스 확인

1. 비용과 변경 계획 승인 후 인프라를 준비한다. 기존 Aurora를 사용하면 [Aurora 연결 점검](../AURORA.md)에 따라 관리 호스트에서 `aurora-check`로 Writer와 TLS를 검증한다. 전용 RDS PostgreSQL 17은 관리 계정 `cce_owner`의 암호를 자체 관리한다. 전용 RDS 초기화가 필요할 때만 `maintenance_sg`에 전용 관리 호스트 SG를 지정한다. 사설망에서 `db_host`에 연결해 `cce` DB에 전용 로그인 역할 `cce`를 만들고 해당 스키마의 사용 및 마이그레이션 권한을 부여한다. 웹 서비스에 관리 계정을 사용하지 않는다.
2. [PostgreSQL](../DEPLOYMENT.md#외부-postgresql) 또는 [Aurora](../AURORA.md) 설정에 따라 같은 앱 버전과 키, 전용 DB 계정, `verify-full`, 리전 RDS CA 파일을 관리 호스트에서 설정한다. `python init_db.py`로 한 번만 초기화하고 `python -m flask --app app:create_app enroll-mfa admin`으로 MFA를 등록한다. 작업 후 임시 SG 허용을 해제한다.
3. ECS의 JSON 객체 또는 EKS 전용 네임스페이스의 기존 `cce-runtime` Secret에 아래 공통 키 6개와 해당 DB의 키 2개만 주입한다. EKS Secret 동기화와 회전은 외부에서 관리한다. PEM 값은 실제 개행을 포함해야 한다. 런타임은 PEM을 `/run/cce`에 권한 0600으로 만들고 EFS의 `/var/lib/cce/data`는 0700으로 사용한다.

   | 용도 | 필수 키 |
   |---|---|
   | 세션, 보고서, MFA, 감사 | `CCE_SECRET_KEY`, `CCE_REPORT_KEY`, `CCE_MFA_KEY`, `CCE_AUDIT_KEY` |
   | 전용 RDS | `CCE_PG_PASSWORD`, `CCE_PG_CA_PEM` |
   | 기존 Aurora | `CCE_AURORA_PASSWORD`, `CCE_AURORA_CA_PEM` |
   | 웹 TLS | `CCE_TLS_CERT_PEM`, `CCE_TLS_KEY_PEM` |

4. ECS는 `ecs_start = true` 변경 계획을 검토한다. EKS는 전용 네임스페이스와 Secret을 준비한 뒤 아래 명령으로 배포 입력을 검토한다. 배포 시에도 같은 릴리스 이름과 네임스페이스를 사용한다.

   ```bash
   terraform -chdir=infra/aws output -json helm_values | helm template cce infra/chart -n cce -f -
   ```

5. 승인된 배포 후 내부 ALB의 HTTPS 443, 대상 HTTPS 8443과 `/healthz` 200을 확인한다. [ALB 상태 확인](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-troubleshooting.html)에 쓰이는 IPv4:8443 Host는 HTTPS GET `/healthz`에서만 허용한다. 전달 헤더를 신뢰하지 않으므로 로그인 IP 제한과 감사 로그에 프록시 주소가 보일 수 있다. 실제 사용자 경로에서 확인한다.
6. 사설 DNS 연결 후 MFA 로그인, XML 등록, 다른 복제본에서 조회, 감사 검증과 [Rust 집계](../CCE-OPS.md)를 점검한다. ECS 앱 로그와 EKS 제어 영역 로그의 CloudWatch 보관 기간은 30일이다. EKS Pod 로그 전달 설정과 알람은 별도로 구성한다. ALB 비정상 대상·5xx·응답 지연, Pod 재시작, RDS 연결·공간과 저장소 지표(EFS 처리량 또는 S3 오류·지연 시간)를 변경 전후에 비교한다.

## 장애 시 복구

신규 트래픽을 중지하고 변경 전 이미지 digest와 호환되는 비밀 버전으로 돌아간다. ECS는 배포 회로 차단기와 직전 정상 태스크 정의를 확인하고 EKS는 이전 Helm 릴리스를 복구한다. 스키마가 변경됐다면 앱 롤백 전에 호환성을 확인한다. 데이터 복구는 [백업 절차](../BACKUP.md)에 따라 같은 시점의 DB·보고서와 키로 별도 환경에서 먼저 검증한다. RDS와 EFS의 삭제 방지를 해제하거나 state를 직접 수정해 복구하지 않는다.
