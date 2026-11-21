from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    LoginView,
    LogoutView,
    RegisterView,
    UserMeView,
)


urlpatterns = [
    path(
        "auth/register/",
        RegisterView.as_view(),
        name="auth_register",
    ),
    path(
        "auth/login/",
        LoginView.as_view(),
        name="auth_login",
    ),
    path(
        "auth/refresh/",
        TokenRefreshView.as_view(),
        name="auth_refresh",
    ),
    path(
        "auth/logout/",
        LogoutView.as_view(),
        name="auth_logout",
    ),
    path(
        "me/",
        UserMeView.as_view(),
        name="user_me",
    ),
]