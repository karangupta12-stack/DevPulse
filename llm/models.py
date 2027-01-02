from django.db import models


class Usage(models.Model):
    """Short-lived shared budgets. Never store prompts, credentials or answers."""

    token = models.UUIDField(primary_key=True)
    user_id = models.UUIDField()
    started = models.DateTimeField()
    active = models.BooleanField(default=True)


class ProviderConfiguration(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    generation = models.PositiveBigIntegerField(default=0)
    provider = models.CharField(max_length=16)
    model = models.CharField(max_length=128, blank=True)
    credential_digest = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name='llm_single_configuration')]
