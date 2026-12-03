from django.core.management.base import BaseCommand

from archive.photos import pending_photos, upload_photo


class Command(BaseCommand):
    help = (
        "Upload every pending, failed, and stale uploading photo to Google Drive. "
        "Use after an outage or crash."
    )

    def handle(self, *args, **options):
        photos = list(pending_photos().select_related("item"))
        uploaded = failed = skipped = 0
        for photo in photos:
            result = upload_photo(photo)
            if result.status == photo.Status.UPLOADED:
                uploaded += 1
            elif result.status == photo.Status.FAILED:
                failed += 1
                self.stderr.write(
                    f"Photo {photo.pk} (item {photo.item_id}): {result.upload_error}"
                )
            else:
                skipped += 1
        summary = f"{uploaded} uploaded, {failed} failed, {skipped} skipped."
        self.stdout.write(self.style.ERROR(summary) if failed else summary)
