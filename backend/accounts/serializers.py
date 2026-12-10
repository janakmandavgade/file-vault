import re

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

USERNAME_RE = re.compile(r'^[A-Za-z0-9_.-]{3,32}$')


class SignupSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=32, trim_whitespace=True)
    password = serializers.CharField(max_length=128, write_only=True, trim_whitespace=False)

    def validate_username(self, value):
        if not USERNAME_RE.match(value):
            raise serializers.ValidationError(
                'Use 3-32 characters: letters, digits, dot, dash or underscore.')
        if get_user_model().objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError('That username is taken.')
        return value

    def validate(self, attrs):
        user = get_user_model()(username=attrs['username'])
        try:
            validate_password(attrs['password'], user=user)
        except Exception as exc:  # django ValidationError
            raise serializers.ValidationError({'password': list(getattr(exc, 'messages', [str(exc)]))})
        return attrs


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, trim_whitespace=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class PasswordChangeSerializer(serializers.Serializer):
    current_password = serializers.CharField(max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(max_length=128, trim_whitespace=False)


def me_payload(user):
    from django.conf import settings
    from vault.services import ensure_root_folder

    root = ensure_root_folder(user)
    return {
        'id': user.pk,
        'username': user.username,
        'is_staff': user.is_staff,
        'used_bytes': user.used_bytes,
        'quota_bytes': user.quota_bytes,
        'root_folder_id': str(root.pk),
        'limits': {
            'chunk_size': settings.CHUNK_SIZE,
            'max_file_size': settings.MAX_FILE_SIZE,
        },
    }
