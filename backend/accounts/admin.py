from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class VaultUserAdmin(UserAdmin):
    list_display = ('username', 'is_active', 'is_staff', 'used_bytes', 'quota_bytes', 'date_joined')
    fieldsets = UserAdmin.fieldsets + (('Storage', {'fields': ('used_bytes', 'quota_bytes')}),)
