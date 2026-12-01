from django.core.exceptions import ValidationError
from pathlib import Path


MAX_IMAGE_SIZE = 5 * 1024 * 1024


def validate_image_size(image):
    if image.size > MAX_IMAGE_SIZE:
        raise ValidationError("Image size must not exceed 5 MB.")


def validate_product_video(video):
    if Path(video.name).suffix.lower() != ".mp4":
        raise ValidationError("ارفع فيديو بصيغة MP4.")
    if video.size > 50 * 1024 * 1024:
        raise ValidationError("حجم الفيديو يجب ألا يتجاوز 50 ميجابايت.")
    was_closed = video.closed
    position = video.tell()
    try:
        video.seek(0)
        header = video.read(12)
        if len(header) < 12 or header[4:8] != b"ftyp":
            raise ValidationError("الملف ليس فيديو MP4 صالحًا.")
    finally:
        if was_closed:
            video.close()
        else:
            video.seek(position)
