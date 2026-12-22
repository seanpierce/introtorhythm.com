from django.contrib import admin
from django.urls import path, include

admin.site.index_template = "django_sysmon/index.html"

urlpatterns = [
    path("admin/sysmon/", include("django_sysmon.urls")),       
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
]