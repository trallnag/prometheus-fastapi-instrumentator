import asyncio
import time

import pytest
from fastapi import BackgroundTasks, FastAPI, responses, status
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from starlette.requests import Request

from prometheus_fastapi_instrumentator import Instrumentator, metrics
from prometheus_fastapi_instrumentator.middleware import (
    PrometheusInstrumentatorMiddleware,
)


def _scope(app: FastAPI, path: str, root_path: str = "") -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "root_path": root_path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
        "app": app,
    }


def test_info_body_default():
    """
    Tests that `info.response.body` is empty even if response body is not empty.
    This is the expected default that can be changed with `body_handlers`.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/", response_class=responses.PlainTextResponse)
    def root():
        return "123456789"

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 0

    Instrumentator().instrument(app).add(instrumentation)

    client.get("/")
    assert instrumentation_executed


def test_get_handler_respects_root_path_setting():
    """Tests that handler resolution can include or exclude `root_path`."""

    app = FastAPI(root_path="/proxy")

    @app.get("/items/{item_id}")
    def get_item(item_id: int) -> dict:
        return {"item_id": item_id}

    request = Request(_scope(app, "/proxy/items/42", root_path="/proxy"))

    assert PrometheusInstrumentatorMiddleware(
        app,
        should_include_root_path=False,
    )._get_handler(request) == ("/items/{item_id}", True)
    assert PrometheusInstrumentatorMiddleware(
        app,
        should_include_root_path=True,
    )._get_handler(request) == ("/proxy/items/{item_id}", True)


def test_instrumentator_passes_root_path_setting_to_middleware():
    """Tests that instrumentator forwards `should_include_root_path`."""

    app = FastAPI()

    Instrumentator(should_include_root_path=True).instrument(app)

    assert len(app.user_middleware) == 1
    middleware = app.user_middleware[0]

    assert middleware.cls is PrometheusInstrumentatorMiddleware
    assert middleware.kwargs["should_include_root_path"] is True


def test_info_body_empty():
    """
    Tests that `info.response.body` is empty if actual response is also empty.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/")
    def root():
        return responses.Response(status_code=status.HTTP_200_OK)

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 0

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    client.get("/")
    assert instrumentation_executed


def test_info_body_stream_small():
    """
    Tests that `info.response.body` is correct if small response is streamed.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/")
    def root():
        return responses.StreamingResponse((str(num) + "xxx" for num in range(5)))

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 20
        assert info.response.body.decode() == "0xxx1xxx2xxx3xxx4xxx"

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    response = client.get("/")
    assert instrumentation_executed
    assert len(response.content) == 20
    assert response.content.decode() == "0xxx1xxx2xxx3xxx4xxx"


def test_info_body_stream_large():
    """
    Tests that `info.response.body` is correct if large response is streamed.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/")
    def root():
        return responses.StreamingResponse(("x" * 1_000_000 for _ in range(5)))

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 5_000_000

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    response = client.get("/")
    assert instrumentation_executed
    assert len(response.content) == 5_000_000


def test_info_body_bulk_small():
    """
    Tests that `info.response.body` is correct if small response is returned.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/", response_class=responses.PlainTextResponse)
    def root():
        return "123456789"

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        print(info.response.body)
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 9
        assert info.response.body == b"123456789"

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    response = client.get("/")
    assert instrumentation_executed
    assert len(response.content) == 9
    assert response.content == b"123456789"


def test_info_body_bulk_large():
    """
    Tests that `info.response.body` is correct if large response is returned.
    """

    app = FastAPI()
    client = TestClient(app)

    @app.get("/", response_class=responses.PlainTextResponse)
    def root():
        return "x" * 5_000_000

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        print(info.response.body)
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert len(info.response.body) == 5_000_000

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    response = client.get("/")
    assert instrumentation_executed
    assert len(response.content) == 5_000_000


def test_info_body_duration_without_streaming():
    app = FastAPI()
    client = TestClient(app)

    @app.get("/")
    def root():
        return responses.StreamingResponse(("x" * 1_000 for _ in range(5)))

    instrumentation_executed = False

    def instrumentation(info: metrics.Info) -> None:
        nonlocal instrumentation_executed
        instrumentation_executed = True
        assert info.modified_duration_without_streaming < info.modified_duration

    Instrumentator(body_handlers=[r".*"]).instrument(app).add(instrumentation)

    client.get("/")
    assert instrumentation_executed


def test_inprogress_respects_namespace_and_subsystem():
    """Tests that inprogress gauge applies `metric_namespace` and `metric_subsystem`."""

    before = set(REGISTRY._collector_to_names.keys())
    app = FastAPI()

    @app.get("/")
    def root():
        return "ok"

    try:
        instrumentator = Instrumentator(
            should_instrument_requests_inprogress=True,
            inprogress_labels=True,
        )
        instrumentator.instrument(
            app,
            metric_namespace="myapp",
            metric_subsystem="webapi",
        )
        instrumentator.expose(app)

        client = TestClient(app)
        response = client.get("/metrics")
        assert response.status_code == 200
        assert (
            'myapp_webapi_http_requests_inprogress{handler="/metrics",method="GET"} 1.0'
            in response.text
        )
        assert "# TYPE http_requests_inprogress gauge" not in response.text
    finally:
        for collector in list(REGISTRY._collector_to_names.keys()):
            if collector not in before:
                REGISTRY.unregister(collector)


@pytest.mark.parametrize(
    "response_factory",
    [
        lambda: responses.Response(status_code=status.HTTP_200_OK),
        lambda: responses.Response(status_code=status.HTTP_204_NO_CONTENT),
        lambda: responses.Response(content=b"ok", media_type="text/plain"),
        lambda: responses.StreamingResponse(("x" * 1000 for _ in range(5))),
    ],
    ids=["empty_body", "no_content", "full_body", "streaming_body"],
)
@pytest.mark.parametrize(
    "is_async_bg",
    [False, True],
    ids=["sync_background_task", "async_background_task"],
)
def test_info_body_durations_exclude_background_tasks(response_factory, is_async_bg):
    app = FastAPI()
    client = TestClient(app)

    background_task_executed = False

    def sync_background_task():
        nonlocal background_task_executed
        time.sleep(0.15)
        background_task_executed = True

    async def async_background_task():
        nonlocal background_task_executed
        await asyncio.sleep(0.15)
        background_task_executed = True

    @app.get("/with-background")
    def with_background(background_tasks: BackgroundTasks):
        background_tasks.add_task(
            async_background_task if is_async_bg else sync_background_task
        )
        return response_factory()

    @app.get("/without-background")
    def without_background():
        return response_factory()

    duration_bg = None
    duration_no_bg = None
    duration_without_streaming_bg = None
    duration_without_streaming_no_bg = None
    instrumentation_execute_count = 0

    def instrumentation(info: metrics.Info) -> None:
        nonlocal duration_bg, duration_no_bg
        nonlocal duration_without_streaming_bg, duration_without_streaming_no_bg
        nonlocal instrumentation_execute_count
        instrumentation_execute_count += 1
        if "with-background" in str(info.request.url):
            duration_bg = info.modified_duration
            duration_without_streaming_bg = info.modified_duration_without_streaming
        else:
            duration_no_bg = info.modified_duration
            duration_without_streaming_no_bg = info.modified_duration_without_streaming

    Instrumentator().instrument(app).add(instrumentation)

    client.get("/with-background")
    client.get("/without-background")

    assert background_task_executed
    assert instrumentation_execute_count == 2

    assert duration_bg is not None
    assert duration_no_bg is not None
    assert duration_without_streaming_bg is not None
    assert duration_without_streaming_no_bg is not None

    assert duration_bg >= duration_without_streaming_bg
    assert duration_no_bg >= duration_without_streaming_no_bg

    duration_diff = abs(duration_bg - duration_no_bg)
    duration_without_streaming_diff = abs(
        duration_without_streaming_bg - duration_without_streaming_no_bg
    )

    assert duration_diff < 0.08
    assert duration_without_streaming_diff < 0.08
