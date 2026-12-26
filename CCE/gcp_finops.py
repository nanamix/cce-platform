import click

from .finops import run_collector


@click.command()
@click.argument("platform", type=click.Choice(["cloud-run", "gke"]))
@click.option(
    "--billing",
    "include_cost",
    is_flag=True,
    help="BigQuery 상세 결제 내보내기를 조회합니다. 쿼리별 처리 한도 1 GiB.",
)
def main(platform, include_cost):
    """Analyze a Cloud Run service or a GKE namespace.

    GCP FinOps Collector · Cloud Run 서비스 또는 GKE 네임스페이스를 분석합니다."""
    run_collector(platform, *(["--billing"] if include_cost else []))


if __name__ == "__main__":
    main()
