"""Company access is resolved from current memberships for every request."""
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import F
from django.shortcuts import get_object_or_404
from rest_framework import mixins, permissions, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from Delivery.models import BusinessInvoiceDraft
from Delivery.services import business_billing as billing

from .models import BusinessCompany, BusinessMembership
from .staff import CanCreateTeam

User = get_user_model()
Role = BusinessMembership.Role


class CompanySerializer(serializers.ModelSerializer):
    role = serializers.CharField(read_only=True)

    class Meta:
        model = BusinessCompany
        fields = ("id", "name", "role")


class CompanyInput(serializers.Serializer):
    name = serializers.CharField(max_length=160)
    administrator_email = serializers.EmailField()


class MembershipInput(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=Role.choices, default=Role.MEMBER)


class MembershipUpdate(serializers.Serializer):
    role = serializers.ChoiceField(choices=Role.choices, required=False)
    active = serializers.BooleanField(required=False)

    def validate(self, attrs):
        if not attrs:
            raise ValidationError("Indiquez le rôle ou l’état à modifier.")
        return attrs


class MembershipSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = BusinessMembership
        fields = ("id", "email", "role", "active")


def verified_account(email):
    try:
        return User.objects.get(email__iexact=email, is_active=True, email_verified=True)
    except (User.DoesNotExist, User.MultipleObjectsReturned):
        raise ValidationError({"email": "Utilisez l’adresse vérifiée d’un compte Be actif."})


def notify_membership(membership):
    email = membership.user.email
    name = membership.company.name
    transaction.on_commit(lambda: send_mail(
        "Votre accès à Be Business",
        f"Votre compte Be a maintenant accès à l’entreprise {name}. "
        "Connectez-vous avec votre compte habituel pour ouvrir Be Business.",
        None, [email],
    ), robust=True)


class BusinessCompanyViewSet(
    mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet,
):
    permission_classes = (permissions.IsAuthenticated,)
    serializer_class = CompanySerializer
    pagination_class = None

    def get_queryset(self):
        return BusinessCompany.objects.filter(
            memberships__user=self.request.user, memberships__active=True,
        ).annotate(role=F("memberships__role")).order_by("name", "pk")

    def get_permissions(self):
        if self.action == "create":
            return [permissions.IsAuthenticated(), CanCreateTeam()]
        return super().get_permissions()

    @transaction.atomic
    def create(self, request):
        form = CompanyInput(data=request.data)
        form.is_valid(raise_exception=True)
        account = verified_account(form.validated_data["administrator_email"])
        company = BusinessCompany.objects.create(name=form.validated_data["name"])
        member = BusinessMembership.objects.create(company=company, user=account, role=Role.ADMIN)
        notify_membership(member)
        return Response({"id": company.pk, "name": company.name}, status=201)

    def administrator_company(self, *, lock=False):
        company = self.get_object()
        if lock:
            # Serialize changes, then check the actor again after acquiring the lock.
            company = BusinessCompany.objects.select_for_update().get(pk=company.pk)
        if not company.memberships.filter(user=self.request.user, active=True, role=Role.ADMIN).exists():
            raise PermissionDenied("Cette action est réservée aux administrateurs de l’entreprise.")
        return company

    @action(detail=True, methods=["get"], url_path="billing/report")
    def billing_report(self, request, pk=None):
        company = self.administrator_company()
        month, start, end = billing.month_window(request.query_params.get("month"))
        return Response(billing.monthly_report(company, month, start, end), headers={"Cache-Control": "no-store"})

    @action(detail=True, methods=["get", "post"], url_path="billing/draft")
    @transaction.atomic
    def invoice_draft(self, request, pk=None):
        company = self.administrator_company(lock=request.method == "POST")
        month, start, end = billing.month_window(request.query_params.get("month"))
        drafts = BusinessInvoiceDraft.objects.filter(company=company, month=month)
        draft = drafts.first()
        status = 200
        if draft is None:
            if request.method == "GET":
                return Response({"detail": "Aucun brouillon pour ce mois."}, status=404)
            draft = BusinessInvoiceDraft.objects.create(
                company=company, month=month, snapshot=billing.draft_snapshot(company, start, end),
            )
            status = 201
        return Response(billing.draft_data(draft), status=status, headers={"Cache-Control": "no-store"})

    @action(detail=True, methods=["get"], url_path="billing/export")
    def invoice_export(self, request, pk=None):
        company = self.administrator_company()
        month, _, _ = billing.month_window(request.query_params.get("month"))
        draft = get_object_or_404(BusinessInvoiceDraft, company=company, month=month)
        return billing.draft_csv(draft)

    @action(detail=True, methods=["get", "post"])
    @transaction.atomic
    def members(self, request, pk=None):
        company = self.administrator_company(lock=request.method == "POST")
        if request.method == "GET":
            members = company.memberships.select_related("user").order_by("-active", "user__email", "pk")
            return Response(MembershipSerializer(members, many=True).data)

        form = MembershipInput(data=request.data)
        form.is_valid(raise_exception=True)
        account = verified_account(form.validated_data["email"])
        role = form.validated_data["role"]
        member, created = company.memberships.get_or_create(user=account, defaults={"role": role})
        if not created and (not member.active or member.role != role):
            return Response({"detail": "Cette adhésion existe déjà. Modifiez-la dans la liste des membres."}, status=409)
        if created:
            notify_membership(member)
        return Response(MembershipSerializer(member).data, status=201 if created else 200)

    @action(detail=True, methods=["patch"], url_path=r"members/(?P<member_id>\d+)")
    @transaction.atomic
    def update_member(self, request, pk=None, member_id=None):
        company = self.administrator_company(lock=True)
        member = get_object_or_404(company.memberships.select_related("user"), pk=member_id)
        form = MembershipUpdate(data=request.data, partial=True)
        form.is_valid(raise_exception=True)
        role = form.validated_data.get("role", member.role)
        active = form.validated_data.get("active", member.active)
        if member.active and member.role == Role.ADMIN and (not active or role != Role.ADMIN):
            other_admins = company.memberships.filter(active=True, role=Role.ADMIN, user__is_active=True).exclude(pk=member.pk)
            if not other_admins.exists():
                raise ValidationError("L’entreprise doit conserver au moins un administrateur actif.")
        reactivated = active and not member.active
        if reactivated and not (member.user.is_active and member.user.email_verified):
            raise ValidationError("Ce compte doit être actif et disposer d’une adresse vérifiée.")
        member.role = role
        member.active = active
        member.save(update_fields=["role", "active"])
        if reactivated:
            notify_membership(member)
        return Response(MembershipSerializer(member).data)
