import pytest

from app.config import Settings


@pytest.mark.parametrize("token", ["dev-token", "replace-before-deploying"])
def test_production_rejects_published_tokens(monkeypatch, token):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("API_BEARER_TOKEN", token)
    with pytest.raises(RuntimeError, match="development default"):
        Settings().validate()


def test_unknown_embedding_backend_rejected(monkeypatch):
    monkeypatch.setenv("EMBEDDING_BACKEND", "openai")
    with pytest.raises(RuntimeError):
        Settings().validate()


def test_zero_limits_rejected(monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "0")
    with pytest.raises(RuntimeError, match="MAX_CONCURRENT_REQUESTS"):
        Settings().validate()


def test_namespace_list_parsing(monkeypatch):
    monkeypatch.setenv("K8S_ALLOWED_NAMESPACES", " a, b ,,")
    assert Settings().allowed_namespaces == ("a", "b")


def test_frontend_dist_must_contain_a_build(monkeypatch, tmp_path):
    monkeypatch.setenv("FRONTEND_DIST", str(tmp_path))
    with pytest.raises(RuntimeError, match="FRONTEND_DIST"):
        Settings().validate()
    (tmp_path / "index.html").write_text("ok")
    Settings().validate()
