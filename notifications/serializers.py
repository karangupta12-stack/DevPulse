from django.contrib.auth import get_user_model
from rest_framework import serializers

from .models import Notification, WebSocketTicket

User = get_user_model()


class NotificationActorSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "name", "email"]


class NotificationSerializer(serializers.ModelSerializer):
    actor = NotificationActorSerializer(read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "actor",
            "notification_type",
            "title",
            "message",
            "target_type",
            "target_id",
            "is_read",
            "created_at",
        ]
        read_only_fields = fields


class WebSocketTicketSerializer(serializers.ModelSerializer):
    class Meta:
        model = WebSocketTicket
        fields = ["ticket", "expires_at"]
        read_only_fields = fields

