from django.contrib import admin
from .models import EmailOTP

@admin.register(EmailOTP)
class EmailOTPAdmin(admin.ModelAdmin):
    list_display = ('email', 'otp', 'verified', 'created_at', 'expires_at', 'is_expired')
    list_filter = ('verified', 'created_at')
    search_fields = ('email',)
    readonly_fields = ('created_at', 'expires_at')