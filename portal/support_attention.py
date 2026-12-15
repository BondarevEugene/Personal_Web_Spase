"""Read model of support conversations that need an operator's reply."""

from sqlalchemy import and_, func, or_, select

from portal.models import Customer, SupportEvent, SupportMessage, SupportTicket


def support_reply_queue(operator_ids: set[str]):
    last_message = (
        select(SupportMessage.id)
        .where(SupportMessage.ticket_id == SupportTicket.id)
        .order_by(SupportMessage.created_at.desc(), SupportMessage.id.desc())
        .limit(1)
        .correlate(SupportTicket)
        .scalar_subquery()
    )
    requested_customer_reply_at = (
        select(func.max(SupportEvent.created_at))
        .where(SupportEvent.ticket_id == SupportTicket.id, SupportEvent.new_status == "waiting_customer")
        .correlate(SupportTicket)
        .scalar_subquery()
    )
    answered_by_customer = and_(Customer.org_id == SupportTicket.org_id, Customer.id.not_in(operator_ids))
    return (
        select(
            SupportTicket.id,
            SupportTicket.subject,
            func.coalesce(SupportMessage.created_at, SupportTicket.created_at).label("waiting_since"),
        )
        .outerjoin(SupportMessage, SupportMessage.id == last_message)
        .outerjoin(Customer, Customer.id == SupportMessage.author_id)
        .where(or_(
            and_(
                SupportTicket.status.in_(("new", "review", "approved", "in_progress")),
                or_(SupportMessage.id.is_(None), answered_by_customer),
            ),
            and_(
                SupportTicket.status == "waiting_customer",
                answered_by_customer,
                SupportMessage.created_at > func.coalesce(requested_customer_reply_at, SupportTicket.created_at),
            ),
        ))
        .subquery()
    )
