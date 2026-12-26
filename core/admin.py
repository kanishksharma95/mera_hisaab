from django.contrib import admin

from .models import AssistantAction


@admin.register(AssistantAction)
class AssistantActionAdmin(admin.ModelAdmin):
    """Read-only trail of writes the AI Sahayak performed for a shop.

    Nothing here is editable: an audit record that can be changed is not an
    audit record. Rows disappear only with the business or user they belong to.
    """

    list_display = ("created_at", "business", "user", "tool", "status")
    list_filter = ("status", "tool", "created_at")
    search_fields = ("tool", "prompt", "user__email", "business__name")
    date_hierarchy = "created_at"
    readonly_fields = (
        "business", "user", "tool", "status", "arguments", "result",
        "prompt", "created_at", "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
