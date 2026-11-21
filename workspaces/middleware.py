from django.http import JsonResponse

from .file_storage import MAX_UPLOAD_REQUEST_SIZE


class FileUploadLimitMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/api/files/upload/" and request.method == "POST":
            content_length = request.META.get("CONTENT_LENGTH")
            if content_length:
                try:
                    request_size = int(content_length)
                except ValueError:
                    return JsonResponse(
                        {"detail": "Invalid upload content length."}, status=400
                    )
                if request_size > MAX_UPLOAD_REQUEST_SIZE:
                    return JsonResponse(
                        {"detail": "Upload request exceeds the 50 MB file limit."},
                        status=413,
                    )
        return self.get_response(request)
