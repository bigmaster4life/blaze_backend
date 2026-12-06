from django.contrib.auth import get_user_model
from django.core import mail
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import AccessToken

from .models import BusinessCompany, BusinessMembership


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BusinessCompanyTests(APITestCase):
    companies = "/api/business/companies/"

    def setUp(self):
        users = get_user_model().objects
        self.staff = users.create(email="manager@blaze.test", is_staff=True, user_type="manager_staff")
        self.employee = users.create(email="employee@blaze.test", is_staff=True, user_type="employee_staff")
        self.admin = users.create(email="admin@example.test", email_verified=True)
        self.member = users.create(email="member@example.test", email_verified=True)
        self.other = users.create(email="other@example.test", email_verified=True)
        self.personal = users.create(email="personal@example.test")

    def login(self, user):
        token = str(AccessToken.for_user(user))
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return token

    def create_company(self, name, admin):
        self.login(self.staff)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.companies, {
                "name": name, "administrator_email": admin.email,
            }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def test_creation_is_restricted_and_notifies_designated_administrator(self):
        payload = {"name": "Entreprise", "administrator_email": self.admin.email}
        self.assertEqual(self.client.post(self.companies, payload).status_code, 401)
        for user in (self.member, self.employee):
            self.login(user)
            self.assertEqual(self.client.post(self.companies, payload).status_code, 403)
        self.login(self.staff)
        response = self.client.post(self.companies, {
            **payload, "administrator_email": self.personal.email,
        }, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BusinessCompany.objects.exists())

        company = self.create_company("Entreprise", self.admin)
        self.assertEqual(mail.outbox[0].to, [self.admin.email])
        self.assertEqual(self.client.get(self.companies).data, [])
        self.login(self.admin)
        self.assertEqual(self.client.get(self.companies).data, [
            {"id": company, "name": "Entreprise", "role": "admin"},
        ])

    def test_admin_adds_member_and_revocation_takes_effect_for_existing_jwt(self):
        company = self.create_company("Entreprise", self.admin)
        detail = f"{self.companies}{company}/"
        self.login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(detail + "members/", {"email": self.member.email}, format="json")
            self.assertEqual(response.status_code, 201, response.data)
            duplicate = self.client.post(detail + "members/", {"email": self.member.email}, format="json")
            self.assertEqual(duplicate.status_code, 200)
        member_path = detail + f"members/{response.data['id']}/"
        self.assertEqual([message.to for message in mail.outbox], [[self.admin.email], [self.member.email]])

        token = self.login(self.member)
        self.assertEqual(self.client.get(detail).data["role"], "member")
        self.assertEqual(self.client.get(detail + "members/").status_code, 403)
        self.assertEqual(self.client.patch(member_path, {"role": "admin"}).status_code, 403)
        self.login(self.admin)
        self.assertEqual(self.client.patch(member_path, {"active": False}).status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(self.client.get(detail).status_code, 404)
        self.assertEqual(self.client.get(self.companies).data, [])
        self.assertEqual(self.client.get("/api/users/me/").status_code, 200)

        self.login(self.admin)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.client.patch(member_path, {"active": True}).status_code, 200)
        self.assertEqual(mail.outbox[-1].to, [self.member.email])
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(self.client.get(detail).status_code, 200)

    def test_company_scope_and_roles_are_independent(self):
        first = self.create_company("A", self.admin)
        second = self.create_company("B", self.other)
        target = BusinessMembership.objects.get(company_id=second, user=self.other)
        first_members = f"{self.companies}{first}/members/"
        second_detail = f"{self.companies}{second}/"
        self.login(self.admin)
        self.assertEqual(self.client.get(second_detail).status_code, 404)
        self.assertEqual(self.client.post(second_detail + "members/", {"email": self.member.email}).status_code, 404)
        self.assertEqual(self.client.patch(first_members + f"{target.pk}/", {"active": False}).status_code, 404)
        own = BusinessMembership.objects.get(company_id=first, user=self.admin)
        self.assertEqual(self.client.patch(first_members + f"{own.pk}/", {"role": "member"}).status_code, 400)

        self.login(self.other)
        self.assertEqual(self.client.post(second_detail + "members/", {"email": self.admin.email}).status_code, 201)
        self.login(self.admin)
        self.assertEqual(
            [(row["id"], row["role"]) for row in self.client.get(self.companies).data],
            [(first, "admin"), (second, "member")],
        )
        self.assertEqual(self.client.get(second_detail + "members/").status_code, 403)

    def test_personal_account_keeps_existing_session_and_services(self):
        self.login(self.personal)
        self.assertEqual(self.client.get(self.companies).data, [])
        self.assertEqual(self.client.get("/api/users/me/").status_code, 200)
        self.assertEqual(self.client.get("/api/delivery/requests/").status_code, 200)
