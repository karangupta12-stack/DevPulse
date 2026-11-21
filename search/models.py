import uuid
from django.db import models


class SearchOutboxEvent(models.Model):
    class EventType(models.TextChoices):
        UPSERT = "UPSERT", "Upsert"
        DELETE = "DELETE", "Delete"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        DONE = "DONE", "Done"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=10, choices=EventType.choices)
    document_id = models.CharField(max_length=100, db_index=True)  # namespaced e.g. "task__uuid"
    payload = models.JSONField(null=True, blank=True)  # For UPSERT; None for DELETE
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    lease_token = models.UUIDField(null=True, blank=True)
    lease_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    available_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["status", "lease_expires_at"]),
            models.Index(fields=["status", "available_at"]),
            models.Index(fields=["document_id", "status"]),
        ]

    def __str__(self):
        return f"[{self.event_type}] {self.document_id} ({self.status})"
