"""Validate performance and virtualization gates for the packaged Windows smoke report."""
from __future__ import annotations

import json

import pytest

from scripts.verify_windows_smoke import (
    _TRUE_FIELDS,
    summarize_theme_profile,
    validate_report,
)


def _report():
    report = {field: True for field in _TRUE_FIELDS}
    report.update({
        "installation_type": "portable",
        "startup_seconds": 0.2,
        "search_render_seconds": 0.1,
        "search_responsiveness_seconds": 0.02,
        "library_500_fixture_insert_seconds": 0.02,
        "library_1000_fixture_insert_seconds": 0.03,
        "library_500_render_seconds": 0.3,
        "library_1000_render_seconds": 0.4,
        "library_render_seconds": 0.4,
        "library_500_scroll_seconds": 7.5,
        "library_1000_scroll_seconds": 7.5,
        "library_scroll_seconds": 15.0,
        "theme_switch_seconds": [0.1] * 100,
        "theme_max_seconds": 0.1,
        "theme_first_dark_to_light_seconds": 0.1,
        "theme_first_light_to_dark_seconds": 0.1,
        "theme_20_switches_per_scenario": {
            "search": 20, "library": 20, "downloads": 20,
            "settings": 20, "embedded_player": 20,
        },
        "search_fixture_results": 48,
        "library_fixture_count": 1000,
        "library_rows_after_prolonged_scroll": 1000,
        "library_initial_cards": 20,
        "library_500_initial_cards": 20,
        "library_1000_initial_cards": 20,
        "library_scroll_max_cards": 20,
        "library_500_scroll_max_cards": 20,
        "library_1000_scroll_max_cards": 20,
        "library_scroll_steps": 500,
        "library_500_scroll_steps": 250,
        "library_1000_scroll_steps": 250,
        "working_set_before_bytes": 121_000_000,
        "working_set_after_bytes": 122_000_000,
        "working_set_delta_bytes": 1_000_000,
        "working_set_before_500_bytes": 120_000_000,
        "working_set_after_500_bytes": 121_000_000,
        "working_set_delta_500_bytes": 1_000_000,
        "working_set_before_1000_bytes": 121_000_000,
        "working_set_after_1000_bytes": 122_000_000,
        "working_set_delta_1000_bytes": 1_000_000,
        "player_fixture_duration_seconds": 30.0,
    })
    pages = ("search", "library", "downloads", "settings", "embedded_player")
    current_mode = "dark"
    details = []
    for page in pages:
        for _ in range(20):
            next_mode = "light" if current_mode == "dark" else "dark"
            details.append({
                "page": page,
                "from_mode": current_mode,
                "to_mode": next_mode,
                "visible_switch_seconds": 0.1,
                "apply_theme_seconds": 0.06,
                "idle_layout_render_seconds": 0.02,
                "pending_event_pump_seconds": 0.01,
                "final_layout_flush_seconds": 0.02,
                "tk_main_thread": True,
                "player_media_active": True,
                "widgets_created": 0,
                "widgets_destroyed": 0,
                "ctk_images_before": 10,
                "ctk_images_after": 10,
                "appearance_callback_ids_stable": True,
                "service_fetch_calls": 0,
                "metadata_fetch_calls": 0,
                "search_thumbnail_fetch_calls": 0,
                "library_thumbnail_fetch_calls": 0,
            })
            current_mode = next_mode
    report["theme_switch_details"] = details
    return report


def test_windows_smoke_report_accepts_measured_target_compliant_metrics():
    validate_report(_report(), "portable")


def test_theme_profile_summary_compacts_stage_and_widget_timings():
    report = _report()
    report["theme_max_seconds"] = 0.2
    report["theme_page_switch_counts"] = {"search": 20}
    report["theme_switch_details"][0].update({
        "apply_theme_seconds": 0.18,
        "appearance_callback_seconds": 0.03,
        "appearance_callback_by_widget_class": {
            "CTkLabel": {"calls": 2, "seconds": 0.03, "image_calls": 1,
                         "image_seconds": 0.02, "failures": 0},
        },
        "theme_profile": {
            "deferred_redraw_count": 5,
            "visible_redraw_count": 10,
            "deferred_idle_update_count": 20,
            "appearance_redraw_failures": 0,
            "customtk_appearance_seconds": 0.04,
            "widget_tree_recolor_seconds": 0.08,
            "widget_tree": {
                "widgets_visited": 4,
                "color_cget_calls": 76,
                "cget_seconds": 0.02,
                "widget_classes": {
                    "CTkLabel": {"widgets_visited": 2, "color_cget_calls": 38,
                                 "cget_seconds": 0.02, "configure_calls": 1,
                                 "configure_seconds": 0.01, "winfo_children_calls": 2,
                                 "child_lookup_seconds": 0.002},
                },
            },
            "view_apply_seconds": {"downloads": 0.01},
        },
    })

    summary = summarize_theme_profile(report)

    assert summary["switch_count"] == 100
    assert summary["timings"]["visible_switch_seconds"]["max_seconds"] == 0.1
    assert summary["timings"]["color_cget_seconds"]["max_seconds"] == 0.02
    assert summary["slowest_widget_classes_by_cget_time"][0]["class"] == "CTkLabel"
    assert summary["slowest_appearance_callback_classes"][0]["class"] == "CTkLabel"
    diagnostic = summary["diagnostic"]
    assert diagnostic["switches"] == 100
    assert diagnostic["stages_ms_avg_max"]["visible"]["max"] == 100
    assert diagnostic["stages_ms_avg_max"]["tree"]["avg"] > 0
    assert diagnostic["redraws"] == [10, 5, 20, 0]
    assert diagnostic["smoke_baseline_ms"]["library_1000_render"] == 400
    assert diagnostic["smoke_baseline_ms"]["playback_started"] is True
    assert len(json.dumps(diagnostic, separators=(",", ":"))) < 3500


def test_windows_smoke_report_rejects_empty_library_render_windows():
    report = _report()
    report["library_500_initial_cards"] = 0
    with pytest.raises(ValueError, match="did not contain rendered cards"):
        validate_report(report, "portable")


def test_windows_smoke_report_rejects_theme_switch_over_500ms():
    report = _report()
    report["theme_switch_seconds"] = [0.1] * 99 + [0.501]
    report["theme_switch_details"][-1]["visible_switch_seconds"] = 0.501
    report["theme_max_seconds"] = 0.501
    report["theme_target_under_500ms"] = True
    with pytest.raises(ValueError, match="500ms"):
        validate_report(report, "portable")


def test_theme_limit_measures_theme_redraw_not_unrelated_event_queue_work():
    report = _report()
    report["theme_switch_seconds"][0] = 0.4
    report["theme_first_dark_to_light_seconds"] = 0.4
    report["theme_max_seconds"] = 0.4
    detail = report["theme_switch_details"][0]
    detail.update({
        "visible_switch_seconds": 0.4,
        "apply_theme_seconds": 0.36,
        "idle_layout_render_seconds": 0.02,
        "final_layout_flush_seconds": 0.02,
        "pending_event_pump_seconds": 0.75,
    })

    validate_report(report, "portable")


def test_windows_smoke_report_rejects_theme_timing_that_omits_layout_work():
    report = _report()
    report["theme_switch_seconds"][0] = 0.4
    report["theme_first_dark_to_light_seconds"] = 0.4
    report["theme_max_seconds"] = 0.4
    report["theme_switch_details"][0].update({
        "visible_switch_seconds": 0.4,
        "apply_theme_seconds": 0.26,
        "idle_layout_render_seconds": 0.02,
        "final_layout_flush_seconds": 0.02,
        "pending_event_pump_seconds": 0.01,
    })

    with pytest.raises(ValueError, match="apply and Tk layout stages"):
        validate_report(report, "portable")


def test_installed_smoke_requires_after_exit_activation_even_if_native_toast_is_unavailable():
    report = _report()
    report.update({
        "installation_type": "installer",
        "toast_activation_after_close_configured": True,
        "native_toast_host_activation_simulated": True,
        "native_toast_activation_update_dialog_routed": True,
        "native_toast_status": "in-app-fallback",
        "native_toast_fallback_window": True,
    })
    validate_report(report, "installer")

    report["toast_activation_after_close_configured"] = False
    with pytest.raises(ValueError, match="after-exit toast activator"):
        validate_report(report, "installer")


def test_windows_smoke_rejects_inconsistent_or_unbounded_working_set_growth():
    report = _report()
    report["working_set_delta_bytes"] += 1
    with pytest.raises(ValueError, match="does not match"):
        validate_report(report, "portable")

    report = _report()
    report["working_set_after_bytes"] = report["working_set_before_bytes"] - 1
    report["working_set_delta_bytes"] = -1
    report["working_set_after_1000_bytes"] = report["working_set_after_bytes"]
    report["working_set_delta_1000_bytes"] = -1
    validate_report(report, "portable")

    report = _report()
    report["working_set_after_bytes"] = (
        report["working_set_before_bytes"] + 256 * 1024 * 1024 + 1
    )
    report["working_set_delta_bytes"] = (
        report["working_set_after_bytes"] - report["working_set_before_bytes"]
    )
    with pytest.raises(ValueError, match="256 MiB"):
        validate_report(report, "portable")
