from __future__ import annotations

from typing import Any, Dict, List

from app.services.intelligence.analytics import get_business_metrics


def generate_insights(business_id: str) -> List[Dict[str, Any]]:
    metrics = get_business_metrics(business_id)
    insights: List[Dict[str, Any]] = []
    total_agreements = int(metrics.get("total_agreements", 0))
    performance = metrics.get("performance", {})
    stalled_rate = float(performance.get("negotiation_success_rate", 0.0))

    if total_agreements < 5:
        insights.append({"type": "growth", "message": "Agreement volume is still low. Improve lead qualification, response quality, and provider turnaround speed."})
    if stalled_rate < 0.5:
        insights.append({"type": "workflow", "message": "Negotiation success is low. Review stalled deals, sharpen the offer framing, and tighten provider turnaround."})
    return insights
