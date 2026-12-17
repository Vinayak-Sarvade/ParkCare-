"""Secure image validation, compression, database persistence (BYTEA/BLOB), and serving."""

import io
import os
import uuid

from flask import Response, has_app_context, make_response, send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename


ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
EXTENSION_TO_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB upload ceiling
MAX_IMAGE_DIMENSION = 1600  # Resize oversized smartphone photos cleanly
MIN_COMPRESS_THRESHOLD_BYTES = 64 * 1024  # Skip re-encoding already tiny images (< 64 KB)


class ImageValidationError(ValueError):
    """Raised when an uploaded image fails type, content, or size checks."""


def detect_image_format(data: bytes) -> str | None:
    """Inspect magic bytes to verify the file is genuinely JPEG, PNG, or WEBP."""
    if len(data) < 12:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def validate_uploaded_image(
    file_storage: FileStorage | None,
    max_bytes: int = MAX_IMAGE_SIZE_BYTES,
) -> tuple[bytes, str, str]:
    """Validate an uploaded image's filename, size, and binary header.

    Returns ``(image_bytes, normalized_extension, mime_type)``.
    """
    if file_storage is None or not file_storage.filename:
        raise ImageValidationError("No image file was provided.")

    safe_name = secure_filename(file_storage.filename)
    if "." not in safe_name:
        raise ImageValidationError("Uploaded image must include a valid file extension (.jpg, .jpeg, .png, .webp).")

    ext = safe_name.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ImageValidationError("Unsupported image format. Please upload a JPG, JPEG, PNG, or WEBP image.")

    stream = file_storage.stream
    stream.seek(0)
    image_bytes = stream.read(max_bytes + 1)
    stream.seek(0)

    if not image_bytes:
        raise ImageValidationError("Uploaded image file is empty.")

    if len(image_bytes) > max_bytes:
        max_mb = max_bytes / (1024 * 1024)
        raise ImageValidationError(f"Image exceeds the maximum allowed size of {max_mb:.0f} MB.")

    detected_format = detect_image_format(image_bytes)
    if detected_format is None:
        raise ImageValidationError("Uploaded file content is not a valid JPG, PNG, or WEBP image.")

    expected_format = "jpeg" if ext in ("jpg", "jpeg") else ext
    if detected_format != expected_format:
        raise ImageValidationError("Image file extension does not match its actual image content.")

    return image_bytes, ext, EXTENSION_TO_MIME[ext]


def compress_validated_image(image_bytes: bytes, extension: str) -> tuple[bytes, str, str]:
    """Resize oversized dimensions, strip EXIF metadata, and compress image to save DB storage."""
    clean_ext = secure_filename(extension).lower()
    if clean_ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ImageValidationError("Invalid image extension.")

    fallback_mime = EXTENSION_TO_MIME[clean_ext]
    if len(image_bytes) <= MIN_COMPRESS_THRESHOLD_BYTES:
        return image_bytes, clean_ext, fallback_mime

    try:
        with Image.open(io.BytesIO(image_bytes)) as opened:
            img = ImageOps.exif_transpose(opened)
            orig_w, orig_h = img.size
            resized = orig_w > MAX_IMAGE_DIMENSION or orig_h > MAX_IMAGE_DIMENSION
            if resized:
                img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION), Image.Resampling.LANCZOS)

            out = io.BytesIO()
            if clean_ext in ("jpg", "jpeg"):
                if img.mode not in ("RGB", "L"):
                    img = img.convert("RGB")
                img.save(out, format="JPEG", quality=82, optimize=True)
            elif clean_ext == "webp":
                img.save(out, format="WEBP", quality=82, method=6)
            else:
                img.save(out, format="PNG", optimize=True, compress_level=9)

            compressed = out.getvalue()
            if compressed and (resized or len(compressed) < len(image_bytes)):
                return compressed, clean_ext, fallback_mime
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise ImageValidationError("Uploaded image could not be decoded safely.")

    return image_bytes, clean_ext, fallback_mime


def save_validated_image(
    image_bytes: bytes,
    extension: str,
    upload_folder: str,
    persist_to_db: bool = True,
) -> str:
    """Compress and persist validated image bytes to database storage (and local folder if writable)."""
    compressed_bytes, clean_ext, mime_type = compress_validated_image(image_bytes, extension)
    if len(compressed_bytes) > MAX_IMAGE_SIZE_BYTES:
        raise ImageValidationError("Compressed image still exceeds maximum storage limit.")

    generated_name = f"complaint_{uuid.uuid4().hex}.{clean_ext}"

    if upload_folder:
        try:
            os.makedirs(upload_folder, exist_ok=True)
            real_folder = os.path.realpath(upload_folder)
            destination = os.path.realpath(os.path.join(real_folder, generated_name))
            if os.path.commonpath([real_folder, destination]) != real_folder:
                raise ImageValidationError("Unsafe upload path detected.")
            with open(destination, "wb") as handle:
                handle.write(compressed_bytes)
        except OSError:
            if not (persist_to_db and has_app_context()):
                raise

    if persist_to_db and has_app_context():
        from app.extensions import db
        from app.models.media import UploadedMedia

        media = UploadedMedia(
            filename=generated_name,
            mime_type=mime_type,
            byte_size=len(compressed_bytes),
            data=compressed_bytes,
        )
        db.session.add(media)
        db.session.commit()

    return generated_name


def serve_uploaded_image_response(safe_name: str, upload_folder: str) -> Response:
    """Serve an authorized image from PostgreSQL/SQLite media storage or local upload folder."""
    if has_app_context():
        from app.models.media import UploadedMedia

        media = UploadedMedia.query.filter_by(filename=safe_name).first()
        if media is not None:
            response = Response(media.data, mimetype=media.mime_type)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Cache-Control"] = "private, max-age=3600"
            return response

    response = make_response(
        send_from_directory(upload_folder, safe_name, as_attachment=False)
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
