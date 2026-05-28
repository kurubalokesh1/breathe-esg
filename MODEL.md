from django.contrib import admin
from .models import Client, DataSource, RawRecord, NormalizedRecord, AuditLog

admin.site.register(Client)
admin.site.register(DataSource)
admin.site.register(RawRecord)
admin.site.register(NormalizedRecord)
admin.site.register(AuditLog)
