from django.contrib import admin

from .models import Stock


@admin.register(Stock)
class StockAdmin(admin.ModelAdmin):
    list_display = ("symbol", "company_name", "sector", "is_active", "updated_at")
    list_filter = ("is_active", "sector")
    search_fields = ("symbol", "company_name")
    ordering = ("symbol",)
    list_per_page = 50
    readonly_fields = ("created_at", "updated_at")
    actions = ("activate", "deactivate")

    @admin.action(description="Mark selected stocks active")
    def activate(self, request, queryset):
        queryset.update(is_active=True)

    @admin.action(description="Mark selected stocks inactive")
    def deactivate(self, request, queryset):
        queryset.update(is_active=False)
