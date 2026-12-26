# CCE Ops · 멀티클라우드 FinOps

ECS 서비스, Cloud Run 서비스 또는 GKE 네임스페이스의 비용 변동과 리소스 사용률을 분석합니다. 비용 조회는 선택 사항입니다. 기존 워크로드에도 사용할 수 있으며 CCE 웹 서버, DB와 Terraform 배포가 필요하지 않습니다.

![ECS 및 GCP FinOps Collector와 Rust 분석 흐름](docs/architecture/finops.png)

[Draw.io 원본](docs/architecture/finops.drawio) · [구성요소와 신뢰 경계](docs/architecture/README.md) · [운영 지표 분석](CCE-OPS.md)

## 로컬 분석

```sh
cargo build --release --locked
target/release/cce-ops --finops --demo
target/release/cce-ops --finops --demo --format html -o example.ops.html
```

내장 예시는 합성 데이터입니다. macOS에서는 [CCE Ops](CCE-OPS.md#mac에서-시작하기)의 **FinOps 예시** 또는 **FinOps 분석**을 선택합니다. 기존 운영 지표의 `--baseline`, `--check`, `--require-security-hub`는 FinOps에 적용하지 않습니다.

실제 분석에서는 승인된 환경에 필요한 Collector만 설치합니다. 자격증명은 기존 역할이나 승인된 인증 세션에서 사용합니다. 환경 파일은 저장소 외부에 보관하고 민감한 값은 `op://` 참조로 관리합니다. 별도 환경 파일을 사용하면 파이프 왼쪽의 Python 명령에만 `op run --env-file "$profile" --`을 적용합니다.

## AWS ECS

[소스](CCE/ecs_finops.py) · [ECS 사용률 정의](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service_utilization.html)

```sh
python -m pip install -r requirements.txt -r requirements-aws.txt
export CCE_ECS_ACCOUNT_ID=123456789012 CCE_ECS_REGION=ap-northeast-2
export CCE_ECS_CLUSTER=example-cluster CCE_ECS_SERVICE=example-web
set -o pipefail
python -m CCE.ecs_finops | target/release/cce-ops --finops -
```

- 기본 경로는 호출 계정을 검증한 후 `ecs:DescribeServices`와 `cloudwatch:GetMetricStatistics`를 사용합니다. 실행·목표 태스크 수는 조회 시점의 값입니다. Spot 전략은 설정 여부를 나타내며 실제 사용 비중은 포함하지 않습니다.
- `--cost-scope tag`는 지정한 비용 할당 태그의 합계를 조회합니다. [ECS 태그](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/ecs-using-tags.html)가 태스크에 전파되었는지, 비용 할당 태그가 활성화되었는지, 다른 서비스가 같은 값을 공유하는지 확인합니다. 이 저장소의 Terraform은 신규 태스크에 `CCEWorkload` 키와 환경 이름을 전파합니다. 기존 환경의 키와 값은 직접 지정합니다.
- `--cost-scope regional`은 지정 계정과 리전의 전체 ECS 비용을 조회합니다. 서비스별 보고서를 합산하면 동일 비용이 중복됩니다. ECS on EC2의 공유 호스트 비용 배분에는 별도의 CUR 분할 비용 할당 데이터가 필요합니다.
- 두 비용 옵션은 `ce:GetCostAndUsage`로 [일별 AmortizedCost](https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetCostAndUsage.html)를 조회합니다. [Cost Explorer API 요금](https://aws.amazon.com/aws-cost-management/aws-cost-explorer/pricing/)이 발생합니다. 호출당 최대 10페이지까지 처리합니다. 기본값 `usage-only`에서 `--savings-plans`를 생략하면 Cost Explorer를 호출하지 않습니다.
- Fargate의 `--optimizer`는 [Compute Optimizer 권고](https://docs.aws.amazon.com/compute-optimizer/latest/APIReference/API_GetECSServiceRecommendations.html)를 조회합니다. `compute-optimizer:GetECSServiceRecommendations` 권한과 기존 활성화가 필요합니다. 현재 태스크 정의와 일치하는 첫 번째 권고의 CPU·메모리 및 제공되는 경우 할인 반영 월 예상 절감액을 표시합니다. 절감 실적은 변경 후 비용으로 검증합니다.

```sh
export CCE_ECS_TAG_KEY=CCEWorkload CCE_ECS_TAG_VALUE=example-web
set -o pipefail
python -m CCE.ecs_finops --cost-scope tag --optimizer | \
  target/release/cce-ops --finops --format html -o ecs.ops.html -
```

### Savings Plans

앞에서 설정한 ECS 환경 변수를 사용합니다. `--savings-plans`는 유료 Cost Explorer API를 호출합니다. 추가로 필요한 읽기 권한은 `ce:GetSavingsPlansUtilization`, `ce:GetSavingsPlansCoverage`, `ce:GetSavingsPlansPurchaseRecommendation`입니다. `--target-coverage`에는 목표 충당률을 1~100 사이 정수로 입력합니다.

```sh
set -o pipefail
python -m CCE.ecs_finops --savings-plans --target-coverage 90 | \
  target/release/cce-ops --finops -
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

[소스](CCE/gcp_finops.py) · [애플리케이션 기본 사용자 인증 정보](https://cloud.google.com/docs/authentication/application-default-credentials)

기본 분석은 선택한 프로젝트의 Cloud Monitoring 시계열을 조회합니다. `monitoring.timeSeries.list` 권한과 해당 워크로드의 지표가 필요합니다. 위치에는 Cloud Run 리전 또는 GKE 클러스터의 실제 리전·영역을 지정합니다.

```sh
python -m pip install -r requirements.txt -r requirements-gcp.txt
export CCE_GCP_PROJECT=example-project CCE_GCP_LOCATION=asia-northeast3
export CCE_GCP_SERVICE=example-web
set -o pipefail
python -m CCE.gcp_finops cloud-run | target/release/cce-ops --finops -

export CCE_GCP_CLUSTER=example-cluster CCE_GCP_NAMESPACE=example-namespace
python -m CCE.gcp_finops gke | target/release/cce-ops --finops -
```

비용을 포함하려면 [Cloud Billing 상세 내보내기](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/detailed-usage)를 사용합니다. 쿼리 실행 프로젝트에서 `bigquery.jobs.create`, 대상 테이블에서 `bigquery.tables.getData` 등 조회 권한이 필요합니다. 결제 데이터셋 위치는 워크로드 위치와 다를 수 있습니다.

```sh
export CCE_GCP_BILLING_TABLE=billing-project.dataset.gcp_billing_export_resource_v1_XXXXXX_YYYYYY_ZZZZZZ
export CCE_GCP_BILLING_LOCATION=US
set -o pipefail
python -m CCE.gcp_finops cloud-run --billing | target/release/cce-ops --finops --format html -o run.ops.html -
python -m CCE.gcp_finops gke --billing | target/release/cce-ops --finops --format html -o gke.ops.html -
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
set -C
python -m CCE.ecs_finops > service.finops.json
target/release/cce-ops --finops service.finops.json --format json -o service.ops.json
```

원격 리소스 식별자는 기본 출력에 포함되지 않습니다. 비용과 사용률도 내부 운영 정보이므로 승인된 환경에서만 보관합니다. Rust 보고서의 `cce-finops-report/1`과 Collector의 입력 형식은 다릅니다. 종료 코드 0은 보고서 생성 성공을 뜻합니다. 누락된 지표와 잠정 비용은 별도로 검토합니다.
