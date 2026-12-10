from datetime import datetime, time, timedelta

import django_filters
from django import forms
from django.utils import timezone

from .models import File


def _start_of_day(value):
    return timezone.make_aware(datetime.combine(value, time.min))


def latest_allowed_date():
    """UTC today + 1 day: clients east of UTC may already be in tomorrow."""
    return timezone.now().date() + timedelta(days=1)


class CharInFilter(django_filters.BaseInFilter, django_filters.CharFilter):
    pass


class FileFilterForm(forms.Form):
    def clean(self):
        cleaned = super().clean()
        min_size, max_size = cleaned.get('min_size'), cleaned.get('max_size')
        if min_size is not None and max_size is not None and min_size > max_size:
            self.add_error('max_size', 'max_size must be greater than or equal to min_size.')
        latest = latest_allowed_date()
        for field in ('uploaded_after', 'uploaded_before'):
            value = cleaned.get(field)
            if value and value > latest:
                self.add_error(field, 'Date cannot be in the future.')
        after, before = cleaned.get('uploaded_after'), cleaned.get('uploaded_before')
        if after and before and after > before:
            self.add_error('uploaded_before', 'uploaded_before must be on or after uploaded_after.')
        return cleaned


class FileFilter(django_filters.FilterSet):
    folder = django_filters.UUIDFilter(field_name='folder_id')
    # icontains on Postgres is served by the pg_trgm GIN index on name.
    search = django_filters.CharFilter(field_name='name', lookup_expr='icontains', max_length=255,
                                       method='filter_search')
    file_type = CharInFilter(field_name='file_type', lookup_expr='in')
    min_size = django_filters.NumberFilter(field_name='size', lookup_expr='gte', min_value=0)
    max_size = django_filters.NumberFilter(field_name='size', lookup_expr='lte', min_value=0)
    uploaded_after = django_filters.DateFilter(method='filter_uploaded_after')
    uploaded_before = django_filters.DateFilter(method='filter_uploaded_before')

    class Meta:
        model = File
        fields = []
        form = FileFilterForm

    def filter_search(self, queryset, name, value):
        value = value.strip()
        return queryset.filter(name__icontains=value) if value else queryset

    def filter_uploaded_after(self, queryset, name, value):
        return queryset.filter(uploaded_at__gte=_start_of_day(value))

    def filter_uploaded_before(self, queryset, name, value):
        return queryset.filter(uploaded_at__lt=_start_of_day(value + timedelta(days=1)))
