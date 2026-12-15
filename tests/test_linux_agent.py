import json

from agents.linux.voicebridge_agent import (
    build_heartbeat_request,
    collect_battery_status,
    normalize_printer_status,
    validate_api_url,
)


def test_linux_agent_requires_https_except_loopback():
    try:
        validate_api_url("http://example.org")
        assert False, "Public HTTP must be rejected."
    except ValueError:
        pass
    assert validate_api_url("https://api.example.test/") == "https://api.example.test"
    assert validate_api_url("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"


def test_linux_agent_heartbeat_sends_only_authorized_status_fields():
    request = build_heartbeat_request("https://api.example.test", "device-token")
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer device-token"
    assert json.loads(request.data.decode()) == {"state": "online"}


def test_linux_printer_status_is_bounded_and_counts_only_queue_ids():
    printers = "\n".join([
        "printer office-hp is idle. enabled since Mon",
        "printer lab-printer is disabled. enabled since Mon",
    ])
    jobs = "\n".join([
        "office-hp-101 user 1024 Mon",
        "office-hp-102 user 2048 Mon",
        "lab-printer-103 user 512 Mon",
    ])
    result = normalize_printer_status(printers, jobs, "system default destination: office-hp")
    assert result == [
        {"printer_name": "office-hp", "status": "idle", "jobs_waiting": 2, "is_default": True},
        {"printer_name": "lab-printer", "status": "disabled", "jobs_waiting": 1, "is_default": False},
    ]


def test_linux_battery_reader_uses_only_standard_sysfs_attributes(tmp_path):
    battery = tmp_path / "BAT0"
    battery.mkdir()
    (battery / "type").write_text("Battery", encoding="ascii")
    (battery / "capacity").write_text("78", encoding="ascii")
    (battery / "status").write_text("Charging", encoding="ascii")
    assert collect_battery_status(str(tmp_path)) == {
        "level_percent": 78, "is_charging": True
    }


def test_linux_battery_reader_ignores_invalid_or_non_battery_devices(tmp_path):
    ac = tmp_path / "AC"
    ac.mkdir()
    (ac / "type").write_text("Mains", encoding="ascii")
    assert collect_battery_status(str(tmp_path)) is None


def test_linux_printer_queue_names_with_shared_prefix_are_counted_correctly():
    printers = "printer lab is idle. enabled since Mon\\nprinter lab-color is idle. enabled since Mon"
    jobs = "lab-1 user 100 Mon\\nlab-color-2 user 200 Mon"
    result = normalize_printer_status(printers, jobs)
    assert [item["jobs_waiting"] for item in result] == [1, 1]
