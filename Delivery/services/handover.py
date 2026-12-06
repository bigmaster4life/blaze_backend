import re
import secrets
from datetime import timedelta

from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from Delivery.models import BusinessHandover

MAX_ATTEMPTS = 5


def digest(nonce, code):
    return salted_hmac("blaze.business.handover", nonce + code, algorithm="sha256").hexdigest()


def issue(delivery):
    code = f"{secrets.randbelow(1000000):06d}"
    nonce = secrets.token_hex(16)
    expires_at = timezone.now() + timedelta(minutes=30)
    BusinessHandover.objects.update_or_create(delivery=delivery, defaults={
        "digest": digest(nonce, code), "nonce": nonce, "expires_at": expires_at,
        "failed_attempts": 0,
    })
    return {"code": code, "expires_at": expires_at}


def verify(delivery, driver, code):
    proof = BusinessHandover.objects.filter(delivery=delivery).first()
    if proof is None or not proof.expires_at or proof.expires_at <= timezone.now():
        return "Demandez un nouveau code de remise."
    if proof.failed_attempts >= MAX_ATTEMPTS:
        return "Trop de tentatives. Demandez un nouveau code de remise."
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
        return "Saisissez les six chiffres du code de remise."
    if not constant_time_compare(proof.digest, digest(proof.nonce, code)):
        proof.failed_attempts += 1
        proof.save(update_fields=["failed_attempts"])
        return "Code de remise incorrect."
    proof.verified_at = timezone.now()
    proof.verified_by = driver
    proof.digest = proof.nonce = ""
    proof.expires_at = None
    proof.save(update_fields=["verified_at", "verified_by", "digest", "nonce", "expires_at"])
    return None
