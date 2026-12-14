from agents.windows.voicebridge_agent import build_heartbeat_request, validate_api_url


def test_agent_rejects_public_http_urls():
    try:
        validate_api_url("http://example.com")
        assert False, "Public HTTP must be rejected."
    except ValueError:
        pass


def test_agent_accepts_https_and_loopback_development():
    assert validate_api_url("https://api.example.test/") == "https://api.example.test"
    assert validate_api_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"


def test_heartbeat_contains_only_status_and_bearer_auth():
    request = build_heartbeat_request("https://api.example.test", "test-device-token")
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer test-device-token"
    assert request.data == b'{"state": "online"}'
