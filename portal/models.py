from django.conf import settings
from django.db import models

User = settings.AUTH_USER_MODEL


class StatusMixin(models.Model):
    """Gives a model a readable status label and a badge colour."""

    class Meta:
        abstract = True

    @property
    def status_label(self):
        return self.status.replace("_", " ").title()

    @property
    def badge(self):
        good = ("ACTIVE", "APPROVED", "RESOLVED", "CLOSED", "COMPLETED", "DECOMMISSIONED")
        bad = ("FAILED", "REJECTED", "CANCELLED")
        warn = ("DEGRADED", "ESCALATED", "AWAITING_INFO", "WAITING_CUSTOMER", "SUSPENDED")
        if self.status in good:
            return "success"
        if self.status in bad:
            return "danger"
        if self.status in warn:
            return "warning"
        return "primary"


class Tenant(models.Model):
    name = models.CharField(max_length=120, unique=True)
    contact_email = models.EmailField(blank=True)
    region = models.CharField(max_length=60, blank=True)
    status = models.CharField(max_length=20, default="ACTIVE")  # ACTIVE or SUSPENDED

    def __str__(self):
        return self.name


class Profile(models.Model):
    """Links a login user to a tenant. Empty tenant = internal JJK staff."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    tenant = models.ForeignKey(Tenant, null=True, blank=True, on_delete=models.PROTECT)

    def __str__(self):
        return self.user.get_username()


class ServiceCategory(models.Model):
    name = models.CharField(max_length=60, unique=True)

    class Meta:
        verbose_name_plural = "service categories"

    def __str__(self):
        return self.name


class ServiceOffering(models.Model):
    category = models.ForeignKey(ServiceCategory, on_delete=models.PROTECT)
    name = models.CharField(max_length=120)
    description = models.TextField()
    prerequisites = models.TextField(blank=True)
    limitations = models.TextField(blank=True)
    price_model = models.CharField(max_length=120, blank=True)  # indicative only
    quote_required = models.BooleanField(default=False)
    available = models.BooleanField(default=True)
    published = models.BooleanField(default=False)

    def __str__(self):
        return self.name


class ServiceRequest(StatusMixin):
    TYPES = [("NEW", "New service"), ("UPGRADE", "Upgrade"), ("CHANGE", "Change"),
             ("RENEWAL", "Renewal"), ("CANCELLATION", "Cancellation")]
    STATUSES = ["DRAFT", "SUBMITTED", "UNDER_REVIEW", "AWAITING_INFO", "QUOTED", "APPROVED",
                "REJECTED", "PROVISIONING", "VALIDATION", "ACTIVE", "FAILED", "CANCELLED",
                "COMPLETED"]

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT)
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="requests_made")
    offering = models.ForeignKey(ServiceOffering, on_delete=models.PROTECT)
    request_type = models.CharField(max_length=20, choices=TYPES, default="NEW")
    plan = models.CharField(max_length=60, blank=True)
    config_notes = models.TextField()
    status = models.CharField(max_length=30, default="DRAFT", db_index=True)
    assigned_engineer = models.ForeignKey(User, null=True, blank=True,
                                          on_delete=models.SET_NULL,
                                          related_name="assigned_requests")
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Request {self.pk} ({self.offering})"


class ServiceInstance(StatusMixin):
    STATUSES = ["PENDING", "PROVISIONING", "ACTIVE", "DEGRADED", "SUSPENDED", "MAINTENANCE",
                "FAILED", "DECOMMISSIONING", "DECOMMISSIONED"]

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT)
    request = models.OneToOneField(ServiceRequest, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="instance")
    offering = models.ForeignKey(ServiceOffering, on_delete=models.PROTECT)
    identifier = models.CharField(max_length=60, unique=True)
    environment = models.CharField(max_length=40, default="sandbox")
    config_summary = models.TextField(blank=True)
    endpoint = models.CharField(max_length=200, blank=True)
    simulated = models.BooleanField(default=True)
    status = models.CharField(max_length=30, default="PENDING", db_index=True)
    validation_evidence = models.TextField(blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return self.identifier


class ResourceAllocation(models.Model):
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="allocations")
    cpu = models.PositiveIntegerField(default=1)
    memory_gb = models.PositiveIntegerField(default=1)
    storage_gb = models.PositiveIntegerField(default=10)
    network = models.CharField(max_length=60, blank=True)


class Subscription(models.Model):
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT)
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="subscriptions")
    plan = models.CharField(max_length=60)
    billing_period = models.CharField(max_length=20, default="MONTHLY")
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    renewal_status = models.CharField(max_length=20, default="AUTO")
    commercial_ref = models.CharField(max_length=60, blank=True)


class UsageRecord(models.Model):
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="usage")
    metric = models.CharField(max_length=40)  # storage_gb, compute_hours, bandwidth_gb
    value = models.DecimalField(max_digits=12, decimal_places=2)
    period = models.DateField()
    simulated = models.BooleanField(default=True)


class InvoiceRecord(models.Model):
    """Never store card numbers here. Reference, amount and status only."""

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT)
    reference = models.CharField(max_length=40, unique=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default="ZAR")
    due_date = models.DateField()
    payment_status = models.CharField(max_length=20, default="UNPAID")  # simulated


class SupportTicket(StatusMixin):
    STATUSES = ["OPEN", "TRIAGED", "ASSIGNED", "IN_PROGRESS", "WAITING_CUSTOMER", "ESCALATED",
                "RESOLVED", "CLOSED"]
    SEVERITIES = [("LOW", "Low"), ("MEDIUM", "Medium"), ("HIGH", "High"), ("CRITICAL", "Critical")]

    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT)
    instance = models.ForeignKey(ServiceInstance, null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="tickets")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="tickets_raised")
    category = models.CharField(max_length=60, default="Incident")
    severity = models.CharField(max_length=10, choices=SEVERITIES, default="MEDIUM")
    description = models.TextField()
    status = models.CharField(max_length=30, default="OPEN", db_index=True)
    assignee = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="tickets_assigned")
    responded_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class DeploymentRecord(models.Model):
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="deployments")
    environment = models.CharField(max_length=60)
    operator = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    outcome = models.CharField(max_length=20)  # SUCCESS or FAILED
    notes = models.TextField(blank=True)
    rollback_reference = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class MonitoringEvent(models.Model):
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="events")
    metric = models.CharField(max_length=60)
    severity = models.CharField(max_length=20, default="INFO")
    message = models.CharField(max_length=200, blank=True)
    acknowledged = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class BackupRecord(models.Model):
    instance = models.ForeignKey(ServiceInstance, on_delete=models.CASCADE,
                                 related_name="backups")
    policy = models.CharField(max_length=80)
    schedule = models.CharField(max_length=60)
    last_run = models.DateTimeField(null=True, blank=True)
    result = models.CharField(max_length=20, blank=True)
    retention = models.CharField(max_length=60, blank=True)
    restore_test_status = models.CharField(max_length=20, default="NOT_TESTED")


class AuditLog(models.Model):
    actor = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=60)
    record_type = models.CharField(max_length=60)
    record_id = models.IntegerField(default=0)
    outcome = models.CharField(max_length=20, default="OK")
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-id"]
