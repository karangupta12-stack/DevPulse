"""Explicit shared provider activation, serialized with request admission."""
from django.conf import settings
from django.db import connection, transaction
from django.utils.crypto import salted_hmac

from .models import ProviderConfiguration, Usage
from . import service


def identity(provider):
    if provider is None:
        return ('none', '', '')
    digest = salted_hmac('llm.provider.credential', provider.key, algorithm='sha256').hexdigest()
    return (provider.name, provider.model, digest)


def configured():
    if settings.LLM_PROVIDER == 'none':
        return None
    return service.selected()


def current(provider):
    row = ProviderConfiguration.objects.filter(pk=1).first()
    if row is None or (row.provider, row.model, row.credential_digest) != identity(provider):
        raise service.Unavailable
    return row.generation


@transaction.atomic
def activate():
    provider = configured()
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [1129468755, 2])
    if Usage.objects.filter(active=True).exists():
        raise service.Unavailable
    name, model, digest = identity(provider)
    row = ProviderConfiguration.objects.filter(pk=1).first()
    if row is None:
        row = ProviderConfiguration(id=1, generation=1, provider=name, model=model, credential_digest=digest)
    elif (row.provider, row.model, row.credential_digest) != (name, model, digest):
        row.generation += 1
        row.provider, row.model, row.credential_digest = name, model, digest
    row.save()
    return row.generation
