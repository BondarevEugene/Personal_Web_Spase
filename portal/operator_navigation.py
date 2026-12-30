"""Presentation-only capabilities for the common operator navigation."""
from portal.nexus import is_nexus_owner


def operator_nav_permissions(request):
    """Only use identity already authenticated by require_operator in this request."""
    user = getattr(request.state, "omni_navigation_operator", None)
    if user is None:
        return {"finance": False, "owner": False}
    from portal.bot_finance import finance_operator_ids

    return {"finance": user.id.lower() in finance_operator_ids(), "owner": is_nexus_owner(user)}
