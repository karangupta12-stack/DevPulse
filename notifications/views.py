from datetime import timedelta
import hashlib
import secrets

from django.db import models
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Notification, WebSocketTicket
from .serializers import NotificationSerializer, WebSocketTicketSerializer


class NotificationPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class NotificationListView(generics.ListAPIView):
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = NotificationSerializer
    pagination_class = NotificationPagination

    def get_queryset(self):
        return (
            Notification.objects.filter(recipient=self.request.user)
            .select_related("actor")
            .order_by("-created_at")
        )


class UnreadNotificationCountView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        count = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
        ).count()
        return Response({"unread_count": count}, status=status.HTTP_200_OK)


class MarkNotificationReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, pk):
        notification = get_object_or_404(
            Notification,
            id=pk,
            recipient=request.user,
        )
        if not notification.is_read:
            notification.is_read = True
            notification.save(update_fields=["is_read", "updated_at"])
        return Response(
            NotificationSerializer(notification).data,
            status=status.HTTP_200_OK,
        )


class MarkAllNotificationsReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request):
        updated_count = Notification.objects.filter(
            recipient=request.user,
            is_read=False,
        ).update(is_read=True)
        return Response(
            {"marked_read": updated_count},
            status=status.HTTP_200_OK,
        )


class WebSocketTicketView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        now = timezone.now()
        WebSocketTicket.objects.filter(
            models.Q(expires_at__lte=now) | models.Q(is_used=True)
        ).delete()

        raw_ticket = secrets.token_urlsafe(32)
        ticket_hash = hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()
        expires_at = now + timedelta(seconds=60)
        WebSocketTicket.objects.create(
            user=request.user,
            ticket=ticket_hash,
            expires_at=expires_at,
        )
        return Response(
            {
                "ticket": raw_ticket,
                "expires_at": expires_at.isoformat(),
            },
            status=status.HTTP_200_OK,
        )

