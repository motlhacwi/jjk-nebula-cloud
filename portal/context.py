from .permissions import role_of


def roles(request):
    """Makes role flags available in every template (used by the menu)."""
    r = role_of(request.user)
    return {
        "role": r,
        "is_customer": r in ("TENANT_ADMIN", "CUSTOMER_USER"),
        "is_tenant_admin": r == "TENANT_ADMIN",
        "is_ops": r == "CLOUD_OPS_MANAGER",
        "is_eng": r == "CLOUD_ENGINEER",
        "is_support": r == "SUPPORT_ENGINEER",
        "is_admin": r == "PLATFORM_ADMIN",
        "is_devops": r == "DEVOPS_ENGINEER",
        "is_auditor": r == "AUDITOR",
    }
