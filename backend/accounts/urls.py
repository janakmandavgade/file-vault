from django.urls import path

from . import views

urlpatterns = [
    path('me/', views.MeView.as_view(), name='auth-me'),
    path('signup/', views.SignupView.as_view(), name='auth-signup'),
    path('login/', views.LoginView.as_view(), name='auth-login'),
    path('logout/', views.LogoutView.as_view(), name='auth-logout'),
    path('password/', views.PasswordChangeView.as_view(), name='auth-password'),
]
