from .models import Capture
from .photos import pending_photos


def attention(request):
    """Number of problems shown in the navbar: two cheap count queries."""
    return {
        "attention_count": pending_photos().count()
        + Capture.objects.filter(status=Capture.Status.RECEIVED).count()
    }
