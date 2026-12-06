from datetime import datetime, timezone

from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from users.models import BusinessCompany, CustomUser
from .models import BusinessHandover, BusinessInvoiceDraft, DeliveryDriver, DeliveryPaymentAllocation, DeliveryRequest


class BusinessBillingTests(TestCase):
    month = "2025-02"
    february = datetime(2025, 2, 10, tzinfo=timezone.utc)

    def setUp(self):
        self.company = BusinessCompany.objects.create(name="Entreprise A")
        self.other = BusinessCompany.objects.create(name="Entreprise B")
        self.admin = CustomUser.objects.create(email="billing-admin@example.test")
        self.member = CustomUser.objects.create(email="billing-member@example.test")
        self.company.memberships.create(user=self.admin, role="admin")
        self.company.memberships.create(user=self.member, role="member")
        self.driver = DeliveryDriver.objects.create(full_name="Livreur", phone="077010203")
        self.client = APIClient()
        self.login(self.admin)

    def login(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def path(self, action, company=None, month=None):
        pk = (company or self.company).pk
        return f"/api/business/companies/{pk}/billing/{action}/?month={month or self.month}"

    def delivery(self, *, company=None, verified=True, paid=True, cash_at=None, proof_at=None, status="delivered"):
        delivery = DeliveryRequest.objects.create(
            user=self.admin, business_company=company or self.company, status=status,
            is_paid=paid, cash_received_at=(cash_at or self.february) if paid else None,
            estimated_price=9999, final_price=9999,
        )
        DeliveryRequest.objects.filter(pk=delivery.pk).update(created_at=self.february)
        if verified:
            BusinessHandover.objects.create(
                delivery=delivery, verified_at=proof_at or self.february, verified_by=self.driver,
            )
        if paid:
            DeliveryPaymentAllocation.objects.create(
                request=delivery, driver=self.driver, paid_amount=1500, commission_rate=".22",
                platform_amount=330, driver_amount=1170,
            )
        return delivery

    def test_report_uses_settlement_and_verification_dates_and_local_period(self):
        self.delivery()
        self.delivery(verified=False)
        self.delivery(paid=False)
        self.delivery(company=self.other)
        self.delivery(status="cancelled")
        self.delivery(proof_at=datetime(2025, 2, 28, 23, tzinfo=timezone.utc))
        self.delivery(cash_at=datetime(2025, 2, 28, 22, 59, tzinfo=timezone.utc))
        report = self.client.get(self.path("report"))
        self.assertEqual(report.status_code, 200, report.data)
        self.assertEqual(report.data["requests_created"], 6)
        self.assertEqual(report.data["requests_by_status"]["cancelled"], 1)
        self.assertEqual(report.data["paid_verified_count"], 2)
        self.assertEqual(report.data["paid_total"], "3000.00")
        self.assertEqual(self.client.get(self.path("report", month="2025-03")).data["paid_total"], "1500.00")

    def test_draft_is_immutable_idempotent_and_exportable(self):
        delivery = self.delivery()
        self.assertEqual(self.client.get(self.path("draft")).status_code, 404)
        draft = self.client.post(self.path("draft"))
        self.assertEqual(draft.status_code, 201, draft.data)
        self.assertEqual(draft.data["status"], "draft")
        self.assertEqual(draft.data["lines"][0]["delivery_id"], delivery.pk)
        self.assertEqual(draft.data["paid_total"], "1500.00")
        self.company.name = "Nouveau nom"
        self.company.save(update_fields=["name"])
        DeliveryPaymentAllocation.objects.filter(request=delivery).update(paid_amount=10)
        again = self.client.post(self.path("draft"))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data, draft.data)
        self.assertEqual(BusinessInvoiceDraft.objects.count(), 1)
        csv = self.client.get(self.path("export"))
        self.assertEqual(csv.status_code, 200)
        self.assertEqual(csv.headers["Cache-Control"], "no-store")
        self.assertIn("1500.00", csv.content.decode("utf-8-sig"))

    def test_billing_rights_and_unavailable_months(self):
        self.delivery()
        self.assertEqual(self.client.get(self.path("report", company=self.other)).status_code, 404)
        self.assertEqual(self.client.post(self.path("draft", month="2025-13")).status_code, 400)
        self.assertEqual(self.client.post(self.path("draft", month="2025-01")).status_code, 400)
        from django.utils.timezone import localdate

        self.assertEqual(self.client.post(self.path("draft", month=localdate().strftime("%Y-%m"))).status_code, 400)
        self.assertEqual(self.client.post(self.path("draft")).status_code, 201)
        self.login(self.member)
        for action in ("report", "draft", "export"):
            self.assertEqual(self.client.get(self.path(action)).status_code, 403)
        self.assertEqual(self.client.post(self.path("draft")).status_code, 403)
        self.login(self.admin)
        self.company.memberships.filter(user=self.admin).update(active=False)
        self.assertEqual(self.client.get(self.path("export")).status_code, 404)
