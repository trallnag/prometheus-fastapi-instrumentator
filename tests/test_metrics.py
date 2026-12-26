from typing import Any, Dict, Optional

import pytest
from fastapi import FastAPI, HTTPException, responses
from helpers import utils
from prometheus_client import REGISTRY, Histogram
from requests import Response as TestClientResponse
from starlette.testclient import TestClient

from prometheus_fastapi_instrumentator import Instrumentator, metrics

# ------------------------------------------------------------------------------
# Setup


CUSTOM_METRICS = ["http_request_duration_seconds"]


def create_app() -> FastAPI:
    app = FastAPI()
    utils.reset_collectors()

    @app.get("/")
    def read_root():
        return "Hello World!"

    @app.get("/always_error")
    def read_always_error():
        raise HTTPException(status_code=404, detail="Not really error")

    @app.get("/ignore")
    def read_ignore():
        return "Should be ignored"

    @app.get("/items/{item_id}")
    def read_item(item_id: int, q: Optional[str] = None):
        return {"item_id": item_id, "q": q}

    @app.get("/just_another_endpoint")
    def read_just_another_endpoint():
        return "Green is my pepper"

    @app.get("/slash_ending_endpoint/")
    def read_slash_ending_endpoint():
        return "Use a slash"

    @app.post("/items")
    def create_item(item: Dict[Any, Any]):
        return None

    @app.get("/runtime_error")
    def always_error():
        raise RuntimeError()

    return app


def get_response(client: TestClient, path: str) -> TestClientResponse:
    response = client.get(path)

    print(f"\nResponse  path='{path}' status='{response.status_code}':\n")
    for line in response.content.split(b"\n"):
        print(line.decode())

    return response


# ------------------------------------------------------------------------------
# Test helpers / misc


def test_is_duplicated_time_series():
    error = ValueError("xx Duplicated timeseries in CollectorRegistry: xx")
    assert metrics._is_duplicated_time_series(error)

    error = ValueError("xx Duplicated time series in CollectorRegistry: xx")
    assert metrics._is_duplicated_time_series(error)

    error = ValueError("xx xx")
    assert not metrics._is_duplicated_time_series(error)


def test_existence_of_attributes():
    info = metrics.Info(
        request=None,
        response=None,
        method=None,
        modified_duration=None,
        modified_status=None,
        modified_handler=None,
    )
    assert info.request is None
    assert info.response is None
    assert info.method is None
    assert info.modified_duration is None
    assert info.modified_status is None
    assert info.modified_handler is None
    assert info.modified_duration_without_streaming == 0.0


def test_build_label_attribute_names_all_false():
    label_names, info_attribute_names = metrics._build_label_attribute_names(
        should_include_handler=False,
        should_include_method=False,
        should_include_status=False,
    )
    assert label_names == []
    assert info_attribute_names == []


def test_build_label_attribute_names_all_true():
    label_names, info_attribute_names = metrics._build_label_attribute_names(
        should_include_handler=True,
        should_include_method=True,
        should_include_status=True,
    )
    assert label_names == ["handler", "method", "status"]
    assert info_attribute_names == [
        "modified_handler",
        "method",
        "modified_status",
    ]


def test_build_label_attribute_names_mixed():
    label_names, info_attribute_names = metrics._build_label_attribute_names(
        should_include_handler=True,
        should_include_method=False,
        should_include_status=True,
    )
    assert label_names == ["handler", "status"]
    assert info_attribute_names == ["modified_handler", "modified_status"]


def test_api_throwing_error():
    app = create_app()
    client = TestClient(app)
    with pytest.raises(RuntimeError):
        get_response(client, "/runtime_error")


# ------------------------------------------------------------------------------
# request_size


def test_request_size_all_labels():
    app = create_app()
    Instrumentator().add(metrics.request_size()).instrument(app)
    client = TestClient(app)

    client.request(method="GET", url="/", content="some data")

    assert (
        REGISTRY.get_sample_value(
            "http_request_size_bytes_sum",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        == 9
    )


def test_request_size_no_labels():
    app = create_app()
    Instrumentator().add(
        metrics.request_size(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
        )
    ).instrument(app)
    client = TestClient(app)

    client.request(method="GET", url="/", content="some data")

    assert REGISTRY.get_sample_value("http_request_size_bytes_sum", {}) == 9


def test_namespace_subsystem():
    app = create_app()
    Instrumentator().add(
        metrics.request_size(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
            metric_namespace="namespace",
            metric_subsystem="subsystem",
        )
    ).instrument(app).expose(app)
    client = TestClient(app)

    response = get_response(client, "/metrics")

    assert b" http_request_size_bytes" not in response.content
    assert b" namespace_subsystem_http_request_size_bytes" in response.content


def test_request_size_no_cl():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(metrics.request_size()).instrument(
        app
    ).expose(app)
    client = TestClient(app)

    client.get("/")

    response = get_response(client, "/metrics")

    assert b"http_request_size_bytes" in response.content
    assert b"http_request_size_bytes_count{" in response.content


# ------------------------------------------------------------------------------
# Malformed Content-Length


SIZE_INSTRUMENTATIONS = [
    metrics.request_size,
    metrics.response_size,
    metrics.combined_size,
    metrics.default,
]


def test_parse_content_length():
    assert metrics._parse_content_length("123") == 123
    assert metrics._parse_content_length(0) == 0
    assert metrics._parse_content_length("-5") == 0
    assert metrics._parse_content_length(-5) == 0
    assert metrics._parse_content_length("abc") == 0
    assert metrics._parse_content_length("") == 0


@pytest.mark.parametrize("instrumentation", SIZE_INSTRUMENTATIONS)
def test_malformed_request_content_length(instrumentation):
    app = create_app()
    Instrumentator().add(instrumentation()).instrument(app)
    client = TestClient(app)

    response = client.get("/", headers={"Content-Length": "abc"})

    assert response.status_code == 200


@pytest.mark.parametrize("instrumentation", SIZE_INSTRUMENTATIONS)
def test_malformed_response_content_length(instrumentation):
    app = create_app()

    @app.get("/malformed_content_length")
    def read_malformed_content_length():
        return responses.Response(headers={"Content-Length": "abc"})

    Instrumentator().add(instrumentation()).instrument(app)
    client = TestClient(app)

    response = client.get("/malformed_content_length")

    assert response.status_code == 200


def test_malformed_request_content_length_observes_zero():
    app = create_app()
    Instrumentator().add(metrics.request_size()).instrument(app)
    client = TestClient(app)

    client.get("/", headers={"Content-Length": "abc"})

    labels = {"handler": "/", "method": "GET", "status": "2xx"}
    assert REGISTRY.get_sample_value("http_request_size_bytes_count", labels) == 1
    assert REGISTRY.get_sample_value("http_request_size_bytes_sum", labels) == 0


# ------------------------------------------------------------------------------
# response_size


def test_response_size_all_labels():
    app = create_app()
    Instrumentator().add(metrics.response_size()).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_response_size_bytes_sum",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        == 14
    )


def test_response_size_no_labels():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(
        metrics.response_size(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
        )
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert REGISTRY.get_sample_value("http_response_size_bytes_sum", {}) == 14


def test_response_size_with_runtime_error():
    app = create_app()
    Instrumentator().add(metrics.response_size()).instrument(app).expose(app)
    client = TestClient(app)

    try:
        get_response(client, "/runtime_error")
    except RuntimeError:
        pass

    response = get_response(client, "/metrics")

    assert (
        b'http_response_size_bytes_count{handler="/runtime_error",method="GET",status="5xx"} 1.0'
        in response.content
    )


# ------------------------------------------------------------------------------
# combined_size


def test_combined_size_all_labels():
    app = create_app()
    Instrumentator().add(metrics.combined_size()).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_combined_size_bytes_sum",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        == 14
    )


def test_combined_size_all_labels_with_data():
    app = create_app()
    Instrumentator().add(metrics.combined_size()).instrument(app).expose(app)
    client = TestClient(app)

    client.request(method="GET", url="/", content="fegfgeegeg")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_combined_size_bytes_sum",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        == 24
    )


def test_combined_size_no_labels():
    app = create_app()
    Instrumentator().add(
        metrics.combined_size(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
        )
    ).instrument(app)
    client = TestClient(app)

    client.get("/")

    assert REGISTRY.get_sample_value("http_combined_size_bytes_sum", {}) == 14


def test_combined_size_with_runtime_error():
    app = create_app()
    Instrumentator().add(metrics.combined_size()).instrument(app).expose(app)
    client = TestClient(app)

    try:
        get_response(client, "/runtime_error")
    except RuntimeError:
        pass

    response = get_response(client, "/metrics")

    assert (
        b'http_combined_size_bytes_count{handler="/runtime_error",method="GET",status="5xx"} 1.0'
        in response.content
    )


# ------------------------------------------------------------------------------
# latency


def test_latency_all_labels():
    app = create_app()
    Instrumentator().add(metrics.latency()).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_seconds_sum",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        > 0
    )


def test_latency_no_labels():
    app = create_app()
    Instrumentator().add(
        metrics.latency(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
        )
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_seconds_sum",
            {},
        )
        > 0
    )


def test_latency_with_bucket_no_inf():
    app = create_app()
    Instrumentator().add(
        metrics.latency(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
            buckets=(1, 2, 3),
        )
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_seconds_sum",
            {},
        )
        > 0
    )


def test_latency_duration_without_streaming():
    _ = create_app()
    app = FastAPI()
    client = TestClient(app)

    @app.get("/")
    def root():
        return responses.StreamingResponse(("x" * 1_000 for _ in range(5)))

    METRIC = Histogram(
        "http_request_duration_with_streaming_seconds",
        "x",
    )

    def instrumentation(info: metrics.Info) -> None:
        METRIC.observe(info.modified_duration)

    Instrumentator().add(
        metrics.latency(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
            should_exclude_streaming_duration=True,
        ),
        instrumentation,
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert REGISTRY.get_sample_value(
        "http_request_duration_seconds_sum",
        {},
    ) < REGISTRY.get_sample_value(
        "http_request_duration_with_streaming_seconds_sum",
        {},
    )


# ------------------------------------------------------------------------------
# default


def test_default():
    app = create_app()
    Instrumentator().add(metrics.default()).instrument(app).expose(app)
    client = TestClient(app)

    client.request(method="GET", url="/", content="fefeef")
    client.request(method="GET", url="/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_size_bytes_sum",
            {"handler": "/"},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_response_size_bytes_sum",
            {"handler": "/"},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_highr_seconds_sum",
            {},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_seconds_sum",
            {"handler": "/", "method": "GET"},
        )
        > 0
    )


def test_default_should_only_respect_2xx_for_highr():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(
        metrics.default(should_only_respect_2xx_for_highr=True)
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.request(method="GET", url="/efefewffe", content="fefeef")
    client.request(method="GET", url="/ffe04904nfiuo-ni")

    response = get_response(client, "/metrics")

    assert b"http_request_duration_highr_seconds_count 0.0" in response.content


def test_default_should_not_only_respect_2xx_for_highr():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(
        metrics.default(should_only_respect_2xx_for_highr=False)
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/efefewffe")
    client.get("/ffe04904nfiuo-ni")

    response = get_response(client, "/metrics")

    assert b"http_request_duration_highr_seconds_count 0.0" not in response.content
    assert b"http_request_duration_highr_seconds_count 2.0" in response.content


def test_default_with_runtime_error():
    app = create_app()
    Instrumentator().instrument(app).expose(app)
    client = TestClient(app)

    try:
        get_response(client, "/runtime_error")
    except RuntimeError:
        pass

    response = get_response(client, "/metrics")

    assert (
        b'http_request_size_bytes_count{handler="/runtime_error"} 1.0' in response.content
    )


def test_default_duration_without_streaming():
    _ = create_app()
    app = FastAPI()

    @app.get("/")
    def root():
        return responses.StreamingResponse(("x" * 1_000 for _ in range(5)))

    METRIC = Histogram(
        "http_request_duration_with_streaming_seconds", "x", labelnames=["handler"]
    )

    def instrumentation(info: metrics.Info) -> None:
        METRIC.labels(info.modified_handler).observe(info.modified_duration)

    Instrumentator().add(
        metrics.default(should_exclude_streaming_duration=True), instrumentation
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert REGISTRY.get_sample_value(
        "http_request_duration_with_streaming_seconds_sum",
        {"handler": "/"},
    ) > REGISTRY.get_sample_value(
        "http_request_duration_seconds_sum",
        {"handler": "/", "method": "GET"},
    )


def test_custom_labels():
    app = create_app()
    Instrumentator().add(
        metrics.default(custom_labels={"a_custom_label": "a_custom_value"})
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.request(method="GET", url="/", content="foo")
    client.request(method="GET", url="/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {
                "handler": "/",
                "method": "GET",
                "status": "2xx",
                "a_custom_label": "a_custom_value",
            },
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_size_bytes_sum",
            {
                "handler": "/",
                "a_custom_label": "a_custom_value",
                "a_custom_label": "a_custom_value",
            },
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_response_size_bytes_sum",
            {"handler": "/", "a_custom_label": "a_custom_value"},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_highr_seconds_sum",
            {},
        )
        > 0
    )
    assert (
        REGISTRY.get_sample_value(
            "http_request_duration_seconds_sum",
            {"handler": "/", "method": "GET", "a_custom_label": "a_custom_value"},
        )
        > 0
    )


# ------------------------------------------------------------------------------
# requests


def test_request_all_labels():
    app = create_app()
    Instrumentator().add(metrics.requests()).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/", "method": "GET", "status": "2xx"},
        )
        == 1
    )


def test_request_no_labels():
    app = create_app()
    Instrumentator().add(
        metrics.requests(
            should_include_handler=False,
            should_include_method=False,
            should_include_status=False,
        )
    ).instrument(app).expose(app)
    client = TestClient(app)

    client.get("/")

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {},
        )
        == 2
    )


def test_request_custom_namespace():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).instrument(
        app, metric_namespace="namespace", metric_subsystem="example"
    ).expose(app)
    client = TestClient(app)

    client.get("/")

    response = get_response(client, "/metrics")

    assert (
        b"namespace_example_http_request_duration_highr_seconds_bucket"
        in response.content
    )


def test_request_mount_redirection_bug():
    app = create_app()

    async def mounted_asgi_app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/plain")],
            }
        )
        await send({"type": "http.response.body", "body": b"mounted"})

    app.mount("/mounted_app", mounted_asgi_app)

    Instrumentator().add(metrics.requests(should_include_status=False)).instrument(
        app
    ).expose(app)
    client = TestClient(app)

    # Hitting the Mount without a trailing slash triggers a 307.
    # The old `route_name[:-1]` chopped the last char, mislabelling the handler as "/mounted_ap".
    client.get("/mounted_app", follow_redirects=False)

    _ = get_response(client, "/metrics")

    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/mounted_app", "method": "GET"},
        )
        == 1
    )


def test_trailing_slash_redirect_preserves_template_with_path_params():
    app = create_app()

    Instrumentator(should_ignore_untemplated=True).add(
        metrics.requests(should_include_status=False)
    ).instrument(app).expose(app)
    client = TestClient(app)

    # Trailing slash on non-slash route: triggers 307 redirect
    assert client.get("/items/1/", follow_redirects=False).status_code == 307
    assert client.get("/items/2/", follow_redirects=False).status_code == 307

    # Missing slash on slash-ending route: triggers 307 redirect
    assert client.get("/slash_ending_endpoint", follow_redirects=False).status_code == 307

    _ = get_response(client, "/metrics")

    # The redirect requests must be labeled with the template, not raw paths
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/items/{item_id}/", "method": "GET"},
        )
        == 2
    )
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/items/1/", "method": "GET"},
        )
        is None
    )
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/items/2/", "method": "GET"},
        )
        is None
    )
    assert (
        REGISTRY.get_sample_value(
            "http_requests_total",
            {"handler": "/slash_ending_endpoint", "method": "GET"},
        )
        == 1
    )


# ------------------------------------------------------------------------------
# Namespace and subsystem inheritance


@pytest.mark.parametrize(
    ("metric_factory", "expected_metric_type"),
    [
        (metrics.requests, "http_requests_total"),
        (metrics.latency, "http_request_duration_seconds"),
        (metrics.request_size, "http_request_size_bytes"),
        (metrics.response_size, "http_response_size_bytes"),
        (metrics.combined_size, "http_combined_size_bytes"),
        (metrics.default, "http_request_duration_highr_seconds"),
    ],
)
def test_added_metrics_inherit_namespace_and_subsystem(
    metric_factory, expected_metric_type
):
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(metric_factory()).instrument(
        app,
        metric_namespace="appns",
        metric_subsystem="appsub",
    ).expose(app)
    client = TestClient(app)

    client.get("/")

    response = get_response(client, "/metrics")

    assert f"# TYPE appns_appsub_{expected_metric_type} ".encode() in response.content
    assert f"# TYPE {expected_metric_type} ".encode() not in response.content


def test_added_metrics_explicit_namespace_and_subsystem_override():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).add(
        metrics.requests(metric_namespace="customns"),
        metrics.latency(metric_subsystem="customsub"),
        metrics.response_size(
            metric_namespace="fullns",
            metric_subsystem="fullsub",
        ),
        metrics.request_size(),
    ).instrument(
        app,
        metric_namespace="appns",
        metric_subsystem="appsub",
    ).expose(
        app
    )
    client = TestClient(app)

    client.get("/")

    response = get_response(client, "/metrics")

    assert b"# TYPE customns_appsub_http_requests_total " in response.content
    assert b"# TYPE appns_customsub_http_request_duration_seconds " in response.content
    assert b"# TYPE fullns_fullsub_http_response_size_bytes " in response.content
    assert b"# TYPE appns_appsub_http_request_size_bytes " in response.content


def test_added_after_instrument_inherits_namespace_and_subsystem():
    app = create_app()
    Instrumentator(excluded_handlers=["/metrics"]).instrument(
        app,
        metric_namespace="appns",
        metric_subsystem="appsub",
    ).add(
        metrics.requests(),
        metrics.latency(),
    ).expose(
        app
    )
    client = TestClient(app)

    client.get("/")

    response = get_response(client, "/metrics")

    assert b"# TYPE appns_appsub_http_requests_total " in response.content
    assert b"# TYPE appns_appsub_http_request_duration_seconds " in response.content
    assert b"# TYPE http_requests_total " not in response.content


def test_added_metric_callable_directly_without_instrumentator():
    utils.reset_collectors()
    fn = metrics.requests(
        should_include_handler=False,
        should_include_method=False,
        should_include_status=False,
    )
    info = metrics.Info(
        request=None,
        response=None,
        method="GET",
        modified_handler="/",
        modified_status="2xx",
        modified_duration=0.1,
    )
    fn(info)

    assert REGISTRY.get_sample_value("http_requests_total", {}) == 1


def test_multiple_apps_added_metrics_distinct_namespaces():
    utils.reset_collectors()
    app1 = FastAPI()
    app2 = FastAPI()

    @app1.get("/ping")
    def ping1():
        return "ok1"

    @app2.get("/ping")
    def ping2():
        return "ok2"

    Instrumentator().add(metrics.requests()).instrument(
        app1, metric_namespace="svc1"
    ).expose(app1)
    Instrumentator().add(metrics.requests()).instrument(
        app2, metric_namespace="svc2"
    ).expose(app2)

    client1 = TestClient(app1)
    client2 = TestClient(app2)

    client1.get("/ping")
    client2.get("/ping")

    m1 = client1.get("/metrics").text
    m2 = client2.get("/metrics").text

    assert 'svc1_http_requests_total{handler="/ping",method="GET",status="2xx"} 1.0' in m1
    assert 'svc2_http_requests_total{handler="/ping",method="GET",status="2xx"} 1.0' in m2
    assert "# TYPE http_requests_total " not in m1
    assert "# TYPE http_requests_total " not in m2
