from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse

from . import services
from .forms import ServiceRequestForm
from .models import (DeploymentRecord, Profile, ServiceCategory, ServiceInstance,
                     ServiceOffering, ServiceRequest, SupportTicket, Tenant)
from .permissions import ALL_ROLES

PW = "test-pass-12345"


class BaseCase(TestCase):
    """Creates two tenants, one user per role and a few records."""

    def setUp(self):
        for role in ALL_ROLES:
            Group.objects.create(name=role)
        self.ta = Tenant.objects.create(name="Tenant A")
        self.tb = Tenant.objects.create(name="Tenant B")
        self.alice = self.make_user("alice", "TENANT_ADMIN", self.ta)
        self.bob = self.make_user("bob", "TENANT_ADMIN", self.tb)
        self.ops = self.make_user("ops", "CLOUD_OPS_MANAGER")
        self.eng = self.make_user("eng", "CLOUD_ENGINEER")
        self.sup = self.make_user("sup", "SUPPORT_ENGINEER")
        self.aud = self.make_user("aud", "AUDITOR")

        category = ServiceCategory.objects.create(name="Hosting")
        self.offer = ServiceOffering.objects.create(
            category=category, name="Web Hosting", description="Test",
            published=True, available=True)
        self.req_a = self.make_request(self.ta, self.alice, "UNDER_REVIEW")
        self.req_b = self.make_request(self.tb, self.bob, "UNDER_REVIEW")
        self.inst_b = ServiceInstance.objects.create(
            tenant=self.tb, offering=self.offer, identifier="SIM-B-1", status="PROVISIONING")
        self.ticket_b = SupportTicket.objects.create(
            tenant=self.tb, created_by=self.bob, description="Problem")

    def make_user(self, name, role, tenant=None):
        user = User.objects.create_user(name, password=PW)
        user.groups.add(Group.objects.get(name=role))
        Profile.objects.create(user=user, tenant=tenant)
        return user

    def make_request(self, tenant, user, status):
        return ServiceRequest.objects.create(
            tenant=tenant, requested_by=user, offering=self.offer, plan="Basic",
            config_notes="Some configuration notes", status=status)

    def login(self, name):
        self.assertTrue(self.client.login(username=name, password=PW))


class TenantIsolationTests(BaseCase):
    def test_other_tenant_request_is_404(self):
        self.login("alice")
        response = self.client.get(reverse("request_detail", args=[self.req_b.pk]))
        self.assertEqual(response.status_code, 404)

    def test_request_list_hides_other_tenant(self):
        self.login("alice")
        response = self.client.get(reverse("request_list"))
        self.assertContains(response, "Tenant A")
        self.assertNotContains(response, "Tenant B")

    def test_other_tenant_instance_and_ticket_are_404(self):
        self.login("alice")
        self.assertEqual(
            self.client.get(reverse("instance_detail", args=[self.inst_b.pk])).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("ticket_detail", args=[self.ticket_b.pk])).status_code, 404)


class PermissionTests(BaseCase):
    def test_customer_cannot_approve(self):
        self.login("alice")
        url = reverse("request_transition", args=[self.req_a.pk])
        response = self.client.post(url, {"status": "APPROVED"})
        self.assertEqual(response.status_code, 403)
        self.req_a.refresh_from_db()
        self.assertEqual(self.req_a.status, "UNDER_REVIEW")

    def test_customer_cannot_provision(self):
        self.login("alice")
        response = self.client.post(reverse("provision", args=[self.req_a.pk]))
        self.assertEqual(response.status_code, 403)

    def test_auditor_cannot_change_tickets(self):
        self.login("aud")
        response = self.client.post(reverse("ticket_transition", args=[self.ticket_b.pk]),
                                    {"status": "TRIAGED"})
        self.assertEqual(response.status_code, 403)

    def test_support_cannot_open_requests(self):
        self.login("sup")
        self.assertEqual(self.client.get(reverse("request_list")).status_code, 403)


class RequestValidationTests(BaseCase):
    def data(self, **extra):
        values = {"offering": self.offer.pk, "request_type": "NEW", "plan": "Basic",
                  "config_notes": "A long enough description"}
        values.update(extra)
        return values

    def test_valid_request(self):
        self.assertTrue(ServiceRequestForm(self.data(), tenant=self.ta).is_valid())

    def test_unpublished_offering_rejected(self):
        self.offer.published = False
        self.offer.save()
        self.assertFalse(ServiceRequestForm(self.data(), tenant=self.ta).is_valid())

    def test_short_notes_rejected(self):
        form = ServiceRequestForm(self.data(config_notes="short"), tenant=self.ta)
        self.assertFalse(form.is_valid())

    def test_suspended_tenant_rejected(self):
        self.ta.status = "SUSPENDED"
        self.ta.save()
        self.assertFalse(ServiceRequestForm(self.data(), tenant=self.ta).is_valid())


class ApprovalAndTransitionTests(BaseCase):
    def test_ops_can_approve(self):
        services.change_status(self.req_a, "APPROVED", self.ops)
        self.req_a.refresh_from_db()
        self.assertEqual(self.req_a.status, "APPROVED")

    def test_customer_cannot_approve_in_service_layer(self):
        with self.assertRaises(PermissionDenied):
            services.change_status(self.req_a, "APPROVED", self.alice)

    def test_cannot_approve_a_draft(self):
        draft = self.make_request(self.ta, self.alice, "DRAFT")
        with self.assertRaises(ValidationError):
            services.change_status(draft, "APPROVED", self.ops)

    def test_invalid_jump_rejected(self):
        submitted = self.make_request(self.ta, self.alice, "SUBMITTED")
        with self.assertRaises(ValidationError):
            services.change_status(submitted, "ACTIVE", self.eng)


class ActivationTests(BaseCase):
    def test_cannot_activate_without_deployment_record(self):
        self.inst_b.validation_evidence = "Looks fine"
        with self.assertRaises(ValidationError):
            services.activate_instance(self.inst_b, self.eng)

    def test_cannot_activate_without_evidence(self):
        DeploymentRecord.objects.create(instance=self.inst_b, environment="sim",
                                        operator=self.eng, outcome="SUCCESS")
        with self.assertRaises(ValidationError):
            services.activate_instance(self.inst_b, self.eng)

    def test_activation_works_with_both(self):
        DeploymentRecord.objects.create(instance=self.inst_b, environment="sim",
                                        operator=self.eng, outcome="SUCCESS")
        self.inst_b.validation_evidence = "Health check passed"
        services.activate_instance(self.inst_b, self.eng)
        self.inst_b.refresh_from_db()
        self.assertEqual(self.inst_b.status, "ACTIVE")

    def test_customer_cannot_activate(self):
        DeploymentRecord.objects.create(instance=self.inst_b, environment="sim",
                                        operator=self.eng, outcome="SUCCESS")
        self.inst_b.validation_evidence = "Health check passed"
        with self.assertRaises(PermissionDenied):
            services.activate_instance(self.inst_b, self.bob)

    def test_full_journey(self):
        services.change_status(self.req_a, "APPROVED", self.ops)
        inst = services.provision_request(self.req_a, self.eng)
        self.assertTrue(inst.simulated)
        self.req_a.refresh_from_db()
        self.assertEqual(self.req_a.status, "VALIDATION")
        with self.assertRaises(ValidationError):
            services.activate_instance(inst, self.eng)  # no evidence yet
        inst.validation_evidence = "Endpoint reachable (simulated)"
        services.activate_instance(inst, self.eng)
        self.req_a.refresh_from_db()
        self.assertEqual(self.req_a.status, "ACTIVE")


class TicketWorkflowTests(BaseCase):
    def test_full_ticket_flow(self):
        ticket = self.ticket_b
        for new_status in ("TRIAGED", "ASSIGNED", "IN_PROGRESS", "RESOLVED"):
            services.change_status(ticket, new_status, self.sup)
        self.assertIsNotNone(ticket.resolved_at)
        services.change_status(ticket, "CLOSED", self.sup)
        self.assertEqual(ticket.status, "CLOSED")

    def test_open_cannot_jump_to_closed(self):
        with self.assertRaises(ValidationError):
            services.change_status(self.ticket_b, "CLOSED", self.sup)

    def test_customer_cannot_triage(self):
        with self.assertRaises(PermissionDenied):
            services.change_status(self.ticket_b, "TRIAGED", self.bob)
