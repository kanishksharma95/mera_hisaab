"""Template context processors: branding + current tenant."""
from django.conf import settings


def branding(request):
    """Expose Mera Hisaab branding to every template."""
    return {
        "APP_NAME": getattr(settings, "APP_NAME", "Mera Hisaab"),
        "APP_TAGLINE": getattr(settings, "APP_TAGLINE", ""),
    }


def current_business(request):
    """Expose the active business and the user's memberships.

    Memberships power the business switcher in the navbar.
    """
    from core.assistant_images import max_upload_bytes, photos_enabled
    from core.assistant_labels import action_labels, field_labels

    business = getattr(request, "business", None)
    memberships = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from businesses.models import BusinessMembership

        memberships = list(
            BusinessMembership.objects.select_related("business").filter(
                user=user, is_active=True, business__is_active=True
            )
        )
    return {
        "current_business": business,
        "current_membership": getattr(request, "membership", None),
        "user_memberships": memberships,
        # Needed by the floating AI Sahayak widget, which renders on every
        # in-app page rather than from one view.
        "assistant_speech_langs": getattr(settings, "ASSISTANT_SPEECH_LANGS", []),
        "assistant_photos_enabled": photos_enabled(),
        "assistant_max_image_bytes": max_upload_bytes(),
        # Plain-language names for the write-confirmation card, shared by the
        # widget and the full chat page.
        "assistant_action_labels": action_labels(),
        "assistant_field_labels": field_labels(),
    }
