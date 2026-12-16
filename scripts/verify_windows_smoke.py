"""Validate the JSON report emitted by the packaged Windows GUI smoke test."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

MAX_WORKING_SET_INCREASE_BYTES = 256 * 1024 * 1024

_TRUE_FIELDS = (
    "startup",
    "search_background_responsive",
    "player_playback_started",
    "player_media_preserved_across_theme_switch",
    "downloads_queued_row_rendered",
    "library_virtualized",
    "theme_repeated_switches",
    "theme_target_under_500ms",
    "dialogs_preserved_on_theme_switch",
    "in_app_update_fallback_rendered",
    "libmpv_dll_loaded",
    "embedded_player_initialized",
    "theme_dark",
    "theme_light",
    "url_parsing",
    "invalid_input_rejected",
    "library_favorites_persisted",
    "queue_persistence",
    "settings_persisted",
    "clean_shutdown",
    "settings_saved_on_shutdown",
)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def validate_report(report: dict, expected_install_type: str) -> None:
    _require(isinstance(report, dict), "Windows smoke report is not a JSON object.")
    if report.get("error"):
        raise ValueError(f"Packaged Windows smoke test reported an error: {report['error']}")
    for field in _TRUE_FIELDS:
        _require(report.get(field) is True, f"Windows smoke test did not confirm {field}.")
    _require(report.get("installation_type") == expected_install_type,
             f"Expected {expected_install_type} installation, got {report.get('installation_type')!r}.")

    for field in (
        "startup_seconds", "search_render_seconds", "search_responsiveness_seconds",
        "library_500_fixture_insert_seconds", "library_1000_fixture_insert_seconds",
        "library_500_render_seconds", "library_1000_render_seconds", "library_render_seconds",
        "library_500_scroll_seconds", "library_1000_scroll_seconds", "library_scroll_seconds",
    ):
        value = report.get(field)
        _require(isinstance(value, (int, float)) and value >= 0,
                 f"Windows smoke test did not record a valid {field}.")
    _require(report["search_responsiveness_seconds"] < 1.0,
             "The mocked background Search fixture did not keep the UI responsive within one second.")
    timings = report.get("theme_switch_seconds")
    _require(isinstance(timings, list) and len(timings) == 20,
             "Windows smoke test did not record all 20 Dark/Light theme switches.")
    _require(all(isinstance(value, (int, float)) and value >= 0 for value in timings),
             "Windows smoke test reported an invalid theme timing.")
    _require(max(timings) < 0.5, f"Theme switch missed the 500ms target: {max(timings):.3f}s.")
    _require(report.get("theme_max_seconds") == max(timings),
             "Windows smoke theme maximum does not match the measured samples.")

    _require(report.get("search_fixture_results") == 48, "Search render fixture did not contain 48 results.")
    _require(report.get("library_fixture_count") == 1000,
             "Library render fixture did not contain 1,000 items.")
    _require(report.get("library_rows_after_prolonged_scroll") == 1000,
             "Library item count changed during the 500/1,000-item scroll stress tests.")
    for field in ("library_initial_cards", "library_500_initial_cards", "library_1000_initial_cards",
                  "library_scroll_max_cards", "library_500_scroll_max_cards", "library_1000_scroll_max_cards"):
        _require(isinstance(report.get(field), int) and 0 < report[field] <= 20,
                 f"{field} did not contain rendered cards within the 20-card bound.")
    for field in ("library_scroll_steps", "library_500_scroll_steps", "library_1000_scroll_steps"):
        _require(isinstance(report.get(field), int) and report[field] > 0,
                 f"Windows smoke test did not exercise {field}.")

    memory_samples = (
        ("working_set_before_500_bytes", "working_set_after_500_bytes", "working_set_delta_500_bytes"),
        ("working_set_before_1000_bytes", "working_set_after_1000_bytes", "working_set_delta_1000_bytes"),
        ("working_set_before_bytes", "working_set_after_bytes", "working_set_delta_bytes"),
    )
    for before, after, delta in memory_samples:
        for field in (before, after):
            _require(isinstance(report.get(field), int) and report[field] >= 0,
                     f"Windows smoke test did not record a valid {field}.")
        _require(isinstance(report.get(delta), int),
                 f"Windows smoke test did not record a valid {delta}.")
        actual_delta = report[after] - report[before]
        _require(report[delta] == actual_delta,
                 f"Windows smoke {delta} does not match its before/after measurements.")
        _require(actual_delta <= MAX_WORKING_SET_INCREASE_BYTES,
                 f"Library scrolling increased working set by more than 256 MiB ({delta}).")
    _require(report["working_set_before_bytes"] == report["working_set_before_1000_bytes"]
             and report["working_set_after_bytes"] == report["working_set_after_1000_bytes"],
             "The legacy working-set measurements do not match the 1,000-item measurements.")
    _require(isinstance(report.get("player_fixture_duration_seconds"), (int, float))
             and report["player_fixture_duration_seconds"] >= 20,
             "The local Player fixture did not report a playable duration.")

    if expected_install_type == "installer":
        status = report.get("native_toast_status")
        _require(report.get("toast_activation_after_close_configured") is True,
                 "The installed build did not register its after-exit toast activator.")
        _require(report.get("native_toast_host_activation_simulated") is True,
                 "The installed activation host did not foreground Settings and check releases.")
        _require(report.get("native_toast_activation_update_dialog_routed") is True,
                 "A toast activation did not route to the verified update dialog.")
        _require(status in ("published", "in-app-fallback"),
                 "Installed-build smoke test did not attempt a native Windows notification.")
        if status == "published":
            _require(len(str(report.get("native_toast_tag") or "")) == 16,
                     "Native notification tag does not meet the Windows 16-character limit.")
            _require(report.get("native_toast_group") == "tubedesk-updates",
                     "Native notification did not use the update group.")
            _require(report.get("native_toast_duplicate_key_stable") is True,
                     "Repeated native notifications did not retain the same tag and group.")
            _require(report.get("native_activation_callback_simulated") is True,
                     "The native notification activation callback was not routed to Tk.")
        else:
            _require(report.get("native_toast_fallback_window") is True,
                     "The unavailable native notification did not show its in-app fallback.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--expected-install-type", required=True, choices=("installer", "portable"))
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        validate_report(report, args.expected_install_type)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
