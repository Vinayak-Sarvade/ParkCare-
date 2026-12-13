"""Secure image upload validation and storage service."""

import os
import uuid

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename


ALLOWED_IMAGE_EXTENSIONS = {"jpg", "jpeg", "png", "webp"}
EXTENSION_TO_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB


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


def save_validated_image(image_bytes: bytes, extension: str, upload_folder: str) -> str:
    """Persist validated image bytes securely inside ``upload_folder`` and return the filename."""
    clean_ext = secure_filename(extension).lower()
    if clean_ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ImageValidationError("Invalid image extension.")

    os.makedirs(upload_folder, exist_ok=True)
    generated_name = f"complaint_{uuid.uuid4().hex}.{clean_ext}"

    real_folder = os.path.realpath(upload_folder)
    destination = os.path.realpath(os.path.join(real_folder, generated_name))
    if os.path.commonpath([real_folder, destination]) != real_folder:
        raise ImageValidationError("Unsafe upload path detected.")

    with open(destination, "wb") as handle:
        handle.write(image_bytes)

    return generated_name
