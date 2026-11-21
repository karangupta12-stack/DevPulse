import json

from rest_framework import serializers

from .api_execution import (
    DISALLOWED_HEADERS,
    ExecutionValidationError,
    _is_sensitive_header,
    _validate_headers,
    validate_url,
)
from .models import APICollection, APIRequest


class APICollectionSerializer(serializers.ModelSerializer):
    class Meta:
        model = APICollection
        fields = ["id", "name", "created_at", "updated_at"]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Collection name cannot be empty.")
        project = self.context.get("project")
        if project and APICollection.objects.filter(project=project, name=value).exclude(
            pk=getattr(self.instance, "pk", None)
        ).exists():
            raise serializers.ValidationError("A collection with this name already exists.")
        return value


class APIRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = APIRequest
        fields = [
            "id",
            "collection",
            "name",
            "method",
            "url",
            "headers",
            "body",
            "auth_type",
            "response_snapshot",
            "response_status_code",
            "response_duration_ms",
            "executed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "collection",
            "response_snapshot",
            "response_status_code",
            "response_duration_ms",
            "executed_at",
            "created_at",
            "updated_at",
        ]

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Request name cannot be empty.")
        return value

    def validate_url(self, value):
        try:
            validate_url(value)
        except ExecutionValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return value

    def validate_headers(self, value):
        try:
            _validate_headers(value)
        except ExecutionValidationError as exc:
            raise serializers.ValidationError(str(exc)) from exc
        return value

    def validate_body(self, value):
        if value is not None:
            try:
                body = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode(
                    "utf-8"
                )
            except (TypeError, ValueError, UnicodeEncodeError) as exc:
                raise serializers.ValidationError("Body must be valid JSON.") from exc
            if len(body) > 1024 * 1024:
                raise serializers.ValidationError("Request body exceeds the 1 MB limit.")
        return value

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        representation["headers"] = {
            name: value
            for name, value in representation["headers"].items()
            if name.lower() not in DISALLOWED_HEADERS
            and not name.lower().startswith("x-projectos-")
            and not _is_sensitive_header(name)
        }
        return representation


class APIRequestRunSerializer(serializers.Serializer):
    credentials = serializers.DictField(required=False, write_only=True)

    def validate_credentials(self, value):
        request_instance = self.context["api_request"]
        auth_type = request_instance.auth_type
        if auth_type == APIRequest.AuthChoices.NONE:
            if value:
                raise serializers.ValidationError("This request does not use authentication.")
            return {}

        expected = {"token"} if auth_type == APIRequest.AuthChoices.BEARER else {
            "username",
            "password",
        }
        if set(value) != expected:
            raise serializers.ValidationError("Provide the required authentication credentials.")
        if any(not isinstance(item, str) for item in value.values()):
            raise serializers.ValidationError("Authentication credentials must be strings.")
        if any(len(item) > 4096 for item in value.values()):
            raise serializers.ValidationError("Authentication credentials exceed the size limit.")
        if any("\r" in item or "\n" in item for item in value.values()):
            raise serializers.ValidationError("Authentication credentials are invalid.")
        if auth_type == APIRequest.AuthChoices.BEARER and not value["token"]:
            raise serializers.ValidationError("A bearer token is required.")
        return value

    def validate(self, attrs):
        attrs["credentials"] = self.validate_credentials(attrs.get("credentials", {}))
        return attrs
