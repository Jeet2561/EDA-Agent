"""Generate a realistic demo dataset with missing values, outliers, and churn signal."""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / "sample_data" / "ecommerce_customers.csv"
random.seed(42)

COUNTRIES = ["United States", "United Kingdom", "Germany", "France", "India", "Canada", "Brazil"]
SEGMENTS = ["Consumer", "SMB", "Enterprise"]
CHANNELS = ["Organic", "Paid Search", "Social", "Referral", "Email"]
WEIGHTS = [0.32, 0.27, 0.18, 0.13, 0.10]


def main() -> None:
    rows: list[dict[str, object]] = []
    start = date(2023, 1, 1)
    for index in range(600):
        segment = random.choices(SEGMENTS, weights=[0.62, 0.27, 0.11])[0]
        country = random.choice(COUNTRIES)
        channel = random.choices(CHANNELS, weights=WEIGHTS)[0]
        signup = start + timedelta(days=random.randint(0, 900))
        age = random.randint(19, 72)
        base_spend = {
            "Consumer": 85,
            "SMB": 320,
            "Enterprise": 1100,
        }[segment]
        monthly_spend = round(random.lognormvariate(0, 0.65) * base_spend, 2)
        orders = max(0, int(random.gauss(8 if segment == "Consumer" else 17, 6)))
        support_tickets = max(0, int(random.gauss(2.2, 2.0)))
        satisfaction = min(10, max(1, int(random.gauss(7.6, 1.5))))
        last_purchase = min(365, max(0, int(random.expovariate(1 / 55))))
        discount = round(max(0, min(45, random.gauss(11, 7))), 1)

        churn_probability = 0.08
        churn_probability += 0.28 if last_purchase > 120 else 0.0
        churn_probability += 0.12 if satisfaction <= 5 else 0.0
        churn_probability += 0.08 if support_tickets >= 5 else 0.0
        churn_probability -= 0.05 if segment == "Enterprise" else 0.0
        churned = int(random.random() < max(0.02, min(0.92, churn_probability)))

        # A few deliberate data-quality problems.
        if random.random() < 0.055:
            age_value: object = ""
        else:
            age_value = age
        if random.random() < 0.075:
            spend_value: object = ""
        else:
            spend_value = monthly_spend
        if random.random() < 0.04:
            satisfaction_value: object = ""
        else:
            satisfaction_value = satisfaction
        if random.random() < 0.025:
            country_value: object = ""
        else:
            country_value = country

        # A handful of extreme spenders so outlier analysis has something to find.
        if random.random() < 0.015:
            spend_value = round(float(spend_value or monthly_spend) * 9.5, 2)

        rows.append(
            {
                "customer_id": f"C{10000 + index}",
                "signup_date": signup.isoformat(),
                "age": age_value,
                "country": country_value,
                "segment": segment,
                "acquisition_channel": channel,
                "monthly_spend": spend_value,
                "orders": orders,
                "support_tickets": support_tickets,
                "satisfaction_score": satisfaction_value,
                "discount_pct": discount,
                "days_since_last_purchase": last_purchase,
                "churned": churned,
            }
        )

    # Add a few exact duplicates to exercise the quality checks.
    rows.extend(rows[:7])
    random.shuffle(rows)

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows):,} rows to {OUTPUT}")


if __name__ == "__main__":
    main()
