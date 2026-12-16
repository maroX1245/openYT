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
    "theme_no_widget_reconstruction",
    "theme_no_repeated_images",
    "theme_no_network_or_thumbnail_fetches",
    "theme_appearance_callbacks_stable",
    "theme_image_cache_retained",
    "theme_visible_change_verified",
    "theme_main_thread_only",
    "theme_deferred_redraws_flushed",
    "theme_deferred_recolors_consistent",
    "theme_player_active_on_all_scenarios",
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


def _timing_summary(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0, "average_seconds": 0.0, "max_seconds": 0.0}
    return {
        "count": len(values),
        "average_seconds": sum(values) / len(values),
        "max_seconds": max(values),
    }


def summarize_theme_profile(report: dict) -> dict:
    """Return a compact profile that can be read from a failed Actions check."""
    details = [item for item in report.get("theme_switch_details", ()) if isinstance(item, dict)]
    numeric_fields = {
        "visible_switch_seconds": lambda item: item.get("visible_switch_seconds"),
        "apply_theme_seconds": lambda item: item.get("apply_theme_seconds"),
        "appearance_update_seconds": lambda item: (item.get("theme_profile") or {}).get(
            "customtk_appearance_seconds"
        ),
        "appearance_callback_seconds": lambda item: item.get("appearance_callback_seconds"),
        "widget_tree_recolor_seconds": lambda item: (item.get("theme_profile") or {}).get(
            "widget_tree_recolor_seconds"
        ),
        "color_cget_seconds": lambda item: ((item.get("theme_profile") or {}).get(
            "widget_tree"
        ) or {}).get("cget_seconds"),
        "color_mapping_seconds": lambda item: ((item.get("theme_profile") or {}).get(
            "widget_tree"
        ) or {}).get("color_mapping_seconds"),
        "widget_configure_seconds": lambda item: ((item.get("theme_profile") or {}).get(
            "widget_tree"
        ) or {}).get("configure_seconds"),
        "child_lookup_seconds": lambda item: ((item.get("theme_profile") or {}).get(
            "widget_tree"
        ) or {}).get("child_lookup_seconds"),
        "view_callbacks_seconds": lambda item: sum((item.get("theme_profile") or {}).get(
            "view_apply_seconds", {}
        ).values()),
        "downloads_rebuild_seconds": lambda item: item.get("downloads_rebuild_seconds"),
        "downloads_rebuild_calls": lambda item: item.get("downloads_rebuild_calls"),
        "library_refresh_calls": lambda item: item.get("library_refresh_calls"),
        "appearance_callback_calls": lambda item: item.get("appearance_callback_calls"),
        "appearance_image_callback_seconds": lambda item: item.get("appearance_image_callback_seconds"),
        "ctk_image_create_seconds": lambda item: item.get("ctk_image_create_seconds"),
        "ctk_image_cache_misses": lambda item: item.get("ctk_image_cache_misses"),
        "idle_layout_seconds": lambda item: item.get("idle_layout_render_seconds"),
        "pending_event_pump_seconds": lambda item: item.get("pending_event_pump_seconds"),
        "final_layout_flush_seconds": lambda item: item.get("final_layout_flush_seconds"),
        "pending_after_callbacks_before": lambda item: item.get("pending_after_callbacks_before"),
        "pending_after_callbacks_after": lambda item: item.get("pending_after_callbacks_after"),
        "deferred_redraw_count": lambda item: (item.get("theme_profile") or {}).get(
            "deferred_redraw_count"
        ),
        "visible_redraw_count": lambda item: (item.get("theme_profile") or {}).get(
            "visible_redraw_count"
        ),
        "deferred_idle_update_count": lambda item: (item.get("theme_profile") or {}).get(
            "deferred_idle_update_count"
        ),
        "appearance_redraw_failures": lambda item: (item.get("theme_profile") or {}).get(
            "appearance_redraw_failures"
        ),
    }
    values_by_page: dict[str, dict[str, list[float]]] = {}
    all_values: dict[str, list[float]] = {name: [] for name in numeric_fields}
    widget_classes: dict[str, dict[str, float | int]] = {}
    callback_classes: dict[str, dict[str, float | int]] = {}
    for item in details:
        page = str(item.get("page") or "unknown")
        page_values = values_by_page.setdefault(page, {name: [] for name in numeric_fields})
        for name, getter in numeric_fields.items():
            value = getter(item)
            if isinstance(value, (int, float)):
                all_values[name].append(float(value))
                page_values[name].append(float(value))
        tree = ((item.get("theme_profile") or {}).get("widget_tree") or {})
        for class_name, metrics in tree.get("widget_classes", {}).items():
            total = widget_classes.setdefault(class_name, {
                "widgets_visited": 0, "color_cget_calls": 0, "cget_seconds": 0.0,
                "configure_calls": 0, "configure_seconds": 0.0,
                "winfo_children_calls": 0, "child_lookup_seconds": 0.0,
            })
            for metric in total:
                total[metric] += metrics.get(metric, 0)
        for class_name, metrics in item.get("appearance_callback_by_widget_class", {}).items():
            total = callback_classes.setdefault(class_name, {
                "calls": 0, "seconds": 0.0, "image_calls": 0,
                "image_seconds": 0.0, "failures": 0,
            })
            for metric in total:
                total[metric] += metrics.get(metric, 0)
    top_widget_classes = sorted(
        widget_classes.items(), key=lambda pair: pair[1]["cget_seconds"], reverse=True,
    )[:8]
    top_configure_classes = sorted(
        widget_classes.items(), key=lambda pair: pair[1]["configure_seconds"], reverse=True,
    )[:8]
    top_callback_classes = sorted(
        callback_classes.items(), key=lambda pair: pair[1]["seconds"], reverse=True,
    )[:8]

    def milliseconds(values: list[float]) -> dict[str, float]:
        if not values:
            return {"avg": 0.0, "max": 0.0}
        return {
            "avg": round(sum(values) * 1000 / len(values), 2),
            "max": round(max(values) * 1000, 2),
        }

    stage_fields = {
        "visible": "visible_switch_seconds",
        "apply": "apply_theme_seconds",
        "appearance": "appearance_update_seconds",
        "callbacks": "appearance_callback_seconds",
        "tree": "widget_tree_recolor_seconds",
        "cget": "color_cget_seconds",
        "mapping": "color_mapping_seconds",
        "configure": "widget_configure_seconds",
        "downloads": "downloads_rebuild_seconds",
        "views": "view_callbacks_seconds",
        "idle": "idle_layout_seconds",
        "events": "pending_event_pump_seconds",
        "flush": "final_layout_flush_seconds",
    }
    switch_count = max(len(details), 1)
    widget_classes_for_annotation = dict(top_widget_classes[:4])
    widget_classes_for_annotation.update(dict(top_configure_classes[:4]))
    annotation_pages = {
        page: {
            alias: milliseconds(values_by_page[page][field])
            for alias, field in stage_fields.items()
            if alias in {"visible", "apply", "appearance", "tree", "idle", "events"}
        }
        for page in values_by_page
    }
    diagnostic = {
        "error": report.get("error"),
        "switches": len(details),
        "first_d2l_ms": round(float(report.get("theme_first_dark_to_light_seconds") or 0) * 1000, 2),
        "first_l2d_ms": round(float(report.get("theme_first_light_to_dark_seconds") or 0) * 1000, 2),
        "max_visible_ms": round(float(report.get("theme_max_seconds") or 0) * 1000, 2),
        "smoke_baseline_ms": {
            "startup": round(float(report.get("startup_seconds") or 0) * 1000, 2),
            "search_render": round(float(report.get("search_render_seconds") or 0) * 1000, 2),
            "search_responsiveness": round(float(report.get("search_responsiveness_seconds") or 0) * 1000, 2),
            "library_500_render": round(float(report.get("library_500_render_seconds") or 0) * 1000, 2),
            "library_1000_render": round(float(report.get("library_1000_render_seconds") or 0) * 1000, 2),
            "library_1000_scroll": round(float(report.get("library_1000_scroll_seconds") or 0) * 1000, 2),
            "playback_started": bool(report.get("player_playback_started")),
        },
        "stages_ms_avg_max": {
            alias: milliseconds(all_values[field]) for alias, field in stage_fields.items()
        },
        "scenarios_ms_avg_max": annotation_pages,
        "widget_class_ms_per_switch": [
            [
                name,
                round(metrics["cget_seconds"] * 1000 / switch_count, 2),
                round(metrics["configure_seconds"] * 1000 / switch_count, 2),
                round(metrics["color_cget_calls"] / switch_count, 1),
                round(metrics["configure_calls"] / switch_count, 1),
            ]
            for name, metrics in widget_classes_for_annotation.items()
        ],
        "callback_class_ms_per_switch": [
            [name, round(metrics["seconds"] * 1000 / switch_count, 2),
             round(metrics["calls"] / switch_count, 1),
             round(metrics["image_seconds"] * 1000 / switch_count, 2)]
            for name, metrics in top_callback_classes[:4]
        ],
        "images": [
            sum(int(item.get("ctk_image_create_calls", 0)) for item in details),
            round(sum(float(item.get("ctk_image_create_seconds", 0)) for item in details) * 1000, 2),
            sum(int(item.get("ctk_image_cache_hits", 0)) for item in details),
            sum(int(item.get("ctk_image_cache_misses", 0)) for item in details),
        ],
        "library_refresh_calls": sum(int(item.get("library_refresh_calls", 0)) for item in details),
        "downloads_rebuild_calls": sum(int(item.get("downloads_rebuild_calls", 0)) for item in details),
        "redraws": [
            sum(int((item.get("theme_profile") or {}).get("visible_redraw_count", 0)) for item in details),
            sum(int((item.get("theme_profile") or {}).get("deferred_redraw_count", 0)) for item in details),
            sum(int((item.get("theme_profile") or {}).get("deferred_idle_update_count", 0)) for item in details),
            sum(int((item.get("theme_profile") or {}).get("appearance_redraw_failures", 0)) for item in details),
        ],
        "fetches": [
            sum(int(item.get("service_fetch_calls", 0)) for item in details),
            sum(int(item.get("metadata_fetch_calls", 0)) for item in details),
            sum(int(item.get("search_thumbnail_fetch_calls", 0)) for item in details),
            sum(int(item.get("library_thumbnail_fetch_calls", 0)) for item in details),
        ],
    }
    return {
        "error": report.get("error"),
        "switch_count": len(details),
        "first_dark_to_light_seconds": report.get("theme_first_dark_to_light_seconds"),
        "first_light_to_dark_seconds": report.get("theme_first_light_to_dark_seconds"),
        "max_visible_seconds": report.get("theme_max_seconds"),
        "switch_counts_by_scenario": report.get("theme_page_switch_counts", {}),
        "timings": {name: _timing_summary(values) for name, values in all_values.items()},
        "timings_by_scenario": {
            page: {name: _timing_summary(values) for name, values in metrics.items()}
            for page, metrics in values_by_page.items()
        },
        "widget_tree_counts": {
            "visited_per_switch_max": max(
                (int(((item.get("theme_profile") or {}).get("widget_tree") or {}).get(
                    "widgets_visited", 0
                )) for item in details), default=0,
            ),
            "color_cget_calls_per_switch_max": max(
                (int(((item.get("theme_profile") or {}).get("widget_tree") or {}).get(
                    "color_cget_calls", 0
                )) for item in details), default=0,
            ),
        },
        "slowest_widget_classes_by_cget_time": [
            {"class": name, **metrics} for name, metrics in top_widget_classes
        ],
        "slowest_widget_classes_by_configure_time": [
            {"class": name, **metrics} for name, metrics in top_configure_classes
        ],
        "slowest_appearance_callback_classes": [
            {"class": name, **metrics} for name, metrics in top_callback_classes
        ],
        "image_profile": report.get("theme_image_profile_total", {}),
        "library_refresh_calls": sum(
            int(item.get("library_refresh_calls", 0)) for item in details
        ),
        "thumbnail_fetches": {
            "search": sum(int(item.get("search_thumbnail_fetch_calls", 0)) for item in details),
            "library": sum(int(item.get("library_thumbnail_fetch_calls", 0)) for item in details),
        },
        "diagnostic": diagnostic,
    }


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
    _require(isinstance(timings, list) and len(timings) == 100,
             "Windows smoke test did not record 20 theme switches for all five scenarios.")
    _require(all(isinstance(value, (int, float)) and value >= 0 for value in timings),
             "Windows smoke test reported an invalid theme timing.")
    _require(max(timings) < 0.5, f"Theme switch missed the 500ms target: {max(timings):.3f}s.")
    _require(report.get("theme_max_seconds") == max(timings),
             "Windows smoke theme maximum does not match the measured samples.")
    _require(report.get("theme_first_dark_to_light_seconds") == timings[0],
             "Windows smoke did not separately record the first Dark-to-Light switch.")
    _require(report.get("theme_first_light_to_dark_seconds") == timings[1],
             "Windows smoke did not separately record the first Light-to-Dark switch.")
    details = report.get("theme_switch_details")
    _require(isinstance(details, list) and len(details) == 100,
             "Windows smoke did not preserve the per-switch timing breakdown.")
    _require([item.get("visible_switch_seconds") for item in details] == timings,
             "Windows smoke detailed theme timings do not match the acceptance samples.")
    scenario_counts = report.get("theme_20_switches_per_scenario")
    expected_scenarios = {
        "search": 20, "library": 20, "downloads": 20,
        "settings": 20, "embedded_player": 20,
    }
    _require(scenario_counts == expected_scenarios,
             f"Theme benchmark did not complete 20 switches per scenario: {scenario_counts!r}.")
    _require(details[0].get("page") == "search"
             and details[0].get("from_mode") == "dark" and details[0].get("to_mode") == "light",
             "The first measured theme switch was not Dark-to-Light on Search.")
    _require(details[1].get("page") == "search"
             and details[1].get("from_mode") == "light" and details[1].get("to_mode") == "dark",
             "The second measured theme switch was not Light-to-Dark on Search.")
    for item in details:
        timing_parts = (
            item.get("apply_theme_seconds"),
            item.get("idle_layout_render_seconds"),
            item.get("final_layout_flush_seconds"),
            item.get("pending_event_pump_seconds"),
        )
        _require(all(isinstance(value, (int, float)) and value >= 0 for value in timing_parts),
                 "A theme switch did not record valid redraw and event-pump stages.")
        rendered_seconds = sum(timing_parts[:3])
        _require(
            abs(item["visible_switch_seconds"] - rendered_seconds) <= 0.01,
            "The measured theme time does not match the apply and Tk layout stages.",
        )
        _require(item.get("tk_main_thread") is True,
                 "A measured theme switch did not run on Tk's main thread.")
        _require(item.get("player_media_active") is True,
                 "The embedded player did not remain active during every theme scenario.")
        _require(item.get("widgets_created") == 0 and item.get("widgets_destroyed") == 0,
                 "A theme switch reconstructed widgets.")
        _require(item.get("ctk_images_before") == item.get("ctk_images_after"),
                 "A theme switch replaced a CTkImage instance.")
        _require(item.get("appearance_callback_ids_stable") is True,
                 "A theme switch replaced or duplicated an appearance callback.")
        _require(not any((item.get("service_fetch_calls"), item.get("metadata_fetch_calls"),
                          item.get("search_thumbnail_fetch_calls"),
                          item.get("library_thumbnail_fetch_calls"))),
                 "A theme switch initiated a network request or thumbnail fetch.")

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
    parser.add_argument("--expected-install-type", choices=("installer", "portable"))
    parser.add_argument("--theme-summary", action="store_true",
                        help="Print a compact theme timing profile without validating other smoke gates.")
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if args.theme_summary:
            print(json.dumps(summarize_theme_profile(report), indent=2, sort_keys=True))
            return 0
        if not args.expected_install_type:
            parser.error("--expected-install-type is required unless --theme-summary is selected.")
        validate_report(report, args.expected_install_type)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
