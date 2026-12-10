from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path

from vault.spa import spa_index

urlpatterns = [
    path('api/auth/', include('accounts.urls')),
    path('api/', include('vault.urls')),
]

if settings.ADMIN_ENABLED:
    urlpatterns.insert(0, path('admin/', admin.site.urls))

# Client-side routes (/login, /f/<id>, ...) get the SPA's index.html.
# WhiteNoise has already served any real file before Django routes run.
urlpatterns.append(re_path(r'^(?!api/|admin/|django-static/|static/).*$', spa_index, name='spa'))
