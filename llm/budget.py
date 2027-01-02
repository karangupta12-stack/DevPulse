from datetime import timedelta

from django.db import connection, transaction
from django.db.models.functions import Now

from .models import Usage


class Limited(Exception):
    pass


@transaction.atomic
def reserve(user_id, token, verify=None):
    # Serialize the count and insert across processes, never the HTTP request.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [1129468755, 2])
    if verify:
        verify()
    Usage.objects.filter(active=False, started__lt=Now() - timedelta(days=1)).delete()
    active = Usage.objects.filter(active=True)
    personal = Usage.objects.filter(user_id=user_id)
    if (active.count() >= 2 or personal.filter(active=True).exists()
            or personal.count() >= 20 or Usage.objects.count() >= 200
            or Usage.objects.filter(started__gte=Now() - timedelta(minutes=1)).count() >= 10
            or Usage.objects.filter(token=token).exists()):
        raise Limited
    Usage.objects.create(token=token, user_id=user_id, started=Now())


def release(token):
    Usage.objects.filter(token=token, active=True).update(active=False)
