"""Port of see_flt lib/data/vision/image_prep.dart: apply orientation, long edge
1280 px, JPEG quality 85, and no EXIF, GPS or ICC data."""

import io

from PIL import Image, ImageOps

MODEL_LONG_EDGE = 1280
MODEL_QUALITY = 85


def prepare_for_model(data: bytes) -> bytes:
    with Image.open(io.BytesIO(data)) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((MODEL_LONG_EDGE, MODEL_LONG_EDGE), Image.LANCZOS)
    image.info.clear()  # Pillow would otherwise copy metadata into the JPEG
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=MODEL_QUALITY)
    return out.getvalue()
