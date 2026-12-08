from django.contrib import admin

from apps.schedule.models.show import Show
from apps.schedule.models.show_admin import ShowAdmin

admin.site.register(Show, ShowAdmin)
