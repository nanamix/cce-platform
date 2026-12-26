# CCE Ops · 멀티클라우드 FinOps

ECS 서비스, Cloud Run 서비스 또는 GKE 네임스페이스의 비용 변동과 리소스 사용률을 분석합니다. 비용 조회는 선택 사항입니다. 기존 워크로드에도 사용할 수 있으며 CCE 웹 서버, DB와 Terraform 배포가 필요하지 않습니다.

![ECS 및 GCP FinOps Collector와 Rust 분석 흐름](docs/architecture/finops.png)

[Draw.io 원본](docs/architecture/finops.drawio) · [구성요소와 신뢰 경계](docs/architecture/README.md) · [운영 지표 분석](CCE-OPS.md)

## 로컬 분석

CCE Ops 실행 파일에 Rust Collector와 분석 엔진이 함께 들어 있습니다. [GitHub Releases](https://github.com/nanamix/cce-platform/releases)에서 운영체제와 CPU에 맞는 실행 파일을 받아 `PATH`에 설치하거나, 저장소 루트에서 다음 명령으로 빌드하세요. 실행할 때 Python이나 클라우드 CLI를 따로 설치할 필요는 없습니다. 인증 프로필이 외부 인증 프로그램을 참조하는 경우에는 해당 도구가 필요합니다.

```sh
cargo build --release --locked
export PATH="$PWD/target/release:$PATH"
```

먼저 합성 데이터로 결과를 확인합니다. 아래 명령은 클라우드에 연결하지 않습니다.

```sh
cce-ops --finops --demo
cce-ops --finops --demo --format html -o example.ops.html
cce-ops collect --help
```

macOS에서는 [CCE Ops](CCE-OPS.md#mac에서-시작하기)의 **FinOps 예시**로 합성 보고서를 확인하고 **FinOps 분석**으로 기존 `.finops.json` 파일을 열 수 있습니다. 운영 지표용 `--baseline`, `--check`, `--require-security-hub`는 FinOps에 적용하지 않습니다.

### macOS에서 클라우드 직접 조회

1. **ECS 직접 분석**, **Cloud Run 직접 분석**, **GKE 직접 분석** 중 하나를 선택합니다.
2. 아래 공급자별 환경 변수가 앱에 전달되도록 **현재 실행 환경** 또는 **1Password CLI 환경 파일**을 선택합니다. Finder에서 앱을 열면 터미널에 설정한 변수가 전달되지 않으므로 별도 환경 파일을 준비하세요.
3. 필요한 비용 범위와 추가 분석을 선택합니다. 유료 옵션은 API 비용과 접근 권한을 확인한 후 사용하세요. 새 파일 이름으로 HTML 보고서를 저장합니다.

## 조회와 보고서 형식

`cce-ops collect` 다음에 `ecs`, `cloud-run` 또는 `gke`를 지정합니다. 세 명령은 기본으로 사용률을 조회합니다. 비용은 아래 공급자별 옵션을 추가할 때 조회합니다.

| 출력 옵션 | 결과 | 용도 |
|---|---|---|
| `--format snapshot` (기본) | `cce-finops/1` JSON | 조회 결과를 보관한 뒤 같은 데이터를 다시 분석 |
| `--format text` | 터미널 보고서 | 사용률과 비용, 데이터 누락 여부 즉시 확인 |
| `--format html` | HTML 보고서 | 브라우저 열람과 인쇄 |
| `--format json` | `cce-finops-report/1` JSON | 자동화에서 분석 결과 소비 |

`-o`를 생략하면 표준 출력에 기록합니다. `-o`로 저장할 때는 새 파일 이름을 사용합니다. 기존 파일에 덮어쓰지 않습니다.

조회 전 예시의 대상 식별자를 실제 환경에 맞게 바꾸고 승인된 인증 세션을 준비하세요. 환경 파일은 저장소 외부에 보관하고 민감한 값은 `op://` 참조로 관리합니다. 별도 환경 파일을 사용하는 경우 조회 명령 앞에 `op run --env-file "$profile" --`을 붙입니다.

## AWS ECS

[ECS Collector](rust/collect/ecs.rs) · [Cost Explorer와 Savings Plans](rust/collect/cost.rs) · [ECS 사용률 정의](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service_utilization.html)

```sh
export CCE_ECS_ACCOUNT_ID=123456789012 CCE_ECS_REGION=ap-northeast-2
export CCE_ECS_CLUSTER=example-cluster CCE_ECS_SERVICE=example-web
cce-ops collect ecs --format text
```

- AWS SDK의 기본 자격증명 체인을 사용합니다. 지정한 계정과 STS 호출 계정이 일치하는지 검증한 후 `ecs:DescribeServices`와 `cloudwatch:GetMetricStatistics`를 사용합니다. 실행·목표 태스크 수는 조회 시점의 값입니다. Spot 전략은 설정 여부를 나타내며 실제 사용 비중은 포함하지 않습니다.
- `--cost-scope tag`는 지정한 비용 할당 태그의 합계를 조회합니다. [ECS 태그](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-using-tags.html)가 태스크에 전파되었는지, 비용 할당 태그가 활성화되었는지, 다른 서비스가 같은 값을 공유하는지 확인합니다. 이 저장소의 Terraform은 신규 태스크에 `CCEWorkload` 키와 환경 이름을 전파합니다. 기존 환경의 키와 값은 직접 지정합니다.
- `--cost-scope regional`은 지정 계정과 리전의 전체 ECS 비용을 조회합니다. 서비스별 보고서를 합산하면 동일 비용이 중복됩니다. ECS on EC2의 공유 호스트 비용 배분에는 별도의 CUR 분할 비용 할당 데이터가 필요합니다.
- 두 비용 옵션은 `ce:GetCostAndUsage`로 [일별 AmortizedCost](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetCostAndUsage.html)를 조회합니다. [Cost Explorer API 요금](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/)이 발생합니다. 호출당 최대 10페이지까지 처리합니다. 기본값 `usage-only`에서 `--savings-plans`를 생략하면 Cost Explorer를 호출하지 않습니다.
- Fargate의 `--optimizer`는 [Compute Optimizer 권고](https://docs.aws.amazon.com/compute-optimizer/latest/APIReference/API_GetECSServiceRecommendations.html)를 조회합니다. `compute-optimizer:GetECSServiceRecommendations` 권한과 기존 활성화가 필요합니다. 현재 태스크 정의와 일치하는 첫 번째 권고의 CPU·메모리 및 제공되는 경우 할인 반영 월 예상 절감액을 표시합니다. 절감 실적은 변경 후 비용으로 검증합니다.

```sh
export CCE_ECS_TAG_KEY=CCEWorkload CCE_ECS_TAG_VALUE=example-web
cce-ops collect ecs --cost-scope tag --optimizer --format html -o ecs.ops.html
```

### Savings Plans

앞에서 설정한 ECS 환경 변수를 사용합니다. `--savings-plans`는 유료 Cost Explorer API를 호출합니다. 추가로 필요한 읽기 권한은 `ce:GetSavingsPlansUtilization`, `ce:GetSavingsPlansCoverage`, `ce:GetSavingsPlansPurchaseRecommendation`입니다. `--target-coverage`에는 목표 충당률을 1~100 사이 정수로 입력합니다.

```sh
cce-ops collect ecs --savings-plans --target-coverage 90 --format text
```

**연결 계정 전체**를 조회합니다. 리전·서비스·비용 할당 태그별 ECS 비용과 범위가 다릅니다. 동일한 계정의 여러 서비스 보고서에서 이 수치를 합산하지 마세요.

| 표시 항목 | 계산과 해석 |
|---|---|
| [약정 이용률](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetSavingsPlansUtilization.html) | 최근 7일 사용 약정액 ÷ 총약정액 × 100 |
| [비용 충당률](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetSavingsPlansCoverage.html) | 최근 7일의 충당 비용 ÷ (충당 비용 + 미충당 온디맨드 비용) × 100. 일별 금액을 먼저 합산합니다. |
| 목표 충당 시나리오 | 목표와 현재 충당률 차이의 양수 부분을 %p로 표시합니다. 이를 미충당률로 나눠 현재 미충당 비용 중 필요한 전환 비율을 계산합니다. |
| [추가 구매 검토 비율](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_SavingsPlansPurchaseRecommendationDetail.html) | (기존 약정 기준 예상 온디맨드 비용 − 권고 적용 후 예상 온디맨드 비용) ÷ 기존 약정 기준 예상 온디맨드 비용 × 100. AWS 응답으로 계산한 지표입니다. 전체 비용 절감률과 구분합니다. |

예를 들어 현재 충당률이 75%이고 목표가 90%라면 차이는 15%p입니다. 현재 미충당분 25% 중 60%를 전환하는 시나리오입니다. 실제 시간당 약정액은 [Compute Savings Plans 권고](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetSavingsPlansPurchaseRecommendation.html)에서 별도로 가져옵니다. 조건은 1년, 선결제 없음, 30일 분석입니다. 권고 생성일과 시간별 수요, 예정된 용량 변경을 함께 검토합니다. 권고가 비어 있거나 분모가 0이면 해당 비율을 `산정 불가`로 표시합니다. 일별 충당 데이터가 불완전하면 충당률과 목표 계산을 보류합니다. 구매는 실행하지 않습니다.

## Google Cloud Run 및 GKE

[GCP Collector](rust/collect/gcp.rs) · [애플리케이션 기본 사용자 인증 정보](https://cloud.google.com/docs/authentication/application-default-credentials)

Rust Collector가 애플리케이션 기본 사용자 인증 정보(ADC)를 읽어 선택한 프로젝트의 Cloud Monitoring 시계열을 조회합니다. `monitoring.timeSeries.list` 권한과 해당 워크로드의 지표가 필요합니다. 위치에는 Cloud Run 리전 또는 GKE 클러스터의 실제 리전·영역을 지정합니다.

```sh
export CCE_GCP_PROJECT=example-project CCE_GCP_LOCATION=asia-northeast3
export CCE_GCP_SERVICE=example-web
cce-ops collect cloud-run --format text

export CCE_GCP_CLUSTER=example-cluster CCE_GCP_NAMESPACE=example-namespace
cce-ops collect gke --format text
```

비용을 포함하려면 [Cloud Billing 상세 내보내기](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/detailed-usage)를 사용합니다. 쿼리 실행 프로젝트에서 `bigquery.jobs.create`, 대상 테이블에서 `bigquery.tables.getData` 등 조회 권한이 필요합니다. 결제 데이터셋 위치는 워크로드 위치와 다를 수 있습니다.

```sh
export CCE_GCP_BILLING_TABLE=billing-project.dataset.gcp_billing_export_resource_v1_XXXXXX_YYYYYY_ZZZZZZ
export CCE_GCP_BILLING_LOCATION=US
cce-ops collect cloud-run --billing --format html -o run.ops.html
cce-ops collect gke --billing --format html -o gke.ops.html
```

- Cloud Run은 프로젝트, 리전과 서비스 리소스 이름으로 필터링합니다. GKE는 [비용 할당](https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations)이 활성화되어야 합니다. 클러스터 이름·위치와 네임스페이스 레이블이 모두 일치하는 행만 포함하므로 공통 비용과 미할당 리소스는 제외됩니다.
- `--billing`은 비용이 발생할 수 있는 BigQuery 조회 작업을 실행합니다. [maximumBytesBilled](https://docs.cloud.google.com/bigquery/docs/reference/rest/v2/jobs/query)를 쿼리당 1 GiB로 제한합니다. 시간 초과 시 작업이 계속 실행될 수 있으므로 재시도 전에 이력을 확인합니다.
- 일별 비용은 청구 통화로 원가와 크레딧 금액을 합산합니다. 통화가 혼합된 결과와 불완전한 응답은 거부합니다. 비용 데이터는 지연 반영될 수 있습니다.

## 지표 해석과 검증

비용 반영 지연을 고려해 UTC 기준 당일과 전일을 제외합니다. 최근 7일과 직전 7일의 일별 비용을 비교하고 최근 7일의 시간별 사용률을 분석합니다. AWS와 GCP의 회계 기준이 다르므로 보고서에서 자동 환산하거나 합산하지 않습니다.

| 대상 | 서비스별 사용률의 계산 기준 |
|---|---|
| ECS | CloudWatch의 서비스별 시간 평균 168개 중 P95와 시간별 Maximum의 최댓값 |
| [Cloud Run](https://docs.cloud.google.com/monitoring/api/metrics_gcp_p_z) | 시간별 리비전 시계열의 분포 P95 중 최댓값을 선택한 뒤 주간 P95와 최댓값 계산 |
| [GKE](https://docs.cloud.google.com/monitoring/api/metrics_kubernetes) | 컨테이너별 요청량 대비 시간 평균 중 최댓값을 선택한 뒤 주간 P95와 최댓값 계산. 요청량을 초과하면 100% 이상 가능 |

관측된 시간만 정렬해 95% 순위의 올림값을 사용합니다. 168시간 전체의 지표가 있어도 개별 리비전이나 컨테이너의 관측 완전성은 보장되지 않습니다. 비가동 시간, 요청량 미설정과 모니터링 공백을 구분합니다. 용량 조정 전후에는 같은 워크로드의 요청량, 지연 시간, 오류율, 재시작 횟수를 함께 비교합니다.

## 파일과 자동화

`cce-finops/1` 입력은 최대 64 KiB입니다. 날짜는 UTC, 비용은 통화 단위의 백만분의 일, 사용률은 0.01% 단위입니다. 비용이 누락된 주는 합계와 증감을 계산하지 않습니다. 직전 주 합계가 0 이하면 증감률을 생략합니다. API 오류는 표준 오류와 비정상 종료로 전달합니다.

```sh
umask 077
cce-ops collect ecs -o service.finops.json
cce-ops --finops service.finops.json --format json -o service.ops.json
cce-ops --finops service.finops.json --format html -o service.ops.html
```

위 예시는 ECS를 한 번만 조회한 뒤 저장된 스냅샷으로 두 보고서를 생성합니다. 원격 리소스 식별자는 기본 출력에 포함되지 않습니다. 비용과 사용률도 내부 운영 정보이므로 승인된 환경에서만 보관합니다. `--finops`로 다시 분석할 때에는 `--format snapshot`으로 저장한 파일을 사용하세요. 종료 코드 0은 보고서 생성 성공을 뜻합니다. 누락된 지표와 잠정 비용은 별도로 검토합니다.

### 기존 Python 실행 명령 이전

기존 `python -m` 명령은 옵션을 검증한 뒤 Rust 실행 파일에 전달합니다. `CCE_OPS_BIN`에 신뢰하는 실행 파일의 절대 경로를 지정하거나 `PATH`에 `cce-ops`를 설치하세요. Python용 클라우드 SDK를 추가로 설치할 필요는 없습니다. 대상 환경 변수와 표준 출력의 `cce-finops/1` 스냅샷 형식은 유지됩니다. 신규 자동화에서 보고서 형식이나 출력 파일을 지정할 때는 아래 Rust 명령을 직접 사용하세요.

| 기존 호출 | Rust 호출 |
|---|---|
| `python -m CCE.ecs_finops` | `cce-ops collect ecs` |
| `python -m CCE.gcp_finops cloud-run` | `cce-ops collect cloud-run` |
| `python -m CCE.gcp_finops gke` | `cce-ops collect gke` |
