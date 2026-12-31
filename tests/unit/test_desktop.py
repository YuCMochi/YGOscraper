"""桌面版提供前端檔案的測試（視窗和安裝流程由 installer/e2e.mjs 在 Windows 上測）"""
import mimetypes

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desktop import mount_frontend


@pytest.fixture
def client(tmp_path):
    (tmp_path / "index.html").write_text("<title>首頁</title>", encoding="utf-8")
    (tmp_path / "main.js").write_text("export {}", encoding="utf-8")
    app = FastAPI()

    @app.get("/api/version")
    def version():
        return {"version": "1"}

    # 模擬登錄檔被其他軟體改過的 Windows
    mimetypes.add_type("text/plain", ".js")
    mount_frontend(app, tmp_path)
    return TestClient(app)


@pytest.mark.parametrize("path", ["/", "/project/20260101_120000", "/project/1/results"])
def test_frontend_urls_return_index(client, path):
    response = client.get(path)
    assert response.status_code == 200
    assert "首頁" in response.text


def test_js_has_script_mime_type(client):
    assert client.get("/main.js").headers["content-type"].startswith("text/javascript")


def test_api_is_not_replaced_by_index(client):
    assert client.get("/api/version").json() == {"version": "1"}
    assert client.get("/api/unknown").status_code == 404
