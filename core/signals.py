"""Security audit signal handlers for intrusion visibility.

Logs failed login attempts and brute-force lockouts (django-axes) to the
``mera_hisaab.security`` logger with client IP and attempted email — never
logging passwords or secrets.
"""
import logging

from django.contrib.auth.signals import user_login_failed
from django.dispatch import receiver

security_logger = logging.getLogger("mera_hisaab.security")


def _client_ip(request):
    if request is None:
        return "unknown"
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


@receiver(user_login_failed)
def log_failed_login(sender, credentials, request=None, **kwargs):
    identifier = (credentials or {}).get("username") or (credentials or {}).get("email") or "<unknown>"
    path = getattr(request, "path", "<unknown>")
    security_logger.warning(
        "Failed login attempt for '%s' from IP %s on %s",
        identifier,
        _client_ip(request),
        path,
    )


try:
    from axes.signals import user_locked_out

    @receiver(user_locked_out)
    def log_axes_lockout(sender, request=None, username=None, ip_address=None, **kwargs):
        security_logger.error(
            "Brute-force lockout triggered for '%s' from IP %s",
            username or "<unknown>",
            ip_address or _client_ip(request),
        )
except ImportError:  # pragma: no cover
    pass
