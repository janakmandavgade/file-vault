from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


def default_quota():
    return settings.DEFAULT_USER_QUOTA


class User(AbstractUser):
    # Logical bytes in the user's files (what counts against the quota).
    used_bytes = models.BigIntegerField(default=0)
    quota_bytes = models.BigIntegerField(default=default_quota)
    # The one session allowed to act for this user ("newest login wins").
    active_session_key = models.CharField(max_length=40, blank=True, default='')

    class Meta:
        db_table = 'accounts_user'
