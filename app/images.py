"""Turn phone photos into small WebP files."""
import secrets
import threading

from flask import current_app
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PIXELS = 50_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
SIZES = {"large": 1200, "small": 480}
_one_at_a_time = threading.Lock()  # protects the 1 GB server's memory


class BadImage(ValueError):
    pass


def paths(name):
    folder = current_app.config["DATA_DIR"] / "uploads"
    return {k: folder / f"{name}-{k}.webp" for k in SIZES}


def save(upload):
    """Save an uploaded photo and return its generated name."""
    label = upload.filename or "photo"
    with _one_at_a_time:
        try:
            img = Image.open(upload.stream, formats=("JPEG", "PNG", "WEBP"))
            if img.width * img.height > MAX_PIXELS:
                raise BadImage(f"{label} is too large. Use a photo under 50 megapixels.")
            img.draft("RGB", (SIZES["large"], SIZES["large"]))  # cheap JPEG downscale
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                white = Image.new("RGBA", img.size, "white")
                img = Image.alpha_composite(white, img)
            img = img.convert("RGB")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise BadImage(f"{label} could not be read. Upload a JPG, PNG or WebP photo.") from exc

        name = secrets.token_hex(10)
        for key, path in paths(name).items():  # largest first
            img.thumbnail((SIZES[key], SIZES[key]))
            img.save(path, "WEBP", quality=80, method=4)  # metadata is not copied
    return name


def save_logo(upload):
    """Save a logo as one small WebP file, keeping transparency."""
    with _one_at_a_time:
        try:
            img = Image.open(upload.stream, formats=("JPEG", "PNG", "WEBP"))
            if img.width * img.height > 16_000_000:
                raise BadImage("The logo is too large. Use an image under 4000 x 4000 pixels.")
            img = ImageOps.exif_transpose(img).convert("RGBA")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise BadImage("The logo could not be read. Upload a PNG, JPG or WebP file.") from exc
        box = img.getchannel("A").getbbox()  # trim empty transparent edges
        if box is None:
            raise BadImage("The logo is completely transparent.")
        img = img.crop(box)
        img.thumbnail((600, 160))
        name = f"logo-{secrets.token_hex(10)}.webp"
        img.save(current_app.config["DATA_DIR"] / "uploads" / name, "WEBP", lossless=True)
    return name


def delete(name):
    for path in paths(name).values():
        path.unlink(missing_ok=True)
