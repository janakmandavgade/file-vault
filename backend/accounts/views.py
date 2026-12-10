from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.db import IntegrityError, transaction
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from vault.middleware import set_rls_user

from .serializers import LoginSerializer, PasswordChangeSerializer, SignupSerializer, me_payload
from .sessions import claim_session, release_session
from .throttles import LoginIPThrottle, LoginUsernameThrottle, SignupIPThrottle


def _start_session(request, user):
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    claim_session(request, user)
    # The RLS middleware ran while the request was still anonymous.
    set_rls_user(user.pk)


@method_decorator(ensure_csrf_cookie, name='dispatch')
class MeView(APIView):
    """GET: the signed-in user, or 401. Always sets the csrftoken cookie."""
    permission_classes = [AllowAny]

    def get(self, request):
        if not request.user.is_authenticated:
            return Response({'detail': 'Not signed in.', 'signup_enabled': settings.SIGNUP_ENABLED},
                            status=status.HTTP_401_UNAUTHORIZED)
        request.user.refresh_from_db(fields=['used_bytes', 'quota_bytes'])
        return Response(me_payload(request.user))


@method_decorator(csrf_protect, name='dispatch')
class SignupView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [SignupIPThrottle]

    def post(self, request):
        if not settings.SIGNUP_ENABLED:
            return Response({'detail': 'Sign-ups are closed.'}, status=status.HTTP_403_FORBIDDEN)
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                user = get_user_model().objects.create_user(
                    username=serializer.validated_data['username'],
                    password=serializer.validated_data['password'],
                )
        except IntegrityError:
            return Response({'username': ['That username is taken.']}, status=status.HTTP_400_BAD_REQUEST)
        _start_session(request, user)
        return Response(me_payload(user), status=status.HTTP_201_CREATED)


@method_decorator(csrf_protect, name='dispatch')
class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [LoginIPThrottle, LoginUsernameThrottle]

    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = serializer.validated_data['username']
        match = get_user_model().objects.filter(username__iexact=username).values_list('username', flat=True).first()
        user = authenticate(request, username=match or username, password=serializer.validated_data['password'])
        if user is None or not user.is_active:
            return Response({'detail': 'Wrong username or password.'}, status=status.HTTP_400_BAD_REQUEST)
        _start_session(request, user)
        return Response(me_payload(user))


class LogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if request.user.is_authenticated:
            release_session(request.user, request.session.session_key)
        logout(request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordChangeView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [LoginIPThrottle]

    def post(self, request):
        serializer = PasswordChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        if not user.check_password(serializer.validated_data['current_password']):
            return Response({'current_password': ['Wrong password.']}, status=status.HTTP_400_BAD_REQUEST)
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError
        try:
            validate_password(serializer.validated_data['new_password'], user=user)
        except ValidationError as exc:
            return Response({'new_password': exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        user.set_password(serializer.validated_data['new_password'])
        user.save(update_fields=['password'])
        update_session_auth_hash(request, user)
        claim_session(request, user)
        return Response(status=status.HTTP_204_NO_CONTENT)
