"""Serving the React build. WhiteNoise serves every real file in it; this
view answers client-side routes (/login, /f/<id>, ...) with index.html."""
import os

from django.conf import settings
from django.http import FileResponse, HttpResponseNotFound


def spa_index(request):
    index = os.path.join(settings.FRONTEND_BUILD_DIR, 'index.html')
    if request.method not in ('GET', 'HEAD') or not os.path.exists(index):
        return HttpResponseNotFound('Not found')
    response = FileResponse(open(index, 'rb'), content_type='text/html; charset=utf-8')
    response['Cache-Control'] = 'no-cache'
    return response

