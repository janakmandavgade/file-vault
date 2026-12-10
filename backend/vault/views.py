import logging
import os

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.models import Count, Sum
from django.shortcuts import get_object_or_404
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.throttles import ChunkUploadThrottle, UserDefaultThrottle
from chunkstore import store
from chunkstore.models import Chunk

from . import downloads, services, uploads
from .exceptions import Conflict
from .filters import FileFilter
from .models import File, FileChunk, Folder, UploadSession
from .serializers import (FileSerializer, FileUpdateSerializer, FolderSerializer, FolderWriteSerializer,
                          UploadCreateSerializer, UploadSessionSerializer)
from .utils import detect_file_type

logger = logging.getLogger(__name__)


def _own_folder(user, folder_id):
    if folder_id is None:
        return services.ensure_root_folder(user)
    folder = Folder.objects.filter(pk=folder_id, owner=user).first()
    if folder is None:
        raise ValidationError({'folder': ['Folder not found.']})
    return folder


class FolderViewSet(viewsets.GenericViewSet):
    """GET    /api/folders/?parent=<id>   children of a folder (root by default)
    GET    /api/folders/?all=1            every folder (for move dialogs)
    POST   /api/folders/                  {name, parent?}
    GET    /api/folders/<id>/             folder + breadcrumb path
    PATCH  /api/folders/<id>/             {name?, parent?}  rename / move
    DELETE /api/folders/<id>/             recursive delete
    """
    serializer_class = FolderSerializer
    pagination_class = None

    def get_queryset(self):
        return Folder.objects.filter(owner=self.request.user)

    def list(self, request):
        qs = self.get_queryset().order_by('name')
        if request.query_params.get('all'):
            return Response(FolderSerializer(qs.filter(parent__isnull=False), many=True).data)
        parent = _own_folder(request.user, request.query_params.get('parent') or None)
        return Response(FolderSerializer(qs.filter(parent=parent), many=True).data)

    def retrieve(self, request, pk=None):
        folder = get_object_or_404(self.get_queryset(), pk=pk)
        path, node = [], folder
        while node is not None:
            path.append({'id': str(node.pk), 'name': node.name})
            node = node.parent
        data = FolderSerializer(folder).data
        data['path'] = list(reversed(path))
        data['is_root'] = folder.is_root
        return Response(data)

    def create(self, request):
        serializer = FolderWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if 'name' not in serializer.validated_data:
            raise ValidationError({'name': ['This field is required.']})
        parent = _own_folder(request.user, serializer.validated_data.get('parent'))
        name = serializer.validated_data['name']
        if services.name_taken(request.user, parent, name):
            raise Conflict('A file or folder with that name already exists here.')
        try:
            with transaction.atomic():
                folder = Folder.objects.create(owner=request.user, parent=parent, name=name)
        except IntegrityError:
            raise Conflict('A file or folder with that name already exists here.')
        return Response(FolderSerializer(folder).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        folder = get_object_or_404(self.get_queryset(), pk=pk)
        if folder.is_root:
            raise Conflict('The root folder cannot be renamed or moved.')
        serializer = FolderWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get('name', folder.name)
        parent = folder.parent
        if 'parent' in serializer.validated_data:
            parent = _own_folder(request.user, serializer.validated_data['parent'])
            if services.would_create_cycle(folder, parent):
                raise Conflict('A folder cannot be moved into itself.')
        if services.name_taken(request.user, parent, name, exclude_folder=folder):
            raise Conflict('A file or folder with that name already exists here.')
        folder.name, folder.parent = name, parent
        try:
            with transaction.atomic():
                folder.save(update_fields=['name', 'parent'])
        except IntegrityError:
            raise Conflict('A file or folder with that name already exists here.')
        return Response(FolderSerializer(folder).data)

    def destroy(self, request, pk=None):
        folder = get_object_or_404(self.get_queryset(), pk=pk)
        services.delete_folder(folder)
        return Response(status=status.HTTP_204_NO_CONTENT)


class FileViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """Files are created through /api/uploads/. Here: list, retrieve,
    rename/move (PATCH), delete, download, stats, types."""
    serializer_class = FileSerializer
    filterset_class = FileFilter
    ordering_fields = ['uploaded_at', 'size', 'name']
    ordering = ['-uploaded_at']

    def get_queryset(self):
        return File.objects.filter(owner=self.request.user)

    def partial_update(self, request, pk=None):
        file = get_object_or_404(self.get_queryset(), pk=pk)
        serializer = FileUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        name = serializer.validated_data.get('name', file.name)
        folder = file.folder
        if 'folder' in serializer.validated_data:
            folder = _own_folder(request.user, serializer.validated_data['folder'])
        if services.name_taken(request.user, folder, name, exclude_file=file):
            raise Conflict('A file or folder with that name already exists here.')
        file.name, file.folder = name, folder
        try:
            with transaction.atomic():
                file.save(update_fields=['name', 'folder', 'updated_at'])
        except IntegrityError:
            raise Conflict('A file or folder with that name already exists here.')
        return Response(FileSerializer(file).data)

    def destroy(self, request, pk=None):
        file = get_object_or_404(self.get_queryset(), pk=pk)
        if not services.delete_file(file):
            raise NotFound()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        file = get_object_or_404(self.get_queryset(), pk=pk)
        return downloads.serve(request, file)

    @action(detail=False, methods=['get'])
    def stats(self, request):
        user = request.user
        user.refresh_from_db(fields=['used_bytes', 'quota_bytes'])
        files = File.objects.filter(owner=user)
        totals = files.aggregate(count=Count('id'), logical=Sum('size'), distinct=Count('content_hash', distinct=True))
        # Bytes this user's files actually occupy: each distinct chunk once.
        # Only the user's own files are counted, so nothing about other users leaks.
        own_chunks = Chunk.objects.filter(
            hash__in=FileChunk.objects.filter(file__owner=user).values('chunk_id')
        ).aggregate(count=Count('hash'), total=Sum('size'))
        logical = totals['logical'] or 0
        physical = own_chunks['total'] or 0
        saved = max(0, logical - physical)
        data = {
            'file_count': totals['count'],
            'folder_count': Folder.objects.filter(owner=user, parent__isnull=False).count(),
            'used_bytes': user.used_bytes,
            'quota_bytes': user.quota_bytes,
            'logical_bytes': logical,
            'physical_bytes': physical,
            'unique_chunks': own_chunks['count'],
            'saved_bytes': saved,
            'savings_percent': round(saved / logical * 100, 2) if logical else 0.0,
            'duplicate_files': totals['count'] - totals['distinct'],
        }
        if user.is_staff:
            data['global'] = cache.get_or_set('vault:global-stats', self._global_stats, 30)
        return Response(data)

    @staticmethod
    def _global_stats():
        from django.contrib.auth import get_user_model
        logical = get_user_model().objects.aggregate(total=Sum('used_bytes'))['total'] or 0
        physical = Chunk.objects.aggregate(count=Count('hash'), total=Sum('size'))
        stored = physical['total'] or 0
        return {
            'logical_bytes': logical,
            'unique_chunks': physical['count'],
            'physical_bytes': stored,
            'saved_bytes': max(0, logical - stored),
            'savings_percent': round((logical - stored) / logical * 100, 2) if logical else 0.0,
        }

    @action(detail=False, methods=['get'])
    def types(self, request):
        types = (self.get_queryset().order_by('file_type').values_list('file_type', flat=True).distinct())
        return Response(list(types))


class UploadViewSet(viewsets.GenericViewSet):
    serializer_class = UploadSessionSerializer
    pagination_class = None

    def get_throttles(self):
        if self.action == 'chunk':
            return [ChunkUploadThrottle()]
        return [UserDefaultThrottle()]

    def _payload(self, session, missing):
        data = UploadSessionSerializer(session).data
        data['missing'] = missing
        return data

    def list(self, request):
        """Open uploads, so the client can offer to resume them."""
        sessions = UploadSession.objects.filter(owner=request.user, status=UploadSession.OPEN).order_by('-created_at')
        return Response([self._payload(s, uploads.missing_indexes(s)) for s in sessions[:50]])

    def create(self, request):
        serializer = UploadCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        folder = _own_folder(request.user, data.get('folder'))
        session = uploads.create_session(
            request.user, folder, data['name'], data['size'],
            detect_file_type(data['name'], data.get('file_type') or None), data['chunk_hashes'],
        )
        return Response(self._payload(session, uploads.missing_indexes(session)), status=status.HTTP_201_CREATED)

    def retrieve(self, request, pk=None):
        session = UploadSession.objects.filter(pk=pk, owner=request.user).first()
        if session is None:
            raise NotFound()
        missing = uploads.missing_indexes(session) if session.status == UploadSession.OPEN else []
        data = self._payload(session, missing)
        if session.file_id:
            data['file'] = str(session.file_id)
        return Response(data)

    def destroy(self, request, pk=None):
        if not uploads.abort_session(request.user, pk):
            raise NotFound()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['put'], url_path=r'chunks/(?P<index>\d+)')
    def chunk(self, request, pk=None, index=None):
        session = uploads.get_open_session(request.user, pk)
        if session is None:
            raise NotFound()
        index = int(index)
        if index >= session.chunk_count:
            raise ValidationError({'index': [f'Chunk index must be below {session.chunk_count}.']})
        expected = session.chunk_length(index)
        try:
            length = int(request.META.get('CONTENT_LENGTH') or -1)
        except ValueError:
            length = -1
        if length != expected:
            status_code = (status.HTTP_413_REQUEST_ENTITY_TOO_LARGE if length > expected
                           else status.HTTP_400_BAD_REQUEST)
            return Response({'detail': f'Chunk {index} must be exactly {expected} bytes.',
                             'code': 'bad_chunk_length'}, status=status_code)
        try:
            missing = uploads.receive_chunk(session, index, request._request)
        except store.ChunkHashMismatch:
            return Response({'detail': 'Chunk content does not match its hash.', 'code': 'hash_mismatch'},
                            status=status.HTTP_422_UNPROCESSABLE_ENTITY)
        except store.ChunkTruncated:
            return Response({'detail': 'Chunk body ended early.', 'code': 'truncated'},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response({'index': index, 'missing': missing})

    @action(detail=True, methods=['post'])
    def complete(self, request, pk=None):
        file, missing = uploads.complete_session(request.user, pk)
        if file is None and missing is None:
            raise NotFound()
        if missing:
            return Response({'detail': 'Some chunks have not been uploaded yet.', 'code': 'incomplete',
                             'missing': missing}, status=status.HTTP_409_CONFLICT)
        return Response(FileSerializer(file).data, status=status.HTTP_201_CREATED)


class HealthView(APIView):
    """200 when Postgres, Redis and the data volume all work; 503 otherwise."""
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def get(self, request):
        checks = {'database': 'ok', 'redis': 'ok', 'storage': 'ok'}
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
        except DatabaseError:
            logger.exception('Health check: database unavailable')
            checks['database'] = 'error'
        try:
            from . import dlcache
            dlcache.client().ping()
        except Exception:
            logger.exception('Health check: redis unavailable')
            checks['redis'] = 'error'
        try:
            store.ensure_dirs()
            for path in (settings.CHUNK_ROOT, settings.DLCACHE_ROOT, settings.UPLOAD_TMP):
                if not os.access(path, os.W_OK):
                    raise OSError(path)
        except OSError:
            logger.exception('Health check: storage not writable')
            checks['storage'] = 'error'
        healthy = all(v == 'ok' for v in checks.values())
        response = Response({'status': 'ok' if healthy else 'error', 'checks': checks},
                            status=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE)
        response['Cache-Control'] = 'no-store'
        return response
