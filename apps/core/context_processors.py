from django.conf import settings


def globals(request):
    """Provide global template variables for Dripay layouts and navigation."""
    user = getattr(request, "user", None)
    unread_count = 0
    if user is not None and user.is_authenticated:
        unread_count = 0

    return {
        "demo_mode": getattr(settings, "DEMO_MODE", False),
        "unread_count": unread_count,
    }
