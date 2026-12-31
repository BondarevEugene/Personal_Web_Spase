"""Presentation-only capabilities for the common operator navigation."""
from portal.nexus import is_nexus_owner
from portal.rbac import destinations


def operator_nav_permissions(request):
    """Only use identity already authenticated by require_operator in this request."""
    user = getattr(request.state, "omni_navigation_operator", None)
    if user is None:
        return {"finance": False, "owner": False}
    from portal.bot_finance import finance_operator_ids

    grants = getattr(request.state, "omni_delegated_grants", ())
    return {"finance": user.id.lower() in finance_operator_ids(), "owner": is_nexus_owner(user),
            "restricted": bool(grants), "links": destinations(grants),
            "read_only": bool(grants) and all(ops <= {"read", "export"} for _, _, ops in grants)}
