from audit.services import record_audit
import logging

from django.db import DatabaseError
from django.db import transaction
from django.http import Http404
from rest_framework import generics, permissions, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from .file_serializers import (
    ProjectFileDetailSerializer,
    ProjectFileListSerializer,
    ProjectFileUploadSerializer,
)
from .file_storage import (
    CloudinaryConfigurationError,
    CloudinaryOperationError,
    FileMetadataPersistenceError,
    FileValidationError,
    MAX_FILE_SIZE,
    create_project_file,
    delete_cloudinary_file,
    signed_file_url,
    validate_uploaded_file,
)
from .models import Project, ProjectFile, WorkspaceMembership
from search.outbox import enqueue_file_delete

logger = logging.getLogger(__name__)


def _project_membership(project, user):
    workspace = project.workspace
    workspace.ensure_owner_membership()
    membership = WorkspaceMembership.objects.filter(
        workspace=workspace, user=user
    ).first()
    if not membership:
        raise Http404("Project not found.")
    return membership


def _project_file_for_user(file_id, user):
    project_file = generics.get_object_or_404(
        ProjectFile.objects.select_related(
            "project", "project__workspace", "uploader"
        ),
        id=file_id,
    )
    membership = _project_membership(project_file.project, user)
    return project_file, membership


class ProjectFileUploadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ProjectFileUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        project = generics.get_object_or_404(
            Project.objects.select_related("workspace"),
            id=serializer.validated_data["project_id"],
        )
        membership = _project_membership(project, request.user)
        if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
            raise PermissionDenied("Viewers cannot upload project files.")

        uploaded_file = serializer.validated_data["file"]
        if uploaded_file.size > MAX_FILE_SIZE:
            return Response(
                {"detail": "Files must be 50 MB or smaller."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        try:
            validated_file = validate_uploaded_file(uploaded_file)
        except FileValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        try:
            project_file = create_project_file(
                project, request.user, uploaded_file, validated_file
            )
        except CloudinaryConfigurationError:
            return Response(
                {"detail": "File storage is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except CloudinaryOperationError:
            return Response(
                {"detail": "File storage could not complete the upload."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except FileMetadataPersistenceError:
            return Response(
                {"detail": "File metadata could not be saved."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            ProjectFileListSerializer(project_file).data,
            status=status.HTTP_201_CREATED,
        )


class ProjectFileListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = ProjectFileListSerializer

    def get_queryset(self):
        project = generics.get_object_or_404(
            Project.objects.select_related("workspace"),
            id=self.kwargs["project_id"],
        )
        _project_membership(project, self.request.user)
        return ProjectFile.objects.filter(project=project).select_related(
            "uploader"
        )


class ProjectFileDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk):
        project_file, _ = _project_file_for_user(pk, request.user)
        try:
            download_url = signed_file_url(project_file)
        except CloudinaryConfigurationError:
            return Response(
                {"detail": "File storage is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except CloudinaryOperationError:
            return Response(
                {"detail": "A secure file link could not be generated."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        return Response(
            ProjectFileDetailSerializer(
                project_file, context={"file_url": download_url}
            ).data
        )

    def delete(self, request, pk):
        project_file, membership = _project_file_for_user(pk, request.user)
        if membership.role == WorkspaceMembership.RoleChoices.VIEWER:
            raise PermissionDenied("Viewers cannot delete project files.")
        if (
            membership.role == WorkspaceMembership.RoleChoices.MEMBER
            and project_file.uploader_id != request.user.id
        ):
            raise PermissionDenied("Members can only delete their own uploaded files.")

        file_id = project_file.id
        try:
            with transaction.atomic():
                record_audit(actor=request.user, action="FILE_DELETED", object_id=file_id, workspace_id=project_file.project.workspace_id, project_id=project_file.project_id)
                enqueue_file_delete(file_id)
                resource_type = (
                    "image" if project_file.file_type.startswith("image/") else "raw"
                )
                delete_cloudinary_file(project_file.public_id, resource_type)
                project_file.delete()
        except CloudinaryConfigurationError:
            return Response(
                {"detail": "File storage is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except CloudinaryOperationError:
            return Response(
                {"detail": "The stored file could not be deleted."},
                status=status.HTTP_502_BAD_GATEWAY,
            )
        except DatabaseError:
            logger.error("File metadata deletion failed after Cloudinary deletion.")
            return Response(
                {"detail": "File metadata could not be deleted."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)
