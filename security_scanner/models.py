from django.db import models
import uuid

from core.models import BaseModel


class ScanPermit(models.Model):
    token = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user_id = models.UUIDField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)


class Scan(BaseModel):
    # A snapshot survives explicit deletion of the baseline.
    previous_scan_id = models.UUIDField(null=True)
    comparison = models.JSONField(null=True)
    ruleset = models.CharField(max_length=32, default="legacy")
    project = models.ForeignKey(
        "workspaces.Project", on_delete=models.CASCADE, related_name="security_scans"
    )
    created_by = models.UUIDField()
    language = models.CharField(max_length=32)
    source_bytes = models.PositiveIntegerField()
    finding_count = models.PositiveSmallIntegerField()
    truncated = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["project", "-created_at", "-id"], name="scan_project_time")]


class Remediation(BaseModel):
    project = models.ForeignKey("workspaces.Project", on_delete=models.CASCADE)


class TaskLink(BaseModel):
    remediation = models.OneToOneField(Remediation, on_delete=models.CASCADE)
    task = models.OneToOneField("workspaces.Task", on_delete=models.CASCADE)


class Finding(BaseModel):
    remediation = models.ForeignKey(Remediation, null=True, on_delete=models.SET_NULL)
    ambiguous = models.BooleanField(default=False)
    scan = models.ForeignKey(Scan, on_delete=models.CASCADE, related_name="findings")
    rule_id = models.CharField(max_length=40)
    category = models.CharField(max_length=80)
    severity = models.CharField(max_length=12)
    confidence = models.CharField(max_length=12)
    cwe = models.CharField(max_length=16)
    owasp = models.CharField(max_length=16)
    line_number = models.PositiveIntegerField()
    snippet = models.CharField(max_length=160)
    explanation = models.CharField(max_length=512)
    fix = models.CharField(max_length=512)

    class Meta:
        ordering = ["line_number", "rule_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["scan", "line_number", "rule_id"], name="finding_rule_per_line"
            )
        ]
