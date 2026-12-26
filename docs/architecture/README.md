# CCE Platform 아키텍처

구성도는 저장소의 구현과 배포 정의를 기준으로 작성했습니다. 배포 대상 계정의 리소스 현황은 포함하지 않습니다.

## 보안 운영과 AWS 배포

![접근 제어, 웹 애플리케이션, 영구 저장소와 운영 지표 경로](platform.png)

[Draw.io 원본](platform.drawio) · [배포 및 롤백 절차](../../infra/README.md)

| 경계 | 구현 및 검증 지점 |
|---|---|
| 네트워크 | 내부 ALB가 승인된 IPv4 대역에서 HTTPS 443으로 요청을 받습니다. 대상 포트는 HTTPS 8443입니다. [WSGI](../../wsgi.py)는 단일 호스트에서 ALB 상태 확인을 활성화한 경우 GET `/healthz`에 한해 IP Host를 허용합니다. |
| 컴퓨팅 | [ECS](../../infra/aws/ecs.tf)와 [EKS](../../infra/aws/eks.tf)는 같은 컨테이너 이미지를 사용합니다. ECS는 Fargate 태스크로 실행합니다. EKS는 [Helm](../../infra/chart/templates/workload.yaml)으로 웹 서비스를 배포합니다. 관리형 노드 그룹에서는 AWS Load Balancer Controller를 별도로 설치합니다. |
| 영구 저장소 | [RDS와 EFS](../../infra/aws/storage.tf)는 선택한 실행 환경의 보안 그룹에서 접근합니다. EFS 대신 [S3](../../infra/aws/reports_s3.tf)를 선택하면 [애플리케이션](../../CCE/report_storage.py)이 ECS 태스크 역할 또는 EKS Pod Identity로 암호화된 보고서를 저장합니다. [시작 스크립트](../../docker/start_aws.py)는 인증서와 개인 키를 컨테이너별 런타임 경로로 분리합니다. |
| 접근 권한 | [웹 애플리케이션](../../app.py)은 인증, 권한 검사와 감사 기록을 처리합니다. 원본 보고서와 계정 정보를 분석 앱으로 전달하지 않습니다. |
| 지표 | [운영 지표](../../CCE/insights.py)의 관리자 다운로드와 Prometheus 경로는 기본 지표 15개를 제공합니다. 별도 CLI 옵션으로 Security Hub 집계 4개를 추가합니다. Prometheus와 Grafana는 별도 구성입니다. |

## 멀티클라우드 FinOps

![클라우드의 비용과 사용률을 집계하고 로컬 Rust 앱에서 분석하는 경로](finops.png)

[Draw.io 원본](finops.drawio) · [Collector 설정 및 분석 기준](../../FINOPS.md)

1. `cce-ops` 내부의 AWS Collector는 STS로 대상 계정을 검증하고 ECS 서비스와 CloudWatch를 조회합니다. 옵션에 따라 Cost Explorer와 Compute Optimizer를 사용합니다. Savings Plans는 연결 계정 전체의 약정 이용률·비용 충당률과 Compute 구매 권고를 별도로 조회합니다. GCP Collector는 Application Default Credentials로 Cloud Monitoring에 접근합니다. 비용 분석 옵션을 선택하면 상세 결제 내보내기 테이블에 BigQuery 작업을 요청합니다.
2. [Rust Collector](../../rust/collect/mod.rs)은 시간 단위 사용률을 정규화합니다. 두 Collector는 원격 리소스 이름과 인증 정보를 제외한 JSON을 분석 모듈에 전달하거나 스냅샷으로 저장합니다. 파일에는 비용과 사용률이 포함되므로 접근 권한을 제한합니다.
3. [Rust 분석 모듈](../../rust/finops.rs)은 플랫폼, 집계 범위, 통화, 일별 비용과 사용률을 검증합니다. 일부 일자의 청구 데이터가 누락되면 해당 주 합계와 증감 계산을 보류합니다. 앱에서 인프라 구성이나 용량을 변경하지 않습니다.

## 도면 유지보수

기존 원본은 Draw.io에서 직접 편집합니다. 변경된 원본과 PNG를 함께 관리합니다. 아래 명령은 저장소 루트에서 실행합니다. `-e`는 PNG에 편집 가능한 XML을 포함합니다.

```sh
drawio -x -f png -e -b 10 -o docs/architecture/platform.png docs/architecture/platform.drawio
drawio -x -f png -e -b 10 -o docs/architecture/finops.png docs/architecture/finops.drawio
```

[초기 생성 스크립트](generate.py)는 기존 원본과 PNG를 덮어쓰지 않습니다. 최초 구성을 재현하려면 별도 빈 디렉터리에 스크립트만 복사해 실행합니다.
