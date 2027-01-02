"""Cap scan bodies before Django's ASGI handler can spool large inputs to disk."""
from .limits import MAX_BODY
import re


COLLECTION_PATH = re.compile(
    r"(?:^|/)api/projects/[^/]+/security-scans(?:/[^/]+/rescan)?/?$"
)
REMEDIATION_PATH = re.compile(
    r"(?:^|/)api/projects/[^/]+/security-scans/[^/]+/findings/[^/]+/"
    r"(?:task|confirm/[^/]+|ai(?:/preview)?)/?$"
)


def limit_scan_body(application):
    async def wrapped(scope, receive, send):
        path = scope.get("path", "")
        if REMEDIATION_PATH.search(path):
            limit = 1024
        elif COLLECTION_PATH.search(path):
            limit = MAX_BODY
        else:
            return await application(scope, receive, send)

        # Keep the overflow byte so the authenticated view can reject the request.
        remaining = limit + 1

        async def bounded_receive():
            nonlocal remaining
            message = await receive()
            # After truncation Django listens for disconnects on the same channel.
            while remaining == 0 and message["type"] == "http.request":
                message = await receive()
            data = message.get("body", b"")
            if remaining and len(data) >= remaining:
                message = {**message, "body": data[:remaining], "more_body": False}
                remaining = 0
            else:
                remaining -= len(data)
            return message

        return await application(scope, bounded_receive, send)

    return wrapped
