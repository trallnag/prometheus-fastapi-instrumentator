from fastapi import FastAPI
from helpers import utils
from requests import Response as TestClientResponse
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
