from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

# The 8 roles from the brief (each one is a Django Group with exactly this name)
CUST = ["TENANT_ADMIN", "CUSTOMER_USER"]
OPS = ["CLOUD_OPS_MANAGER"]
ENG = ["CLOUD_ENGINEER"]
SUP = ["SUPPORT_ENGINEER"]
ADMIN = ["PLATFORM_ADMIN"]
DEVOPS = ["DEVOPS_ENGINEER"]
AUD = ["AUDITOR"]
ALL_ROLES = CUST + OPS + ENG + SUP + ADMIN + DEVOPS + AUD


def role_of(user):
    """Return the user's role name, or None."""
    if not user.is_authenticated:
        return None
    group = user.groups.first()
    if group:
        return group.name
    return "PLATFORM_ADMIN" if user.is_superuser else None


def tenant_of(user):
    """Return the user's tenant, or None for internal JJK staff."""
    profile = getattr(user, "profile", None)
    return profile.tenant if profile else None


def role_required(*roles):
    """Only let the listed roles in. Everyone else gets 403 Forbidden."""
    allowed = []
    for r in roles:
        allowed += [r] if isinstance(r, str) else list(r)

    def decorator(view):
        @login_required
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if role_of(request.user) not in allowed:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


def scoped(queryset, user):
    """TENANT ISOLATION. Customers only ever see rows of their own tenant."""
    if role_of(user) in CUST:
        tenant = tenant_of(user)
        return queryset.filter(tenant=tenant) if tenant else queryset.none()
    return queryset
