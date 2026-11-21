from rest_framework import serializers

from users.models import User

from .models import ProjectFile


class ProjectFileUploaderSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ["id", "name", "email"]


class ProjectFileListSerializer(serializers.ModelSerializer):
    uploader = ProjectFileUploaderSerializer(read_only=True)

    class Meta:
        model = ProjectFile
        fields = [
            "id",
            "project",
            "uploader",
            "file_name",
            "file_type",
            "file_size",
            "created_at",
        ]
        read_only_fields = fields


class ProjectFileDetailSerializer(ProjectFileListSerializer):
    file_url = serializers.SerializerMethodField()

    class Meta(ProjectFileListSerializer.Meta):
        fields = ProjectFileListSerializer.Meta.fields + ["file_url"]

    def get_file_url(self, instance):
        return self.context["file_url"]


class ProjectFileUploadSerializer(serializers.Serializer):
    project_id = serializers.UUIDField()
    file = serializers.FileField()
