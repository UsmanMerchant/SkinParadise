"""Turn phone photos into small WebP files."""
import secrets
import threading

from flask import current_app
from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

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


LOGO_BOX = (1600, 600)   # big enough to stay sharp on 3x phone screens
LOGO_MIN_HEIGHT = 300
ICON_SIZE = 192


def _content_box(img):
    """Box around the visible logo, ignoring transparent or near-white margins."""
    alpha = img.getchannel("A").point(lambda a: 255 if a > 8 else 0)
    on_white = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img).convert("L")
    not_white = on_white.point(lambda v: 255 if v < 245 else 0)
    return ImageChops.multiply(alpha, not_white).getbbox() or alpha.getbbox()


def save_logo(upload):
    """Save a logo as a sharp lossless WebP plus a square PNG icon.

    Returns (name, warning). The icon is saved as <name without .webp>-icon.png.
    """
    with _one_at_a_time:
        try:
            img = Image.open(upload.stream, formats=("JPEG", "PNG", "WEBP"))
            if img.width * img.height > 16_000_000:
                raise BadImage("The logo is too large. Use an image under 4000 x 4000 pixels.")
            img = ImageOps.exif_transpose(img).convert("RGBA")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise BadImage("The logo could not be read. Upload a PNG, JPG or WebP file.") from exc
        box = _content_box(img)
        if box is None:
            raise BadImage("The logo is completely transparent.")
        img = img.crop(box)
        warning = ""
        if img.height < LOGO_MIN_HEIGHT:
            warning = (f"Your logo is only {img.height} px high after trimming, so it may look "
                       f"soft on phones. Upload one at least {LOGO_MIN_HEIGHT} px high.")
        img.thumbnail(LOGO_BOX, Image.LANCZOS)

        icon = img.copy()
        icon.thumbnail((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
        square = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
        square.paste(icon, ((ICON_SIZE - icon.width) // 2, (ICON_SIZE - icon.height) // 2))

        stem = f"logo-{secrets.token_hex(10)}"
        folder = current_app.config["DATA_DIR"] / "uploads"
        img.save(folder / f"{stem}.webp", "WEBP", lossless=True, method=4)
        square.save(folder / f"{stem}-icon.png", "PNG")
    return f"{stem}.webp", warning


def delete_logo(name):
    if not name:
        return
    folder = current_app.config["DATA_DIR"] / "uploads"
    (folder / name).unlink(missing_ok=True)
    (folder / name.replace(".webp", "-icon.png")).unlink(missing_ok=True)


def delete(name):
    for path in paths(name).values():
        path.unlink(missing_ok=True)
