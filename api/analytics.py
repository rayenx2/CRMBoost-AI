"""Analytics API Endpoints"""

from fastapi import APIRouter, Depends, Query, Request, HTTPException
from sqlalchemy import func, desc
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime, timedelta
from database.connection import get_db
from database.models import Deal, Contact, Customer, AgentLog, AgentEvent

router = APIRouter()


@router.get("/dashboard")
async def get_dashboard(db: Session = Depends(get_db)):
    """Get dashboard metrics"""

    total_leads = db.query(Contact).count()
    total_deals = db.query(Deal).count()
    total_customers = db.query(Customer).count()

    total_pipeline = db.query(Deal).filter(
        Deal.stage.in_(['prospecting', 'qualification', 'proposal', 'negotiation'])
    ).with_entities(func.sum(Deal.value)).scalar() or 0

    total_mrr = db.query(Customer).with_entities(
        func.sum(Customer.mrr)
    ).scalar() or 0

    return {
        "leads": {
            "total": total_leads,
            "qualified": db.query(Contact).filter(Contact.lead_status == 'qualified').count()
        },
        "deals": {
            "total": total_deals,
            "pipeline_value": float(total_pipeline)
        },
        "customers": {
            "total": total_customers,
            "mrr": float(total_mrr),
            "arr": float(total_mrr * 12)
        }
    }


@router.get("/pipeline")
async def get_pipeline_metrics(db: Session = Depends(get_db)):
    """Get pipeline breakdown by stage"""

    stages = ['prospecting', 'qualification', 'proposal', 'negotiation', 'closed_won', 'closed_lost']
    pipeline = {}

    for stage in stages:
        count = db.query(Deal).filter(Deal.stage == stage).count()
        value = db.query(Deal).filter(Deal.stage == stage).with_entities(
            func.sum(Deal.value)
        ).scalar() or 0

        pipeline[stage] = {
            "count": count,
            "value": float(value)
        }

    return pipeline


@router.get("/leads/stats")
async def get_lead_stats(db: Session = Depends(get_db)):
    """
    Lead scoring statistics — breakdown of lead score distribution
    and conversion rates by status.
    Added in Phase 4 by Rayen Lassoued.
    """
    total = db.query(Contact).count()

    score_buckets = {
        "hot_80_100": db.query(Contact).filter(Contact.lead_score >= 80).count(),
        "warm_60_79": db.query(Contact).filter(
            Contact.lead_score >= 60, Contact.lead_score < 80
        ).count(),
        "cold_40_59": db.query(Contact).filter(
            Contact.lead_score >= 40, Contact.lead_score < 60
        ).count(),
        "unscored_0_39": db.query(Contact).filter(Contact.lead_score < 40).count(),
    }

    avg_score = db.query(func.avg(Contact.lead_score)).scalar() or 0

    status_breakdown = {}
    for status in ['new', 'contacted', 'qualified', 'disqualified', 'nurture']:
        status_breakdown[status] = db.query(Contact).filter(
            Contact.lead_status == status
        ).count()

    return {
        "total_leads": total,
        "average_score": round(float(avg_score), 1),
        "score_distribution": score_buckets,
        "status_breakdown": status_breakdown,
        "qualification_rate": round(
            status_breakdown.get('qualified', 0) / max(total, 1) * 100, 1
        )
    }


@router.get("/agents/activity")
async def get_agent_activity(
    limit: int = Query(default=50, le=200, ge=1),
    agent_name: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """
    Agent activity log — shows what each AI agent has done and when.
    Useful for debugging, auditing, and showing interviewers what the agents did.
    Added in Phase 4 by Rayen Lassoued.
    """
    query = db.query(AgentLog)

    if agent_name:
        query = query.filter(AgentLog.agent_name == agent_name)

    logs = query.order_by(desc(AgentLog.created_at)).limit(limit).all()

    return {
        "count": len(logs),
        "logs": [
            {
                "id": str(log.id),
                "agent": log.agent_name,
                "activity_type": log.activity_type,
                "details": log.details,
                "timestamp": log.created_at.isoformat() if log.created_at else None
            }
            for log in logs
        ]
    }


@router.post("/agents/activity/{log_id}/retry")
async def retry_agent_action(log_id: str, request: Request, db: Session = Depends(get_db)):
    """
    Re-run the agent action behind a failed (activity_type='error') log entry.
    Lets a user look at what went wrong and ask the agent to try again,
    instead of the failure being invisible.
    """
    log = db.query(AgentLog).filter(AgentLog.id == log_id).first()
    if not log or log.activity_type != "error":
        raise HTTPException(status_code=404, detail="No retryable error found for that log id")

    retry_info = (log.details or {}).get("retry")
    if not retry_info:
        raise HTTPException(status_code=400, detail="This log entry has no retry information")

    orchestrator = request.app.state.orchestrator
    endpoint = retry_info.get("endpoint", "")

    if endpoint == "/api/agents/qualify-lead":
        result = await orchestrator.process_new_lead(retry_info.get("body", {}), db)
    elif endpoint == "/api/agents/analyze-email":
        result = await orchestrator.process_email(retry_info.get("body", {}), db)
    elif endpoint.startswith("/api/agents/analyze-deal/"):
        result = await orchestrator.analyze_deal(endpoint.rsplit("/", 1)[-1], db)
    elif endpoint.startswith("/api/agents/monitor-customer/"):
        result = await orchestrator.monitor_customer(endpoint.rsplit("/", 1)[-1], db)
    elif endpoint == "/api/agents/schedule-meeting":
        result = await orchestrator.schedule_meeting(retry_info.get("body", {}), db)
    else:
        raise HTTPException(status_code=400, detail=f"Unknown retry endpoint: {endpoint}")

    return {"status": "retried", "result": result}


@router.get("/agents/events")
async def get_agent_events(
    limit: int = Query(default=50, le=200, ge=1),
    unprocessed_only: bool = False,
    db: Session = Depends(get_db)
):
    """
    Agent event bus log — shows all inter-agent messages and events.
    Added in Phase 4 by Rayen Lassoued.
    """
    query = db.query(AgentEvent)

    if unprocessed_only:
        query = query.filter(AgentEvent.processed == False)  # noqa: E712

    events = query.order_by(desc(AgentEvent.created_at)).limit(limit).all()

    return {
        "count": len(events),
        "unprocessed": db.query(AgentEvent).filter(AgentEvent.processed == False).count(),  # noqa: E712
        "events": [
            {
                "id": str(e.id),
                "type": e.event_type,
                "from": e.source_agent,
                "to": e.target_agent,
                "processed": e.processed,
                "timestamp": e.created_at.isoformat() if e.created_at else None
            }
            for e in events
        ]
    }


@router.get("/metrics/summary")
async def get_metrics_summary(
    days: int = Query(default=30, le=365, ge=1),
    db: Session = Depends(get_db)
):
    """
    Time-windowed metrics summary.
    Returns leads, deals, and customer counts created in the last N days.
    Added in Phase 4 by Rayen Lassoued.
    """
    cutoff = datetime.utcnow() - timedelta(days=days)

    new_leads = db.query(Contact).filter(Contact.created_at >= cutoff).count()
    new_deals = db.query(Deal).filter(Deal.created_at >= cutoff).count()
    won_deals = db.query(Deal).filter(
        Deal.stage == 'closed_won',
        Deal.updated_at >= cutoff
    ).count()
    won_revenue = db.query(func.sum(Deal.value)).filter(
        Deal.stage == 'closed_won',
        Deal.updated_at >= cutoff
    ).scalar() or 0

    avg_health = db.query(func.avg(Customer.health_score)).scalar() or 0
    high_churn = db.query(Customer).filter(
        Customer.churn_risk.in_(['high', 'critical'])
    ).count()

    return {
        "period_days": days,
        "leads": {"new": new_leads},
        "deals": {
            "new": new_deals,
            "won": won_deals,
            "revenue_won": float(won_revenue)
        },
        "customers": {
            "avg_health_score": round(float(avg_health), 1),
            "high_churn_risk_count": high_churn
        }
    }
