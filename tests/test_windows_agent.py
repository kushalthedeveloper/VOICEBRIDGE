import json\n\nfrom agents.windows.voicebridge_agent import build_heartbeat_request, validate_api_url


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



def test_printer_status_normalization_is_bounded_and_sanitized():
    from agents.windows.voicebridge_agent import normalize_printer_status

    result = normalize_printer_status([
        {"Name": "Office Printer", "PrinterStatus": "Normal", "JobCount": "3", "Default": True},
        {"Name": "", "PrinterStatus": "Offline"},
        {"Name": "Lab Printer", "PrinterStatus": "Offline", "JobCount": -4},
    ])
    assert result == [
        {"printer_name": "Office Printer", "status": "Normal", "jobs_waiting": 3, "is_default": True},
        {"printer_name": "Lab Printer", "status": "Offline", "jobs_waiting": 0, "is_default": False},
    ]
    assert len(normalize_printer_status([{"Name": f"Printer {i}"} for i in range(30)])) == 20


def test_heartbeat_printer_status_is_opt_in():
    from agents.windows.voicebridge_agent import build_heartbeat_request

    base = build_heartbeat_request("https://api.example.test", "token")
    assert base.data == b'{"state": "online"}'
    with_printers = build_heartbeat_request(
        "https://api.example.test", "token",
        [{"printer_name": "Office Printer", "status": "Normal", "jobs_waiting": 0, "is_default": True}],
    )
    payload = json.loads(with_printers.data.decode())
    assert payload["printer_status"][0]["printer_name"] == "Office Printer"
