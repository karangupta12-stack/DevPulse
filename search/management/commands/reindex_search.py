"""
Management command: reindex_search
Full reindex of all supported resources into Meilisearch.
Safe to rerun (idempotent upserts).
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from workspaces.models import APIRequest, Document, ProjectFile, Task
from search.client import configure_index
from search.documents import (
    build_api_request_document,
    build_document_document,
    build_file_document,
    build_task_document,
)
from search.outbox import enqueue_upsert_documents

BATCH_SIZE = 100


class Command(BaseCommand):
    help = "Reindex all supported resources into Meilisearch."

    def handle(self, *args, **options):
        if not configure_index():
            self.stderr.write("Meilisearch is not available or not configured. Aborting.")
            return

        self.stdout.write("Starting full reindex...")
        total = 0

        # Tasks
        total += self._index_queryset(
            Task.objects.select_related("project").iterator(chunk_size=BATCH_SIZE),
            build_task_document,
            "tasks",
        )
        # Documents
        total += self._index_queryset(
            Document.objects.select_related("project").iterator(chunk_size=BATCH_SIZE),
            build_document_document,
            "documents",
        )
        # API Requests
        total += self._index_queryset(
            APIRequest.objects.select_related("collection__project").iterator(chunk_size=BATCH_SIZE),
            build_api_request_document,
            "api_requests",
        )
        # Files
        total += self._index_queryset(
            ProjectFile.objects.select_related("project").iterator(chunk_size=BATCH_SIZE),
            build_file_document,
            "files",
        )

        self.stdout.write(
            self.style.SUCCESS(f"Reindex complete. {total} documents queued for indexing.")
        )

    def _index_queryset(self, qs, builder_fn, label):
        count = 0
        batch = []
        for obj in qs:
            batch.append(builder_fn(obj))
            if len(batch) >= BATCH_SIZE:
                with transaction.atomic():
                    count += enqueue_upsert_documents(batch, batch_size=BATCH_SIZE)
                batch = []
        if batch:
            with transaction.atomic():
                count += enqueue_upsert_documents(batch, batch_size=BATCH_SIZE)
        self.stdout.write(f"  {label}: {count} queued")
        return count
