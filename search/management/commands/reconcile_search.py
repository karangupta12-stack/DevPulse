"""
Management command: reconcile_search
Compares database and index IDs using bounded batches and disk-backed staging.
"""
import os
import sqlite3
import tempfile
import uuid
from contextlib import closing

from django.core.management.base import BaseCommand
from django.db import transaction

from workspaces.models import APIRequest, Document, ProjectFile, Task
from search.client import configure_index, get_index, wait_for_task
from search.documents import (
    build_api_request_document,
    build_document_document,
    build_file_document,
    build_task_document,
)
from search.outbox import enqueue_upsert_documents

BATCH_SIZE = 500
INDEX_PAGE_SIZE = 500
RESOURCE_MODELS = (
    ("task", Task, build_task_document, {"project": "project"}),
    ("document", Document, build_document_document, {"project": "project"}),
    (
        "api_request",
        APIRequest,
        build_api_request_document,
        {"collection__project": "collection__project"},
    ),
    ("file", ProjectFile, build_file_document, {"project": "project"}),
)


def _doc_id(doc):
    value = getattr(doc, "id", None)
    if value is None and isinstance(doc, dict):
        value = doc.get("id")
    return str(value) if value else None


def _known_database_ids(document_ids):
    ids_by_type = {}
    valid_ids = set()
    for document_id in document_ids:
        try:
            resource_type, raw_id = document_id.split("__", 1)
            object_id = uuid.UUID(raw_id)
        except (AttributeError, ValueError):
            continue
        ids_by_type.setdefault(resource_type, []).append(object_id)

    models = {
        "task": Task,
        "document": Document,
        "api_request": APIRequest,
        "file": ProjectFile,
    }
    for resource_type, object_ids in ids_by_type.items():
        model = models.get(resource_type)
        if model:
            valid_ids.update(
                f"{resource_type}__{object_id}"
                for object_id in model.objects.filter(id__in=object_ids).values_list(
                    "id", flat=True
                )
            )
    return valid_ids


class Command(BaseCommand):
    help = "Reconcile Meilisearch index with current database state."

    def handle(self, *args, **options):
        if not configure_index():
            self.stderr.write("Meilisearch is not available or not configured. Aborting.")
            return

        index = get_index()
        if not index:
            self.stderr.write("Meilisearch index unavailable.")
            return

        self.stdout.write("Starting reconciliation...")
        with tempfile.TemporaryDirectory(prefix="projectos-search-reconcile-") as temp_dir:
            db_path = os.path.join(temp_dir, "indexed_ids.sqlite3")
            with closing(sqlite3.connect(db_path)) as connection:
                connection.execute(
                    "CREATE TABLE indexed_ids (document_id TEXT PRIMARY KEY)"
                )
                indexed_count = self._stage_index_ids(index, connection)
                self.stdout.write(f"  Found {indexed_count} indexed documents.")

                removed = self._remove_orphans(index, connection)
                queued = self._queue_missing(connection)

        self.stdout.write(
            self.style.SUCCESS(
                f"Reconciliation complete. Removed: {removed}, Queued: {queued}."
            )
        )

    def _stage_index_ids(self, index, connection):
        offset = 0
        count = 0
        while True:
            result = index.get_documents(
                {
                    "limit": INDEX_PAGE_SIZE,
                    "offset": offset,
                    "fields": ["id"],
                }
            )
            docs = getattr(result, "results", None)
            if docs is None:
                docs = result.get("results", []) if isinstance(result, dict) else list(result)
            if not docs:
                break
            ids = [
                (document_id,)
                for document_id in (_doc_id(doc) for doc in docs)
                if document_id
            ]
            connection.executemany(
                "INSERT OR IGNORE INTO indexed_ids(document_id) VALUES (?)",
                ids,
            )
            connection.commit()
            count += len(ids)
            if len(docs) < INDEX_PAGE_SIZE:
                break
            offset += len(docs)
        return connection.execute(
            "SELECT COUNT(*) FROM indexed_ids"
        ).fetchone()[0]

    def _remove_orphans(self, index, connection):
        cursor = connection.execute("SELECT document_id FROM indexed_ids")
        removed = 0
        while True:
            indexed_batch = [row[0] for row in cursor.fetchmany(BATCH_SIZE)]
            if not indexed_batch:
                break
            existing = _known_database_ids(indexed_batch)
            orphaned = [document_id for document_id in indexed_batch if document_id not in existing]
            if orphaned:
                wait_for_task(index.delete_documents(orphaned))
                removed += len(orphaned)
        return removed

    def _queue_missing(self, connection):
        queued = 0
        for resource_type, model, builder, related in RESOURCE_MODELS:
            queryset = model.objects.select_related(*related.keys()).iterator(
                chunk_size=BATCH_SIZE
            )
            batch = []
            for instance in queryset:
                batch.append((resource_type, instance, builder))
                if len(batch) >= BATCH_SIZE:
                    queued += self._queue_missing_batch(connection, batch)
                    batch = []
            if batch:
                queued += self._queue_missing_batch(connection, batch)
        return queued

    def _queue_missing_batch(self, connection, objects):
        documents = []
        cursor = connection.cursor()
        for _, instance, builder in objects:
            document = builder(instance)
            exists = cursor.execute(
                "SELECT 1 FROM indexed_ids WHERE document_id = ?",
                (document["id"],),
            ).fetchone()
            if not exists:
                documents.append(document)
        if not documents:
            return 0
        with transaction.atomic():
            return enqueue_upsert_documents(documents, batch_size=BATCH_SIZE)
