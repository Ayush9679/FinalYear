async def test_metrics_use_route_templates_and_omit_self(app, client_for):
    async with client_for(app) as client:
        assert (await client.get("/health")).status_code == 200
        response = await client.get("/metrics")
    assert response.status_code == 200
    assert 'path="/health"' in response.text
    assert 'path="/metrics"' not in response.text
    assert "econav_http_request_duration_seconds_bucket" in response.text


async def test_request_body_limit_returns_safe_error(app, client_for):
    async with client_for(app) as client:
        response = await client.post(
            "/api/v1/auth/login",
            content=b"x" * (app.state.settings.MAX_REQUEST_BODY_BYTES + 1),
            headers={"content-type": "application/json"},
        )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert response.headers.get("x-request-id")
