# Delivery/models.py
from django.db import models, transaction
from django.conf import settings
from django.utils import timezone


class CityChoices(models.TextChoices):
    LIBREVILLE = "libreville", "Libreville"
    OWENDO = "owendo", "Owendo"
    ANGONDJE = "angondje", "Angondjé"
    NTOUM = "ntoum", "Ntoum"
    KANGO = "kango", "Kango"
    PORT_GENTIL = "port_gentil", "Port-Gentil"
    FRANCEVILLE = "franceville", "Franceville"


class DeliveryDriver(models.Model):
    VEHICLE_MOTO = "moto"
    VEHICLE_CAR = "car"
    VEHICLE_VAN = "van"
    VEHICLE_BOAT = "boat"
    VEHICLE_CHOICES = (
        (VEHICLE_MOTO, "Moto"),
        (VEHICLE_CAR, "Voiture"),
        (VEHICLE_VAN, "Van"),
        (VEHICLE_BOAT, "Bateau"),
    )

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="delivery_driver_profile",
        null=True,
        blank=True,
    )
    fcm_token = models.CharField(max_length=255, blank=True, null=True)

    # Infos de base
    full_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=30)

    city = models.CharField(
        max_length=20,
        choices=CityChoices.choices,
        default=CityChoices.LIBREVILLE
    )

    vehicle_type = models.CharField(
        max_length=10,
        choices=VEHICLE_CHOICES,
        default=VEHICLE_MOTO
    )

    # Onboarding & validation manuelle
    onboarding_completed = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)

    # Documents
    identity_card = models.FileField(
        upload_to="delivery_drivers/identity_cards/",
        null=True,
        blank=True
    )
    driving_license = models.FileField(
        upload_to="delivery_drivers/licenses/",
        null=True,
        blank=True
    )
    photo = models.ImageField(
        upload_to="delivery_drivers/photos/",
        null=True,
        blank=True
    )

    # Disponibilité
    is_active = models.BooleanField(default=True)
    is_available = models.BooleanField(default=True)

    # Localisation
    last_lat = models.FloatField(null=True, blank=True)
    last_lng = models.FloatField(null=True, blank=True)
    last_location_update = models.DateTimeField(null=True, blank=True)

    # Stats
    total_deliveries = models.PositiveIntegerField(default=0)
    total_earnings = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    is_blocked = models.BooleanField(default=False)
    block_reason = models.TextField(blank=True, null=True)

    def mark_verified(self):
        self.is_verified = True
        self.verified_at = timezone.now()
        self.save(update_fields=["is_verified", "verified_at"])

    def __str__(self):
        return f"{self.full_name} ({self.vehicle_type})"


class DeliveryZone(models.Model):
    # (tu peux la garder pour plus tard; v1 pricing = city enum)
    name = models.CharField(max_length=80, unique=True)
    base_price = models.PositiveIntegerField()
    keywords = models.TextField(blank=True, default="")
    is_active = models.BooleanField(default=True)


class DeliveryRequest(models.Model):
    TYPE_PACKAGE = "package"
    TYPE_FOOD = "food"
    TYPE_DOCUMENTS = "documents"
    TYPE_EXPRESS = "express"
    TYPE_CHOICES = (
        (TYPE_PACKAGE, "Colis & Paquets"),
        (TYPE_FOOD, "Nourriture & Courses"),
        (TYPE_DOCUMENTS, "Documents"),
        (TYPE_EXPRESS, "Express"),
    )

    STATUS_PENDING = "pending"
    STATUS_SEARCHING = "searching"
    STATUS_OPERATOR_REQUIRED = "operator_required"  # ✅ VAN
    STATUS_ASSIGNED = "assigned"
    STATUS_PICKED_UP = "picked_up"
    STATUS_DELIVERED = "delivered"
    STATUS_CANCELLED = "cancelled"
    STATUS_FAILED = "failed"
    STATUS_NO_DRIVER = "no_driver"
    STATUS_DELIVERED_BY_DRIVER = "delivered_by_driver"
    STATUS_CONFIRMED_BY_CLIENT = "confirmed_by_client"

    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_SEARCHING, "Searching"),
        (STATUS_OPERATOR_REQUIRED, "Operator required"),
        (STATUS_ASSIGNED, "Assigned"),
        (STATUS_PICKED_UP, "Picked up"),
        (STATUS_DELIVERED_BY_DRIVER, "Delivered by driver"),
        (STATUS_CONFIRMED_BY_CLIENT, "Confirmed by client"),
        (STATUS_DELIVERED, "Delivered"),
        (STATUS_CANCELLED, "Cancelled"),
        (STATUS_FAILED, "Failed"),
        (STATUS_NO_DRIVER, "No driver available"),
    )

    PAY_CASH = "cash"
    PAYMENT_CHOICES = ((PAY_CASH, "Cash"),)

    VAN_SERVICE_MOVING = "moving"
    VAN_SERVICE_SHIPPING = "shipping"
    VAN_SERVICE_CHOICES = (
        (VAN_SERVICE_MOVING, "Déménagement"),
        (VAN_SERVICE_SHIPPING, "Shipping"),
    )

    MANUAL_VEHICLES = (DeliveryDriver.VEHICLE_VAN, DeliveryDriver.VEHICLE_BOAT)

    class QuoteStatus(models.TextChoices):
        SENT = "sent", "Envoyé"
        ACCEPTED = "accepted", "Accepté"
        REFUSED = "refused", "Refusé"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="delivery_requests")

    business_company = models.ForeignKey(
        "users.BusinessCompany", on_delete=models.PROTECT, null=True, blank=True,
        related_name="deliveries",
    )

    type = models.CharField(max_length=12, choices=TYPE_CHOICES, default=TYPE_PACKAGE)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)

    # ✅ ville choisie (pour pricing + filtrage drivers)
    city = models.CharField(max_length=20, choices=CityChoices.choices, default=CityChoices.LIBREVILLE)

    # (tu peux garder zone si déjà en prod)
    zone = models.ForeignKey(DeliveryZone, on_delete=models.SET_NULL, null=True, blank=True)

    pickup_zone = models.CharField(
        max_length=20,
        choices=CityChoices.choices,
        default=CityChoices.LIBREVILLE,
    )

    dropoff_zone = models.CharField(
        max_length=20,
        choices=CityChoices.choices,
        default=CityChoices.LIBREVILLE,
    )

    pickup_label = models.CharField(max_length=200)
    pickup_lat = models.FloatField(null=True, blank=True)
    pickup_lng = models.FloatField(null=True, blank=True)

    dropoff_label = models.CharField(max_length=200)
    dropoff_lat = models.FloatField(null=True, blank=True)
    dropoff_lng = models.FloatField(null=True, blank=True)

    contact_name = models.CharField(max_length=120)
    contact_phone = models.CharField(max_length=30)
    note = models.TextField(blank=True, default="")
    order_details = models.JSONField(default=dict, blank=True)

    vehicle_type = models.CharField(
        max_length=10,
        choices=DeliveryDriver.VEHICLE_CHOICES,
        default=DeliveryDriver.VEHICLE_MOTO,
    )

    # ✅ VAN (form simplifié)
    van_service = models.CharField(max_length=20, choices=VAN_SERVICE_CHOICES, null=True, blank=True)
    scheduled_for = models.DateTimeField(null=True, blank=True)

    estimated_price = models.PositiveIntegerField(default=0)
    final_price = models.PositiveIntegerField(null=True, blank=True)

    distance_km = models.FloatField(default=0)

    payment_method = models.CharField(max_length=10, choices=PAYMENT_CHOICES, default=PAY_CASH)
    is_paid = models.BooleanField(default=False)  # delivery fee only; goods are separate
    payment_payer = models.CharField(max_length=12, choices=[('sender', 'Expéditeur au retrait'), ('recipient', 'Destinataire à la remise'), ('unknown', 'Payeur non renseigné')], default='sender')
    cash_received_at = models.DateTimeField(null=True, blank=True)
    purchase_funds_amount = models.PositiveIntegerField(null=True, blank=True)
    purchase_funds_received_at = models.DateTimeField(null=True, blank=True)
    purchase_actual_amount = models.PositiveIntegerField(null=True, blank=True)
    purchase_advance_accepted_at = models.DateTimeField(null=True, blank=True)
    purchase_reimbursed_at = models.DateTimeField(null=True, blank=True)
    purchase_change_returned_at = models.DateTimeField(null=True, blank=True)

    assigned_driver = models.ForeignKey(
        DeliveryDriver,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_deliveries",
    )
    assigned_by_operator = models.BooleanField(default=False)

    quote_amount = models.PositiveIntegerField(null=True, blank=True)
    quote_version = models.PositiveIntegerField(default=0)
    quote_status = models.CharField(max_length=8, choices=QuoteStatus.choices, blank=True)
    quote_sent_at = models.DateTimeField(null=True, blank=True)
    quote_answered_at = models.DateTimeField(null=True, blank=True)

    operator_note = models.TextField(blank=True, default="")
    operator_handled_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def requires_manual_quote(self):
        return self.vehicle_type in self.MANUAL_VEHICLES

    def compute_estimated_price(self) -> int:
        if self.requires_manual_quote:
            return 0

        # Express (livreur dédié)
        if self.type == self.TYPE_EXPRESS:
            return 5000
        
        pickup_zone = self.pickup_zone or CityChoices.LIBREVILLE
        dropoff_zone = self.dropoff_zone or CityChoices.LIBREVILLE

        # distance calculée côté frontend/backend si dispo
        distance_km = 0
        try:
            if hasattr(self, "distance_km") and self.distance_km:
                distance_km = float(self.distance_km)
        except Exception:
            distance_km = 0
        
        urban_zones = {
            CityChoices.LIBREVILLE,
            CityChoices.OWENDO,
            CityChoices.ANGONDJE,
        }

        outer_zones = {
            CityChoices.NTOUM,
            CityChoices.KANGO,
        }

        # 1) Même zone
        if pickup_zone == dropoff_zone:
            if distance_km <= 3:
                return 1500
            return 2000
        
        # 2) Zones urbaines
        if pickup_zone in urban_zones and dropoff_zone in urban_zones:
            if distance_km <= 3:
                return 2000
            return 3000
        
        # 3) Zones extérieures
        if pickup_zone in outer_zones or dropoff_zone in outer_zones:
            if distance_km <= 15:
                return 5000
            elif distance_km <= 30:
                return 7000
            elif distance_km <= 50:
                return 10000
            return 15000

        # Port-Gentil / Franceville = 2500
        special_zones = {
            CityChoices.PORT_GENTIL,
            CityChoices.FRANCEVILLE,
        }
        if pickup_zone in special_zones or dropoff_zone in special_zones:
            return 2500

        return 2000

    def save(self, *args, **kwargs):
        if not self.estimated_price:
            self.estimated_price = self.compute_estimated_price()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"DeliveryRequest #{self.id} ({self.type}) - {self.status}"


class DeliveryOffer(models.Model):
    """
    Offre envoyée à un livreur. Le livreur doit accepter.
    Timeout global: expires_at (120s).
    """
    STATUS_PENDING = "pending"
    STATUS_ACCEPTED = "accepted"
    STATUS_REJECTED = "rejected"
    STATUS_EXPIRED = "expired"

    STATUS_CHOICES = (
        (STATUS_PENDING, "Pending"),
        (STATUS_ACCEPTED, "Accepted"),
        (STATUS_REJECTED, "Rejected"),
        (STATUS_EXPIRED, "Expired"),
    )

    request = models.ForeignKey(DeliveryRequest, on_delete=models.CASCADE, related_name="offers")
    driver = models.ForeignKey(DeliveryDriver, on_delete=models.CASCADE, related_name="offers")

    distance_km = models.FloatField(default=0)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)

    expires_at = models.DateTimeField()
    responded_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("request", "driver")

    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at


class DeliveryPaymentAllocation(models.Model):
    """Fee split recorded at collection; not a wallet or an executed payout."""
    request = models.OneToOneField(DeliveryRequest, on_delete=models.PROTECT, related_name='payment_allocation')
    driver = models.ForeignKey(DeliveryDriver, on_delete=models.PROTECT, related_name='payment_allocations')
    commission_rate = models.DecimalField(max_digits=5, decimal_places=4)
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2)
    platform_amount = models.DecimalField(max_digits=12, decimal_places=2)
    driver_amount = models.DecimalField(max_digits=12, decimal_places=2)
    cash_commission_due = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    created_at = models.DateTimeField(auto_now_add=True)


class Restaurant(models.Model):
    name = models.CharField(max_length=160)
    city = models.CharField(max_length=20, choices=CityChoices.choices)
    address = models.CharField(max_length=200)
    latitude = models.FloatField()
    longitude = models.FloatField()
    phone = models.CharField(max_length=30, blank=True)
    photo = models.ImageField(upload_to='restaurants/', blank=True)
    is_active = models.BooleanField(default=False)
    is_open = models.BooleanField(default=False)
    periodic_payment = models.BooleanField(default=False)
    settlement_terms = models.CharField(max_length=250, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class RestaurantMenuItem(models.Model):
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT, related_name='menu')
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True, max_length=1500)
    category = models.CharField(max_length=80, blank=True)
    price = models.PositiveIntegerField()
    photo = models.ImageField(upload_to='restaurant-menu/', blank=True)
    is_available = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class RestaurantOrder(models.Model):
    request = models.OneToOneField(DeliveryRequest, on_delete=models.PROTECT, related_name='restaurant_order')
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT, related_name='orders')
    checkout_id = models.UUIDField(unique=True)
    cart_fingerprint = models.CharField(max_length=64)
    restaurant_name = models.CharField(max_length=160)
    lines = models.JSONField(default=list)
    food_total = models.PositiveIntegerField()
    state = models.CharField(max_length=16, default='pending', choices=[('pending','À commander'),('confirmed','Commandée'),('ready','Prête')])
    restaurant_reference = models.CharField(max_length=100, blank=True)
    funding = models.CharField(max_length=16, blank=True, choices=[('paid','Payé par Blaze'),('contract_due','À régler selon contrat')])
    settlement_terms = models.CharField(max_length=250, blank=True)
    restaurant_paid_at = models.DateTimeField(null=True, blank=True)
    restaurant_payment_reference = models.CharField(max_length=160, blank=True)
    collected_at = models.DateTimeField(null=True, blank=True)
    collected_total = models.PositiveIntegerField(null=True, blank=True)
    cash_remitted_at = models.DateTimeField(null=True, blank=True)
    cash_remitted_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    cash_remittance_reference = models.CharField(max_length=160, blank=True)
    settlement = models.ForeignKey('RestaurantSettlement', null=True, blank=True, on_delete=models.PROTECT, related_name='orders')
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)


class RestaurantOrderEvent(models.Model):
    order = models.ForeignKey(RestaurantOrder, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=40)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class CustomerReceipt(models.Model):
    # A saved snapshot: later menu / profile edits must never rewrite an issued receipt.
    import uuid
    number = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    delivery = models.OneToOneField(DeliveryRequest, null=True, blank=True, on_delete=models.PROTECT)
    ride = models.OneToOneField('RideVTC.Ride', null=True, blank=True, on_delete=models.PROTECT)
    snapshot = models.JSONField(default=dict)
    issued_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=(models.Q(delivery__isnull=False, ride__isnull=True) | models.Q(delivery__isnull=True, ride__isnull=False)), name='receipt_exactly_one_service')]


class RestaurantSettlement(models.Model):
    """Evidence of an external payment, never a bank transfer instruction."""
    import uuid
    idempotency_key = models.UUIDField(default=uuid.uuid4, unique=True)
    restaurant = models.ForeignKey(Restaurant, on_delete=models.PROTECT)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    payment_reference = models.CharField(max_length=160)
    amount = models.PositiveIntegerField()
    order_versions = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)


class BusinessHandover(models.Model):
    delivery = models.OneToOneField(DeliveryRequest, on_delete=models.CASCADE, related_name="handover")
    digest = models.CharField(max_length=64, blank=True)
    nonce = models.CharField(max_length=32, blank=True)
    expires_at = models.DateTimeField(null=True)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True)
    verified_by = models.ForeignKey(DeliveryDriver, on_delete=models.SET_NULL, null=True)


class BusinessInvoiceDraft(models.Model):
    """Frozen monthly breakdown of delivered transport already paid in Be."""

    company = models.ForeignKey(
        "users.BusinessCompany", on_delete=models.PROTECT, related_name="invoice_drafts",
    )
    month = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    snapshot = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("company", "month"), name="unique_business_invoice_draft_month"),
        ]
