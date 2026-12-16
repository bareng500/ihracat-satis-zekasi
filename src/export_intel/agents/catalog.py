"""Yerleşik ajan kataloğu.

Bu modül içe aktarıldığında 20 ajanın tamamı ``@register`` dekoratörüyle kayıt defterine eklenir.
Yeni bir ajan eklemek için modülünü oluşturup aşağıdaki listeye ekleyin.
"""

from export_intel.agents import (  # noqa: F401 - kayıt yan etkisi için içe aktarılır
    anomaly_detection,
    churn_retention,
    competitor_intelligence,
    credit_risk,
    currency_risk,
    customer_profitability,
    customer_segmentation,
    demand_seasonality,
    executive_summary,
    export_incentives,
    growth_opportunity,
    inventory_supply,
    logistics_cost,
    market_country,
    pricing_strategy,
    product_profitability,
    sales_forecast,
    sales_performance,
    scenario_simulation,
    trade_compliance,
)

BUILTIN_AGENTS = (
    "sales_performance",
    "sales_forecast",
    "demand_seasonality",
    "product_profitability",
    "customer_profitability",
    "customer_segmentation",
    "market_country",
    "pricing_strategy",
    "currency_risk",
    "logistics_cost",
    "trade_compliance",
    "competitor_intelligence",
    "inventory_supply",
    "credit_risk",
    "churn_retention",
    "anomaly_detection",
    "export_incentives",
    "growth_opportunity",
    "scenario_simulation",
    "executive_summary",
)
