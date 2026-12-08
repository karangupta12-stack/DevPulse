from audit.services import record_audit
from django.http import Http404
from django.db import transaction
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .api_execution import (
    ExecutionConnectionError,
    ExecutionTimeoutError,
    ExecutionValidationError,
    execute_request,
)
from .api_serializers import (
    APICollectionSerializer,
    APIRequestRunSerializer,
    APIRequestSerializer,
)
from .models import APICollection, APIRequest, Project, WorkspaceMembership
from search.outbox import (
    enqueue_api_request_delete,
    enqueue_api_request_upsert,
    enqueue_delete_events,
    enqueue_upsert_documents,
)
from search.documents import build_api_request_document


def _project_membership(project, user):
    workspace = project.workspace
    workspace.ensure_owner_membership()
    membership = WorkspaceMembership.objects.filter(
        workspace=workspace, user=user
    ).first()
    if not membership:
        raise Http404("Project not found.")
    return membership


def _ensure_access(membership, *, write=False, execute=False):
    if membership.role == WorkspaceMembership.RoleChoices.VIEWER and (write or execute):
        raise PermissionDenied("Viewers have read-only access to API Workspace.")


def _get_project(project_id, user):
    project = generics.get_object_or_404(
        Project.objects.select_related("workspace"), id=project_id
    )
    return project, _project_membership(project, user)


def _get_collection(collection_id, user):
    collection = generics.get_object_or_404(
        APICollection.objects.select_related("project", "project__workspace"),
        id=collection_id,
    )
    return collection, _project_membership(collection.project, user)


def _get_api_request(request_id, user):
    api_request = generics.get_object_or_404(
        APIRequest.objects.select_related(
            "collection", "collection__project", "collection__project__workspace"
        ),
        id=request_id,
    )
    return api_request, _project_membership(api_request.collection.project, user)


class APICollectionListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = APICollectionSerializer

    def get_project_access(self, write=False):
        project, membership = _get_project(self.kwargs["project_id"], self.request.user)
        _ensure_access(membership, write=write)
        return project

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return APICollection.objects.none()
        project = self.get_project_access()
        return APICollection.objects.filter(project=project)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if not getattr(self, "swagger_fake_view", False):
            context["project"] = self.get_project_access()
        return context

    def perform_create(self, serializer):
        project = self.get_project_access(write=True)
        serializer.save(project=project)


class APICollectionDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = APICollectionSerializer
    queryset = APICollection.objects.all()

    def get_object(self):
        collection, membership = _get_collection(self.kwargs["pk"], self.request.user)
        _ensure_access(
            membership,
            write=self.request.method in {"PUT", "PATCH", "DELETE"},
        )
        return collection

    def perform_destroy(self, instance):
        with transaction.atomic():
            enqueue_delete_events(
                f"api_request__{request_id}"
                for request_id in instance.requests.values_list("id", flat=True).iterator()
            )
            instance.delete()

    def perform_update(self, serializer):
        with transaction.atomic():
            collection = serializer.save()
            enqueue_upsert_documents(
                build_api_request_document(api_request)
                for api_request in collection.requests.select_related(
                    "collection__project"
                ).iterator()
            )

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if self.request.method in {"PUT", "PATCH"}:
            context["project"] = self.get_object().project
        return context


class APIRequestListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = APIRequestSerializer

    def get_collection_access(self, write=False):
        collection, membership = _get_collection(
            self.kwargs["collection_id"], self.request.user
        )
        _ensure_access(membership, write=write)
        return collection

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return APIRequest.objects.none()
        collection = self.get_collection_access()
        return APIRequest.objects.filter(collection=collection)

    def perform_create(self, serializer):
        collection = self.get_collection_access(write=True)
        with transaction.atomic():
            api_request = serializer.save(collection=collection)
            enqueue_api_request_upsert(api_request)


class APIRequestDetailView(generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = APIRequestSerializer
    queryset = APIRequest.objects.all()

    def perform_update(self, serializer):
        with transaction.atomic():
            api_request = serializer.save()
            enqueue_api_request_upsert(api_request)

    def perform_destroy(self, instance):
        req_id = instance.id
        with transaction.atomic():
            record_audit(actor=self.request.user, action="API_REQUEST_DELETED", object_id=instance.pk, workspace_id=instance.collection.project.workspace_id, project_id=instance.collection.project_id)
            instance.delete()
            enqueue_api_request_delete(req_id)

    def get_object(self):
        api_request, membership = _get_api_request(
            self.kwargs["pk"], self.request.user
        )
        _ensure_access(
            membership,
            write=self.request.method in {"PUT", "PATCH", "DELETE"},
        )
        return api_request


class APIRequestRunView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        api_request, membership = _get_api_request(pk, request.user)
        _ensure_access(membership, execute=True)

        serializer = APIRequestRunSerializer(
            data=request.data, context={"api_request": api_request}
        )
        serializer.is_valid(raise_exception=True)
        try:
            result = execute_request(
                api_request, serializer.validated_data["credentials"]
            )
        except ExecutionValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except ExecutionTimeoutError:
            return Response(
                {"detail": "The upstream request timed out."},
                status=status.HTTP_504_GATEWAY_TIMEOUT,
            )
        except ExecutionConnectionError:
            return Response(
                {"detail": "Could not connect to the upstream service."},
                status=status.HTTP_502_BAD_GATEWAY,
            )

        executed_at = timezone.now()
        api_request.response_snapshot = result["response_snapshot"]
        api_request.response_status_code = result["status_code"]
        api_request.response_duration_ms = result["duration_ms"]
        api_request.executed_at = executed_at
        api_request.save(
            update_fields=[
                "response_snapshot",
                "response_status_code",
                "response_duration_ms",
                "executed_at",
                "updated_at",
            ]
        )
        return Response(
            {
                **result,
                "executed_at": executed_at,
            },
            status=status.HTTP_200_OK,
        )
