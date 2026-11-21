import io
import os
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
from unittest import skipUnless

import httpx
from cloudinary import uploader
from django.conf import settings
from django.test import SimpleTestCase, override_settings

from .file_storage import _configure_cloudinary, signed_file_url


RUN_CLOUDINARY_INTEGRATION_TESTS = (
    os.environ.get("RUN_CLOUDINARY_INTEGRATION_TESTS") == "1"
    and bool(settings.CLOUDINARY_CLOUD_NAME)
    and bool(settings.CLOUDINARY_API_KEY)
    and bool(settings.CLOUDINARY_API_SECRET)
    and bool(settings.CLOUDINARY_AUTH_TOKEN_KEY)
)


@skipUnless(
    RUN_CLOUDINARY_INTEGRATION_TESTS,
    "Set RUN_CLOUDINARY_INTEGRATION_TESTS=1 with configured Cloudinary token auth.",
)
@override_settings(CLOUDINARY_DELIVERY_URL_TTL_SECONDS=30)
class CloudinaryExpiringDeliveryIntegrationTests(SimpleTestCase):
    def setUp(self):
        _configure_cloudinary()
        self.public_id = f"integration-tests/{uuid.uuid4().hex}.txt"
        self.uploaded = False

    def tearDown(self):
        if self.uploaded:
            uploader.destroy(
                self.public_id,
                resource_type="raw",
                type="authenticated",
                invalidate=True,
            )

    def test_delivery_url_expires_and_tampered_url_is_rejected(self):
        uploader.upload(
            io.BytesIO(b"synthetic authenticated delivery test"),
            public_id=self.public_id,
            resource_type="raw",
            type="authenticated",
            overwrite=False,
            unique_filename=False,
            use_filename=False,
        )
        self.uploaded = True
        project_file = type(
            "StoredFile",
            (),
            {"public_id": self.public_id, "file_type": "text/plain"},
        )()
        url = signed_file_url(project_file)
        token = parse_qs(urlparse(url).query)["__cld_token__"][0]
        expiration = int(token.split("exp=", 1)[1].split("~", 1)[0])

        with httpx.Client(timeout=30, follow_redirects=False, trust_env=False) as client:
            before_expiry = client.get(url)
            self.assertEqual(before_expiry.status_code, 200)

            parsed = urlparse(url)
            query = parse_qs(parsed.query)
            token_parts = query["__cld_token__"][0].split("~")
            old_hmac = token_parts[-1][5:]
            token_parts[-1] = "hmac=" + old_hmac[:-1] + (
                "0" if old_hmac[-1] != "0" else "1"
            )
            query["__cld_token__"] = ["~".join(token_parts)]
            tampered_url = urlunparse(
                parsed._replace(query=urlencode(query, doseq=True))
            )
            tampered = client.get(tampered_url)
            self.assertNotEqual(tampered.status_code, 200)

            time.sleep(max(0, expiration - int(time.time()) + 1))
            expired = client.get(url)
            self.assertNotEqual(expired.status_code, 200)
