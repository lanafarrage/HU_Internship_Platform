from django.urls import path
from django.views.generic import RedirectView

from . import views

app_name = "accounts"

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="accounts:login"), name="index"),
    path("register/", views.register_choice_view, name="register"),
    path("register/student/", views.register_student_view, name="register_student"),
    path("register/company/", views.register_company_view, name="register_company"),
    path("login/", views.CustomLoginView.as_view(), name="login"),
    path("logout/", views.CustomLogoutView.as_view(), name="logout"),
    path("home/", views.home_view, name="home"),
    path("home-redirect/", views.site_home, name="site_home"),
]
