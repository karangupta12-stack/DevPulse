import hashlib

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.utils import timezone

from .models import WebSocketTicket


@database_sync_to_async
def validate_and_consume_ticket(ticket_str):
    if not ticket_str:
        return None
    now = timezone.now()
    ticket_hash = hashlib.sha256(ticket_str.encode("utf-8")).hexdigest()
    ticket = (
        WebSocketTicket.objects.filter(
            ticket=ticket_hash,
            is_used=False,
            expires_at__gt=now,
        )
        .select_related("user")
        .first()
    )
    if not ticket:
        return None
    ticket.is_used = True
    ticket.save(update_fields=["is_used"])
    return ticket.user


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = None
        self.group_name = None

    async def connect(self):
        protocols = self.scope.get("subprotocols", [])
        if "projectos.notifications" not in protocols:
            await self.close(code=4401)
            return
        ticket_protocol = next(
            (
                protocol.removeprefix("projectos.ticket.")
                for protocol in protocols
                if protocol.startswith("projectos.ticket.")
            ),
            None,
        )
        if not ticket_protocol:
            await self.close(code=4401)
            return

        user = await validate_and_consume_ticket(ticket_protocol)
        if not user or not user.is_authenticated:
            await self.close(code=4401)
            return

        self.user = user
        self.group_name = f"user_{self.user.id}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept(subprotocol="projectos.notifications")

    async def disconnect(self, close_code):
        if self.group_name and self.channel_layer:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        # Notifications stream is server-to-client push only
        pass

    async def notification_message(self, event):
        await self.send_json(event["notification"])
