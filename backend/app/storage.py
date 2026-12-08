import os
from pathlib import Path

import boto3
from botocore.client import Config

from app.config import get_settings


def _s3_client(public: bool = False):
    s = get_settings()
    endpoint = (s.s3_public_endpoint if public else s.s3_endpoint_url) or None
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=s.s3_region,
        aws_access_key_id=s.s3_access_key,
        aws_secret_access_key=s.s3_secret_key,
        config=Config(signature_version="s3v4", s3={"addressing_style": s.s3_addressing_style}),
    )


def ensure_bucket() -> None:
    s = get_settings()
    if s.storage_backend != "s3":
        Path(s.storage_root).mkdir(parents=True, exist_ok=True)
        return
    client = _s3_client()
    client.head_bucket(Bucket=s.s3_bucket)
    client.put_bucket_cors(
        Bucket=s.s3_bucket,
        CORSConfiguration={
            "CORSRules": [
                {
                    "AllowedHeaders": ["*"],
                    "AllowedMethods": ["POST", "PUT", "GET", "HEAD"],
                    "AllowedOrigins": [s.frontend_origin],
                    "ExposeHeaders": ["ETag"],
                    "MaxAgeSeconds": 3000,
                }
            ]
        },
    )


def local_path(key: str) -> Path:
    root = Path(get_settings().storage_root).resolve()
    candidate = (root / key).resolve()
    if root not in candidate.parents:
        raise ValueError("Unsafe storage key.")
    candidate.parent.mkdir(parents=True, exist_ok=True)
    return candidate


def upload_instructions(key: str, content_type: str, max_bytes: int) -> tuple[str | None, str, dict[str, str], dict[str, str]]:
    s = get_settings()
    if s.storage_backend == "s3":
        post = _s3_client(public=True).generate_presigned_post(
            s.s3_bucket,
            key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=s.upload_url_ttl_seconds,
        )
        return post["url"], "POST", {}, post["fields"]
    return None, "PUT", {"Content-Type": content_type}, {}


def object_size(key: str) -> int:
    s = get_settings()
    if s.storage_backend == "s3":
        return int(_s3_client().head_object(Bucket=s.s3_bucket, Key=key)["ContentLength"])
    return local_path(key).stat().st_size


def download_object(key: str, destination: str | Path) -> None:
    s = get_settings()
    target = Path(destination)
    if s.storage_backend == "s3":
        _s3_client().download_file(s.s3_bucket, key, str(target))
    else:
        source = local_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())


def upload_object(source: str | Path, key: str, content_type: str = "video/mp4") -> None:
    s = get_settings()
    if s.storage_backend == "s3":
        _s3_client().upload_file(str(source), s.s3_bucket, key, ExtraArgs={"ContentType": content_type})
    else:
        destination = local_path(key)
        destination.write_bytes(Path(source).read_bytes())


def delete_object(key: str) -> None:
    s = get_settings()
    if s.storage_backend == "s3":
        _s3_client().delete_object(Bucket=s.s3_bucket, Key=key)
    else:
        try:
            local_path(key).unlink(missing_ok=True)
        except ValueError:
            pass


def download_url(key: str) -> str | None:
    s = get_settings()
    if s.storage_backend == "s3":
        return _s3_client(public=True).generate_presigned_url(
            "get_object", Params={"Bucket": s.s3_bucket, "Key": key}, ExpiresIn=600
        )
    return None


def preview_url(key: str) -> str | None:
    s = get_settings()
    if s.storage_backend == "s3":
        return _s3_client(public=True).generate_presigned_url(
            "get_object",
            Params={"Bucket": s.s3_bucket, "Key": key, "ResponseContentDisposition": "inline"},
            ExpiresIn=600,
        )
    return None
