from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (AuditLog, DeploymentRecord, ResourceAllocation, ServiceInstance,
                     ServiceRequest, Subscription, SupportTicket)
from .permissions import CUST, ENG, OPS, SUP, role_of

# ---------------------------------------------------------------------------
# The state machines. Format:  current status -> {new status: [roles allowed]}
# ---------------------------------------------------------------------------
REQUEST_FLOW = {
    "DRAFT": {"SUBMITTED": CUST, "CANCELLED": CUST},
    "SUBMITTED": {"UNDER_REVIEW": OPS, "CANCELLED": CUST},
    "UNDER_REVIEW": {"AWAITING_INFO": OPS, "QUOTED": OPS, "APPROVED": OPS, "REJECTED": OPS},
    "AWAITING_INFO": {"UNDER_REVIEW": OPS + CUST, "CANCELLED": CUST},
    "QUOTED": {"APPROVED": OPS, "REJECTED": OPS, "CANCELLED": CUST},
    "APPROVED": {"PROVISIONING": ENG},
    "PROVISIONING": {"VALIDATION": ENG, "FAILED": ENG},
    "VALIDATION": {"ACTIVE": ENG, "FAILED": ENG},
    "ACTIVE": {"COMPLETED": OPS},
    "FAILED": {"CANCELLED": OPS},
}

INSTANCE_FLOW = {
    "PENDING": {"PROVISIONING": ENG},
    "PROVISIONING": {"ACTIVE": ENG, "FAILED": ENG},
    "ACTIVE": {"DEGRADED": ENG + OPS, "SUSPENDED": OPS, "MAINTENANCE": ENG,
               "DECOMMISSIONING": OPS},
    "DEGRADED": {"ACTIVE": ENG, "FAILED": ENG},
    "MAINTENANCE": {"ACTIVE": ENG, "FAILED": ENG},
    "SUSPENDED": {"ACTIVE": OPS, "DECOMMISSIONING": OPS},
    "FAILED": {"PROVISIONING": ENG},
    "DECOMMISSIONING": {"DECOMMISSIONED": ENG},
}

TICKET_FLOW = {
    "OPEN": {"TRIAGED": SUP},
    "TRIAGED": {"ASSIGNED": SUP},
    "ASSIGNED": {"IN_PROGRESS": SUP, "ESCALATED": SUP},
    "IN_PROGRESS": {"WAITING_CUSTOMER": SUP, "ESCALATED": SUP, "RESOLVED": SUP},
    "WAITING_CUSTOMER": {"IN_PROGRESS": SUP + CUST},
    "ESCALATED": {"IN_PROGRESS": SUP, "RESOLVED": SUP},
    "RESOLVED": {"CLOSED": SUP + CUST, "IN_PROGRESS": SUP + CUST},
}

FLOWS = {
    "ServiceRequest": REQUEST_FLOW,
    "ServiceInstance": INSTANCE_FLOW,
    "SupportTicket": TICKET_FLOW,
}


def audit(user, action, record, outcome="OK", details=None):
    """Write one line in the audit trail: who did what, to which record, and when."""
    AuditLog.objects.create(
        actor=user if getattr(user, "is_authenticated", False) else None,
        action=action,
        record_type=type(record).__name__,
        record_id=record.pk or 0,
        outcome=outcome,
        details=details or {},
    )


def allowed_actions(obj, user):
    """Which new statuses may this user move this record to right now?"""
    flow = FLOWS[type(obj).__name__]
    role = role_of(user)
    return [s for s, roles in flow.get(obj.status, {}).items() if role in roles]


def _check_guards(obj, new_status):
    """Extra rules that the brief demands before a service can be Active."""
    if isinstance(obj, ServiceInstance) and new_status == "ACTIVE":
        if not obj.deployments.filter(outcome="SUCCESS").exists():
            raise ValidationError("Cannot activate: no successful provisioning record.")
        if not obj.validation_evidence.strip():
            raise ValidationError("Cannot activate: validation evidence is required.")
    if isinstance(obj, ServiceRequest) and new_status == "ACTIVE":
        if not hasattr(obj, "instance") or obj.instance.status != "ACTIVE":
            raise ValidationError("A request is only Active once its service is Active.")


def change_status(obj, new_status, user, note=""):
    """THE ONLY WAY to change a status. Checks the flow, the role and the guards."""
    role = role_of(user)
    old = obj.status
    allowed = FLOWS[type(obj).__name__].get(old, {}).get(new_status)
    if allowed is None:
        audit(user, "STATUS_CHANGE", obj, "DENIED",
              {"from": old, "to": new_status, "reason": "invalid transition"})
        raise ValidationError(f"Invalid change: {old} -> {new_status}")
    if role not in allowed:
        audit(user, "STATUS_CHANGE", obj, "DENIED",
              {"from": old, "to": new_status, "reason": "role not allowed"})
        raise PermissionDenied("Your role may not make this change.")
    _check_guards(obj, new_status)

    obj.status = new_status
    if isinstance(obj, SupportTicket):
        now = timezone.now()
        if new_status in ("TRIAGED", "ASSIGNED", "IN_PROGRESS") and not obj.responded_at:
            obj.responded_at = now
        if new_status == "RESOLVED":
            obj.resolved_at = now
    obj.save()
    audit(user, "STATUS_CHANGE", obj, "OK", {"from": old, "to": new_status, "note": note})


def submit_request(req, user):
    audit(user, "REQUEST_CREATED", req, details={"offering": req.offering.name})
    change_status(req, "SUBMITTED", user)


@transaction.atomic
def provision_request(req, user):
    """SIMULATED provisioning. Nothing real is created in any cloud."""
    if req.status != "APPROVED":
        raise ValidationError("Only an approved request can be provisioned.")
    change_status(req, "PROVISIONING", user)
    inst = ServiceInstance.objects.create(
        tenant=req.tenant, request=req, offering=req.offering,
        identifier=f"SIM-{req.tenant_id}-{req.pk}",
        environment="sandbox (simulated)",
        config_summary=f"{req.plan}: {req.config_notes[:200]}",
        endpoint=f"sim://nebula/{req.tenant_id}/{req.pk}",
        simulated=True, status="PENDING")
    change_status(inst, "PROVISIONING", user)
    DeploymentRecord.objects.create(
        instance=inst, environment="sandbox (simulated)", operator=user,
        outcome="SUCCESS", notes="Simulated provisioning completed")
    ResourceAllocation.objects.create(
        instance=inst, cpu=2, memory_gb=4, storage_gb=50, network="private-sim")
    Subscription.objects.create(
        tenant=req.tenant, instance=inst, plan=req.plan or "Standard",
        start_date=timezone.now().date(), commercial_ref=f"SIM-SUB-{req.pk}")
    change_status(req, "VALIDATION", user)
    audit(user, "PROVISIONED_SIMULATED", inst, details={"request": req.pk})
    return inst


@transaction.atomic
def activate_instance(inst, user):
    """Make a service Active. The guards inside change_status protect this."""
    change_status(inst, "ACTIVE", user, note="validated")
    inst.started_at = timezone.now()
    inst.save()
    req = inst.request
    if req and req.status == "VALIDATION":
        change_status(req, "ACTIVE", user)
