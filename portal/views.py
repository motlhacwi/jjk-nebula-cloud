from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from . import services
from .forms import ServiceRequestForm, TicketForm
from .models import (AuditLog, InvoiceRecord, MonitoringEvent, ServiceCategory,
                     ServiceInstance, ServiceOffering, ServiceRequest, SupportTicket, Tenant)
from .permissions import (ADMIN, ALL_ROLES, AUD, CUST, DEVOPS, ENG, OPS, SUP, role_of,
                          role_required, scoped, tenant_of)

User = get_user_model()


def err_text(error):
    """Turn a ValidationError into plain text for a message box."""
    return " ".join(error.messages) if hasattr(error, "messages") else str(error)


def label(status):
    return status.replace("_", " ").title()


def action_buttons(obj, user, hide=()):
    """List of (status, label) buttons this user may press on this record."""
    return [(s, label(s)) for s in services.allowed_actions(obj, user) if s not in hide]


def get_date(text):
    try:
        return parse_date(text or "")
    except ValueError:
        return None


@login_required
def home(request):
    if role_of(request.user) in CUST:
        return redirect("catalogue")
    return redirect("dashboard")


def health(request):
    return JsonResponse({"status": "UP"})


# --- STEP 7 --- catalogue pages -------------------------------------------
@login_required
def catalogue(request):
    items = ServiceOffering.objects.filter(published=True).select_related("category")
    q = request.GET.get("q", "").strip()
    cat = request.GET.get("category", "")
    sort = request.GET.get("sort", "name")
    if q:
        items = items.filter(Q(name__icontains=q) | Q(description__icontains=q))
    if cat.isdigit():
        items = items.filter(category_id=int(cat))
    if sort not in ("name", "category__name"):
        sort = "name"
    context = {"items": items.order_by(sort), "categories": ServiceCategory.objects.all(),
               "q": q, "cat": cat, "sort": sort}
    return render(request, "portal/catalogue.html", context)


@login_required
def offering_detail(request, pk):
    offering = get_object_or_404(ServiceOffering, pk=pk, published=True)
    return render(request, "portal/offering_detail.html", {"o": offering})


# --- STEP 8 --- service requests -----------------------------------------
@role_required(CUST)
def request_create(request):
    tenant = tenant_of(request.user)
    initial = {}
    if request.GET.get("offering", "").isdigit():
        initial["offering"] = int(request.GET["offering"])
    form = ServiceRequestForm(request.POST or None, tenant=tenant, initial=initial)
    if request.method == "POST" and form.is_valid():
        req = form.save(commit=False)
        req.tenant = tenant
        req.requested_by = request.user
        req.save()
        services.submit_request(req, request.user)
        messages.success(request, "Your request was submitted.")
        return redirect("request_detail", pk=req.pk)
    return render(request, "portal/request_form.html", {"form": form})


@role_required(CUST, OPS, ENG, ADMIN, AUD)
def request_list(request):
    rows = scoped(ServiceRequest.objects.select_related("tenant", "offering"), request.user)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    sort = request.GET.get("sort", "-id")
    if q:
        rows = rows.filter(Q(offering__name__icontains=q) | Q(tenant__name__icontains=q))
    if status:
        rows = rows.filter(status=status)
    if sort not in ("id", "-id", "status", "tenant__name", "offering__name"):
        sort = "-id"
    context = {"rows": rows.order_by(sort), "q": q, "status": status, "sort": sort,
               "statuses": ServiceRequest.STATUSES}
    return render(request, "portal/request_list.html", context)


@role_required(CUST, OPS, ENG, ADMIN, AUD)
def request_detail(request, pk):
    req = get_object_or_404(scoped(ServiceRequest.objects.all(), request.user), pk=pk)
    context = {
        "req": req,
        "history": AuditLog.objects.filter(record_type="ServiceRequest", record_id=req.pk),
        "buttons": action_buttons(req, request.user,
                                  hide=("PROVISIONING", "VALIDATION", "ACTIVE")),
        "can_provision": role_of(request.user) in ENG and req.status == "APPROVED",
        "can_assign": role_of(request.user) in OPS,
        "engineers": User.objects.filter(groups__name="CLOUD_ENGINEER"),
    }
    return render(request, "portal/request_detail.html", context)


@require_POST
@role_required(CUST, OPS, ENG)
def request_transition(request, pk):
    req = get_object_or_404(scoped(ServiceRequest.objects.all(), request.user), pk=pk)
    new_status = request.POST.get("status", "")
    note = request.POST.get("note", "").strip()
    try:
        if note and role_of(request.user) in OPS:
            req.review_note = note
        services.change_status(req, new_status, request.user, note)
        messages.success(request, f"Request is now {label(new_status)}.")
    except ValidationError as error:
        messages.error(request, err_text(error))
    return redirect("request_detail", pk=req.pk)


@require_POST
@role_required(OPS)
def request_assign(request, pk):
    req = get_object_or_404(ServiceRequest, pk=pk)
    engineer_id = request.POST.get("engineer", "")
    engineer = None
    if engineer_id.isdigit():
        engineer = User.objects.filter(pk=engineer_id, groups__name="CLOUD_ENGINEER").first()
    if engineer is None:
        messages.error(request, "Please choose a Cloud Engineer.")
    else:
        req.assigned_engineer = engineer
        req.save()
        services.audit(request.user, "REQUEST_ASSIGNED", req,
                       details={"engineer": engineer.get_username()})
        messages.success(request, f"Assigned to {engineer.get_username()}.")
    return redirect("request_detail", pk=req.pk)


# --- STEP 9 --- provisioning, activation, service inventory ---------------
@require_POST
@role_required(ENG)
def provision(request, pk):
    req = get_object_or_404(ServiceRequest, pk=pk)
    try:
        inst = services.provision_request(req, request.user)
    except ValidationError as error:
        messages.error(request, err_text(error))
        return redirect("request_detail", pk=req.pk)
    messages.success(request, "Simulated provisioning done. Now record validation evidence.")
    return redirect("instance_detail", pk=inst.pk)


@role_required(ALL_ROLES)
def instance_list(request):
    rows = scoped(ServiceInstance.objects.select_related("tenant", "offering"), request.user)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    sort = request.GET.get("sort", "-id")
    if q:
        rows = rows.filter(Q(identifier__icontains=q) | Q(offering__name__icontains=q)
                           | Q(tenant__name__icontains=q))
    if status:
        rows = rows.filter(status=status)
    if sort not in ("id", "-id", "status", "tenant__name", "offering__name"):
        sort = "-id"
    context = {"rows": rows.order_by(sort), "q": q, "status": status, "sort": sort,
               "statuses": ServiceInstance.STATUSES}
    return render(request, "portal/instance_list.html", context)


@role_required(ALL_ROLES)
def instance_detail(request, pk):
    inst = get_object_or_404(
        scoped(ServiceInstance.objects.select_related("tenant", "offering"), request.user),
        pk=pk)
    show_billing = role_of(request.user) in ADMIN + OPS + AUD + ["TENANT_ADMIN"]
    context = {
        "inst": inst,
        "deployments": inst.deployments.all(),
        "allocations": inst.allocations.all(),
        "usage": inst.usage.values("metric").annotate(total=Sum("value")),
        "backups": inst.backups.all(),
        "events": inst.events.all()[:5],
        "invoices": InvoiceRecord.objects.filter(tenant=inst.tenant) if show_billing else [],
        "show_billing": show_billing,
        "buttons": action_buttons(inst, request.user,
                                  hide=("ACTIVE",) if inst.status == "PROVISIONING" else ()),
        "can_activate": role_of(request.user) in ENG and inst.status == "PROVISIONING",
    }
    return render(request, "portal/instance_detail.html", context)


@require_POST
@role_required(ENG, OPS)
def instance_transition(request, pk):
    inst = get_object_or_404(ServiceInstance, pk=pk)
    new_status = request.POST.get("status", "")
    try:
        services.change_status(inst, new_status, request.user)
        messages.success(request, f"Service is now {label(new_status)}.")
    except ValidationError as error:
        messages.error(request, err_text(error))
    return redirect("instance_detail", pk=inst.pk)


@require_POST
@role_required(ENG)
def instance_activate(request, pk):
    inst = get_object_or_404(ServiceInstance, pk=pk)
    inst.validation_evidence = request.POST.get("evidence", "").strip()
    inst.save()
    try:
        services.activate_instance(inst, request.user)
        messages.success(request, "The service is now Active.")
    except ValidationError as error:
        messages.error(request, err_text(error))
    return redirect("instance_detail", pk=inst.pk)


# --- STEP 10 --- support tickets ------------------------------------------
@role_required(ALL_ROLES)
def ticket_list(request):
    rows = scoped(SupportTicket.objects.select_related("tenant", "instance"), request.user)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    sort = request.GET.get("sort", "-id")
    if q:
        rows = rows.filter(Q(description__icontains=q) | Q(category__icontains=q))
    if status:
        rows = rows.filter(status=status)
    if sort not in ("id", "-id", "status", "severity"):
        sort = "-id"
    context = {"rows": rows.order_by(sort), "q": q, "status": status, "sort": sort,
               "statuses": SupportTicket.STATUSES}
    return render(request, "portal/ticket_list.html", context)


@role_required(CUST)
def ticket_create(request):
    tenant = tenant_of(request.user)
    if tenant is None:
        raise PermissionDenied
    form = TicketForm(request.POST or None, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        ticket = form.save(commit=False)
        ticket.tenant = tenant
        ticket.created_by = request.user
        ticket.save()
        services.audit(request.user, "TICKET_CREATED", ticket)
        messages.success(request, "Your ticket was created.")
        return redirect("ticket_detail", pk=ticket.pk)
    return render(request, "portal/ticket_form.html", {"form": form})


@role_required(ALL_ROLES)
def ticket_detail(request, pk):
    ticket = get_object_or_404(scoped(SupportTicket.objects.all(), request.user), pk=pk)
    context = {
        "t": ticket,
        "history": AuditLog.objects.filter(record_type="SupportTicket", record_id=ticket.pk),
        "buttons": action_buttons(ticket, request.user),
        "supporters": User.objects.filter(groups__name="SUPPORT_ENGINEER"),
    }
    return render(request, "portal/ticket_detail.html", context)


@require_POST
@role_required(CUST, SUP)
def ticket_transition(request, pk):
    ticket = get_object_or_404(scoped(SupportTicket.objects.all(), request.user), pk=pk)
    new_status = request.POST.get("status", "")
    if new_status == "ASSIGNED" and role_of(request.user) in SUP:
        assignee = request.user
        chosen = request.POST.get("assignee", "")
        if chosen.isdigit():
            assignee = User.objects.filter(pk=chosen, groups__name="SUPPORT_ENGINEER"
                                           ).first() or request.user
        ticket.assignee = assignee
    try:
        services.change_status(ticket, new_status, request.user,
                               request.POST.get("note", "").strip())
        messages.success(request, f"Ticket is now {label(new_status)}.")
    except ValidationError as error:
        messages.error(request, err_text(error))
    return redirect("ticket_detail", pk=ticket.pk)


# --- STEP 11 --- dashboard, reports, audit --------------------------------
@role_required(OPS, ENG, SUP, ADMIN, DEVOPS, AUD)
def dashboard(request):
    reqs = ServiceRequest.objects.all()
    insts = ServiceInstance.objects.all()
    context = {
        "awaiting_review": reqs.filter(status__in=["SUBMITTED", "UNDER_REVIEW"]).count(),
        "awaiting_info": reqs.filter(status="AWAITING_INFO").count(),
        "provisioning_queue": reqs.filter(status__in=["APPROVED", "PROVISIONING"]).count(),
        "active_services": insts.filter(status="ACTIVE").count(),
        "problem_services": insts.filter(status__in=["DEGRADED", "FAILED"]).count(),
        "open_incidents": SupportTicket.objects.exclude(
            status__in=["RESOLVED", "CLOSED"]).count(),
        "exceptions": insts.filter(status__in=["DEGRADED", "FAILED"])[:5],
        "events": MonitoringEvent.objects.filter(acknowledged=False)[:5],
    }
    return render(request, "portal/dashboard.html", context)


@role_required(OPS, ADMIN, AUD)
def report_services(request):
    rows = ServiceInstance.objects.filter(status="ACTIVE")
    tenant_id = request.GET.get("tenant", "")
    date_from = get_date(request.GET.get("from"))
    date_to = get_date(request.GET.get("to"))
    if tenant_id.isdigit():
        rows = rows.filter(tenant_id=int(tenant_id))
    if date_from:
        rows = rows.filter(created_at__date__gte=date_from)
    if date_to:
        rows = rows.filter(created_at__date__lte=date_to)
    table = (rows.values("tenant__name", "offering__category__name")
             .annotate(total=Count("id")).order_by("tenant__name", "offering__category__name"))
    context = {"table": table, "tenants": Tenant.objects.all(), "tenant_id": tenant_id,
               "date_from": request.GET.get("from", ""), "date_to": request.GET.get("to", "")}
    return render(request, "portal/report_services.html", context)


@role_required(OPS, ADMIN, AUD)
def report_performance(request):
    reqs = ServiceRequest.objects.all()
    tickets = SupportTicket.objects.all()
    tenant_id = request.GET.get("tenant", "")
    date_from = get_date(request.GET.get("from"))
    date_to = get_date(request.GET.get("to"))
    if tenant_id.isdigit():
        reqs = reqs.filter(tenant_id=int(tenant_id))
        tickets = tickets.filter(tenant_id=int(tenant_id))
    if date_from:
        reqs = reqs.filter(created_at__date__gte=date_from)
        tickets = tickets.filter(created_at__date__gte=date_from)
    if date_to:
        reqs = reqs.filter(created_at__date__lte=date_to)
        tickets = tickets.filter(created_at__date__lte=date_to)
    average = tickets.filter(resolved_at__isnull=False).aggregate(
        avg=Avg(ExpressionWrapper(F("resolved_at") - F("created_at"),
                                  output_field=DurationField())))["avg"]
    context = {
        "request_rows": reqs.order_by().values("status").annotate(total=Count("id")),
        "ticket_rows": tickets.order_by().values("status").annotate(total=Count("id")),
        "avg_minutes": round(average.total_seconds() / 60, 1) if average else None,
        "tenants": Tenant.objects.all(), "tenant_id": tenant_id,
        "date_from": request.GET.get("from", ""), "date_to": request.GET.get("to", ""),
    }
    return render(request, "portal/report_performance.html", context)


@role_required(ADMIN, OPS, AUD)
def audit_list(request):
    rows = AuditLog.objects.select_related("actor")
    q = request.GET.get("q", "").strip()
    if q:
        rows = rows.filter(Q(action__icontains=q) | Q(record_type__icontains=q)
                           | Q(actor__username__icontains=q))
    return render(request, "portal/audit_list.html", {"rows": rows[:200], "q": q})
