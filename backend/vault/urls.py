from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import FileViewSet, FolderViewSet, HealthView, UploadViewSet

router = DefaultRouter(trailing_slash=True)
router.include_root_view = False
router.register(r'files', FileViewSet, basename='file')
router.register(r'folders', FolderViewSet, basename='folder')
router.register(r'uploads', UploadViewSet, basename='upload')

urlpatterns = [
    path('health/', HealthView.as_view(), name='health'),
    path('', include(router.urls)),
]
