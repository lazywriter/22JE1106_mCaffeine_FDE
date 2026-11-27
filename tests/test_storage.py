"""Supabase Storage client: the request shape (headers, URLs) without calling the real service."""
import httpx
import pytest

from app.storage import StorageError, SupabaseStorage


class FakeHttp:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, **kw):
        self.calls.append((url, kw))
        return self.responses.pop(0)


def resp(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "https://x"))


@pytest.mark.parametrize("key", ["eyJhbGciOiJIUzI1NiJ9.legacy.service_role", "sb_secret_newstylekey"])
def test_both_key_types_send_apikey_and_authorization(monkeypatch, key):
    fake = FakeHttp([resp(200, {"Key": "po-pdfs/a.pdf"})])
    monkeypatch.setattr(httpx, "post", fake)
    SupabaseStorage("https://proj.supabase.co", key, "po-pdfs").put("2026/11/a.pdf", b"%PDF-1.4")
    url, kw = fake.calls[0]
    assert url == "https://proj.supabase.co/storage/v1/object/po-pdfs/2026/11/a.pdf"
    assert kw["headers"]["apikey"] == key and kw["headers"]["Authorization"] == f"Bearer {key}"


def test_missing_bucket_is_created_and_upload_retried(monkeypatch):
    fake = FakeHttp([
        resp(400, {"statusCode": "404", "error": "Bucket not found", "message": "Bucket not found"}),
        resp(200, {"name": "po-pdfs"}),  # POST /bucket (create)
        resp(200, {"Key": "po-pdfs/a.pdf"}),  # retried upload
    ])
    monkeypatch.setattr(httpx, "post", fake)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: resp(404, {"message": "Bucket not found"}))
    SupabaseStorage("https://proj.supabase.co", "sb_secret_x", "po-pdfs").put("a.pdf", b"%PDF")
    assert [c[0].rsplit("/storage/v1", 1)[1] for c in fake.calls] == [
        "/object/po-pdfs/a.pdf", "/bucket", "/object/po-pdfs/a.pdf"]
    assert fake.calls[1][1]["json"]["public"] is False  # the bucket is private


def test_other_errors_raise_storage_error(monkeypatch):
    monkeypatch.setattr(httpx, "post", FakeHttp([resp(403, {"message": "Invalid Compact JWS"})]))
    with pytest.raises(StorageError, match="403"):
        SupabaseStorage("https://proj.supabase.co", "bad", "po-pdfs").put("a.pdf", b"%PDF")


@pytest.mark.parametrize("raw", [
    "https://proj.supabase.co", "https://proj.supabase.co/", "https://proj.supabase.co/rest/v1/",
    "https://proj.supabase.co/storage/v1", "proj.supabase.co",
])
def test_supabase_url_is_reduced_to_scheme_and_host(raw):
    from app.config import normalize_supabase_url
    assert normalize_supabase_url(raw) == "https://proj.supabase.co"


def test_signed_url_is_absolute(monkeypatch):
    fake = FakeHttp([resp(200, {"signedURL": "/object/sign/po-pdfs/a.pdf?token=abc"})])
    monkeypatch.setattr(httpx, "post", fake)
    url = SupabaseStorage("https://proj.supabase.co", "sb_secret_x", "po-pdfs").signed_url("a.pdf")
    assert url == "https://proj.supabase.co/storage/v1/object/sign/po-pdfs/a.pdf?token=abc"
    assert fake.calls[0][1]["json"] == {"expiresIn": 300}
