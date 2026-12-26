"""
Shared model building blocks used across every Mera Hisaab app.

The central idea is tenant isolation: almost every business record must belong
to exactly one Business, and code should never be able to *accidentally* query
across tenants. ``TenantBaseModel`` + ``TenantManager`` make the correct thing
easy and the wrong thing explicit.
"""
from django.conf import settings
from django.db import models


class TimeStampedModel(models.Model):
    """Adds created/updated timestamps to any model."""

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class TenantQuerySet(models.QuerySet):
    """QuerySet with an explicit, readable tenant filter."""

    def for_business(self, business):
        """Return only rows belonging to ``business``.

        ``business`` may be a Business instance or its id.
        """
        return self.filter(business=business)


class TenantManager(models.Manager.from_queryset(TenantQuerySet)):
    """Default manager for tenant-scoped models.

    Deliberately does NOT auto-filter by tenant globally: that pattern hides
    the tenant boundary and is easy to bypass. Instead, callers must be
    explicit with ``Model.objects.for_business(request.business)`` — the
    boundary is visible in every query.
    """


class TenantBaseModel(TimeStampedModel):
    """Abstract base for every model owned by a single Business.

    Subclasses automatically get:
      * a non-null ``business`` foreign key,
      * created/updated timestamps,
      * a tenant-aware manager exposing ``.for_business(...)``.
    """

    business = models.ForeignKey(
        "businesses.Business",
        on_delete=models.CASCADE,
        related_name="%(class)ss",
        db_index=True,
    )

    objects = TenantManager()

    class Meta:
        abstract = True


class NumberSequence(models.Model):
    """Per-business, per-key, per-year monotonic counter for document numbers.

    Used to generate gap-safe, unique invoice/purchase numbers WITHOUT relying
    on ``count()`` (which is racy). The billing service locks the row with
    ``select_for_update`` before incrementing. See ``core.services.next_number``.
    """

    business = models.ForeignKey(
        "businesses.Business", on_delete=models.CASCADE, related_name="number_sequences"
    )
    key = models.CharField(max_length=20)  # e.g. "sale", "purchase"
    year = models.PositiveIntegerField()
    last_value = models.PositiveIntegerField(default=0)

    objects = TenantManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["business", "key", "year"], name="unique_sequence_per_scope"
            )
        ]

    def __str__(self):
        return f"{self.business_id}:{self.key}:{self.year}={self.last_value}"


class SoftDeleteModel(models.Model):
    """Catalog-style models use ``is_active`` instead of hard deletes."""

    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        abstract = True

    def deactivate(self, *, save=True):
        self.is_active = False
        if save:
            self.save(update_fields=["is_active", "updated_at"])


class AssistantMessage(TenantBaseModel):
    """One turn of an AI Sahayak conversation, stored per business + user.

    The ADK runner keeps its own short-lived in-memory session, which dies with
    the web worker. Persisting turns here means the shopkeeper's conversation
    survives restarts, redeploys and being served by a different worker — and
    can be rendered back into the page on load.
    """

    class Role(models.TextChoices):
        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="assistant_messages",
    )
    role = models.CharField(max_length=16, choices=Role.choices)
    text = models.TextField()

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(
                fields=["business", "user", "created_at"],
                name="assistant_msg_scope_idx",
            ),
        ]

    def __str__(self):
        return f"{self.role}@{self.business_id}/{self.user_id}: {self.text[:40]}"


class AssistantAction(TenantBaseModel):
    """Audit record of a write the AI Sahayak attempted on a shop's behalf.

    Sales, payments and voids made through the assistant are otherwise
    indistinguishable from ones a human typed in. This records who asked, which
    tool ran, with what arguments, and how it ended — so an unexpected change
    can always be traced back to the conversation that caused it.
    """

    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        ERROR = "error", "Error"
        FORBIDDEN = "forbidden", "Forbidden"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="assistant_actions",
    )
    tool = models.CharField(max_length=80, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, db_index=True)
    # Arguments the model proposed, and a trimmed view of what came back.
    arguments = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    # The shopkeeper's own words that led to this action.
    prompt = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(
                fields=["business", "-created_at"],
                name="assistant_action_scope_idx",
            ),
        ]

    def __str__(self):
        return f"{self.tool} ({self.status}) by user {self.user_id}"
