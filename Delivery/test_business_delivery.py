from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from users.models import BusinessCompany, BusinessMembership, CustomUser
from .models import DeliveryDriver, DeliveryRequest


class BusinessDeliveryTests(TestCase):
    endpoint = "/api/delivery/requests/"
    payload = {
        "type": "package", "vehicle_type": "van", "van_service": "shipping",
        "pickup_zone": "libreville", "pickup_label": "Départ", "pickup_lat": .4, "pickup_lng": 9.4,
        "dropoff_zone": "owendo", "dropoff_label": "Arrivée", "dropoff_lat": .35, "dropoff_lng": 9.5,
        "contact_name": "Client", "contact_phone": "077010203", "payment_payer": "recipient",
    }

    def setUp(self):
        self.company = BusinessCompany.objects.create(name="Entreprise")
        self.other_company = BusinessCompany.objects.create(name="Autre entreprise")
        self.creator = CustomUser.objects.create(email="creator@biz.test")
        self.member = CustomUser.objects.create(email="member@biz.test")
        self.outsider = CustomUser.objects.create(email="outsider@biz.test")
        self.operator = CustomUser.objects.create(email="operator@biz.test", is_staff=True)
        self.driver_user = CustomUser.objects.create(email="driver@biz.test")
        self.driver = DeliveryDriver.objects.create(
            user=self.driver_user, full_name="Livreur", phone="077010203", vehicle_type="van",
            is_verified=True, onboarding_completed=True, is_active=True, is_available=True,
        )
        self.membership = self.company.memberships.create(user=self.creator, role=BusinessMembership.Role.ADMIN)
        self.company.memberships.create(user=self.member, role=BusinessMembership.Role.MEMBER)
        self.other_company.memberships.create(user=self.creator, role=BusinessMembership.Role.ADMIN)
        self.client = APIClient()

    def as_user(self, user):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")

    def request_delivery(self, vehicle="van"):
        self.as_user(self.creator)
        data = {**self.payload, "vehicle_type": vehicle, "business_company": self.company.pk}
        if vehicle != "van":
            data.pop("van_service")
        quote = self.client.post(self.endpoint + "quote/", data, format="json")
        self.assertEqual(quote.status_code, 200, quote.data)
        body = {**data, "quote_token": quote.data["quote_token"]}
        replay = self.client.post(self.endpoint, {**body, "business_company": self.other_company.pk}, format="json")
        self.assertEqual(replay.status_code, 400)
        created = self.client.post(self.endpoint, body, format="json")
        self.assertEqual(created.status_code, 201, created.data)
        return created.data["id"]

    def test_company_scoping_and_revocation(self):
        pk = self.request_delivery()
        detail = f"{self.endpoint}{pk}/"
        self.as_user(self.member)
        self.assertEqual(self.client.get(detail).status_code, 200)
        self.assertEqual(self.client.get(self.endpoint).data, [])
        result = self.client.get(self.endpoint, {"business_company": self.company.pk})
        self.assertEqual([row["id"] for row in result.data["results"]], [pk])
        self.as_user(self.outsider)
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.get(detail + "driver_location/").status_code, 404)
        self.assertEqual(self.client.post(detail + "handover-code/").status_code, 404)
        self.assertEqual(self.client.post(self.endpoint + "quote/", {
            **self.payload, "business_company": self.company.pk,
        }, format="json").status_code, 400)
        self.as_user(self.creator)
        self.membership.active = False
        self.membership.save(update_fields=["active"])
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.post(detail + "answer-quote/", {
            "version": 1, "decision": "accepted",
        }, format="json").status_code, 404)

    def test_van_quote_and_handover_proof(self):
        self.check_quote_and_handover("van")

    def test_boat_quote_and_handover_proof(self):
        self.check_quote_and_handover("boat")

    def check_quote_and_handover(self, vehicle):
        self.driver.vehicle_type = vehicle
        self.driver.save(update_fields=["vehicle_type"])
        pk = self.request_delivery(vehicle)
        detail = f"{self.endpoint}{pk}/"
        queue = f"/api/delivery/operator/queue/{pk}/"
        driver_path = f"/api/delivery/drivers/me/{pk}/"
        self.as_user(self.operator)
        self.assertEqual(self.client.post(queue + "send-quote/", {"amount": 5000, "version": 0}).status_code, 200)
        self.as_user(self.member)
        self.assertEqual(self.client.post(detail + "answer-quote/", {"version": 1, "decision": "accepted"}).status_code, 200)
        self.assertEqual(self.client.post(detail + "handover-code/").status_code, 409)
        self.as_user(self.operator)
        self.assertEqual(self.client.post(queue + "assign_driver/", {"driver_id": self.driver.pk}).status_code, 200)
        self.as_user(self.driver_user)
        self.assertEqual(self.client.post(driver_path + "mark-picked-up/").status_code, 200)
        self.assertEqual(self.client.post(driver_path + "mark-delivered/").status_code, 400)
        self.as_user(self.member)
        with patch("Delivery.services.handover.secrets.randbelow", side_effect=[123, 456]):
            old = self.client.post(detail + "handover-code/").data["code"]
            issued = self.client.post(detail + "handover-code/")
        self.assertEqual(issued["Cache-Control"], "no-store")
        self.assertEqual(old, "000123")
        self.assertEqual(self.client.get(detail).data["handover_verified_at"], None)
        self.assertNotIn("digest", self.client.get(detail).data)
        self.as_user(self.driver_user)
        for _ in range(5):
            self.assertEqual(self.client.post(driver_path + "mark-delivered/", {"handover_code": old}).status_code, 400)
        self.assertEqual(self.client.post(driver_path + "mark-delivered/", {"handover_code": "000456"}).status_code, 400)
        self.as_user(self.member)
        code = self.client.post(detail + "handover-code/").data["code"]
        self.as_user(self.driver_user)
        self.assertEqual(self.client.post(driver_path + "mark-delivered/", {"handover_code": code}).status_code, 200)
        self.assertEqual(self.client.post(driver_path + "mark-delivered/", {"handover_code": code}).status_code, 200)
        delivery = DeliveryRequest.objects.get(pk=pk)
        self.assertEqual(delivery.handover.verified_by, self.driver)
        self.assertLessEqual(delivery.handover.verified_at, timezone.now())
        self.assertEqual(delivery.handover.digest, "")
        self.as_user(self.member)
        self.assertIsNotNone(self.client.get(detail).data["handover_verified_at"])
        self.assertEqual(self.client.post(detail + "handover-code/").status_code, 409)
