from audit.services import record_audit
import codecs
import logging
import uuid

import cloudinary
from cloudinary import uploader
from cloudinary.utils import cloudinary_url
from django.conf import settings
from django.db import transaction

from .models import ProjectFile

logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 50 * 1024 * 1024
MAX_UPLOAD_REQUEST_SIZE = MAX_FILE_SIZE + 1024 * 1024
DEFAULT_DELIVERY_URL_TTL_SECONDS = 300
MIN_DELIVERY_URL_TTL_SECONDS = 30
MAX_DELIVERY_URL_TTL_SECONDS = 900
FILE_TYPES = {
    ".jpg": ("image/jpeg", "image"),
    ".jpeg": ("image/jpeg", "image"),
    ".png": ("image/png", "image"),
    ".gif": ("image/gif", "image"),
    ".webp": ("image/webp", "image"),
    ".pdf": ("application/pdf", "raw"),
    ".txt": ("text/plain", "raw"),
    ".csv": ("text/csv", "raw"),
}
CLIENT_MIME_ALIASES = {
    "application/octet-stream",
    "binary/octet-stream",
    "application/vnd.ms-excel",
}


class FileValidationError(Exception):
    pass


class CloudinaryConfigurationError(Exception):
    pass


class CloudinaryOperationError(Exception):
    pass


class FileMetadataPersistenceError(Exception):
    pass


def _safe_file_name(name):
    if not isinstance(name, str):
        raise FileValidationError("A valid file name is required.")
    normalized = name.replace("\\", "/").rsplit("/", 1)[-1]
    if (
        not normalized
        or normalized in {".", ".."}
        or len(normalized) > 255
        or any(ord(char) < 32 or ord(char) == 127 for char in normalized)
    ):
        raise FileValidationError("The file name is invalid.")
    return normalized


def _read_prefix(uploaded_file, size=16):
    try:
        uploaded_file.seek(0)
        prefix = uploaded_file.read(size)
        uploaded_file.seek(0)
        return prefix
    except (OSError, AttributeError) as exc:
        raise FileValidationError("The uploaded file could not be read.") from exc


def _valid_text_file(uploaded_file):
    decoder = codecs.getincrementaldecoder("utf-8-sig")("strict")
    try:
        uploaded_file.seek(0)
        for chunk in uploaded_file.chunks():
            decoded = decoder.decode(chunk)
            if "\x00" in decoded or any(
                ord(char) < 32 and char not in "\t\n\r\f" for char in decoded
            ):
                return False
        decoder.decode(b"", final=True)
        return True
    except (UnicodeDecodeError, OSError):
        return False
    finally:
        uploaded_file.seek(0)


def validate_uploaded_file(uploaded_file):
    file_name = _safe_file_name(getattr(uploaded_file, "name", None))
    extension = "." + file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
    expected = FILE_TYPES.get(extension)
    if not expected:
        raise FileValidationError("This file extension is not allowed.")
    if not uploaded_file.size or uploaded_file.size > MAX_FILE_SIZE:
        raise FileValidationError("Files must be between 1 byte and 50 MB.")

    expected_mime, resource_type = expected
    prefix = _read_prefix(uploaded_file)
    if extension in {".jpg", ".jpeg"}:
        valid_signature = prefix.startswith(b"\xff\xd8\xff")
    elif extension == ".png":
        valid_signature = prefix.startswith(b"\x89PNG\r\n\x1a\n")
    elif extension == ".gif":
        valid_signature = prefix.startswith((b"GIF87a", b"GIF89a"))
    elif extension == ".webp":
        valid_signature = (
            len(prefix) >= 12 and prefix[:4] == b"RIFF" and prefix[8:12] == b"WEBP"
        )
    elif extension == ".pdf":
        valid_signature = prefix.startswith(b"%PDF-")
    else:
        valid_signature = _valid_text_file(uploaded_file)
    if not valid_signature:
        raise FileValidationError("The file content does not match its extension.")

    declared_mime = (getattr(uploaded_file, "content_type", "") or "").split(";", 1)[0].lower()
    if declared_mime and declared_mime != expected_mime and declared_mime not in CLIENT_MIME_ALIASES:
        raise FileValidationError("The declared MIME type does not match the file.")
    return {
        "file_name": file_name,
        "file_type": expected_mime,
        "file_size": uploaded_file.size,
        "extension": extension.lstrip("."),
        "resource_type": resource_type,
    }


def _configure_cloudinary():
    cloud_name = getattr(settings, "CLOUDINARY_CLOUD_NAME", "")
    api_key = getattr(settings, "CLOUDINARY_API_KEY", "")
    api_secret = getattr(settings, "CLOUDINARY_API_SECRET", "")
    if not cloud_name or not api_key or not api_secret:
        raise CloudinaryConfigurationError
    cloudinary.config(
        cloud_name=cloud_name,
        api_key=api_key,
        api_secret=api_secret,
        secure=True,
    )


def _delivery_url_ttl_seconds():
    ttl = getattr(
        settings,
        "CLOUDINARY_DELIVERY_URL_TTL_SECONDS",
        DEFAULT_DELIVERY_URL_TTL_SECONDS,
    )
    if (
        type(ttl) is not int
        or ttl < MIN_DELIVERY_URL_TTL_SECONDS
        or ttl > MAX_DELIVERY_URL_TTL_SECONDS
    ):
        raise CloudinaryConfigurationError
    return ttl


def _delivery_auth_token():
    key = getattr(settings, "CLOUDINARY_AUTH_TOKEN_KEY", "")
    if not isinstance(key, str) or not key:
        raise CloudinaryConfigurationError
    try:
        if len(bytes.fromhex(key)) < 16:
            raise CloudinaryConfigurationError
    except ValueError as exc:
        raise CloudinaryConfigurationError from exc
    return {
        "key": key,
        "duration": _delivery_url_ttl_seconds(),
        "set_url_signature": True,
    }


def _public_id(project_id, extension, resource_type):
    identifier = uuid.uuid4().hex
    suffix = f".{extension}" if resource_type == "raw" else ""
    return f"project-files/{project_id.hex}/{identifier}{suffix}"


def delete_cloudinary_file(public_id, resource_type):
    _configure_cloudinary()
    try:
        result = uploader.destroy(
            public_id,
            resource_type=resource_type,
            type="authenticated",
            invalidate=True,
        )
    except Exception as exc:
        raise CloudinaryOperationError from exc
    if not isinstance(result, dict) or result.get("result") not in {"ok", "not found"}:
        raise CloudinaryOperationError


def _cleanup_uploaded_asset(public_id, resource_type):
    try:
        delete_cloudinary_file(public_id, resource_type)
    except (CloudinaryConfigurationError, CloudinaryOperationError):
        logger.error("Cloudinary object cleanup failed after upload persistence failure.")


def _resource_type(file_type):
    return "image" if file_type.startswith("image/") else "raw"


def create_project_file(project, uploader_user, uploaded_file, validated):
    _configure_cloudinary()
    public_id = _public_id(
        project.id, validated["extension"], validated["resource_type"]
    )
    try:
        result = uploader.upload(
            uploaded_file,
            public_id=public_id,
            resource_type=validated["resource_type"],
            type="authenticated",
            overwrite=False,
            unique_filename=False,
            use_filename=False,
            invalidate=True,
        )
    except Exception as exc:
        _cleanup_uploaded_asset(public_id, validated["resource_type"])
        raise CloudinaryOperationError from exc

    cloud_public_id = result.get("public_id") if isinstance(result, dict) else None
    if not cloud_public_id:
        _cleanup_uploaded_asset(public_id, validated["resource_type"])
        raise CloudinaryOperationError

    try:
        with transaction.atomic():
            project_file = ProjectFile.objects.create(
                project=project,
                uploader=uploader_user,
                public_id=cloud_public_id,
                file_name=validated["file_name"],
                file_type=validated["file_type"],
                file_size=validated["file_size"],
            )
            from search.outbox import enqueue_file_upsert
            enqueue_file_upsert(project_file)
            record_audit(actor=uploader_user, action="FILE_UPLOADED", object_id=project_file.pk, workspace_id=project.workspace_id, project_id=project.pk)
            return project_file
    except Exception as exc:
        _cleanup_uploaded_asset(cloud_public_id, validated["resource_type"])
        raise FileMetadataPersistenceError from exc


def signed_file_url(project_file, *, attachment=False):
    _configure_cloudinary()
    auth_token = _delivery_auth_token()
    resource_type = _resource_type(project_file.file_type)
    try:
        url, _ = cloudinary_url(
            project_file.public_id,
            resource_type=resource_type,
            type="authenticated",
            sign_url=True,
            secure=True,
            auth_token=auth_token,
            format=(
                project_file.file_type.split("/", 1)[1]
                if resource_type == "image"
                else None
            ),
            flags="attachment" if attachment else None,
        )
    except Exception as exc:
        raise CloudinaryOperationError from exc
    if not isinstance(url, str) or not url.startswith("https://"):
        raise CloudinaryOperationError
    if attachment:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}fl_attachment"
    return url
