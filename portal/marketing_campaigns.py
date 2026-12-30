"""Campaign identities and aggregate attribution; never a second finance ledger."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    and_,
    case,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, mapped_column

from omni_site.inquiry_context import PUBLIC_SOURCES
from portal.accounting_register import AccountingBook, AccountingOperation
from portal.db import Base
from portal.models import GrowthLead, GrowthLeadProject, utcnow, uuid

SOURCES = ("instagram", "facebook", "threads", "telegram", "google", "email", "partner", "other")
MEDIUMS = ("social", "cpc", "email", "referral", "organic")
STAGES = ("new", "review", "contacted", "qualified", "won", "lost")
# Blueprint does not yet preserve campaign parameters when generating a brief.
TARGETS = {"/studio": "OmniFactory · заявка", **{path: label for path, label in PUBLIC_SOURCES.items()
                                                   if path != "/demo/blueprint"}}
NUMEROLOGY_DESTINATION = "numerology-register"
FOOD_DESTINATION = "food-porn-bot"
FOOD_TRACKED_SOURCE = "food_porn"
FOOD_TRACKED_MEDIUM = "tracked"
FOOD_BOT_URL = "https://t.me/MenuDishesForLove_bot"
NUMEROLOGY_REGISTER = "https://numerologyportal-production.up.railway.app/register"
LIMIT = 200
KYIV = ZoneInfo("Europe/Kyiv")


class MarketingCampaign(Base):
    __tablename__ = "portal_marketing_campaigns"
    __table_args__ = (UniqueConstraint("source", "medium", "slug", name="uq_marketing_utm"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid)
    actor_id: Mapped[str] = mapped_column(ForeignKey("portal_customers.id"))
    label: Mapped[str] = mapped_column(String(120))
    source: Mapped[str] = mapped_column(String(40))
    medium: Mapped[str] = mapped_column(String(40))
    slug: Mapped[str] = mapped_column(String(50))
    destination: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=utcnow)

    @property
    def key(self):
        return self.source, self.medium, self.slug

    @property
    def direction(self):
        # A stable, unique accounting direction; never parse free-form notes.
        if self.destination == FOOD_DESTINATION:
            return "ads:food:" + self.slug
        return "ads:" + self.id

    @property
    def product_campaign_code(self):
        # Stable opaque signup link; no account identifier or client data.
        if self.destination == FOOD_DESTINATION:
            return self.slug
        return self.source + "--num-" + self.id.replace("-", "")[:16]

    @property
    def landing_path(self):
        if self.destination == FOOD_DESTINATION:
            # Only validated registered Food campaign keys are written here.
            return FOOD_BOT_URL + "?" + urlencode({"start": "adv_" + self.slug})
        if self.destination == NUMEROLOGY_DESTINATION:
            return NUMEROLOGY_REGISTER + "?" + urlencode({
                "utm_source": self.source, "utm_campaign": self.product_campaign_code.split("--", 1)[1],
            })
        return self.destination + "?" + urlencode({
            "utm_source": self.source, "utm_medium": self.medium, "utm_campaign": self.slug,
        }) + ("#contact" if self.destination == "/studio" else "")

    @property
    def url(self):
        return self.landing_path if self.destination in {NUMEROLOGY_DESTINATION, FOOD_DESTINATION} else "https://omnifactory.up.railway.app" + self.landing_path

    @property
    def tracking_url(self):
        return "https://omnifactory.up.railway.app/go/" + self.id


class MarketingDailyClick(Base):
    """Only a campaign, a Kyiv calendar day, and a count: no visitor record."""
    __tablename__ = "portal_marketing_daily_clicks"
    campaign_id: Mapped[str] = mapped_column(ForeignKey("portal_marketing_campaigns.id"), primary_key=True)
    day: Mapped[date] = mapped_column(Date(), primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger(), nullable=False, default=0)


def record_click(db, campaign_id: str, day: date):
    table = MarketingDailyClick.__table__
    # Atomic increment in both supported database engines; no lost updates.
    dialect = db.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        raise RuntimeError("Unsupported click counter database")
    insert = pg_insert if dialect == "postgresql" else sqlite_insert
    stmt = insert(table).values(campaign_id=campaign_id, day=day, count=1)
    db.execute(stmt.on_conflict_do_update(
        index_elements=[table.c.campaign_id, table.c.day], set_={"count": table.c.count + 1},
    ))


def click_totals(db, first, today):
    c = MarketingDailyClick
    return dict(db.execute(select(c.campaign_id, func.sum(c.count)).where(
        c.day >= first, c.day <= today,
    ).group_by(c.campaign_id)).all())


def campaign_directions(db):
    return [(c.direction, c.label) for c in db.scalars(
        select(MarketingCampaign).order_by(MarketingCampaign.created_at.desc()).limit(LIMIT)
    )]


def period(now, days):
    """Kyiv calendar days including current partial day; compare cohort status now."""
    today = now.astimezone(KYIV).date()
    first = today - timedelta(days=days-1)
    start = datetime.combine(first, time.min, tzinfo=KYIV).astimezone(UTC).replace(tzinfo=None)
    end = now.astimezone(UTC).replace(tzinfo=None)
    return first, today, start, end


def lead_counts():
    return (
        func.count(GrowthLead.id).label("total"),
        *(func.count(case((GrowthLead.status == stage, 1))).label(stage) for stage in STAGES),
        func.count(GrowthLeadProject.lead_id).label("projects"),
    )


def lead_aggregate(db, start, end):
    lead = GrowthLead
    handoff = GrowthLeadProject
    cohort = and_(lead.created_at >= start, lead.created_at <= end)
    base = select(*lead_counts()).select_from(lead).outerjoin(handoff, handoff.lead_id == lead.id).where(cohort)
    summary = dict(db.execute(base).one()._mapping)
    group_query = base.add_columns(
        lead.utm_source.label("source"), lead.utm_medium.label("medium"), lead.utm_campaign.label("slug"),
    ).group_by(lead.utm_source, lead.utm_medium, lead.utm_campaign)
    registry = MarketingCampaign
    match = select(registry.id).where(
        registry.source == lead.utm_source, registry.medium == lead.utm_medium, registry.slug == lead.utm_campaign, registry.destination.in_(TARGETS),
    ).exists()
    registered = {
        (r.source, r.medium, r.slug): dict(r._mapping)
        for r in db.execute(group_query.where(match))
    }
    unregistered = [dict(r._mapping) for r in db.execute(
        group_query.where(~match).order_by(func.count(lead.id).desc(), lead.utm_source, lead.utm_medium,
                                         lead.utm_campaign).limit(31)
    )]
    return summary, registered, unregistered[:30], len(unregistered) > 30


def financial_rows(db, campaigns, first, today):
    """Read only posted expense and signed reversals by EXACT direction and book."""
    op = AccountingOperation
    if not campaigns:
        return {}
    directions = {c.direction for c in campaigns}
    # Only exact direction, original expenses plus their signed corrections.
    rows = db.execute(
        select(op.direction, AccountingBook.name, op.currency,
               func.sum(op.amount_minor), func.count(op.id))
        .join(AccountingBook, AccountingBook.id == op.book_id)
        .where(op.direction.in_(directions), op.kind == "expense",
               op.occurred_on >= first, op.occurred_on <= today)
        .group_by(op.direction, AccountingBook.id, AccountingBook.name, op.currency)
        .order_by(op.direction, AccountingBook.name, op.currency)
    )
    result = {}
    for direction, book, currency, amount, count in rows:
        result.setdefault(direction, []).append({
            "book": book, "currency": currency, "amount": int(amount), "entries": int(count),
        })
    return result


def cost_per_lead(amount: int, total: int) -> int | None:
    # Amount is already in minor units, and the display uses matching currency.
    if total == 0 or amount < 0:
        return None
    return int((Decimal(amount) / total).quantize(Decimal(1)))


def empty_counts():
    return dict.fromkeys(("total", *STAGES, "projects"), 0)
