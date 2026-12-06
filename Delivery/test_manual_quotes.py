from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from users.models import CustomUser
from .models import DeliveryDriver, DeliveryRequest


class ManualDeliveryQuoteTests(TestCase):
    def setUp(self):
        self.customer = CustomUser.objects.create(email="quote-customer@example.test")
        self.other = CustomUser.objects.create(email="quote-other@example.test")
        self.operator = CustomUser.objects.create(email="quote-staff@example.test", is_staff=True)
        self.client = APIClient()
        notifier = patch("Delivery.views.publish_delivery_status")
        self.notify = notifier.start()
        self.addCleanup(notifier.stop)

    def post(self, user, url, data):
        self.client.force_authenticate(user)
        return self.client.post(url, data, format="json")

    def test_manual_delivery_lifecycle(self):
        for vehicle in DeliveryRequest.MANUAL_VEHICLES:
            with self.subTest(vehicle=vehicle):
                self.check_lifecycle(vehicle)

    def check_lifecycle(self, vehicle):
        requests = "/api/delivery/requests/"
        payload = {
            "type": "package", "vehicle_type": vehicle,
            "pickup_zone": "libreville", "dropoff_zone": "owendo",
            "pickup_label": "Point de départ", "pickup_lat": 0.4, "pickup_lng": 9.4,
            "dropoff_label": "Point d’arrivée", "dropoff_lat": 0.35, "dropoff_lng": 9.5,
            "contact_name": "Client", "contact_phone": "077010203",
        }
        if vehicle == DeliveryDriver.VEHICLE_VAN:
            payload["van_service"] = "shipping"
        initial = self.post(self.customer, requests + "quote/", payload)
        self.assertEqual(initial.status_code, 200, initial.data)
        self.assertIsNone(initial.data["total"])
        created = self.post(self.customer, requests, {**payload, "quote_token": initial.data["quote_token"]})
        self.assertEqual(created.status_code, 201, created.data)
        self.assertEqual(created.data["status"], "operator_required")
        delivery_id = created.data["id"]
        queue = f"/api/delivery/operator/queue/{delivery_id}/"
        answer = f"{requests}{delivery_id}/answer-quote/"
        send = queue + "send-quote/"
        assign = queue + "assign_driver/"
        driver = DeliveryDriver.objects.create(
            user=CustomUser.objects.create(email=f"driver-{vehicle}@example.test"),
            full_name="Livreur", phone=f"7{delivery_id:08d}", vehicle_type=vehicle,
            is_active=True, is_available=True, is_verified=True, onboarding_completed=True,
        )
        assignment = {"driver_id": driver.pk}
        self.assertEqual(self.post(self.operator, assign, assignment).status_code, 409)
        self.assertEqual(self.post(self.customer, send, {"amount": 4000, "version": 0}).status_code, 403)
        self.assertEqual(self.post(self.operator, send, {"amount": 1000001, "version": 0}).status_code, 400)
        first = self.post(self.operator, send, {"amount": 4000, "version": 0})
        self.assertEqual(first.status_code, 200, first.data)
        self.assertIsNotNone(first.data["quote_sent_at"])
        self.assertEqual(self.notify.call_args.kwargs["notification_status"], "quote_sent")
        self.assertEqual(self.post(self.operator, send, {"amount": 4500, "version": 0}).status_code, 409)
        self.assertEqual(self.post(self.operator, send, {"amount": 4500, "version": 1}).status_code, 200)
        from notifications.delivery_tasks import _send_status
        with patch("notifications.fcm.notify_client_update") as push:
            _send_status(delivery_id, "operator_required", 1)
            push.assert_not_called()
            _send_status(delivery_id, "operator_required", 2)
            push.assert_called_once_with(self.customer, "delivery", delivery_id, "quote_sent")
        accept = {"decision": "accepted", "version": 2}
        self.assertEqual(self.post(self.other, answer, accept).status_code, 404)
        self.assertEqual(self.post(self.customer, answer, {**accept, "version": 1}).status_code, 409)
        refused = self.post(self.customer, answer, {"decision": "refused", "version": 2})
        self.assertEqual(refused.data["quote_status"], "refused")
        self.assertEqual(self.post(self.operator, assign, assignment).status_code, 409)
        self.assertEqual(self.post(self.operator, send, {"amount": 5000, "version": 2}).status_code, 200)
        accept["version"] = 3
        accepted = self.post(self.customer, answer, accept)
        self.assertEqual(accepted.data["final_price"], 5000)
        duplicate = self.post(self.customer, answer, accept)
        self.assertEqual(duplicate.data["quote_answered_at"], accepted.data["quote_answered_at"])
        self.assertEqual(self.post(self.operator, send, {"amount": 5500, "version": 3}).status_code, 409)
        self.client.force_authenticate(self.operator)
        self.assertEqual(self.client.get(queue + "eligible-drivers/").data[0]["id"], driver.pk)
        driver.vehicle_type = "moto"
        driver.save(update_fields=["vehicle_type"])
        self.assertEqual(self.post(self.operator, assign, assignment).status_code, 409)
        driver.vehicle_type = vehicle
        driver.save(update_fields=["vehicle_type"])
        self.assertEqual(self.post(self.operator, assign, assignment).status_code, 200)
        self.assertEqual(self.post(self.operator, assign, assignment).status_code, 200)
        delivery = DeliveryRequest.objects.get(pk=delivery_id)
        self.assertEqual((delivery.status, delivery.assigned_driver_id, delivery.final_price), ("assigned", driver.pk, 5000))
        cash = f"/api/delivery/drivers/me/{delivery_id}/confirm-cash/"
        self.assertEqual(self.post(driver.user, cash, {"amount": 4500, "received": True}).status_code, 400)
        payment = self.post(driver.user, cash, {"amount": 5000, "received": True})
        self.assertEqual(payment.status_code, 200, payment.data)
        self.assertTrue(payment.data["is_paid"])
        self.assertEqual(Decimal(payment.data["payment_allocation"]["paid_amount"]), Decimal(5000))
        self.client.force_authenticate(self.customer)
        history = self.client.get(requests, {"manual_quote": "1"}).data
        rows = history if isinstance(history, list) else history["results"]
        self.assertIn(delivery_id, [row["id"] for row in rows])
