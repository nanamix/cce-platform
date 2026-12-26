import click

from .finops import run_collector


@click.command()
@click.option(
    "--cost-scope",
    type=click.Choice(["usage-only", "tag", "regional"]),
    default="usage-only",
    show_default=True,
    help="tag와 regional은 유료 Cost Explorer API를 호출합니다.",
)
@click.option(
    "--optimizer",
    "recommend",
    is_flag=True,
    help="Fargate용 Compute Optimizer 권고를 조회합니다.",
)
@click.option(
    "--savings-plans",
    "plans",
    is_flag=True,
    help="계정의 Savings Plans 이용률·충당률과 Compute 구매 권고를 조회합니다. 유료 API를 사용합니다.",
)
@click.option(
    "--target-coverage",
    "target",
    type=click.IntRange(1, 100),
    help="추가 충당 시나리오의 목표 비율(%)입니다. --savings-plans가 필요합니다.",
)
def main(cost_scope, recommend, plans, target):
    """Export utilization and cost aggregates for the selected ECS service as JSON.

    ECS FinOps Collector · 선택한 서비스의 사용률과 비용 집계를 JSON으로 출력합니다."""
    if target is not None and not plans:
        raise click.UsageError("--target-coverage는 --savings-plans와 함께 사용하세요.")
    args = ["ecs", "--cost-scope", cost_scope]
    if recommend:
        args.append("--optimizer")
    if plans:
        args.append("--savings-plans")
    if target is not None:
        args.extend(["--target-coverage", str(target)])
    run_collector(*args)


if __name__ == "__main__":
    main()
