"""The figures of the dashboard, counted from calls, leads, the CRM timeline, confirmed
outcomes and the measurements of the voice engine. Nothing is stored twice.

What each user may see is decided by `app.crm.service.visible`, as in the CRM.
Definitions are in docs/ANALYTICS.md."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import ColumnElement, Float, Select, and_, case, cast, exists, func, literal_column, or_, select, text
from sqlalchemy import Text as text_type
from sqlalchemy.orm import Session

from app.analytics.filters import AnalyticsQuery, Bucket, LeadsQuery, Range, Window, buckets, resolve
from app.analytics.schemas import (
    AgentAnalytics,
    AgentPoint,
    CallAnalytics,
    CallPoint,
    Choice,
    Count,
    FilterChoices,
    Funnel,
    FunnelStage,
    LeadAnalytics,
    Metric,
    Money,
    Overview,
    PeriodRead,
    ProductRow,
    SalesAnalytics,
    SalesPoint,
    Timing,
)
from app.core.config import Settings
from app.crm.service import is_admin, matches, read_lead, visible
from app.models import (
    Activity,
    ActivityKind,
    Call,
    CallDirection,
    CallStatus,
    ConversationEvent,
    ConversationMessage,
    Customer,
    HandoffStatus,
    Lead,
    LeadAssessment,
    MessageRole,
    OutcomeType,
    PipelineStatus,
    Product,
    SalesOutcome,
    User,
)

STAGES = ("new", "contacted", "interested", "qualified", "converted")
P = PipelineStatus
# A status counts only while the lead has not been set back below it (a corrected mistake).
_STILL = {
    P.INTERESTED: (P.INTERESTED, P.FOLLOW_UP, P.QUALIFIED, P.CONVERTED, P.LOST),
    P.QUALIFIED: (P.QUALIFIED, P.FOLLOW_UP, P.CONVERTED, P.LOST),
    P.CONVERTED: (P.CONVERTED,),
    P.LOST: (P.LOST,),
}
# Calls that the AI could not finish for a technical reason.
_BROKEN = ("audio_failed", "interrupted", "server_shutdown", "provider_disconnected")

_to = Activity.data["to"].astext
_answered = and_(Call.answered_at.is_not(None), Call.status != CallStatus.FAILED)
_unanswered = and_(Call.answered_at.is_(None), Call.status != CallStatus.FAILED)
_KINDS: dict[str, ColumnElement[bool]] = {  # every call is exactly one of these
    "answered": _answered,
    "missed": and_(_unanswered, Call.direction == CallDirection.INBOUND),
    "not_reached": and_(_unanswered, Call.direction == CallDirection.OUTBOUND),
    "failed": Call.status == CallStatus.FAILED,
}


def percent(part: float, whole: float) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _round(value: Any, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


class Analytics:
    """The figures for one user and one set of filters."""

    def __init__(self, db: Session, user: User, query: AnalyticsQuery, settings: Settings, now: datetime | None = None) -> None:
        self.db, self.user, self.query = db, user, query
        self.range: Range = resolve(query, settings.telephony_timezone, now)
        # Set by a report that needs other buckets than the days of the period.
        self.days = (self.range.first, self.range.last)

    def period(self) -> PeriodRead:
        r = self.range
        return PeriodRead(
            first_day=r.first, last_day=r.last, previous_from=r.before.start, previous_to=r.before.end, timezone=r.tz,
            generated_at=datetime.now(UTC),
        )

    # --- what the filters and the user's rights leave ----------------------------------------

    def _lead_filters(self, w: Window) -> list[ColumnElement[bool]]:
        q, out = self.query, []
        if q.lead_status is not None:
            out.append(Lead.pipeline_status == q.lead_status)
        if q.product_id is not None:
            talked = exists().where(
                Activity.lead_id == Lead.id, Activity.kind == ActivityKind.PRODUCT_INTEREST,
                Activity.data["product_id"].astext == str(q.product_id),
            )
            out.append(or_(Lead.product_id == q.product_id, talked.correlate(Lead)))
        if q.call_outcome is not None:
            out.append(
                exists().where(Call.lead_id == Lead.id, Call.result == q.call_outcome, *self._within(Call.started_at, w)).correlate(Lead)
            )
        return out

    @staticmethod
    def _within(column: Any, w: Window) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
        return column >= w.start, column < w.end

    def _leads(self, stmt: Select[Any], w: Window) -> Select[Any]:
        """`stmt` selects from `leads`; only leads of a customer count, as in the CRM."""
        return stmt.join(Customer, Customer.id == Lead.customer_id).where(visible(self.user), *self._lead_filters(w))

    def _calls(self, stmt: Select[Any], w: Window) -> Select[Any]:
        q = self.query
        seen = visible(self.user)
        if is_admin(self.user):  # hidden numbers and erased customers
            seen = or_(seen, and_(Call.customer_id.is_(None), Call.organization_id == self.user.organization_id))
        stmt = stmt.outerjoin(Customer, Customer.id == Call.customer_id).where(
            # The second condition follows from the first, but only it can use the index.
            seen, Call.organization_id == self.user.organization_id, Call.ended_at.is_not(None), *self._within(Call.started_at, w)
        )
        if q.call_outcome is not None:
            stmt = stmt.where(Call.result == q.call_outcome)
        if q.product_id is not None or q.lead_status is not None:
            stmt = stmt.where(exists().where(Lead.id == Call.lead_id, *self._lead_filters(w)).correlate(Call))
        return stmt

    def _customers(self, w: Window) -> int:
        q = self.query
        stmt = select(func.count()).select_from(Customer).where(visible(self.user), Customer.created_at < w.end)
        if q.product_id is not None or q.lead_status is not None:
            stmt = stmt.where(exists().where(Lead.customer_id == Customer.id, *self._lead_filters(w)).correlate(Customer))
        elif q.call_outcome is not None:
            stmt = stmt.where(
                exists().where(Call.customer_id == Customer.id, Call.result == q.call_outcome, *self._within(Call.started_at, w))
                .correlate(Customer)
            )
        return self.db.scalar(stmt) or 0

    def _outcomes(self, stmt: Select[Any], w: Window) -> Select[Any]:
        """`stmt` selects from `sales_outcomes`: facts reported by a person or an order system."""
        q = self.query
        seen = visible(self.user)
        if is_admin(self.user):  # the customer was erased, the sale still took place
            seen = or_(seen, and_(SalesOutcome.lead_id.is_(None), SalesOutcome.organization_id == self.user.organization_id))
        stmt = (
            stmt.outerjoin(Lead, Lead.id == SalesOutcome.lead_id).outerjoin(Customer, Customer.id == Lead.customer_id)
            .where(seen, *self._within(SalesOutcome.occurred_at, w))
        )
        if q.product_id is not None:
            stmt = stmt.where(func.coalesce(SalesOutcome.product_id, Lead.product_id) == q.product_id)
        if q.lead_status is not None:
            stmt = stmt.where(Lead.pipeline_status == q.lead_status)
        if q.call_outcome is not None:
            stmt = stmt.where(
                exists().where(Call.lead_id == Lead.id, Call.result == q.call_outcome, *self._within(Call.started_at, w)).correlate(Lead)
            )
        return stmt

    def _bucket(self, column: Any, size: Bucket) -> Any:
        # Constants, not parameters: GROUP BY must see the same expression. `tz` is a checked setting.
        tz = literal_column("'" + self.range.tz.replace("'", "") + "'")
        return func.date_trunc(literal_column(f"'{size}'"), func.timezone(tz, column)).label("bucket")

    def _grouped(self, stmt: Select[Any], size: Bucket | None) -> list[tuple[date | None, Any]]:
        if size is None:
            return [(None, self.db.execute(stmt).one())]
        return [(row.bucket.date(), row) for row in self.db.execute(stmt.group_by(text("bucket"))).all()]

    # --- calls ----------------------------------------------------------------------------------

    def _call_points(self, w: Window, size: Bucket | None) -> dict[date | None, CallPoint]:
        talk = func.coalesce(func.sum(Call.duration_s).filter(Call.answered_at.is_not(None)), 0)
        columns = [
            func.count().label("total"),
            func.count().filter(Call.direction == CallDirection.INBOUND).label("inbound"),
            func.count().filter(Call.direction == CallDirection.OUTBOUND).label("outbound"),
            *(func.count().filter(condition).label(name) for name, condition in _KINDS.items()),
            talk.label("talk_seconds"),
            func.avg(Call.duration_s).filter(_answered).label("average_seconds"),
        ]
        if size is not None:
            columns.insert(0, self._bucket(Call.started_at, size))
        out: dict[date | None, CallPoint] = {}
        for start, row in self._grouped(self._calls(select(*columns).select_from(Call), w), size):
            values = {k: v for k, v in row._mapping.items() if k != "bucket"}
            values["talk_seconds"], values["average_seconds"] = round(float(row.talk_seconds), 1), _round(row.average_seconds)
            out[start] = CallPoint(start=start or self.range.first, **values)
        return out

    def call_trend(self, size: Bucket) -> list[CallPoint]:
        found = self._call_points(self.range.now, size)
        return [found.get(day, CallPoint(start=day)) for day in buckets(*self.days, size)]

    def _counts(self, stmt: Select[Any], limit: int = 50) -> list[Count]:
        rows = self.db.execute(stmt.group_by(text("1")).order_by(text("2 DESC, 1")).limit(limit)).all()
        return [Count(key=str(k), count=n) for k, n in rows if k is not None]

    def calls(self, size: Bucket) -> CallAnalytics:
        w = self.range.now
        reason = func.coalesce(Call.failure_reason, func.replace(cast(Call.status, text_type), "_", " "))
        return CallAnalytics(
            period=self.period(), totals=self._call_points(w, None)[None], trend=self.call_trend(size),
            outcomes=self._counts(self._calls(select(func.coalesce(Call.result, "unknown"), func.count()).select_from(Call), w)),
            failure_reasons=self._counts(
                self._calls(select(reason, func.count()).select_from(Call), w).where(~_answered), limit=10
            ),
        )

    # --- leads ------------------------------------------------------------------------------------

    def _new_leads(self, w: Window, size: Bucket | None = None) -> dict[date | None, int]:
        columns: list[Any] = [func.count().label("n")]
        if size is not None:
            columns.append(self._bucket(Lead.created_at, size))
        stmt = self._leads(select(*columns).select_from(Lead), w).where(*self._within(Lead.created_at, w))
        return {day: row.n for day, row in self._grouped(stmt, size)}

    def _moved(self, w: Window, size: Bucket | None = None) -> dict[date | None, dict[str, int]]:
        """How many leads got each status in this time."""
        columns: list[Any] = [
            func.count(func.distinct(Activity.lead_id))
            .filter(_to == status.value, Lead.pipeline_status.in_(still)).label(status.value)
            for status, still in _STILL.items()
        ]
        if size is not None:
            columns.append(self._bucket(Activity.occurred_at, size))
        stmt = self._leads(select(*columns).select_from(Activity).join(Lead, Lead.id == Activity.lead_id), w).where(
            Activity.organization_id == self.user.organization_id, Activity.kind == ActivityKind.LEAD_STATUS,
            *self._within(Activity.occurred_at, w)
        )
        return {day: {s.value: getattr(row, s.value) for s in _STILL} for day, row in self._grouped(stmt, size)}

    @staticmethod
    def _reached() -> Any:
        """The furthest funnel stage of a lead, 0 (new) to 4 (converted). An open lead stands where
        it is now; a lost or waiting one counts as far as it had come. Converted is never history."""
        past = (
            select(func.max(case((_to.in_(("qualified", "converted")), 3), (_to == "interested", 2), (_to.in_(("contacted", "follow_up")), 1), else_=0)))
            .where(Activity.lead_id == Lead.id, Activity.kind == ActivityKind.LEAD_STATUS).correlate(Lead).scalar_subquery()
        )
        talked = exists().where(Call.lead_id == Lead.id, Call.answered_at.is_not(None)).correlate(Lead)
        now = {P.CONVERTED: 4, P.QUALIFIED: 3, P.INTERESTED: 2, P.CONTACTED: 1, P.NEW: 0}
        return case(
            *((Lead.pipeline_status == s, n) for s, n in now.items()),
            else_=func.greatest(func.coalesce(past, 0), case((or_(Lead.pipeline_status == P.FOLLOW_UP, talked), 1), else_=0)),
        )

    def _cohort(self, stmt: Select[Any]) -> Select[Any]:
        w = self.range.now
        return self._leads(stmt, w).where(*self._within(Lead.created_at, w))

    def funnel(self) -> Funnel:
        reached = self._reached()
        row = self.db.execute(self._cohort(
            select(*(func.count().filter(reached >= i) for i in range(5)), func.count().filter(Lead.pipeline_status == P.LOST)).select_from(Lead)
        )).one()
        return Funnel(
            period=self.period(), lost=row[5],
            stages=[
                FunnelStage(
                    stage=name, count=row[i], percent_of_new=percent(row[i], row[0]),
                    percent_of_previous=percent(row[i], row[i - 1]) if i else None,
                )
                for i, name in enumerate(STAGES)
            ],
        )

    def lead_rows(self, *, stage: str | None = None, q: str | None = None) -> Select[Any]:
        stmt = self._cohort(select(Lead, Customer).select_from(Lead))
        if stage is not None:
            stmt = stmt.where(self._reached() >= STAGES.index(stage))
        if q and q.strip():
            stmt = stmt.where(or_(matches(q.strip()), Lead.product_name.icontains(q.strip(), autoescape=True)))
        return stmt.order_by(Lead.created_at.desc(), Lead.id)

    def leads(self, query: LeadsQuery) -> LeadAnalytics:
        stmt = self.lead_rows(stage=query.stage, q=query.q)
        picked = stmt.order_by(None)
        total, score = self.db.execute(picked.with_only_columns(func.count(), func.avg(Lead.score))).one()
        rows = self.db.execute(stmt.limit(query.limit).offset(query.offset)).all()
        return LeadAnalytics(
            period=self.period(), items=[read_lead(lead, customer) for lead, customer in rows], total=total,
            average_score=_round(score),
            by_status=self._counts(picked.with_only_columns(cast(Lead.pipeline_status, text_type), func.count())),
            by_source=self._counts(picked.with_only_columns(func.coalesce(Lead.source, "Not known"), func.count()), limit=10),
        )

    # --- sales --------------------------------------------------------------------------------------

    def _purchases(self, w: Window, size: Bucket | None = None) -> dict[date | None, tuple[int, dict[str, float]]]:
        columns: list[Any] = [SalesOutcome.currency, func.count().label("n"), func.sum(SalesOutcome.amount).label("amount")]
        if size is not None:
            columns.append(self._bucket(SalesOutcome.occurred_at, size))
        stmt = self._outcomes(select(*columns).select_from(SalesOutcome), w).where(SalesOutcome.type == OutcomeType.PURCHASE)
        stmt = stmt.group_by(SalesOutcome.currency, *([text("bucket")] if size else []))
        out: dict[date | None, tuple[int, dict[str, float]]] = {}
        for row in self.db.execute(stmt).all():
            day = row.bucket.date() if size else None
            count, money = out.get(day, (0, {}))
            if row.currency and row.amount is not None:
                money = {**money, row.currency: float(row.amount)}
            out[day] = (count + row.n, money)
        return out

    @staticmethod
    def _money(amounts: dict[str, float]) -> list[Money]:
        return [Money(currency=c, amount=round(a, 2)) for c, a in sorted(amounts.items())]

    def sales_trend(self, size: Bucket) -> list[SalesPoint]:
        w = self.range.now
        new, moved, bought = self._new_leads(w, size), self._moved(w, size), self._purchases(w, size)
        out = []
        for day in buckets(*self.days, size):
            m, (count, revenue) = moved.get(day, {}), bought.get(day, (0, {}))
            out.append(SalesPoint(
                start=day, new_leads=new.get(day, 0), qualified=m.get("qualified", 0), converted=m.get("converted", 0),
                lost=m.get("lost", 0), confirmed_sales=count, revenue=revenue,
            ))
        return out

    def _products(self) -> list[ProductRow]:
        w = self.range.now
        mentioned = self._leads(
            select(Activity.data["product_id"].astext.label("product"), Activity.lead_id.label("lead"))
            .select_from(Activity).join(Lead, Lead.id == Activity.lead_id), w,
        ).where(
            Activity.organization_id == self.user.organization_id, Activity.kind == ActivityKind.PRODUCT_INTEREST,
            *self._within(Activity.occurred_at, w),
        )
        entered = self._cohort(select(cast(Lead.product_id, text_type), Lead.id).select_from(Lead)).where(Lead.product_id.is_not(None))
        both = mentioned.union(entered).subquery()
        interest = {k: n for k, n in self.db.execute(select(both.c.product, func.count()).group_by(both.c.product)).all() if k}
        product = func.coalesce(SalesOutcome.product_id, Lead.product_id)
        sold: dict[str | None, tuple[int, dict[str, float]]] = {}
        stmt = self._outcomes(
            select(product, SalesOutcome.currency, func.count(), func.sum(SalesOutcome.amount)).select_from(SalesOutcome), w
        ).where(SalesOutcome.type == OutcomeType.PURCHASE)
        for pid, currency, n, amount in self.db.execute(stmt.group_by(text("1, 2"))).all():
            key = str(pid) if pid else None
            count, money = sold.get(key, (0, {}))
            sold[key] = (count + n, {**money, currency: float(amount)} if currency and amount is not None else money)
        keys = {k for k in (*interest, *sold) if k is not None}
        if self.query.product_id is not None:
            keys &= {str(self.query.product_id)}
        names = {str(i): n for i, n in self.db.execute(select(Product.id, Product.name).where(cast(Product.id, text_type).in_(keys))).all()}
        rows = [
            ProductRow(
                product_id=k, name=names.get(k or "", "Deleted product") if k else "Product not stated", interested_leads=interest.get(k, 0),
                confirmed_sales=sold.get(k, (0, {}))[0], revenue=self._money(sold.get(k, (0, {}))[1]),
            )
            for k in [*keys, *([None] if None in sold else [])]
        ]
        return sorted(rows, key=lambda r: (-r.confirmed_sales, -r.interested_leads, r.name))

    def sales(self, size: Bucket) -> SalesAnalytics:
        w = self.range.now
        moved = self._moved(w)[None]
        stages = self.funnel().stages
        count, revenue = self._purchases(w).get(None, (0, {}))
        bought = exists().where(SalesOutcome.lead_id == Lead.id, SalesOutcome.type == OutcomeType.PURCHASE).correlate(Lead)
        intent = self._leads(
            select(func.count(func.distinct(Lead.id))).select_from(LeadAssessment).join(Lead, Lead.id == LeadAssessment.lead_id), w
        ).where(
            LeadAssessment.purchase_intent.is_(True), LeadAssessment.declined.is_(False), ~bought,
            *self._within(LeadAssessment.last_message_at, w),
        )
        return SalesAnalytics(
            period=self.period(), new_leads=stages[0].count, qualified=moved["qualified"], converted=moved["converted"], lost=moved["lost"],
            conversion_rate=percent(stages[4].count, stages[0].count), purchase_intent=self.db.scalar(intent) or 0,
            confirmed_sales=count, confirmed_revenue=self._money(revenue),
            outcomes=self._counts(self._outcomes(select(cast(SalesOutcome.type, text_type), func.count()).select_from(SalesOutcome), w)),
            products=self._products(), trend=self.sales_trend(size),
        )

    # --- the AI agent ----------------------------------------------------------------------------------

    def _agent_calls(self, size: Bucket | None) -> dict[date | None, Any]:
        spoke = or_(
            Call.result.in_(("opted_out", "transferred")),
            exists().where(
                ConversationMessage.conversation_id == Call.conversation_id, ConversationMessage.role == MessageRole.USER
            ).correlate(Call),
        )
        broken = or_(Call.status == CallStatus.FAILED, func.coalesce(Call.result, "").in_(_BROKEN))
        columns: list[Any] = [
            func.count().label("handled"),
            func.count().filter(broken).label("failed"),
            func.count().filter(~broken, spoke).label("successful"),
            func.count().filter(~broken, ~spoke).label("silent"),
            func.count().filter(Call.handoff_status != HandoffStatus.NONE).label("handoffs_requested"),
            func.count().filter(Call.handoff_status == HandoffStatus.COMPLETED).label("handoffs_completed"),
            func.count().filter(Call.handoff_status == HandoffStatus.FAILED).label("handoffs_failed"),
        ]
        if size is not None:
            columns.append(self._bucket(Call.started_at, size))
        stmt = self._calls(select(*columns).select_from(Call), self.range.now).where(*self._handled())
        return dict(self._grouped(stmt, size))

    @staticmethod
    def _handled() -> tuple[ColumnElement[bool], ColumnElement[bool]]:
        return Call.answered_at.is_not(None), Call.conversation_id.is_not(None)

    def _measurements(self, size: Bucket | None) -> tuple[dict[date | None, Any], dict[date | None, Any]]:
        """Timings from the voice engine's events, and from Ollama's own report per answer."""
        E, M = ConversationEvent, ConversationMessage
        reply = and_(E.event_type == "tts_started", E.data["kind"].astext == "reply")
        wait = cast(E.data["response_ms"].astext, Float)
        ollama = cast(M.meta["provider_timings_ms"]["total"].astext, Float)

        def stats(name: str, value: Any, *conditions: ColumnElement[bool]) -> list[Any]:
            values = {"avg": func.avg(value), "n": func.count(value)}
            values |= {f"p{p}": func.percentile_cont(p / 100).within_group(value) for p in (50, 95)}
            return [(v.filter(*conditions) if conditions else v).label(f"{name}_{k}") for k, v in values.items()]

        extra = [self._bucket(Call.started_at, size)] if size else []
        timed = self._calls(
            select(
                *stats("response", wait, reply), *stats("tts", E.duration_ms, reply), *stats("stt", E.duration_ms, E.event_type == "stt_completed"),
                func.count().filter(reply).label("replies"),
                func.count().filter(E.event_type == "ai_interrupted", E.data["kind"].astext == "reply").label("interrupted"), *extra,
            ).select_from(Call).join(E, E.conversation_id == Call.conversation_id), self.range.now,
        ).where(*self._handled(), E.event_type.in_(("tts_started", "stt_completed", "ai_interrupted")))
        answers = self._calls(
            select(*stats("ollama", ollama), *extra).select_from(Call).join(M, M.conversation_id == Call.conversation_id), self.range.now
        ).where(*self._handled(), M.role == MessageRole.ASSISTANT)
        return dict(self._grouped(timed, size)), dict(self._grouped(answers, size))

    @staticmethod
    def _join(
        first: date, calls: dict[date | None, Any], timed: dict[date | None, Any], answers: dict[date | None, Any]
    ) -> dict[date | None, AgentPoint]:
        out = {}
        for day, c in calls.items():
            t, a = timed.get(day), answers.get(day)
            out[day] = AgentPoint(
                start=day or first, handled=c.handled, successful=c.successful, failed=c.failed, silent=c.silent,
                handoffs_requested=c.handoffs_requested, handoffs_completed=c.handoffs_completed,
                replies=t.replies if t else 0, interrupted=t.interrupted if t else 0,
                response_ms=_round(t.response_avg) if t else None, stt_ms=_round(t.stt_avg) if t else None,
                tts_ms=_round(t.tts_avg) if t else None, ollama_ms=_round(a.ollama_avg) if a else None,
            )
        return out

    def agent_trend(self, size: Bucket) -> list[AgentPoint]:
        found = self._join(self.range.first, self._agent_calls(size), *self._measurements(size))
        return [found.get(day, AgentPoint(start=day)) for day in buckets(*self.days, size)]

    def agent(self, size: Bucket) -> AgentAnalytics:
        calls = self._agent_calls(None)
        timed, answers = self._measurements(None)
        totals = self._join(self.range.first, calls, timed, answers)[None]
        t, a = timed[None], answers[None]

        def timing(name: str, row: Any) -> Timing:
            values = {k: getattr(row, f"{name}_{k}") for k in ("n", "avg", "p50", "p95")}
            return Timing(count=values["n"], average_ms=_round(values["avg"]), median_ms=_round(values["p50"]), p95_ms=_round(values["p95"]))

        errors = self._calls(
            select(func.coalesce(ConversationEvent.data["code"].astext, "unknown"), func.count()).select_from(Call)
            .join(ConversationEvent, ConversationEvent.conversation_id == Call.conversation_id), self.range.now,
        ).where(*self._handled(), ConversationEvent.event_type == "error")
        return AgentAnalytics(
            period=self.period(), totals=totals, handoffs_failed=calls[None].handoffs_failed,
            completion_rate=percent(totals.successful, totals.handled), interruption_rate=percent(totals.interrupted, totals.replies),
            response=timing("response", t), stt=timing("stt", t), tts=timing("tts", t), ollama=timing("ollama", a),
            errors=self._counts(errors, limit=10), trend=self.agent_trend(size),
        )

    # --- overview ----------------------------------------------------------------------------------------

    def _figures(self, w: Window) -> dict[str, float]:
        c, moved = self._call_points(w, None)[None], self._moved(w)[None]
        return {
            "total_calls": c.total, "answered_calls": c.answered, "missed_calls": c.missed, "not_reached_calls": c.not_reached,
            "failed_calls": c.failed, "talk_seconds": c.talk_seconds, "total_customers": self._customers(w),
            "new_leads": self._new_leads(w)[None], "interested_leads": moved["interested"], "qualified_leads": moved["qualified"],
            "converted_leads": moved["converted"], "confirmed_sales": self._purchases(w).get(None, (0, {}))[0],
        }

    def _has_earlier_data(self) -> bool:
        """Whether recording had begun when the previous period started; otherwise it is incomplete."""
        org = self.user.organization_id
        first = [
            self.db.scalar(select(func.min(Customer.created_at)).where(Customer.organization_id == org)),
            self.db.scalar(select(func.min(Call.started_at)).where(Call.organization_id == org)),
        ]
        return any(x is not None and x <= self.range.before.start for x in first)

    def overview(self) -> Overview:
        current = self._figures(self.range.now)
        before = self._figures(self.range.before) if self._has_earlier_data() else {}
        metrics = {}
        for name, value in current.items():
            old = before.get(name)
            metrics[name] = Metric(value=value, previous=old, change_percent=percent(value - old, old) if old else None)
        return Overview(
            period=self.period(), metrics=metrics, confirmed_revenue=self._money(self._purchases(self.range.now).get(None, (0, {}))[1])
        )

    def choices(self) -> FilterChoices:
        results = self._calls(select(Call.result).select_from(Call), Window(datetime(2000, 1, 1, tzinfo=UTC), datetime.now(UTC)))
        found = sorted(r for r in self.db.scalars(results.distinct()).all() if r)
        products = self.db.execute(select(Product.id, Product.name).order_by(func.lower(Product.name)).limit(500)).all()
        return FilterChoices(
            products=[Choice(value=str(i), label=n) for i, n in products],
            call_outcomes=[Choice(value=r, label=r.replace("_", " ").capitalize()) for r in found],
        )

