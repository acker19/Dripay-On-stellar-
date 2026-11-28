from apps.audit.models import AuditLog


def write_audit(request, action, instance, *, before=None, after=None):
    user = request.user if request and request.user.is_authenticated else None
    address = request.META.get("REMOTE_ADDR") if request else None
    return AuditLog.objects.create(
        actor=user,
        actor_role=user.role if user else "",
        action=action,
        object_type=instance._meta.label,
        object_id=str(instance.pk),
        before=before or {},
        after=after or {},
        ip=address,
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:300] if request else "",
    )


def write_system_audit(action, instance, *, before=None, after=None):
    return AuditLog.objects.create(
        actor=None,
        actor_role="SYSTEM",
        action=action,
        object_type=instance._meta.label,
        object_id=str(instance.pk),
        before=before or {},
        after=after or {},
    )
