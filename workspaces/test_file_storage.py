import re
import time
from urllib.parse import parse_qs, urlparse
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .file_storage import (
    MAX_FILE_SIZE,
    CloudinaryConfigurationError,
    CloudinaryOperationError,
    FileMetadataPersistenceError,
    FileValidationError,
    create_project_file,
    signed_file_url,
    validate_uploaded_file,
)
from .middleware import FileUploadLimitMiddleware
from .models import Project, ProjectFile, Workspace, WorkspaceMembership

User = get_user_model()

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG_BYTES = b"\xff\xd8\xff" + b"\x00" * 24
PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF"


class ProjectFileValidationTests(SimpleTestCase):
    def test_allowed_extension_signature_and_declared_mime_are_checked(self):
        uploaded = SimpleUploadedFile(
            "photo.png", PNG_BYTES, content_type="image/png"
        )
        self.assertEqual(validate_uploaded_file(uploaded)["file_type"], "image/png")

        with self.assertRaises(FileValidationError):
            validate_uploaded_file(
                SimpleUploadedFile(
                    "photo.png", JPEG_BYTES, content_type="image/png"
                )
            )
        with self.assertRaises(FileValidationError):
            validate_uploaded_file(
                SimpleUploadedFile(
                    "photo.exe", PNG_BYTES, content_type="image/png"
                )
            )
        with self.assertRaises(FileValidationError):
            validate_uploaded_file(
                SimpleUploadedFile(
                    "photo.png", PNG_BYTES, content_type="application/pdf"
                )
            )

    def test_text_validation_uses_content_not_the_supplied_mime(self):
        result = validate_uploaded_file(
            SimpleUploadedFile(
                "notes.txt",
                b"safe text\n",
                content_type="application/octet-stream",
            )
        )
        self.assertEqual(result["file_type"], "text/plain")
        with self.assertRaises(FileValidationError):
            validate_uploaded_file(
                SimpleUploadedFile("notes.txt", b"\xff\xfe", content_type="text/plain")
            )

    def test_path_names_are_reduced_and_file_size_is_bounded(self):
        uploaded = SimpleUploadedFile(
            "..\\secret\\image.jpg", JPEG_BYTES, content_type="image/jpeg"
        )
        result = validate_uploaded_file(uploaded)
        self.assertEqual(result["file_name"], "image.jpg")

        too_large = SimpleUploadedFile(
            "oversized.txt",
            b"x" * (MAX_FILE_SIZE + 1),
            content_type="text/plain",
        )
        with self.assertRaises(FileValidationError):
            validate_uploaded_file(too_large)

    @override_settings(
        CLOUDINARY_AUTH_TOKEN_KEY="ab" * 32,
        CLOUDINARY_DELIVERY_URL_TTL_SECONDS=300,
    )
    @patch("workspaces.file_storage.cloudinary_url")
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_signed_delivery_url_is_secure_and_authenticated(
        self, configure, url_builder
    ):
        url_builder.return_value = (
            "https://res.cloudinary.com/test/image/authenticated/s--signature--/v1/"
            "project-files/id.png?__cld_token__=exp=123~hmac=signature",
            {},
        )
        project_file = type(
            "StoredFile",
            (),
            {
                "public_id": "project-files/id",
                "file_type": "image/png",
            },
        )()
        url = signed_file_url(project_file)
        self.assertTrue(url.startswith("https://"))
        url_builder.assert_called_once_with(
            "project-files/id",
            resource_type="image",
            type="authenticated",
            sign_url=True,
            secure=True,
            auth_token={
                "key": "ab" * 32,
                "duration": 300,
                "set_url_signature": True,
            },
            format="png",
            flags=None,
        )

    @override_settings(
        CLOUDINARY_CLOUD_NAME="test",
        CLOUDINARY_API_KEY="test",
        CLOUDINARY_API_SECRET="test-secret",
        CLOUDINARY_AUTH_TOKEN_KEY="ab" * 32,
        CLOUDINARY_DELIVERY_URL_TTL_SECONDS=120,
    )
    def test_signed_url_contains_time_limited_cloudinary_auth_token(self):
        project_file = type(
            "StoredFile",
            (),
            {
                "public_id": "project-files/id",
                "file_type": "image/png",
            },
        )()
        start_time = int(time.time())
        url = signed_file_url(project_file)
        query = parse_qs(urlparse(url).query)
        token = query["__cld_token__"][0]
        expiration = int(re.search(r"(?:^|~)exp=(\d+)", token).group(1))

        self.assertIn("/s--", url)
        self.assertGreaterEqual(expiration, start_time + 120)
        self.assertLessEqual(expiration, int(time.time()) + 120)
        self.assertRegex(token, r"(?:^|~)hmac=[0-9a-f]{64}$")

    @override_settings(
        CLOUDINARY_CLOUD_NAME="test",
        CLOUDINARY_API_KEY="test",
        CLOUDINARY_API_SECRET="test-secret",
        CLOUDINARY_AUTH_TOKEN_KEY="",
    )
    def test_signed_url_fails_closed_without_auth_token_key(self):
        project_file = type(
            "StoredFile",
            (),
            {
                "public_id": "project-files/id",
                "file_type": "image/png",
            },
        )()
        with self.assertRaises(CloudinaryConfigurationError):
            signed_file_url(project_file)

    @override_settings(
        CLOUDINARY_CLOUD_NAME="test",
        CLOUDINARY_API_KEY="test",
        CLOUDINARY_API_SECRET="test-secret",
        CLOUDINARY_AUTH_TOKEN_KEY="abcd",
    )
    def test_signed_url_fails_closed_with_weak_auth_token_key(self):
        project_file = type(
            "StoredFile",
            (),
            {
                "public_id": "project-files/id",
                "file_type": "image/png",
            },
        )()
        with self.assertRaises(CloudinaryConfigurationError):
            signed_file_url(project_file)

    def test_expired_and_tampered_tokens_are_distinct_from_current_token(self):
        from cloudinary.auth_token import generate

        key = "ab" * 32
        url_path = "/image/authenticated/s--signature--/v1/project-files/id.png"
        expired = generate(url=url_path, expiration=int(time.time()) - 1, key=key)
        valid = generate(url=url_path, expiration=int(time.time()) + 120, key=key)
        self.assertRegex(expired, r"(?:^|=)exp=\d+")
        self.assertLess(
            int(re.search(r"exp=(\d+)", expired).group(1)),
            int(time.time()),
        )
        self.assertNotEqual(expired, valid)
        valid_hmac = valid.rsplit("hmac=", 1)[-1]
        tampered_hmac = ("0" if valid_hmac[0] != "0" else "1") + valid_hmac[1:]
        self.assertNotEqual(valid_hmac, tampered_hmac)
        self.assertNotEqual(expired.rsplit("hmac=", 1)[-1], valid_hmac)

    @override_settings(
        CLOUDINARY_CLOUD_NAME="test",
        CLOUDINARY_API_KEY="test",
        CLOUDINARY_API_SECRET="test-secret",
        CLOUDINARY_AUTH_TOKEN_KEY="ab" * 32,
        CLOUDINARY_DELIVERY_URL_TTL_SECONDS=901,
    )
    def test_signed_url_rejects_unbounded_expiration(self):
        project_file = type(
            "StoredFile",
            (),
            {
                "public_id": "project-files/id",
                "file_type": "image/png",
            },
        )()
        with self.assertRaises(CloudinaryConfigurationError):
            signed_file_url(project_file)


class FileUploadInfrastructureTests(SimpleTestCase):
    def test_request_body_is_rejected_above_infrastructure_allowance(self):
        request = RequestFactory().post(
            "/api/files/upload/",
            data=b"",
            content_type="multipart/form-data; boundary=none",
        )
        request.META["CONTENT_LENGTH"] = str(52 * 1024 * 1024)
        response = FileUploadLimitMiddleware(lambda req: None)(request)
        self.assertEqual(response.status_code, 413)


class ProjectFileAPITests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            email="file-owner@example.test", name="Owner", password="test-password"
        )
        self.admin = User.objects.create_user(
            email="file-admin@example.test", name="Admin", password="test-password"
        )
        self.member = User.objects.create_user(
            email="file-member@example.test", name="Member", password="test-password"
        )
        self.other_member = User.objects.create_user(
            email="file-other@example.test", name="Other Member", password="test-password"
        )
        self.viewer = User.objects.create_user(
            email="file-viewer@example.test", name="Viewer", password="test-password"
        )
        self.outsider = User.objects.create_user(
            email="file-outsider@example.test", name="Outsider", password="test-password"
        )
        self.workspace = Workspace.objects.create(name="File Workspace", owner=self.owner)
        self.project = Project.objects.create(workspace=self.workspace, name="Files")
        self.other_project = Project.objects.create(
            workspace=self.workspace, name="Other Project"
        )
        for user, role in (
            (self.admin, WorkspaceMembership.RoleChoices.ADMIN),
            (self.member, WorkspaceMembership.RoleChoices.MEMBER),
            (self.other_member, WorkspaceMembership.RoleChoices.MEMBER),
            (self.viewer, WorkspaceMembership.RoleChoices.VIEWER),
        ):
            WorkspaceMembership.objects.create(
                workspace=self.workspace, user=user, role=role
            )
        self.upload_url = reverse("file-upload")
        self.list_url = reverse(
            "project-files", kwargs={"project_id": self.project.id}
        )
        self.file = ProjectFile.objects.create(
            project=self.project,
            uploader=self.member,
            public_id=f"project-files/{self.project.id.hex}/image.png",
            file_name="image.png",
            file_type="image/png",
            file_size=len(PNG_BYTES),
        )
        self.other_file = ProjectFile.objects.create(
            project=self.project,
            uploader=self.other_member,
            public_id=f"project-files/{self.project.id.hex}/other.pdf",
            file_name="other.pdf",
            file_type="application/pdf",
            file_size=len(PDF_BYTES),
        )
        self.file_url = reverse("file-detail", kwargs={"pk": self.file.id})
        self.other_project_file = ProjectFile.objects.create(
            project=self.other_project,
            uploader=self.owner,
            public_id=f"project-files/{self.other_project.id.hex}/isolated.txt",
            file_name="isolated.txt",
            file_type="text/plain",
            file_size=6,
        )

    @patch("workspaces.file_views.signed_file_url")
    def test_owner_and_viewer_can_list_and_view_private_signed_file(self, signed_url):
        signed_url.return_value = "https://res.cloudinary.com/signed/private"
        for user in (self.owner, self.admin, self.member, self.viewer):
            self.client.force_authenticate(user=user)
            listed = self.client.get(self.list_url)
            self.assertEqual(listed.status_code, status.HTTP_200_OK)
            self.assertEqual(len(listed.data), 2)

            detail = self.client.get(self.file_url)
            self.assertEqual(detail.status_code, status.HTTP_200_OK)
            self.assertEqual(detail.data["file_url"], "https://res.cloudinary.com/signed/private")
            self.assertEqual(detail.data["uploader"]["id"], str(self.member.id))

    @patch("workspaces.file_views.signed_file_url")
    def test_cross_project_files_and_outsider_access(self, signed_url):
        signed_url.return_value = "https://res.cloudinary.com/signed/private"
        self.assertEqual(self.client.get(self.list_url).status_code, 401)
        self.client.force_authenticate(user=self.outsider)
        self.assertEqual(self.client.get(self.list_url).status_code, 404)
        denied_upload = self.client.post(
            self.upload_url,
            {
                "project_id": str(self.project.id),
                "file": SimpleUploadedFile(
                    "photo.png", PNG_BYTES, content_type="image/png"
                ),
            },
            format="multipart",
        )
        self.assertEqual(denied_upload.status_code, 404)
        self.client.force_authenticate(user=self.member)
        self.assertEqual(
            self.client.get(
                reverse("file-detail", kwargs={"pk": self.other_file.id})
            ).status_code,
            status.HTTP_200_OK,
        )
        self.assertEqual(
            self.client.get(
                reverse("file-detail", kwargs={"pk": self.other_project_file.id})
            ).status_code,
            status.HTTP_200_OK,
        )

        unauthorized_workspace = Workspace.objects.create(
            name="Isolated WS", owner=self.owner
        )
        unauthorized_project = Project.objects.create(
            workspace=unauthorized_workspace, name="Isolated Project"
        )
        unauthorized_file = ProjectFile.objects.create(
            project=unauthorized_project,
            uploader=self.owner,
            public_id=f"project-files/{unauthorized_project.id.hex}/secret.txt",
            file_name="secret.txt",
            file_type="text/plain",
            file_size=10,
        )
        self.assertEqual(
            self.client.get(
                reverse("file-detail", kwargs={"pk": unauthorized_file.id})
            ).status_code,
            status.HTTP_404_NOT_FOUND,
        )

    @patch("workspaces.file_views.create_project_file")
    def test_authenticated_upload_persists_metadata_and_role_rules(self, create_file):
        create_file.return_value = self.file
        for user in (self.owner, self.admin, self.member):
            self.client.force_authenticate(user=user)
            response = self.client.post(
                self.upload_url,
                {
                    "project_id": str(self.project.id),
                    "file": SimpleUploadedFile(
                        "photo.png", PNG_BYTES, content_type="image/png"
                    ),
                },
                format="multipart",
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertNotIn("file_url", response.data)

        self.client.force_authenticate(user=self.viewer)
        denied = self.client.post(
            self.upload_url,
            {
                "project_id": str(self.project.id),
                "file": SimpleUploadedFile(
                    "photo.png", PNG_BYTES, content_type="image/png"
                ),
            },
            format="multipart",
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

    def test_file_validation_and_upload_size_limit(self):
        self.client.force_authenticate(user=self.owner)
        mismatched = self.client.post(
            self.upload_url,
            {
                "project_id": str(self.project.id),
                "file": SimpleUploadedFile(
                    "fake.png", b"%PDF-not-an-image", content_type="image/png"
                ),
            },
            format="multipart",
        )
        self.assertEqual(mismatched.status_code, status.HTTP_400_BAD_REQUEST)
        oversized = self.client.post(
            self.upload_url,
            {
                "project_id": str(self.project.id),
                "file": SimpleUploadedFile(
                    "too-large.txt",
                    b"x" * (MAX_FILE_SIZE + 1),
                    content_type="text/plain",
                ),
            },
            format="multipart",
        )
        self.assertEqual(
            oversized.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE
        )

    @patch("workspaces.file_views.delete_cloudinary_file")
    def test_owner_admin_can_delete_any_file_member_only_own_and_viewer_cannot(
        self, cloud_delete
    ):
        self.client.force_authenticate(user=self.member)
        forbidden_other = self.client.delete(
            reverse("file-detail", kwargs={"pk": self.other_file.id})
        )
        self.assertEqual(forbidden_other.status_code, status.HTTP_403_FORBIDDEN)
        deleted_own = self.client.delete(self.file_url)
        self.assertEqual(deleted_own.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(ProjectFile.objects.filter(pk=self.file.pk).exists())
        cloud_delete.assert_called_once_with(self.file.public_id, "image")

        self.client.force_authenticate(user=self.viewer)
        denied = self.client.delete(
            reverse("file-detail", kwargs={"pk": self.other_file.id})
        )
        self.assertEqual(denied.status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(user=self.admin)
        allowed = self.client.delete(
            reverse("file-detail", kwargs={"pk": self.other_file.id})
        )
        self.assertEqual(allowed.status_code, status.HTTP_204_NO_CONTENT)

    @patch("workspaces.file_views.delete_cloudinary_file")
    def test_cloudinary_deletion_failure_preserves_metadata(self, cloud_delete):
        cloud_delete.side_effect = CloudinaryOperationError
        self.client.force_authenticate(user=self.owner)
        response = self.client.delete(self.file_url)
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
        self.assertTrue(ProjectFile.objects.filter(pk=self.file.pk).exists())

    @patch("workspaces.file_storage.uploader.destroy")
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_cloudinary_delete_requests_cdn_invalidation(
        self, configure, destroy
    ):
        destroy.return_value = {"result": "ok"}

        from .file_storage import delete_cloudinary_file

        delete_cloudinary_file(self.file.public_id, "image")

        destroy.assert_called_once_with(
            self.file.public_id,
            resource_type="image",
            type="authenticated",
            invalidate=True,
        )

    @patch("workspaces.file_views.signed_file_url")
    def test_private_detail_requires_available_signed_delivery(self, signed_url):
        signed_url.side_effect = CloudinaryOperationError
        self.client.force_authenticate(user=self.owner)
        response = self.client.get(self.file_url)
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)

    @override_settings(CLOUDINARY_AUTH_TOKEN_KEY="")
    def test_private_detail_fails_closed_without_delivery_token_key(self):
        self.client.force_authenticate(user=self.owner)

        response = self.client.get(self.file_url)

        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn("api_secret", str(response.data).lower())
        self.assertNotIn("auth_token", str(response.data).lower())

    @patch("workspaces.file_storage.uploader.upload")
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_cloudinary_upload_saves_only_file_metadata(
        self, configure, upload
    ):
        upload.return_value = {
            "public_id": f"project-files/{self.project.id.hex}/image",
        }
        file_obj = SimpleUploadedFile(
            "photo.png", PNG_BYTES, content_type="image/png"
        )
        validated = validate_uploaded_file(file_obj)

        created = create_project_file(self.project, self.owner, file_obj, validated)

        self.assertTrue(ProjectFile.objects.filter(pk=created.pk).exists())
        self.assertEqual(created.project, self.project)
        self.assertEqual(created.uploader, self.owner)
        self.assertEqual(created.file_name, "photo.png")
        self.assertEqual(created.file_type, "image/png")
        self.assertEqual(created.file_size, len(PNG_BYTES))
        self.assertFalse(hasattr(created, "file_url"))
        self.assertEqual(
            created.public_id, f"project-files/{self.project.id.hex}/image"
        )

    @patch("workspaces.file_storage.uploader.destroy")
    @patch("workspaces.file_storage.uploader.upload")
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_database_failure_attempts_cloudinary_cleanup(
        self, configure, upload, destroy
    ):
        upload.return_value = {
            "public_id": "project-files/project/id.png",
        }
        destroy.return_value = {"result": "ok"}
        file_obj = SimpleUploadedFile(
            "test.png", PNG_BYTES, content_type="image/png"
        )
        validated = validate_uploaded_file(file_obj)
        with patch.object(ProjectFile.objects, "create", side_effect=DatabaseError):
            with self.assertRaises(FileMetadataPersistenceError):
                create_project_file(self.project, self.owner, file_obj, validated)
        destroy.assert_called_once_with(
            "project-files/project/id.png",
            resource_type="image",
            type="authenticated",
            invalidate=True,
        )

    @patch("workspaces.file_storage.uploader.destroy")
    @patch("workspaces.file_storage.uploader.upload")
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_outbox_failure_rolls_back_metadata_and_cleans_uploaded_asset(
        self, configure, upload, destroy
    ):
        upload.return_value = {"public_id": "project-files/project/outbox-failure.png"}
        destroy.return_value = {"result": "ok"}
        file_obj = SimpleUploadedFile(
            "outbox-failure.png", PNG_BYTES, content_type="image/png"
        )
        validated = validate_uploaded_file(file_obj)

        with patch(
            "search.models.SearchOutboxEvent.objects.create",
            side_effect=DatabaseError("outbox insert failed"),
        ):
            with self.assertRaises(FileMetadataPersistenceError):
                create_project_file(self.project, self.owner, file_obj, validated)

        self.assertFalse(
            ProjectFile.objects.filter(
                public_id="project-files/project/outbox-failure.png"
            ).exists()
        )
        destroy.assert_called_once_with(
            "project-files/project/outbox-failure.png",
            resource_type="image",
            type="authenticated",
            invalidate=True,
        )

    @patch("workspaces.file_storage._public_id", return_value="project-files/expected.png")
    @patch("workspaces.file_storage.uploader.destroy")
    @patch("workspaces.file_storage.uploader.upload", side_effect=RuntimeError("timeout"))
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_upload_timeout_attempts_cleanup_for_expected_public_id(
        self, configure, upload, destroy, public_id
    ):
        destroy.return_value = {"result": "not found"}
        file_obj = SimpleUploadedFile(
            "timeout.png", PNG_BYTES, content_type="image/png"
        )
        validated = validate_uploaded_file(file_obj)

        with self.assertRaises(CloudinaryOperationError):
            create_project_file(self.project, self.owner, file_obj, validated)

        destroy.assert_called_once_with(
            "project-files/expected.png",
            resource_type="image",
            type="authenticated",
            invalidate=True,
        )

    @patch("workspaces.file_storage._public_id", return_value="project-files/missing-id.png")
    @patch("workspaces.file_storage.uploader.destroy")
    @patch("workspaces.file_storage.uploader.upload", return_value={})
    @patch("workspaces.file_storage._configure_cloudinary")
    def test_incomplete_upload_response_attempts_asset_cleanup(
        self, configure, upload, destroy, public_id
    ):
        destroy.return_value = {"result": "not found"}
        file_obj = SimpleUploadedFile(
            "missing-id.png", PNG_BYTES, content_type="image/png"
        )
        validated = validate_uploaded_file(file_obj)

        with self.assertRaises(CloudinaryOperationError):
            create_project_file(self.project, self.owner, file_obj, validated)

        destroy.assert_called_once_with(
            "project-files/missing-id.png",
            resource_type="image",
            type="authenticated",
            invalidate=True,
        )

    @patch("workspaces.file_views.delete_cloudinary_file")
    def test_database_delete_failure_keeps_file_metadata(self, cloud_delete):
        self.client.force_authenticate(user=self.owner)
        with patch.object(ProjectFile, "delete", side_effect=DatabaseError):
            response = self.client.delete(self.file_url)

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertTrue(ProjectFile.objects.filter(pk=self.file.pk).exists())
        cloud_delete.assert_called_once_with(self.file.public_id, "image")

    @patch("workspaces.file_views.delete_cloudinary_file")
    @patch(
        "search.models.SearchOutboxEvent.objects.create",
        side_effect=DatabaseError("outbox insert failed"),
    )
    def test_file_outbox_failure_preserves_metadata_and_cloud_asset(
        self, outbox_create, cloud_delete
    ):
        self.client.force_authenticate(user=self.owner)
        response = self.client.delete(self.file_url)
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertTrue(ProjectFile.objects.filter(pk=self.file.pk).exists())
        cloud_delete.assert_not_called()

    @patch("workspaces.file_views.create_project_file")
    def test_cloudinary_upload_failure_returns_controlled_error(self, create_file):
        create_file.side_effect = CloudinaryOperationError
        self.client.force_authenticate(user=self.owner)
        response = self.client.post(
            self.upload_url,
            {
                "project_id": str(self.project.id),
                "file": SimpleUploadedFile(
                    "photo.png", PNG_BYTES, content_type="image/png"
                ),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_502_BAD_GATEWAY)
