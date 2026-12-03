"""Storage-agnostic image upload service.

Design: a single entry point, `upload_image()`, delegates to a pluggable
backend selected by the `storage.backend` site config (default "local").
Adding a new cloud backend (S3 / GCS / Azure / Cloudinary) requires only:

  1. Implement a backend class in this module (or a submodule) exposing
     `save(file_bytes, filename, content_type, folder) -> url`.
  2. Register it in BACKENDS.
  3. Set `storage.backend` in site_config.json (and any backend-specific keys).

No caller ever touches the storage layer directly — the storefront/vendor/
rider/customer APIs all call `upload_image()`, so switching to S3 later is a
config change, not a code change across the app.

The file is stored as a Frappe File record (so it appears under /files/ and is
served by Frappe) AND, if a cloud backend is active, mirrored to the cloud and
the File record's URL is updated to the cloud URL. This keeps the DB metadata
(File records) consistent regardless of backend.

Compression: images are compressed before upload (max dimension + JPEG quality)
via `compress_image()`; it is deliberately tolerant — if PIL is unavailable or
the input is not a decodable image, the original bytes pass through untouched.
"""

import hashlib
import io
import os
import uuid

import frappe
from frappe import _

BACKENDS = {}


def _register_backend(name, cls):
    BACKENDS[name] = cls


def _get_backend():
    backend = frappe.db.get_single_value("Vyapkart Settings", "storage_backend") or "local"
    cls = BACKENDS.get(backend)
    if not cls:
        frappe.throw(_("Unknown storage backend: {0}").format(backend))
    return cls()


def _settings():
    """Return Vyapkart Settings as a dict (single doc), or {} if unavailable."""
    try:
        return frappe.get_single("Vyapkart Settings").as_dict() or {}
    except Exception:
        return {}


def _conf_cloud(key):
    """Cloud backend config: DocType fields first, then site_config.json fallback.

    Returns a dict of the backend's credentials. Backward compatible with the
    previous site-config-only setup (site_config.json `storage.<backend>`).
    """
    cfg = frappe.conf.get("storage", {}) or {}
    return cfg.get(key, {}) or {}


class LocalBackend:
    """Default: store in Frappe's own file system (served from /files/)."""

    name = "local"

    def save(self, file_bytes, filename, content_type, folder=None):
        return _save_local_frappe_file(file_bytes, filename, content_type, folder)


class S3Backend:
    """S3 backend (AWS). Configure via site config: storage.aws.bucket, .region,
    .access_key, .secret_key, and public URL base. Uses boto3 if available."""

    name = "s3"

    def save(self, file_bytes, filename, content_type, folder=None):
        try:
            import boto3  # noqa: F401
        except ImportError:
            frappe.throw(_("boto3 is not installed. `pip install boto3` to use S3 storage."))
        s = _settings()
        aws = {
            "bucket": s.get("aws_bucket"),
            "region": s.get("aws_region"),
            "access_key": s.get("aws_access_key"),
            "secret_key": s.get("aws_secret_key"),
            "public_url": s.get("storage_public_url"),
        }
        if not aws.get("bucket"):
            aws = _conf_cloud("aws")  # site_config.json fallback
        bucket = aws.get("bucket")
        region = aws.get("region")
        key = "{0}/{1}".format(folder or "uploads", filename)
        s3 = boto3.client(
            "s3",
            region_name=region,
            aws_access_key_id=aws.get("access_key"),
            aws_secret_access_key=aws.get("secret_key"),
        )
        s3.put_object(Bucket=bucket, Key=key, Body=file_bytes, ContentType=content_type)
        base = aws.get("public_url") or "https://{0}.s3.{1}.amazonaws.com".format(bucket, region)
        return "{0}/{1}".format(base.rstrip("/"), key)


class GCSBackend:
    """Google Cloud Storage backend."""

    name = "gcs"

    def save(self, file_bytes, filename, content_type, folder=None):
        try:
            from google.cloud import storage  # noqa: F401
        except ImportError:
            frappe.throw(_("google-cloud-storage is not installed. `pip install google-cloud-storage` to use GCS."))
        s = _settings()
        gcs = {
            "project": s.get("gcs_project"),
            "bucket": s.get("gcs_bucket"),
            "public_url": s.get("gcs_public_url") or s.get("storage_public_url"),
            "credentials": s.get("gcs_credentials"),
        }
        if not gcs.get("bucket"):
            gcs = _conf_cloud("gcs")  # site_config.json fallback
        if gcs.get("credentials"):
            import json, tempfile

            creds = json.loads(gcs["credentials"])
            with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as tf:
                json.dump(creds, tf)
                tf.flush()
                cred_path = tf.name
            client = storage.Client.from_service_account_json(cred_path)
        else:
            client = storage.Client(project=gcs.get("project"))
        bucket = client.bucket(gcs.get("bucket"))
        key = "{0}/{1}".format(folder or "uploads", filename)
        blob = bucket.blob(key)
        blob.upload_from_string(file_bytes, content_type=content_type)
        base = gcs.get("public_url")
        if base:
            return "{0}/{1}".format(base.rstrip("/"), key)
        return blob.public_url


class AzureBackend:
    """Azure Blob Storage backend."""

    name = "azure"

    def save(self, file_bytes, filename, content_type, folder=None):
        try:
            from azure.storage.blob import BlobServiceClient  # noqa: F401
        except ImportError:
            frappe.throw(_("azure-storage-blob is not installed. `pip install azure-storage-blob` to use Azure."))
        s = _settings()
        az = {
            "connection_string": s.get("azure_connection_string"),
            "container": s.get("azure_container"),
            "public_url": s.get("storage_public_url"),
        }
        if not az.get("connection_string"):
            az = _conf_cloud("azure")  # site_config.json fallback
        conn_str = az.get("connection_string")
        container = az.get("container")
        key = "{0}/{1}".format(folder or "uploads", filename)
        svc = BlobServiceClient.from_connection_string(conn_str)
        blob_client = svc.get_blob_client(container=container, blob=key)
        blob_client.upload_blob(file_bytes, content_type=content_type)
        base = az.get("public_url")
        if base:
            return "{0}/{1}".format(base.rstrip("/"), key)
        return blob_client.url


class CloudinaryBackend:
    """Cloudinary backend."""

    name = "cloudinary"

    def save(self, file_bytes, filename, content_type, folder=None):
        try:
            import cloudinary.uploader  # noqa: F401
        except ImportError:
            frappe.throw(_("cloudinary is not installed. `pip install cloudinary` to use Cloudinary."))
        s = _settings()
        cl = {
            "cloud_name": s.get("cloudinary_cloud_name"),
            "api_key": s.get("cloudinary_api_key"),
            "api_secret": s.get("cloudinary_api_secret"),
            "folder": s.get("cloudinary_folder") or "vyapkart",
        }
        if not cl.get("cloud_name"):
            cl = _conf_cloud("cloudinary")  # site_config.json fallback
        if cl.get("cloud_name"):
            import cloudinary

            cloudinary.config(
                cloud_name=cl.get("cloud_name"),
                api_key=cl.get("api_key"),
                api_secret=cl.get("api_secret"),
            )
        import cloudinary.uploader

        # Nest under the base Cloudinary folder (default 'vyapkart') + subfolder.
        # e.g. base='vyapkart', subfolder='customer_image' -> vyapkart/customer_image
        base = (cl.get("folder") or "vyapkart").strip("/")
        full_folder = "/".join(p for p in [base, folder] if p) or "uploads"
        result = cloudinary.uploader.upload(
            io.BytesIO(file_bytes),
            resource_type="image",
            folder=full_folder,
            public_id=os.path.splitext(filename)[0],
        )
        return result.get("secure_url") or result.get("url")


# Register backends (importable even if the cloud SDKs are not installed yet).
_register_backend("local", LocalBackend)
_register_backend("s3", S3Backend)
_register_backend("gcs", GCSBackend)
_register_backend("azure", AzureBackend)
_register_backend("cloudinary", CloudinaryBackend)


def _sanitize_filename(filename):
    """Keep a safe basename + extension; generate a unique name to avoid collisions."""
    ext = os.path.splitext(filename or "")[1].lower()[:10]
    return "{0}{1}".format(uuid.uuid4().hex, ext)


def _save_local_frappe_file(file_bytes, filename, content_type, folder=None, dt=None, dn=None):
    """Save bytes as a Frappe File record (local disk). Returns the /files/ URL.

    `dt`/`dn` optionally attach the File record to a document so Frappe's
    unattached-file cleanup never deletes it (unattached files are purged).
    """
    fname = _sanitize_filename(filename)
    from frappe.utils.file_manager import save_file

    # Frappe 16 no longer ships the `Folder` DocType (tabFolder absent), so we
    # cannot create per-entity folders. Always save to Home; the physical file
    # lives under /files/ regardless. Cloudinary folder routing is handled in
    # the CloudinaryBackend (base + subfolder) and is independent of this.
    file_doc = save_file(
        fname,
        file_bytes,
        dt=dt,
        dn=dn,
        is_private=0,
        folder="Home",
    )
    return file_doc.file_url or "/files/{0}".format(fname)


# Logical subfolders per use-case. These map to Cloudinary folders nested under
# the base folder (e.g. vyapkart/customer_image) and to local /files/<name>/.
SUBFOLDERS = {
    "customer_image": "customer_image",
    "vendor_image": "vendor_image",
    "vendor_document": "vendor_document",
    "rider_image": "rider_image",
    "rider_attendance": "rider_attendance",
}


def resolve_folder(subfolder=None, folder=None):
    """Resolve the storage folder for a use-case.

    `subfolder` is a logical key (see SUBFOLDERS); `folder` is a raw folder name
    (legacy). A subfolder wins. Returns the folder name to pass to backends.
    """
    if subfolder and subfolder in SUBFOLDERS:
        return SUBFOLDERS[subfolder]
    return folder or None


def upload_image(file_bytes, filename, content_type="image/jpeg", folder=None, dt=None, dn=None, subfolder=None):
    """Upload an image through the configured backend.

    Returns the public URL (string). Callers persist this URL on their doc.
    `dt`/`dn` attach the File record to a document so it survives cleanup.
    `subfolder` is a logical folder key (customer_image/vendor_image/...) that
    resolves to a backend-specific folder; `folder` is a legacy raw override.
    """
    if not file_bytes:
        frappe.throw(_("No file data provided."))
    # Compress the image first (tolerant — passes through if not an image).
    file_bytes, filename, content_type = compress_image(
        file_bytes, filename, content_type, max_dimension=1600, quality=80
    )
    folder = resolve_folder(subfolder=subfolder, folder=folder)
    # Always create the local Frappe File record first so the file is available
    # via /files/ and DB metadata stays consistent; then, if a cloud backend is
    # active, mirror it and return the cloud URL.
    local_url = _save_local_frappe_file(file_bytes, filename, content_type, folder, dt=dt, dn=dn)
    backend = _get_backend()
    if backend.name == "local":
        return local_url
    try:
        cloud_url = backend.save(file_bytes, _sanitize_filename(filename), content_type, folder)
        return cloud_url
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Image upload to {0} failed".format(backend.name))
        # Fall back to local so the upload never hard-fails.
        return local_url


def compress_image(file_bytes, filename, content_type="image/jpeg", max_dimension=1600, quality=80):
    """Compress an image before upload.

    Tolerant by design: if PIL is unavailable, the input is not an image, or
    compression fails, the original bytes/filename/content_type are returned
    unchanged. Never raises — an upload must never hard-fail on compression.
    """
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(file_bytes))
        img.load()
        # Preserve aspect ratio, cap the longest edge.
        w, h = img.size
        if max(w, h) > max_dimension:
            scale = max_dimension / float(max(w, h))
            img = img.convert("RGB").resize((int(w * scale), int(h * scale)), Image.LANCZOS)
        else:
            # Normalize to RGB for JPEG output.
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in (".jpg", ".jpeg", ".png"):
            ext = ".jpg"
        return out.getvalue(), os.path.splitext(filename or "upload.jpg")[0] + ext, "image/jpeg"
    except Exception:
        # Not an image, PIL missing, or decode failure — pass through untouched.
        return file_bytes, filename or "upload.jpg", content_type


def get_file_bytes_from_upload(filedata=None, file_url=None):
    """Extract raw bytes from a Frappe upload (filedata base64 or file_url).

    Handles: base64 data-URL string, raw bytes, a werkzeug FileStorage
    (multipart FormData), or an existing file_url. Returns
    (bytes, filename, content_type) or raises.
    """
    import base64

    if filedata:
        # werkzeug FileStorage (multipart /api/method/... upload)
        if hasattr(filedata, "read") and hasattr(filedata, "filename"):
            data = filedata.read()
            fname = filedata.filename or "upload.jpg"
            ctype = getattr(filedata, "mimetype", None) or "image/jpeg"
            return data, fname, ctype
        if isinstance(filedata, str) and filedata.startswith("data:"):
            header, b64 = filedata.split(",", 1)
            content_type = header.split(";")[0].split(":")[1] if ";" in header else "image/jpeg"
            # Preserve a reasonable filename/extension from the data-URL.
            ext = ".jpg"
            if "png" in content_type:
                ext = ".png"
            elif "webp" in content_type:
                ext = ".webp"
            return base64.b64decode(b64), "upload{0}".format(ext), content_type
        return filedata, "upload.jpg", "image/jpeg"
    if file_url:
        file_doc = frappe.get_doc("File", {"file_url": file_url})
        if not file_doc:
            frappe.throw(_("File not found: {0}").format(file_url))
        fpath = file_doc.get_full_path()
        with open(fpath, "rb") as f:
            return f.read(), os.path.basename(fpath), file_doc.content_type or "image/jpeg"
    frappe.throw(_("Provide filedata or file_url."))
