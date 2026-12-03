import os
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.utils import timezone

from portal.models import (BackupRecord, DeploymentRecord, InvoiceRecord, MonitoringEvent,
                           Profile, ResourceAllocation, ServiceCategory, ServiceInstance,
                           ServiceOffering, ServiceRequest, Subscription, SupportTicket,
                           Tenant, UsageRecord)
from portal.permissions import ALL_ROLES

User = get_user_model()

CATEGORIES = ["Compute", "Hosting", "Storage", "Database", "Networking", "Backup",
              "Security", "Managed Services"]

OFFERINGS = [
    # category, name, description, indicative price, quotation required?
    ("Compute", "Virtual Server - Small", "2 vCPU, 4 GB RAM server.", "R450 per month", False),
    ("Compute", "Virtual Server - Medium", "4 vCPU, 8 GB RAM server.", "R850 per month", False),
    ("Hosting", "Website Hosting - Standard", "Managed hosting with TLS.", "R250 per month", False),
    ("Storage", "Cloud Storage - 500 GB", "Object storage for files.", "R180 per month", False),
    ("Database", "Managed Database - Small", "Managed PostgreSQL.", "R600 per month", False),
    ("Networking", "Private Network (VPN)", "Site-to-site VPN.", "R350 per month", False),
    ("Backup", "Backup and Recovery - Basic", "Scheduled backups.", "R150 per month", False),
    ("Security", "Security Configuration Review", "Review and hardening.", "Quote required", True),
    ("Managed Services", "Managed Infrastructure Support", "Ongoing support.", "Quote required", True),
]


class Command(BaseCommand):
    help = "Create demo roles, users and data. TEST DATA ONLY."

    def handle(self, *args, **options):
        password = os.environ.get("SEED_PASSWORD", "ChangeMe-12345")
        groups = {r: Group.objects.get_or_create(name=r)[0] for r in ALL_ROLES}

        karoo, _ = Tenant.objects.get_or_create(
            name="Karoo Retail (Pty) Ltd",
            defaults={"region": "Gauteng", "contact_email": "it@karoo.example"})
        savanna, _ = Tenant.objects.get_or_create(
            name="Savanna Health (Pty) Ltd",
            defaults={"region": "North West", "contact_email": "it@savanna.example"})

        def make_user(username, role, tenant=None, superuser=False):
            user, created = User.objects.get_or_create(
                username=username, defaults={"email": f"{username}@example.test"})
            if created:
                user.set_password(password)
            user.is_staff = superuser
            user.is_superuser = superuser
            user.save()
            user.groups.set([groups[role]])
            Profile.objects.update_or_create(user=user, defaults={"tenant": tenant})
            return user

        make_user("admin1", "PLATFORM_ADMIN", superuser=True)
        make_user("ops1", "CLOUD_OPS_MANAGER")
        eng = make_user("eng1", "CLOUD_ENGINEER")
        make_user("devops1", "DEVOPS_ENGINEER")
        make_user("support1", "SUPPORT_ENGINEER")
        make_user("auditor1", "AUDITOR")
        karoo_admin = make_user("karoo_admin", "TENANT_ADMIN", karoo)
        make_user("karoo_user", "CUSTOMER_USER", karoo)
        savanna_admin = make_user("savanna_admin", "TENANT_ADMIN", savanna)
        make_user("savanna_user", "CUSTOMER_USER", savanna)

        for name in CATEGORIES:
            ServiceCategory.objects.get_or_create(name=name)
        offerings = []
        for cat, name, desc, price, quote in OFFERINGS:
            offering, _ = ServiceOffering.objects.get_or_create(
                name=name,
                defaults={"category": ServiceCategory.objects.get(name=cat),
                          "description": desc, "price_model": price, "quote_required": quote,
                          "prerequisites": "A registered tenant account.",
                          "limitations": "Simulated service in this prototype. No uptime promise.",
                          "available": True, "published": True})
            offerings.append(offering)

        if ServiceRequest.objects.exists():
            self.stdout.write("Demo requests already exist - nothing more to add.")
            return

        self.build(karoo, "KAR", karoo_admin, eng, offerings, instance_state="DEGRADED")
        self.build(savanna, "SAV", savanna_admin, eng, offerings, instance_state="FAILED")
        self.stdout.write(self.style.SUCCESS("Demo data created. Password = SEED_PASSWORD"))

    def build(self, tenant, tag, owner, eng, offerings, instance_state):
        now = timezone.now()
        today = now.date()
        web, vm, db = offerings[2], offerings[0], offerings[4]

        ServiceRequest.objects.create(
            tenant=tenant, requested_by=owner, offering=vm, plan="Small",
            config_notes="Need a small server for our stock system.", status="SUBMITTED")
        ServiceRequest.objects.create(
            tenant=tenant, requested_by=owner, offering=db, plan="Small",
            config_notes="PostgreSQL for the reporting database.", status="APPROVED",
            review_note="Approved by operations.")
        done = ServiceRequest.objects.create(
            tenant=tenant, requested_by=owner, offering=web, plan="Standard",
            config_notes="Company website with TLS certificate.", status="ACTIVE")

        active = ServiceInstance.objects.create(
            tenant=tenant, request=done, offering=web, identifier=f"SIM-{tag}-001",
            environment="sandbox (simulated)", config_summary="Standard website hosting",
            endpoint=f"sim://nebula/{tag}/001", simulated=True, status="ACTIVE",
            validation_evidence="Health check passed (simulated).", started_at=now)
        problem = ServiceInstance.objects.create(
            tenant=tenant, offering=vm, identifier=f"SIM-{tag}-002",
            environment="sandbox (simulated)", config_summary="Small server",
            endpoint=f"sim://nebula/{tag}/002", simulated=True, status=instance_state,
            validation_evidence="Validated at provisioning (simulated).", started_at=now)

        for inst in (active, problem):
            DeploymentRecord.objects.create(instance=inst, environment="sandbox (simulated)",
                                            operator=eng, outcome="SUCCESS",
                                            notes="Simulated provisioning")
            ResourceAllocation.objects.create(instance=inst, cpu=2, memory_gb=4,
                                              storage_gb=50, network="private-sim")
            Subscription.objects.create(tenant=tenant, instance=inst, plan="Standard",
                                        start_date=today, commercial_ref=f"SIM-{inst.identifier}")
            for i in range(6):
                UsageRecord.objects.create(instance=inst, metric="storage_gb",
                                           value=40 + i, period=today - timedelta(days=i))
                UsageRecord.objects.create(instance=inst, metric="compute_hours",
                                           value=20 + i, period=today - timedelta(days=i))
            BackupRecord.objects.create(instance=inst, policy="Daily, keep 7", schedule="02:00",
                                        last_run=now, result="COMPLETED", retention="7 days",
                                        restore_test_status="NOT_TESTED")

        MonitoringEvent.objects.create(instance=problem, metric="cpu_load", severity="WARNING",
                                       message="High CPU load (mock event)")
        InvoiceRecord.objects.create(tenant=tenant, reference=f"INV-{tag}-0001", amount="1250.00",
                                     due_date=today + timedelta(days=14), payment_status="UNPAID")
        SupportTicket.objects.create(tenant=tenant, instance=active, created_by=owner,
                                     category="Incident", severity="MEDIUM",
                                     description="Website is slow in the afternoons.",
                                     status="OPEN")
        SupportTicket.objects.create(tenant=tenant, instance=active, created_by=owner,
                                     category="Request", severity="LOW",
                                     description="Please add a second domain name.",
                                     status="RESOLVED", resolved_at=now,
                                     responded_at=now - timedelta(hours=2))
