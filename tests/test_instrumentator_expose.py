from fastapi import FastAPI
from helpers import utils
from prometheus_client import CONTENT_TYPE_LATEST
from requests import Response as TestClientResponse
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from prometheus_fastapi_instrumentator import Instrumentator

# ------------------------------------------------------------------------------
# Setup


def create_app() -> FastAPI:
    app = FastAPI()
    utils.reset_collectors()

    @app.get("/")
    def read_root():
        return "Hello World!"

    return app


def get_response(client: TestClient, path: str) -> TestClientResponse:
    response = client.get(path)

    print(f"\nResponse  path='{path}' status='{response.status_code}':\n")
    for line in response.content.split(b"\n"):
        print(line.decode())

    return response


# ------------------------------------------------------------------------------
# Tests


def test_expose_defaults():
    app = create_app()
    Instrumentator().instrument(app).expose(app)
    client = TestClient(app)

    get_response(client, "/")

    response = get_response(client, "/metrics")
    assert response.status_code == 200
    assert b"http_request" in response.content


def test_expose_custom_path():
    app = create_app()
    Instrumentator().instrument(app).expose(app, endpoint="/custom_metrics")
    client = TestClient(app)

    get_response(client, "/")

    response = get_response(client, "/metrics")
    assert response.status_code == 404
    assert b"http_request" not in response.content

    response = get_response(client, "/custom_metrics")
    assert response.status_code == 200
    assert b"http_request" in response.content


def test_expose_openapi_media_type():
    app = create_app()
    Instrumentator().instrument(app).expose(app)
    client = TestClient(app)

    content = app.openapi()["paths"]["/metrics"]["get"]["responses"]["200"]["content"]
    assert list(content) == [CONTENT_TYPE_LATEST]
    assert "application/json" not in content

    response = get_response(client, "/metrics")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == CONTENT_TYPE_LATEST
    assert b"http_request" in response.content


def test_expose_openapi_custom_response_class():
    app = create_app()
    Instrumentator().instrument(app).expose(app, response_class=PlainTextResponse)
    client = TestClient(app)

    content = app.openapi()["paths"]["/metrics"]["get"]["responses"]["200"]["content"]
    assert list(content) == ["text/plain"]

    response = get_response(client, "/metrics")
    assert response.status_code == 200
    assert response.headers["Content-Type"] == CONTENT_TYPE_LATEST
    assert b"http_request" in response.content
