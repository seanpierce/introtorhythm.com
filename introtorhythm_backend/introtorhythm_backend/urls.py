from django.contrib import admin
from django.urls import path, include

from admin_monitoring.views import system_metrics

admin.site.index_template = "admin_monitoring/index.html"

urlpatterns = [
    path("admin/system-metrics/", system_metrics, name="system_metrics"),
    path('admin/', admin.site.urls),
    path('api/', include('api.urls')),
]