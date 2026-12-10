"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import include, path

from accounts import views as account_views
from accounts.forms import ThrottledAuthenticationForm
from accounts.middleware import MANIFEST_PATH, USAGE_BEACON_PATH
from core import pwa_views, usage_views
from core import views as core_views

urlpatterns = [
    path("", core_views.home, name="home"),
    path(MANIFEST_PATH.lstrip("/"), pwa_views.manifest, name="pwa-manifest"),
    path("install/", pwa_views.install_help, name="pwa-install"),
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        # Signed-in logins are sent home (or to a safe ?next=) instead of seeing the form inside
        # the app shell with the sidebar around it; see accounts.views.LoginView.
        account_views.LoginView.as_view(
            template_name="registration/login.html",
            authentication_form=ThrottledAuthenticationForm,
        ),
        name="login",
    ),
    path("accounts/logout/", account_views.logout, name="logout"),
    path("accounts/session/", account_views.session_status, name="session-status"),
    path("accounts/password/change/", account_views.password_change, name="password_change"),
    path("choose-area/", core_views.choose_area, name="choose-area"),
    # Usage beacon (ADR 0027): signed-in only, checked inside the view (401, never a redirect).
    path(USAGE_BEACON_PATH.lstrip("/"), usage_views.beacon, name="usage-beacon"),
    path("guardian/", include("core.portal_urls")),
    path("fees/", include("fees.urls")),
    path("", include("core.urls")),
]
