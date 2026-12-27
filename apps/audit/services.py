from .models import AccessLog


def log_access(request, patient, action: str, obj=None) -> AccessLog:
    """Record that request.user accessed a patient's data.

    `obj` is the specific thing touched (a note, a result). If omitted, the
    patient record itself is logged.
    """
    user = request.user if request.user.is_authenticated else None
    target = obj if obj is not None else patient
    return AccessLog.objects.create(
        user=user,
        patient=patient,
        action=action,
        object_type=type(target).__name__,
        object_id=str(target.pk),
        ip_address=request.META.get("REMOTE_ADDR"),
    )