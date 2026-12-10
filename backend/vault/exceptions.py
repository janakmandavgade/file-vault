from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler as drf_exception_handler


class InsufficientStorage(APIException):
    status_code = status.HTTP_507_INSUFFICIENT_STORAGE
    default_detail = 'Not enough storage space.'
    default_code = 'insufficient_storage'


class QuotaExceeded(APIException):
    status_code = status.HTTP_507_INSUFFICIENT_STORAGE
    default_detail = 'This would exceed your storage quota.'
    default_code = 'quota_exceeded'


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = 'Conflict.'
    default_code = 'conflict'


class Gone(APIException):
    status_code = status.HTTP_410_GONE
    default_detail = 'This upload has expired.'
    default_code = 'gone'


class ContentIntegrityError(APIException):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = 'File content failed an integrity check.'
    default_code = 'content_integrity'


def exception_handler(exc, context):
    response = drf_exception_handler(exc, context)
    if response is not None and isinstance(exc, APIException) and isinstance(response.data, dict):
        codes = exc.get_codes()
        if isinstance(codes, str):
            response.data.setdefault('code', codes)
    return response
