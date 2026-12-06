import csv
import re
from datetime import date, datetime, time
from decimal import Decimal

from django.conf import settings
from django.db.models import Count, Sum
from django.db.models.functions import Greatest
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from Delivery.models import BusinessInvoiceDraft, DeliveryRequest

CURRENCY = "XAF"


def lock_company_billing(delivery):
    from users.models import BusinessCompany

    # Share the company lock with closing a month before recording either timestamp.
    BusinessCompany.objects.select_for_update().get(pk=delivery.business_company_id)


def month_window(value):
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value or ""):
        raise ValidationError({"month": "Sélectionnez un mois au format AAAA-MM."})
    try:
        month = date.fromisoformat(f"{value}-01")
        next_month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    except ValueError:
        raise ValidationError({"month": "Mois invalide."})
    if month > timezone.localdate().replace(day=1):
        raise ValidationError({"month": "Ce mois n’a pas encore commencé."})
    zone = timezone.get_default_timezone()
    start = datetime.combine(month, time.min, tzinfo=zone)
    end = datetime.combine(next_month, time.min, tzinfo=zone)
    return month, start, end


def paid_deliveries(company, start, end):
    return company.deliveries.filter(
        status=DeliveryRequest.STATUS_DELIVERED,
        is_paid=True,
        cash_received_at__isnull=False,
        handover__verified_at__isnull=False,
        payment_allocation__paid_amount__gt=0,
    ).annotate(billing_at=Greatest("cash_received_at", "handover__verified_at")).filter(
        billing_at__gte=start, billing_at__lt=end,
    )


def paid_lines(company, start, end):
    rows = paid_deliveries(company, start, end).order_by("billing_at", "pk").values(
        "id", "vehicle_type", "billing_at", "handover__verified_at",
        "cash_received_at", "payment_allocation__paid_amount",
    )
    return [
        {
            "delivery_id": row["id"],
            "vehicle": row["vehicle_type"],
            "billing_date": timezone.localtime(row["billing_at"], start.tzinfo).date().isoformat(),
            "verified_at": row["handover__verified_at"].isoformat(),
            "paid_at": row["cash_received_at"].isoformat(),
            "amount": format(row["payment_allocation__paid_amount"], ".2f"),
        }
        for row in rows
    ]


def paid_total(lines):
    return format(sum((Decimal(row["amount"]) for row in lines), Decimal("0")), ".2f")


def monthly_report(company, month, start, end):
    counts = dict(company.deliveries.filter(
        created_at__gte=start, created_at__lt=end,
    ).values("status").annotate(count=Count("pk")).values_list("status", "count"))
    paid = paid_deliveries(company, start, end).aggregate(
        count=Count("pk"), total=Sum("payment_allocation__paid_amount"),
    )
    return {
        "month": month.strftime("%Y-%m"),
        "currency": CURRENCY,
        "requests_created": sum(counts.values()),
        "requests_by_status": counts,
        "paid_verified_count": paid["count"],
        "paid_total": format(paid["total"] or Decimal("0"), ".2f"),
        "closed": end <= timezone.now(),
    }


def draft_snapshot(company, start, end):
    if end > timezone.now():
        raise ValidationError({"month": "Le brouillon est disponible après la clôture du mois."})
    lines = paid_lines(company, start, end)
    if not lines:
        raise ValidationError({"detail": "Aucune livraison remise et encaissée pour ce mois."})
    return {
        "company_name": company.name,
        "issuer": {
            "name": settings.BLAZE_BILLING_NAME,
            "address": settings.BLAZE_BILLING_ADDRESS,
            "tax_id": settings.BLAZE_BILLING_TAX_ID,
        },
        "currency": CURRENCY,
        "paid_total": paid_total(lines),
        "lines": lines,
    }


def draft_data(draft: BusinessInvoiceDraft):
    return {
        "reference": f"BB-DRAFT-{draft.pk}",
        "status": "draft",
        "month": draft.month.strftime("%Y-%m"),
        "created_at": draft.created_at.isoformat(),
        **draft.snapshot,
    }


def draft_csv(draft):
    data = draft_data(draft)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="be-business-{data["month"]}-brouillon.csv"'
    response["Cache-Control"] = "no-store"
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(["Référence brouillon", "Mois", "Livraison", "Véhicule", "Date de rattachement", "Remise vérifiée", "Encaissement", "Montant encaissé (XAF)"])
    vehicles = dict(DeliveryRequest._meta.get_field("vehicle_type").choices)
    for row in data["lines"]:
        writer.writerow([
            data["reference"], data["month"], row["delivery_id"], vehicles.get(row["vehicle"], "Autre"),
            row["billing_date"], row["verified_at"], row["paid_at"], row["amount"],
        ])
    writer.writerow([data["reference"], data["month"], "", "", "", "", "Total encaissé", data["paid_total"]])
    return response
