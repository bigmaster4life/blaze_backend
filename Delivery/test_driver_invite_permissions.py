from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from .models import DeliveryDriver


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DriverInvitePermissionTests(APITestCase):
    def test_invite_requires_staff_and_creates_driver_with_email(self):
        user_model = get_user_model()
        customer = user_model.objects.create(email="customer@example.test")
        staff = user_model.objects.create(
            email="staff@example.test", is_staff=True
        )
        url = reverse("delivery-driver-create")
        payload = {
            "full_name": "Aline Test",
            "phone": "077010203",
            "email": "driver@example.test",
            "city": "libreville",
            "vehicle_type": "moto",
        }

        self.assertEqual(self.client.post(url, payload, format="json").status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(customer)}")
        self.assertEqual(self.client.post(url, payload, format="json").status_code, 403)
        self.assertFalse(DeliveryDriver.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(DeliveryDriver.objects.get().user.email, payload["email"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [payload["email"]])
