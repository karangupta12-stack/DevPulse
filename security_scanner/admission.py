"""PostgreSQL admission records deliberately never expire automatically."""
from django.conf import settings
from django.db import connection, transaction

from .models import ScanPermit


def acquire(user_id):
    global_limit = getattr(settings, "SECURITY_SCAN_GLOBAL_LIMIT", 2)
    user_limit = getattr(settings, "SECURITY_SCAN_USER_LIMIT", 1)
    if type(global_limit) is not int or type(user_limit) is not int or min(global_limit, user_limit) < 1:
        raise ValueError("Invalid scanner admission limits")
    if connection.vendor != "postgresql":
        raise RuntimeError("Scanner admission requires PostgreSQL")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [1129468755, 1])
        if (ScanPermit.objects.count() >= global_limit
                or ScanPermit.objects.filter(user_id=user_id).count() >= user_limit):
            return None
        return ScanPermit.objects.create(user_id=user_id).token


def release(token):
    ScanPermit.objects.filter(token=token).delete()
