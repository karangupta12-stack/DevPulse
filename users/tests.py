from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken
from audit.models import AuditLog


User = get_user_model()


class AuthAPITests(APITestCase):

    def setUp(self):
        cache.clear()
        self.register_url = reverse("auth_register")
        self.login_url = reverse("auth_login")
        self.logout_url = reverse("auth_logout")
        self.refresh_url = reverse("auth_refresh")
        self.me_url = reverse("user_me")

        self.user_data = {
            "email": "dev@projectos.io",
            "name": "ProjectOS Developer",
            "password": "SecurePassword123!",
        }

        self.user = User.objects.create_user(
            **self.user_data
        )

    def test_successful_registration(self):
        payload = {
            "email": "newdev@projectos.io",
            "name": "New Developer",
            "password": "StrongPassword456!",
        }

        response = self.client.post(
            self.register_url,
            payload,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
        )

        self.assertIn("user", response.data)
        self.assertIn("tokens", response.data)
        self.assertNotIn(
            "password",
            response.data["user"],
        )

    def test_duplicate_email_rejection(self):
        payload = {
            "email": "dev@projectos.io",
            "name": "Duplicate Person",
            "password": "Password123!",
        }

        response = self.client.post(
            self.register_url,
            payload,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertIn("email", response.data)

    def test_successful_login(self):
        payload = {
            "email": "dev@projectos.io",
            "password": "SecurePassword123!",
        }

        response = self.client.post(
            self.login_url,
            payload,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertIn(
            "access",
            response.data["tokens"],
        )

        self.assertIn(
            "refresh",
            response.data["tokens"],
        )

    def test_invalid_login(self):
        payload = {
            "email": "dev@projectos.io",
            "password": "WrongPassword!",
        }

        response = self.client.post(
            self.login_url,
            payload,
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_login_throttle_preserves_audit_and_uses_ip(self):
        payload = {"email": self.user.email, "password": self.user_data["password"]}
        for _ in range(10):
            response = self.client.post(self.login_url, payload, format="json")
            self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action="LOGIN_SUCCESS", actor_id=self.user.pk).count(), 10)
        before = AuditLog.objects.count()
        response = self.client.post(self.login_url, {"email": "different@example.com", "password": "wrong"}, format="json")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(set(response.data), {"detail"})
        self.assertIn("Request was throttled", str(response.data["detail"]))
        self.assertNotIn("different@example.com", str(response.data))
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertEqual(AuditLog.objects.count(), before)
        response = self.client.post(self.login_url, payload, format="json", REMOTE_ADDR="192.0.2.1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AuditLog.objects.filter(action="LOGIN_SUCCESS", actor_id=self.user.pk).count(), 11)

    def test_register_throttle_is_separate_and_per_ip(self):
        for _ in range(5):
            self.assertEqual(self.client.post(self.register_url, {}, format="json").status_code, 400)
        before = AuditLog.objects.count()
        response = self.client.post(self.register_url, {}, format="json")
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response["Retry-After"]), 0)
        self.assertEqual(AuditLog.objects.count(), before)
        self.assertEqual(self.client.post(self.register_url, {}, format="json", REMOTE_ADDR="192.0.2.1").status_code, 400)
        self.assertEqual(self.client.post(self.login_url, {}, format="json").status_code, 400)

    def test_authenticated_me_endpoint(self):
        refresh = RefreshToken.for_user(self.user)

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {refresh.access_token}"
        )

        response = self.client.get(self.me_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
        )

        self.assertEqual(
            response.data["email"],
            self.user.email,
        )

        self.assertEqual(
            response.data["name"],
            self.user.name,
        )

    def test_logout_and_refresh_token_blacklist(self):
        refresh = RefreshToken.for_user(self.user)

        access_token = str(refresh.access_token)
        refresh_token = str(refresh)

        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {access_token}"
        )

        logout_response = self.client.post(
            self.logout_url,
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(
            logout_response.status_code,
            status.HTTP_200_OK,
        )

        refresh_response = self.client.post(
            self.refresh_url,
            {"refresh": refresh_token},
            format="json",
        )

        self.assertEqual(
            refresh_response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
