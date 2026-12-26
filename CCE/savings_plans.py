"""Read-only, account-scoped Cost Explorer metrics. No resource identifiers exported.

계정 범위의 Cost Explorer 지표를 읽기 전용으로 조회하며 리소스 식별자를 내보내지 않는다."""

from datetime import UTC, datetime
from decimal import Decimal

from .finops import DAY, require, scaled

RECOMMENDATION = {
    "AccountScope": "LINKED",
    "SavingsPlansType": "COMPUTE_SP",
    "TermInYears": "ONE_YEAR",
    "PaymentOption": "NO_UPFRONT",
    "LookbackPeriodInDays": "THIRTY_DAYS",
}


def amount(value):
    number = Decimal(str(value))
    require(number.is_finite() and 0 <= number <= 10**9)
    return number


def coverage(ce, query, end):
    expected = {
        ((end - i * DAY).isoformat(), (end - (i - 1) * DAY).isoformat())
        for i in range(1, 8)
    }
    request = dict(query)
    covered = demand = Decimal(0)
    for _ in range(10):
        response = ce.get_savings_plans_coverage(**request)
        for row in response["SavingsPlansCoverages"]:
            period = row["TimePeriod"]
            key = (period["Start"], period["End"])
            require(key in expected)
            expected.remove(key)
            data = row["Coverage"]
            covered += amount(data["SpendCoveredBySavingsPlans"])
            demand += amount(data["OnDemandCost"])
        if not response.get("NextToken"):
            if expected:
                return None
            return {
                "covered_micro": scaled(covered, 10**6),
                "on_demand_micro": scaled(demand, 10**6),
            }
        request["NextToken"] = response["NextToken"]
    raise ValueError("incomplete coverage")


def purchase(ce, scope, account):
    response = ce.get_savings_plans_purchase_recommendation(
        Filter=scope, **RECOMMENDATION
    )
    require(not response.get("NextPageToken"))
    rec = response["SavingsPlansPurchaseRecommendation"]
    details = rec.get("SavingsPlansPurchaseRecommendationDetails", [])
    require(isinstance(details, list))
    if not details:
        return None
    # A linked account has one Compute SP decision. Never combine alternatives.
    # 연결 계정의 Compute SP 권고는 한 건으로 처리하고 여러 대안을 합산하지 않는다.
    (row,) = details
    require(all(rec[k] == v for k, v in RECOMMENDATION.items()))
    require(row["AccountId"] == account and row["CurrencyCode"] == "USD")
    generated = datetime.fromisoformat(response["Metadata"]["GenerationTimestamp"])
    require(generated.tzinfo is not None)
    before = amount(row["EstimatedOnDemandCostWithCurrentCommitment"])
    after = amount(row["EstimatedOnDemandCost"])
    require(after <= before)
    return {
        "generated": generated.astimezone(UTC).date().isoformat(),
        "hourly_micro": scaled(row["HourlyCommitmentToPurchase"], 10**6),
        "before_micro": scaled(before, 10**6),
        "after_micro": scaled(after, 10**6),
    }


def collect(ce, account, end, target):
    scope = {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account]}}
    query = {
        "TimePeriod": {"Start": (end - 7 * DAY).isoformat(), "End": end.isoformat()},
        "Granularity": "DAILY",
        "Filter": scope,
    }
    response = ce.get_savings_plans_utilization(**query)
    usage = response.get("Total", {}).get("Utilization")
    commitment = None
    if usage:
        used = amount(usage["UsedCommitment"])
        total = amount(usage["TotalCommitment"])
        require(used <= total)
        commitment = {
            "used_micro": scaled(used, 10**6),
            "total_micro": scaled(total, 10**6),
        }
    return {
        "commitment": commitment,
        "coverage": coverage(ce, query, end),
        "target_percent": target,
        "purchase": purchase(ce, scope, account),
    }
