"""Agent Orchestrator - Coordinates all AI agents"""

from typing import Dict, Any
from sqlalchemy.orm import Session
import asyncio
import os
import redis.asyncio as aioredis

from agents import (
    LeadQualificationAgent,
    EmailIntelligenceAgent,
    SalesPipelineAgent,
    CustomerSuccessAgent,
    MeetingSchedulerAgent,
    AnalyticsAgent
)


class AgentOrchestrator:
    """
    Central orchestrator that coordinates all AI agents
    Manages agent communication, task routing, and workflows
    """

    def __init__(self):
        # Initialize LLM (placeholder - use actual LLM client)
        self.llm = self._init_llm()

        # Async Redis client for agent pub/sub and state cache (agent_logs
        # audit trail is persisted separately in Postgres via self._log)
        self.redis = aioredis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))

        # Initialize all agents
        self.lead_agent = LeadQualificationAgent(llm=self.llm, redis_client=self.redis)
        self.email_agent = EmailIntelligenceAgent(llm=self.llm, redis_client=self.redis)
        self.sales_agent = SalesPipelineAgent(llm=self.llm, redis_client=self.redis)
        self.success_agent = CustomerSuccessAgent(llm=self.llm, redis_client=self.redis)
        self.meeting_agent = MeetingSchedulerAgent(llm=self.llm, redis_client=self.redis)
        self.analytics_agent = AnalyticsAgent(llm=self.llm, redis_client=self.redis)

        self.agents = {
            "lead_qualification": self.lead_agent,
            "email_intelligence": self.email_agent,
            "sales_pipeline": self.sales_agent,
            "customer_success": self.success_agent,
            "meeting_scheduler": self.meeting_agent,
            "analytics": self.analytics_agent
        }

    @staticmethod
    def _clean_key(raw: str, placeholders: tuple) -> str:
        """Reject empty/placeholder env values so a naive `cp .env.example .env`
        can't silently route every agent call into an unhandled 401."""
        key = (raw or "").strip()
        if "..." in key or key.lower() in placeholders:
            return ""
        return key

    def _make_openai_compatible_llm(self, api_key: str, base_url: str, model: str):
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=api_key, base_url=base_url)

        class OpenAICompatibleLLM:
            async def agenerate(self, prompts):
                completion = await client.chat.completions.create(
                    model=model,
                    messages=[{"role": "user", "content": prompts[0]}],
                    temperature=0.3,
                )
                text = completion.choices[0].message.content or ""

                class Generation:
                    def __init__(self, text):
                        self.text = text

                class Generations:
                    def __init__(self, text):
                        self.generations = [[Generation(text)]]

                return Generations(text)

        return OpenAICompatibleLLM()

    def _init_llm(self):
        """
        Initialize the LLM client. Tries Groq first (fast free tier), then
        OpenRouter, then falls back to a deterministic mock so the whole
        system still runs with zero API keys configured.
        """
        groq_key = self._clean_key(os.environ.get("GROQ_API_KEY", ""), ("", "gsk_...", "your-api-key-here"))
        if groq_key:
            return self._make_openai_compatible_llm(
                api_key=groq_key,
                base_url=os.environ.get("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
                model=os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile"),
            )

        openrouter_key = self._clean_key(
            os.environ.get("OPENROUTER_API_KEY", ""), ("", "sk-or-...", "your-api-key-here")
        )
        if openrouter_key:
            return self._make_openai_compatible_llm(
                api_key=openrouter_key,
                base_url=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
                model=os.environ.get("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
            )

        # No API key configured — deterministic mock keeps every agent runnable.
        class MockLLM:
            async def agenerate(self, prompts):
                class Generation:
                    def __init__(self):
                        self.text = "Mock LLM response"
                class Generations:
                    def __init__(self):
                        self.generations = [[Generation()]]
                return Generations()

        return MockLLM()

    def get_agent_status(self) -> Dict[str, str]:
        """Get status of all agents"""
        return {
            name: "active" for name in self.agents.keys()
        }

    def _log(self, db: Session, agent_name: str, activity_type: str, details: Dict[str, Any]):
        """
        Persist an agent action to the audit trail (agent_logs table).
        Rolls back first: if this is called from an except block after a DB
        error (e.g. a bad UUID), Postgres has the transaction in an aborted
        state and this INSERT would itself raise — silently hiding the very
        error we're trying to make visible.
        """
        from database.models import AgentLog
        db.rollback()
        db.add(AgentLog(agent_name=agent_name, activity_type=activity_type, details=details))
        db.commit()

    def _emit_event(
        self,
        db: Session,
        event_type: str,
        source_agent: str,
        target_agent: str,
        payload: Dict[str, Any],
        processed: bool = False,
    ):
        """
        Persist a real inter-agent handoff to the agent_events table.
        processed=True means the target agent was actually invoked as part
        of this same call — not just queued for later.
        """
        from database.models import AgentEvent
        db.add(AgentEvent(
            event_type=event_type,
            source_agent=source_agent,
            target_agent=target_agent,
            payload=payload,
            processed=processed,
        ))
        db.commit()

    def _save_meeting(self, db: Session, meeting_result: Dict[str, Any]):
        """
        Persist a MeetingSchedulerAgent result as a real Meeting row. Used by
        every code path that invokes the meeting agent — calling the agent
        without this would leave the meeting existing only in memory, never
        visible in /api/meetings or the dashboard.
        """
        from database.models import Meeting
        meeting = Meeting(
            title=meeting_result.get("subject") or "Untitled meeting",
            meeting_type=meeting_result.get("type"),
            scheduled_at=meeting_result.get("scheduled_time"),
            duration_minutes=meeting_result.get("duration_minutes"),
            attendees=meeting_result.get("attendees"),
            agenda=meeting_result.get("agenda"),
            prep_materials=meeting_result.get("prep_materials"),
            status="scheduled"
        )
        db.add(meeting)
        db.commit()
        self._log(db, "MeetingSchedulerAgent", "meeting_scheduled", {
            "title": meeting.title,
            "scheduled_at": str(meeting.scheduled_at)
        })
        return meeting

    # ========================================================================
    # WORKFLOW: New Lead Processing
    # ========================================================================

    async def process_new_lead(self, lead_data: Dict[str, Any], db: Session):
        """
        Complete workflow for processing a new lead:
        1. Lead Qualification Agent scores and enriches
        2. Email Intelligence Agent drafts welcome email
        3. Meeting Scheduler Agent proposes meeting times
        """
        try:
            return await self._process_new_lead(lead_data, db)
        except Exception as exc:
            self._log(db, "LeadQualificationAgent", "error", {
                "error": str(exc), "retry": {"endpoint": "/api/agents/qualify-lead", "body": lead_data}
            })
            return {"status": "failed", "error": str(exc)}

    async def _process_new_lead(self, lead_data: Dict[str, Any], db: Session):
        # Step 1: Qualify lead
        qualification_result = await self.lead_agent.execute({
            "lead_data": lead_data
        })
        score = qualification_result.get("score", 0)

        # lead_status tracks CRM lifecycle state (new/contacted/qualified/...);
        # the agent's sales-team routing decision is a separate concept and is
        # kept inside enrichment_data instead of overwriting lead_status.
        enriched_data = qualification_result.get("enriched_data") or {}
        enriched_data["routing"] = qualification_result.get("routing")
        enriched_data["signals"] = qualification_result.get("signals")

        # Save to database
        from database.models import Contact
        contact = Contact(
            email=lead_data.get("email"),
            first_name=lead_data.get("first_name"),
            last_name=lead_data.get("last_name"),
            job_title=lead_data.get("job_title"),
            lead_score=score,
            lead_status="qualified" if score >= 70 else "new",
            lead_source=lead_data.get("source"),
            enrichment_data=enriched_data
        )
        db.add(contact)
        db.commit()

        self._log(db, "LeadQualificationAgent", "lead_qualified", {
            "email": lead_data.get("email"),
            "score": score,
            "routing": qualification_result.get("routing")
        })

        # Step 2: Draft welcome email (if high score)
        if score >= 70:
            email_task = {
                "email_data": {
                    "from": lead_data.get("email"),
                    "body": f"New high-value lead: {lead_data.get('first_name')}",
                    "subject": "Welcome"
                }
            }
            await self.email_agent.execute(email_task)
            self._emit_event(
                db, "welcome_email_triggered", "LeadQualificationAgent", "EmailIntelligenceAgent",
                {"email": lead_data.get("email"), "score": score}, processed=True
            )

        # Step 3: Suggest meeting (if very high score)
        if score >= 80:
            meeting_task = {
                "action": "suggest_times",
                "attendees": [lead_data.get("email")],
                "duration": 30
            }
            await self.meeting_agent.execute(meeting_task)
            self._emit_event(
                db, "meeting_suggested", "LeadQualificationAgent", "MeetingSchedulerAgent",
                {"email": lead_data.get("email"), "score": score}, processed=True
            )

        return qualification_result

    # ========================================================================
    # WORKFLOW: Email Processing
    # ========================================================================

    async def process_email(self, email_data: Dict[str, Any], db: Session):
        """
        Process incoming email:
        1. Email Intelligence Agent analyzes sentiment and drafts response
        2. If negative sentiment, alert Customer Success
        3. Create activity record
        """
        try:
            return await self._process_email(email_data, db)
        except Exception as exc:
            self._log(db, "EmailIntelligenceAgent", "error", {
                "error": str(exc), "retry": {"endpoint": "/api/agents/analyze-email", "body": email_data}
            })
            return {"status": "failed", "error": str(exc)}

    async def _process_email(self, email_data: Dict[str, Any], db: Session):
        # Analyze email
        analysis_result = await self.email_agent.execute({
            "email_data": email_data
        })

        # Save to database
        from database.models import Email
        email = Email(
            from_email=email_data.get("from"),
            to_email=email_data.get("to"),
            subject=email_data.get("subject"),
            body=email_data.get("body"),
            direction="inbound",
            sentiment=analysis_result.get("sentiment", {}).get("label"),
            sentiment_score=analysis_result.get("sentiment", {}).get("score"),
            category=analysis_result.get("category"),
            priority=analysis_result.get("priority"),
            draft_response=analysis_result.get("draft_response")
        )
        db.add(email)
        db.commit()

        self._log(db, "EmailIntelligenceAgent", "email_analyzed", {
            "from": email_data.get("from"),
            "sentiment": analysis_result.get("sentiment"),
            "priority": analysis_result.get("priority")
        })

        # If negative, alert customer success — queued, not yet acted on
        # automatically (no automated retention action exists for this event
        # today, so it's honestly left unprocessed for a human to pick up).
        if analysis_result.get("sentiment", {}).get("score", 5) <= 3:
            print(f"ALERT: Negative email from {email_data.get('from')}")
            self._emit_event(
                db, "negative_sentiment_alert", "EmailIntelligenceAgent", "CustomerSuccessAgent",
                {"from": email_data.get("from"), "sentiment": analysis_result.get("sentiment")},
                processed=False
            )

        return analysis_result

    # ========================================================================
    # WORKFLOW: Deal Analysis
    # ========================================================================

    async def analyze_deal(self, deal_id: str, db: Session):
        """
        Analyze deal health:
        1. Sales Pipeline Agent assesses health and risk
        2. If stalled, Meeting Scheduler suggests follow-up
        3. Update deal record with insights
        """
        try:
            return await self._analyze_deal(deal_id, db)
        except Exception as exc:
            self._log(db, "SalesPipelineAgent", "error", {
                "error": str(exc), "retry": {"endpoint": f"/api/agents/analyze-deal/{deal_id}"}
            })
            return {"status": "failed", "error": str(exc)}

    async def _analyze_deal(self, deal_id: str, db: Session):
        # Look up the real deal first so the agent reasons over actual data
        # instead of its internal hardcoded placeholder.
        from database.models import Deal
        from datetime import datetime
        deal = db.query(Deal).filter(Deal.id == deal_id).first()

        deal_data = None
        if deal:
            now = datetime.utcnow()
            days_in_stage = (now - deal.stage_changed_at).days if deal.stage_changed_at else 0
            last_contact_days_ago = (now - deal.updated_at).days if deal.updated_at else 0
            deal_data = {
                "id": str(deal.id),
                "value": deal.value,
                "stage": deal.stage,
                "days_in_stage": days_in_stage,
                "last_contact_days_ago": last_contact_days_ago,
                "engagement_level": "medium",
                "decision_maker_engaged": True,
                "competitor_activity": "low",
                "budget_confirmed": True,
                "timeline_confirmed": deal.probability >= 50 if deal.probability is not None else False,
                "age_days": (now - deal.created_at).days if deal.created_at else 0,
            }

        # Analyze deal
        analysis_result = await self.sales_agent.execute({
            "deal_id": deal_id,
            "action": "analyze",
            "deal_data": deal_data
        })

        # Update deal in database
        if deal:
            deal.health_score = analysis_result.get("health_score", 50)
            deal.is_stalled = analysis_result.get("is_stalled", False)
            deal.risk_factors = analysis_result.get("risk_factors", [])
            db.commit()

        self._log(db, "SalesPipelineAgent", "deal_analyzed", {
            "deal_id": deal_id,
            "health_score": analysis_result.get("health_score"),
            "is_stalled": analysis_result.get("is_stalled")
        })

        # If stalled, schedule follow-up
        if analysis_result.get("is_stalled"):
            meeting_task = {
                "action": "schedule",
                "meeting_type": "follow_up",
                "attendees": [deal.contact.email] if deal.contact else [],
                "subject": f"Follow-up: {deal.name}"
            }
            meeting_result = await self.meeting_agent.execute(meeting_task)
            self._save_meeting(db, meeting_result)
            self._emit_event(
                db, "follow_up_needed", "SalesPipelineAgent", "MeetingSchedulerAgent",
                {"deal_id": deal_id, "health_score": analysis_result.get("health_score")},
                processed=True
            )

        return analysis_result

    # ========================================================================
    # WORKFLOW: Customer Health Monitoring
    # ========================================================================

    async def monitor_customer(self, customer_id: str, db: Session):
        """
        Monitor customer health:
        1. Customer Success Agent calculates health score
        2. If churn risk, trigger retention workflow
        3. Identify upsell opportunities
        """
        try:
            return await self._monitor_customer(customer_id, db)
        except Exception as exc:
            self._log(db, "CustomerSuccessAgent", "error", {
                "error": str(exc), "retry": {"endpoint": f"/api/agents/monitor-customer/{customer_id}"}
            })
            return {"status": "failed", "error": str(exc)}

    async def _monitor_customer(self, customer_id: str, db: Session):
        # Look up the real customer first so the agent reasons over actual
        # data instead of its internal hardcoded placeholder.
        from database.models import Customer
        from datetime import datetime
        customer = db.query(Customer).filter(Customer.id == customer_id).first()

        customer_data = None
        if customer:
            now = datetime.utcnow()
            customer_data = {
                "id": str(customer.id),
                "plan": customer.plan,
                "mrr": customer.mrr,
                "logins_per_week": customer.logins_per_week,
                "features_used": customer.features_used,
                "total_features": customer.total_features,
                "daily_active_users": customer.daily_active_users,
                "license_usage_percent": customer.license_usage_percent,
                "days_since_login": (now - customer.last_login_at).days if customer.last_login_at else 999,
                "support_tickets_30d": customer.support_tickets_30d,
                "critical_tickets": customer.critical_tickets_open,
                "avg_resolution_hours": customer.avg_resolution_hours,
                "csat_score": customer.csat_score,
                "days_since_payment": (now - customer.last_payment_at).days if customer.last_payment_at else 0,
                "payment_delays": customer.payment_delays,
            }

        # Monitor customer
        monitoring_result = await self.success_agent.execute({
            "customer_id": customer_id,
            "action": "monitor",
            "customer_data": customer_data
        })

        # Update customer in database
        if customer:
            customer.health_score = monitoring_result.get("health_score", 50)
            customer.churn_risk = monitoring_result.get("churn_risk", {}).get("level", "low")
            customer.churn_probability = monitoring_result.get("churn_risk", {}).get("probability", 0)
            db.commit()

        self._log(db, "CustomerSuccessAgent", "customer_monitored", {
            "customer_id": customer_id,
            "health_score": monitoring_result.get("health_score"),
            "churn_risk": monitoring_result.get("churn_risk")
        })

        # If high churn risk, alert team — queued for human follow-up, no
        # automated retention action exists yet so this stays unprocessed.
        if monitoring_result.get("churn_risk", {}).get("level") in ["high", "critical"]:
            print(f"ALERT: High churn risk for customer {customer_id}")
            self._emit_event(
                db, "churn_risk_alert", "CustomerSuccessAgent", None,
                {"customer_id": customer_id, "churn_risk": monitoring_result.get("churn_risk")},
                processed=False
            )

        return monitoring_result

    # ========================================================================
    # WORKFLOW: Meeting Scheduling
    # ========================================================================

    async def schedule_meeting(self, meeting_request: Dict[str, Any], db: Session):
        """
        Schedule meeting:
        1. Meeting Scheduler finds available times
        2. Creates meeting record
        3. Generates prep materials
        """
        try:
            return await self._schedule_meeting(meeting_request, db)
        except Exception as exc:
            self._log(db, "MeetingSchedulerAgent", "error", {
                "error": str(exc), "retry": {"endpoint": "/api/agents/schedule-meeting", "body": meeting_request}
            })
            return {"status": "failed", "error": str(exc)}

    async def _schedule_meeting(self, meeting_request: Dict[str, Any], db: Session):
        # Schedule meeting
        meeting_result = await self.meeting_agent.execute({
            "action": "schedule",
            **meeting_request
        })
        self._save_meeting(db, meeting_result)
        return meeting_result

    # ========================================================================
    # WORKFLOW: Analytics Dashboard
    # ========================================================================

    async def generate_dashboard(self, category: str, db: Session):
        """
        Generate analytics dashboard:
        1. Analytics Agent collects metrics
        2. Calculates KPIs
        3. Generates insights
        """

        dashboard = await self.analytics_agent.execute({
            "action": "dashboard",
            "category": category,
            "db": db
        })

        return dashboard

    # ========================================================================
    # AUTOMATED WORKFLOWS (Run Periodically)
    # ========================================================================

    async def run_daily_workflows(self, db: Session) -> Dict[str, Any]:
        """
        Run the full sales workflow across every active deal and customer in
        one pass — the orchestrated equivalent of clicking "Analyze" on each
        deal and "Monitor" on each customer individually, but automatic.
        Returns a plain summary a non-developer can read, not raw agent dumps.
        """
        from database.models import Deal, Customer

        active_deals = db.query(Deal).filter(
            Deal.stage.in_(['prospecting', 'qualification', 'proposal', 'negotiation'])
        ).all()

        deals_stalled = 0
        deal_errors = 0
        for deal in active_deals:
            result = await self.analyze_deal(str(deal.id), db)
            if result.get("status") == "failed":
                deal_errors += 1
            elif result.get("is_stalled"):
                deals_stalled += 1

        customers = db.query(Customer).all()
        customers_at_risk = 0
        customer_errors = 0
        for customer in customers:
            result = await self.monitor_customer(str(customer.id), db)
            if result.get("status") == "failed":
                customer_errors += 1
            elif result.get("churn_risk", {}).get("level") in ("high", "critical"):
                customers_at_risk += 1

        self._log(db, "AgentOrchestrator", "daily_workflow_completed", {
            "deals_analyzed": len(active_deals),
            "deals_stalled": deals_stalled,
            "customers_monitored": len(customers),
            "customers_at_risk": customers_at_risk,
        })

        return {
            "deals_analyzed": len(active_deals),
            "deals_stalled": deals_stalled,
            "deal_errors": deal_errors,
            "customers_monitored": len(customers),
            "customers_at_risk": customers_at_risk,
            "customer_errors": customer_errors,
        }

    async def run_weekly_workflows(self, db: Session):
        """Run weekly automated workflows"""

        # Generate executive report
        report = await self.analytics_agent.execute({
            "action": "report",
            "report_type": "monthly_executive"
        })

        # Analyze pipeline health
        pipeline_health = await self.analytics_agent.execute({
            "action": "report",
            "report_type": "pipeline_health"
        })

        print("Weekly workflows completed")
