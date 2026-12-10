import re

from django.conf import settings
from django.urls import reverse
from rest_framework import serializers

from .models import File, Folder, UploadSession
from .utils import sanitize_name

HASH_RE = re.compile(r'^[0-9a-f]{64}$')


class FolderSerializer(serializers.ModelSerializer):
    class Meta:
        model = Folder
        fields = ['id', 'name', 'parent', 'created_at']
        read_only_fields = ['id', 'created_at']


class FolderWriteSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False, trim_whitespace=False)
    parent = serializers.UUIDField(required=False)

    def validate_name(self, value):
        name = sanitize_name(value)
        if name == 'unnamed' and value.strip() != 'unnamed':
            raise serializers.ValidationError('Enter a valid folder name.')
        return name


class FileSerializer(serializers.ModelSerializer):
    download_url = serializers.SerializerMethodField()

    class Meta:
        model = File
        fields = ['id', 'name', 'folder', 'size', 'file_type', 'content_hash', 'uploaded_at', 'updated_at',
                  'download_url']
        read_only_fields = fields

    def get_download_url(self, obj):
        return reverse('file-download', args=[obj.pk])


class FileUpdateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=255, required=False, trim_whitespace=False)
    folder = serializers.UUIDField(required=False)

    def validate_name(self, value):
        return sanitize_name(value)


class UploadCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=10000, trim_whitespace=False)
    size = serializers.IntegerField(min_value=0)
    file_type = serializers.CharField(max_length=255, required=False, allow_blank=True)
    folder = serializers.UUIDField(required=False)
    chunk_size = serializers.IntegerField(min_value=1)
    chunk_hashes = serializers.ListField(child=serializers.CharField(max_length=64), allow_empty=True,
                                         max_length=200_000)

    def validate_name(self, value):
        return sanitize_name(value)

    def validate_size(self, value):
        if value > settings.MAX_FILE_SIZE:
            raise serializers.ValidationError(f'Files can be at most {settings.MAX_FILE_SIZE} bytes.')
        return value

    def validate_chunk_size(self, value):
        if value != settings.CHUNK_SIZE:
            raise serializers.ValidationError(f'chunk_size must be {settings.CHUNK_SIZE}.')
        return value

    def validate_chunk_hashes(self, value):
        value = [h.lower() for h in value]
        if any(not HASH_RE.match(h) for h in value):
            raise serializers.ValidationError('Each chunk hash must be 64 hex characters (SHA-256).')
        return value

    def validate(self, attrs):
        from .uploads import expected_chunk_count
        expected = expected_chunk_count(attrs['size'], attrs['chunk_size'])
        if len(attrs['chunk_hashes']) != expected:
            raise serializers.ValidationError(
                {'chunk_hashes': [f'Expected {expected} chunk hashes for this size.']})
        return attrs


class UploadSessionSerializer(serializers.ModelSerializer):
    chunk_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = UploadSession
        fields = ['id', 'name', 'folder', 'size', 'chunk_size', 'chunk_count', 'status', 'created_at',
                  'expires_at']
        read_only_fields = fields
