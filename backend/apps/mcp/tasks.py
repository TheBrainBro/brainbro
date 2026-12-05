from celery import shared_task

from .models import CaptureKey, capture_keys_since


@shared_task
def delete_old_capture_keys():
    """Capture keys past their 24 hours: no retry comes that late."""
    CaptureKey.objects.filter(created_at__lt=capture_keys_since()).delete()
