import math
import time

import imgui

from .constants import (
    CLOUD_RADAR_ASSUMED_SPACING_M,
    CLOUD_RADAR_MAX_DRAW_SPACING_M,
    CLOUD_RADAR_MIN_DRAW_SPACING_M,
    CLOUD_THERMAL_MAX_PRECIPITATION,
    LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
    METERS_PER_DEGREE_LATITUDE,
)
from .explain import explain_thermals, explain_waves
from .lift_map import lift_field
from .settings import Settings


class ControlPanel:
    DIAGNOSTIC_MAP_SIZE_PX = 444.0
    DIAGNOSTIC_MAP_RANGE_M = 4000.0
    THERMAL_TOP_FADE_START_FRACTION = 0.85
    WIND_INDICATOR_MARGIN_PX = 50.0
    WIND_INDICATOR_LENGTH_PX = 30.0
    WIND_BARB_SPACING_PX = 6.0
    WIND_BARB_FULL_LENGTH_PX = 14.0
    WIND_BARB_HALF_LENGTH_PX = 7.0
    WIND_BARB_ANGLE_DEGREES = 60.0
    WIND_PENNANT_WIDTH_PX = 6.0
    WIND_CALM_SPEED_KT = 2.0
    MPS_TO_KNOTS = 1.94384
    GLIDER_ICON_HALF_SPAN_PX = 11.0
    GLIDER_ICON_HALF_LENGTH_PX = 9.0
    GLIDER_ICON_TAIL_HALF_SPAN_PX = 5.0
    COMPASS_MARGIN_PX = 50.0
    COMPASS_ARROW_LENGTH_PX = 24.0
    COMPASS_ARROW_HALF_WIDTH_PX = 9.0
    THERMAL_DRIFT_LINE_DIM_FACTOR = 0.55
    # The heat view covers the map's corners when the map is rotated.
    LIFT_FIELD_RANGE_M = DIAGNOSTIC_MAP_RANGE_M * 1.42
    LIFT_FIELD_CELL_M = 300.0
    LIFT_FIELD_REFRESH_SECONDS = 0.25
    LIFT_HEAT_MIN_FRACTION = 0.04
    LIFT_HEAT_MAX_ALPHA = 0.75
    LIFT_HEAT_COLOURS = (
        (0.0, (1.00, 0.90, 0.25)),
        (0.6, (1.00, 0.50, 0.10)),
        (1.0, (0.95, 0.25, 0.10)),
    )
    SINK_HEAT_COLOUR = (0.25, 0.55, 1.00)

    # Pixels the window grows by while a section is open.
    DEV_EXTRA_HEIGHT_PX = 400.0

    ITEM_WIDTH_PX = 190.0
    DIM_TEXT = (.62, .64, .68, 1.0)
    LEVEL_MARKERS = {
        "ok": ("[+]", (.45, .90, .55, 1.0)),
        "warn": ("[!]", (1.0, .75, .30, 1.0)),
        "bad": ("[-]", (1.0, .40, .40, 1.0)),
        "info": ("[i]", (.62, .64, .68, 1.0)),
    }

    def __init__(self):
        self.show_calibration = False
        self.render_cloud_stack = False
        self.cloud_overlay_detail = "Cloud overlay: not drawn yet."
        self.dev_mode = False
        self._lift_cache = None
        self.extra_height_px = 0.0

    def draw(
        self,
        settings,
        aircraft_state,
        thermal_map,
        wave_map,
        force_backend,
        cloud_radar,
        weather_state,
        status_text,
        settings_message,
        on_reset_settings,
        on_save_settings,
        on_load_settings,
        lenticular_cloud_renderer=None,
    ):
        self.dev_mode = bool(settings.dev_mode)
        heading = float(
            getattr(aircraft_state, "true_heading_degrees", 0.0)
        ) % 360.0
        self.draw_diagnostic_map(
            thermal_map,
            wave_map,
            cloud_radar,
            heading,
            force_backend,
            settings,
            aircraft_state,
        )

        imgui.separator()
        imgui.push_item_width(self.ITEM_WIDTH_PX)
        extra = 0.0

        if imgui.collapsing_header(
            "Lift conditions",
            flags=imgui.TREE_NODE_DEFAULT_OPEN,
        )[0]:
            start_y = imgui.get_cursor_pos_y()

            self.draw_lift_conditions(
                settings,
                aircraft_state,
                thermal_map,
                wave_map,
                cloud_radar,
                weather_state,
                force_backend,
            )

            extra += max(0.0, imgui.get_cursor_pos_y() - start_y)

        if imgui.collapsing_header("Settings")[0]:
            start_y = imgui.get_cursor_pos_y()

            self.draw_settings(
                settings,
                on_reset_settings,
                on_save_settings,
                on_load_settings,
            )

            extra += max(0.0, imgui.get_cursor_pos_y() - start_y)

        if self.dev_mode and imgui.collapsing_header("Developer")[0]:
            extra += self.DEV_EXTRA_HEIGHT_PX
            self.draw_developer(
                settings,
                thermal_map,
                wave_map,
                force_backend,
                cloud_radar,
                weather_state,
                lenticular_cloud_renderer,
            )

        imgui.pop_item_width()
        self.extra_height_px = extra

    # Text that never overflows: wrapped at the window edge, or cut with
    # "..." where a single word (a file name) cannot wrap.

    def wrapped(self, text, colour=None):
        if colour is not None:
            imgui.push_style_color(imgui.COLOR_TEXT, *colour)
        imgui.text_wrapped(text)
        if colour is not None:
            imgui.pop_style_color()

    def dim(self, text):
        self.wrapped(text, self.DIM_TEXT)

    def clipped(self, text, colour=None):
        width = imgui.get_content_region_available_width()

        while len(text) > 3 and imgui.calc_text_size(text).x > width:
            text = text[: max(0, len(text) - 4)].rstrip() + "..."

        if colour is not None:
            imgui.text_colored(text, *colour)
        else:
            imgui.text(text)

    def fields(self, parts, colour=None):
        """Join short fields with " | ", starting a new line before one
        would pass the window edge."""
        width = imgui.get_content_region_available_width()
        line = ""

        for part in parts:
            joined = f"{line} | {part}" if line else part

            if line and imgui.calc_text_size(joined).x > width:
                self.wrapped(line, colour)
                line = part
            else:
                line = joined

        if line:
            self.wrapped(line, colour)

    def draw_lift_conditions(
        self,
        settings,
        aircraft_state,
        thermal_map,
        wave_map,
        cloud_radar,
        weather_state,
        force_backend=None,
    ):
        imgui.text("Thermals:")
        self.draw_checklist(
            explain_thermals(
                settings,
                aircraft_state,
                thermal_map,
                weather_state,
                cloud_radar,
            )
        )
        waves = explain_waves(
            settings,
            wave_map,
            force_backend,
            aircraft_state,
        )

        if waves:
            imgui.separator()
            imgui.text("Waves:")
            self.draw_checklist(waves)

    def draw_checklist(self, lines):
        for level, text in lines:
            marker, colour = self.LEVEL_MARKERS[level]
            imgui.text_colored(marker, *colour)
            imgui.same_line()
            imgui.text_wrapped(text)

    def draw_settings(
        self,
        settings,
        on_reset_settings,
        on_save_settings,
        on_load_settings,
    ):
        if imgui.button("Reset"):
            on_reset_settings()
        imgui.same_line()
        if imgui.button("Save"):
            on_save_settings()
        imgui.same_line()
        if imgui.button("Load"):
            on_load_settings()
        imgui.separator()

        _, settings.master_enabled = imgui.checkbox(
            "Updraft enabled",
            settings.master_enabled,
        )
        _, settings.dev_mode = imgui.checkbox(
            "Developer mode",
            settings.dev_mode,
        )

        imgui.separator()
        imgui.text("Thermals")
        _, settings.thermals_enabled = imgui.checkbox(
            "Enable thermal lift",
            settings.thermals_enabled,
        )
        _, settings.thermal_strength_mps = imgui.slider_float(
            "Core lift maximum",
            settings.thermal_strength_mps,
            Settings.THERMAL_STRENGTH_MIN_MPS,
            Settings.THERMAL_STRENGTH_MAX_MPS,
            "%.1f m/s",
        )
        settings.thermal_gate_mode = "automatic"

        imgui.separator()
        imgui.text("Waves")
        _, settings.wave_force_enabled = imgui.checkbox(
            "Enable wave force",
            settings.wave_force_enabled,
        )
        _, settings.wave_strength_mps = imgui.slider_float(
            "Lift/sink maximum",
            settings.wave_strength_mps,
            Settings.WAVE_STRENGTH_MIN_MPS,
            Settings.WAVE_STRENGTH_MAX_MPS,
            "%.1f m/s",
        )
        _, settings.wave_rotor_turbulence = imgui.slider_float(
            "Rotor turbulence",
            settings.wave_rotor_turbulence,
            0.0,
            1.0,
            "%.2f",
        )
        _, settings.lenticular_clouds_enabled = imgui.checkbox(
            "Lenticular clouds",
            settings.lenticular_clouds_enabled,
        )

        settings.validate()

    def draw_developer(
        self,
        settings,
        thermal_map,
        wave_map,
        force_backend,
        cloud_radar,
        weather_state,
        lenticular_cloud_renderer=None,
    ):
        imgui.text("Developer settings")
        _, settings.thermal_placement_bias_enabled = imgui.checkbox(
            "Terrain and solar placement bias",
            settings.thermal_placement_bias_enabled,
        )
        _, settings.cloud_thermals_enabled = imgui.checkbox(
            "Place thermals under cumulus",
            settings.cloud_thermals_enabled,
        )
        _, settings.cloud_thermal_strength_multiplier = imgui.slider_float(
            "Cloud thermal strength",
            settings.cloud_thermal_strength_multiplier,
            1.0,
            2.5,
            "%.2fx",
        )
        _, settings.cloud_thermal_coverage = imgui.slider_float(
            "Cloud thermal coverage",
            settings.cloud_thermal_coverage,
            0.0,
            1.0,
            "%.2f",
        )
        _, settings.cloud_thermal_storms_enabled = imgui.checkbox(
            "Model thunderstorms",
            settings.cloud_thermal_storms_enabled,
        )
        _, settings.wave_rotor_enabled = imgui.checkbox(
            "Rotor zones under each wave",
            settings.wave_rotor_enabled,
        )
        _, settings.wave_rotor_strength_fraction = imgui.slider_float(
            "Rotor lift/sink fraction",
            settings.wave_rotor_strength_fraction,
            0.0,
            1.0,
            "%.2f",
        )
        settings.validate()

        imgui.separator()
        _, self.show_calibration = imgui.checkbox(
            "Show force calibration",
            self.show_calibration,
        )
        if self.show_calibration:
            self.draw_calibration(settings)
            self.draw_wave_calibration(settings)

        imgui.separator()
        imgui.text("Diagnostics")
        self.dim(cloud_radar.message)
        self.dim(self.cloud_overlay_detail)
        self.draw_overhead_sample(cloud_radar)
        self.draw_cloud_layers(weather_state)
        self.dim(thermal_map.regime_detail)
        imgui.separator()
        self.draw_debug(
            thermal_map,
            wave_map,
            force_backend,
            lenticular_cloud_renderer,
        )

    def draw_overhead_sample(self, cloud_radar):
        """The radar reading the lift explanation is based on."""
        sample = (
            cloud_radar.sample_at(cloud_radar.latitude, cloud_radar.longitude)
            if cloud_radar.available
            else None
        )

        if sample is None:
            self.dim("Radar over glider: no sample.")
            return

        self.fields(
            [
                "Radar over glider",
                f"cover {sample['cloud_ratio']:.2f}",
                f"rain {sample['precipitation_ratio']:.2f}",
                f"base {sample['base_msl_m']:.0f} m",
                f"top {sample['top_msl_m']:.0f} m MSL",
            ],
            self.DIM_TEXT,
        )

    def draw_cloud_layers(self, weather_state):
        """What X-Plane reports, so cloud gating can be judged against it."""
        layers = getattr(weather_state, "cloud_layers", None) or []

        if not layers:
            self.dim("Reported cloud layers: none.")
            return

        self.dim("Reported cloud layers:")

        for layer in layers:
            base_msl_m = layer.get("base_msl_m")
            top_msl_m = layer.get("top_msl_m")
            extent = (
                f"{base_msl_m:.0f}-{top_msl_m:.0f} m MSL"
                if base_msl_m is not None and top_msl_m is not None
                else "extent unknown"
            )
            self.dim(
                f"  {layer.get('type', 'Unknown')} "
                f"{layer.get('coverage_percent', 0.0):.0f}%, {extent}"
            )

    def draw_debug(
        self,
        thermal_map,
        wave_map,
        force_backend,
        lenticular_cloud_renderer=None,
    ):
        colour = (
            (.45, .90, .55, 1.0)
            if force_backend.available
            else (1.0, .35, .35, 1.0)
        )
        self.fields(force_backend.message.split(" | "), colour)
        self.fields(
            [
                "Applied thermal",
                f"normal {force_backend.last_normal_force_n:+.0f} N",
                f"axial {force_backend.last_axial_force_n:+.0f} N",
                f"roll {force_backend.last_roll_moment_nm:+.0f} Nm",
            ]
        )
        if force_backend.active_candidate_key is not None:
            self.fields(
                [
                    f"Active {force_backend.active_effect}",
                    str(force_backend.active_candidate_key),
                    f"profile "
                    f"{force_backend.active_candidate_strength_mps:+.2f} m/s",
                ]
            )

        imgui.separator()
        self.fields(
            [
                "Applied wave",
                f"normal {force_backend.last_wave_normal_force_n:+.0f} N",
                f"axial {force_backend.last_wave_axial_force_n:+.0f} N",
            ]
        )
        if force_backend.wave_active_zone_kind != "None":
            self.fields(
                [
                    f"Active wave zone: {force_backend.wave_active_zone_kind}",
                    f"profile "
                    f"{force_backend.wave_active_strength_mps:+.2f} m/s",
                ]
            )

        imgui.separator()
        imgui.text(
            f"Wave altitude factor: "
            f"{wave_map.altitude_factor * 100:.0f}%"
        )
        self.dim(
            "Wave scan: dim orange dots pending, dim grey dots sampled, "
            "dim green dots sampled dry terrain."
        )
        self.dim(
            "Lee wave: white wind barb (wind-from, knots), blue lift, "
            "red sink, orange rotor (lift upwind, sink downwind, turbulent). Opacity is smoothed source "
            "strength x glider altitude factor."
        )
        self.draw_wave_status(wave_map)
        imgui.separator()
        for index, item in enumerate(thermal_map.candidates, 1):
            self.fields(
                [
                    f"T{index}: {item['status']}",
                    f"{item.get('lifecycle_phase', 'Unknown')} "
                    f"{item.get('lifecycle_factor', 0.0) * 100:.0f}%",
                    f"placement {item.get('placement_quality', 1.0):.2f}x",
                ]
            )
            self.dim(
                item.get(
                    "placement_detail",
                    "Awaiting terrain assessment",
                )
            )
        self.dim(thermal_map.message)
        imgui.separator()
        _, self.render_cloud_stack = imgui.checkbox(
            "Render cloud stack for inspection",
            self.render_cloud_stack,
        )
        if self.render_cloud_stack and lenticular_cloud_renderer is not None:
            self.dim(lenticular_cloud_renderer.message)
            for filename, altitude_msl_m in lenticular_cloud_renderer.stack_layout:
                self.layout_line(filename, altitude_msl_m)
            secondary_layout = getattr(
                lenticular_cloud_renderer,
                "secondary_stack_layout",
                (),
            )
            if secondary_layout:
                self.dim(
                    f"Secondary stack "
                    f"(+{LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M:.0f} m E):"
                )
                for filename, altitude_msl_m in secondary_layout:
                    self.layout_line(filename, altitude_msl_m)

    def layout_line(self, filename, altitude_msl_m):
        suffix = f" {altitude_msl_m:.0f} m MSL"
        width = imgui.get_content_region_available_width()
        room = max(
            8,
            int(width / max(1.0, imgui.calc_text_size("W").x)) - len(suffix) - 4,
        )
        name = filename if len(filename) <= room else filename[: room - 3] + "..."
        self.clipped(f"  {name}{suffix}", self.DIM_TEXT)

    def draw_calibration(self, settings):
        _, settings.force_per_mps_n = imgui.slider_float(
            "Normal force per m/s",
            settings.force_per_mps_n,
            10.0,
            1000.0,
            "%.0f N",
        )
        _, settings.force_maximum_normal_n = imgui.slider_float(
            "Maximum normal force",
            settings.force_maximum_normal_n,
            100.0,
            5000.0,
            "%.0f N",
        )
        _, settings.force_minimum_agl_m = imgui.slider_float(
            "Minimum effect height",
            settings.force_minimum_agl_m,
            10.0,
            500.0,
            "%.0f m",
        )
        _, settings.force_core_edge_fade_start_m = imgui.slider_float(
            "Core edge fade start",
            settings.force_core_edge_fade_start_m,
            0.0,
            219.0,
            "%.0f m",
        )
        _, settings.force_sink_strength_fraction = imgui.slider_float(
            "Sink fraction",
            settings.force_sink_strength_fraction,
            0.0,
            1.0,
            "%.2f",
        )
        _, settings.force_normal_ramp_n_per_second = imgui.slider_float(
            "Normal-force ramp",
            settings.force_normal_ramp_n_per_second,
            100.0,
            10000.0,
            "%.0f N/s",
        )
        _, settings.force_roll_sample_half_span_m = imgui.slider_float(
            "Roll sample half span",
            settings.force_roll_sample_half_span_m,
            5.0,
            100.0,
            "%.0f m",
        )
        _, settings.force_roll_moment_per_mps_nm = imgui.slider_float(
            "Roll gain",
            settings.force_roll_moment_per_mps_nm,
            0.0,
            5000.0,
            "%.0f Nm",
        )
        _, settings.force_maximum_roll_moment_nm = imgui.slider_float(
            "Maximum roll moment",
            settings.force_maximum_roll_moment_nm,
            100.0,
            10000.0,
            "%.0f Nm",
        )
        _, settings.force_roll_ramp_nm_per_second = imgui.slider_float(
            "Roll-moment ramp",
            settings.force_roll_ramp_nm_per_second,
            100.0,
            10000.0,
            "%.0f Nm/s",
        )
        _, settings.force_roll_calibration_moment_nm = imgui.slider_float(
            "Roll pulse moment",
            settings.force_roll_calibration_moment_nm,
            100.0,
            10000.0,
            "%.0f Nm",
        )
        _, settings.force_roll_calibration_duration_seconds = (
            imgui.slider_float(
                "Roll pulse duration",
                settings.force_roll_calibration_duration_seconds,
                .02,
                1.0,
                "%.2f s",
            )
        )
        imgui.separator()
        imgui.text("Climb safety limiter: always active")
        _, settings.force_climb_limit_fpm = imgui.slider_float(
            "Climb cutoff",
            settings.force_climb_limit_fpm,
            200.0,
            3000.0,
            "%.0f fpm",
        )
        _, settings.force_climb_limit_fade_fpm = imgui.slider_float(
            "Climb fade band",
            settings.force_climb_limit_fade_fpm,
            50.0,
            2000.0,
            "%.0f fpm",
        )
        settings.validate()

    def draw_wave_calibration(self, settings):
        _, settings.wave_force_per_mps_n = imgui.slider_float(
            "Wave normal force per m/s",
            settings.wave_force_per_mps_n,
            10.0,
            1000.0,
            "%.0f N",
        )
        _, settings.wave_force_maximum_normal_n = imgui.slider_float(
            "Wave maximum normal force",
            settings.wave_force_maximum_normal_n,
            100.0,
            3000.0,
            "%.0f N",
        )
        _, settings.wave_force_normal_ramp_n_per_second = (
            imgui.slider_float(
                "Wave normal-force ramp",
                settings.wave_force_normal_ramp_n_per_second,
                100.0,
                10000.0,
                "%.0f N/s",
            )
        )
        _, settings.wave_force_gate_close_ramp_n_per_second = (
            imgui.slider_float(
                "Wave gate-close zero-out ramp",
                settings.wave_force_gate_close_ramp_n_per_second,
                500.0,
                20000.0,
                "%.0f N/s",
            )
        )
        settings.validate()

    def draw_diagnostic_map(
        self,
        thermal_map,
        wave_map,
        cloud_radar,
        heading,
        force_backend=None,
        settings=None,
        aircraft_state=None,
    ):
        x, y = imgui.get_cursor_screen_pos()
        size = min(
            self.DIAGNOSTIC_MAP_SIZE_PX,
            imgui.get_content_region_available_width(),
        )
        cx, cy = x + size / 2.0, y + size / 2.0
        scale = (size / 2.0) / self.DIAGNOSTIC_MAP_RANGE_M
        draw_list = imgui.get_window_draw_list()
        draw_list.push_clip_rect(x, y, x + size, y + size, True)
        grid = imgui.get_color_u32_rgba(.32, .38, .44, .65)
        self.draw_map_background(
            draw_list,
            x,
            y,
            size,
            cx,
            cy,
            scale,
            grid,
        )
        self.draw_cloud_radar_cells(
            draw_list,
            x,
            y,
            size,
            cx,
            cy,
            scale,
            cloud_radar,
            heading,
        )
        self.draw_regional_scan_progress_bar(
            draw_list,
            x,
            y,
            size,
            wave_map,
        )
        self.draw_wave_scan_coverage(
            draw_list,
            x,
            y,
            size,
            cx,
            cy,
            scale,
            wave_map,
            heading,
        )
        if self.dev_mode or settings is None:
            self.draw_wave_geometry(
                draw_list,
                cx,
                cy,
                scale,
                wave_map,
                heading,
                force_backend,
            )
            self.draw_thermal_drift_lines(
                draw_list,
                x,
                y,
                size,
                cx,
                cy,
                scale,
                thermal_map,
                heading,
            )
            self.draw_thermal_candidates(
                draw_list,
                x,
                y,
                size,
                cx,
                cy,
                scale,
                thermal_map,
                heading,
                imgui.get_color_u32_rgba(.90, .90, .90, 1.0),
            )
        else:
            self.draw_lift_heat(
                draw_list,
                cx,
                cy,
                scale,
                thermal_map,
                wave_map,
                settings,
                aircraft_state,
                heading,
            )
        self.draw_glider_icon(draw_list, cx, cy)
        self.draw_wind_barb(
            draw_list,
            x,
            y,
            wave_map,
            heading,
        )
        self.draw_compass_arrow(
            draw_list,
            x,
            y,
            size,
            heading,
        )
        draw_list.pop_clip_rect()
        imgui.dummy(size, size)

    def draw_regional_scan_progress_bar(
        self,
        draw_list,
        x,
        y,
        size,
        wave_map,
    ):
        total = len(wave_map.regional_keys)
        if total <= 0:
            return

        scanned = sum(
            wave_map.regional_cells[key]["attempted"]
            for key in wave_map.regional_keys
        )
        fraction = max(0.0, min(1.0, scanned / total))

        bar_height = 4.0
        bottom = y + size
        top = bottom - bar_height

        track_colour = imgui.get_color_u32_rgba(
            .55,
            .35,
            .85,
            .18,
        )
        draw_list.add_rect_filled(
            x,
            top,
            x + size,
            bottom,
            track_colour,
        )

        if fraction > 0.0:
            fill_colour = imgui.get_color_u32_rgba(
                .62,
                .40,
                .95,
                .55,
            )
            draw_list.add_rect_filled(
                x,
                top,
                x + size * fraction,
                bottom,
                fill_colour,
            )

    def draw_glider_icon(self, draw_list, cx, cy):
        colour = imgui.get_color_u32_rgba(1.0, 1.0, 1.0, 1.0)
        fuselage_half = self.GLIDER_ICON_HALF_LENGTH_PX
        wing_half = self.GLIDER_ICON_HALF_SPAN_PX
        tail_half = self.GLIDER_ICON_TAIL_HALF_SPAN_PX

        draw_list.add_line(
            cx,
            cy - fuselage_half,
            cx,
            cy + fuselage_half,
            colour,
            thickness=2.0,
        )
        draw_list.add_line(
            cx - wing_half,
            cy,
            cx + wing_half,
            cy,
            colour,
            thickness=2.0,
        )
        draw_list.add_line(
            cx - tail_half,
            cy + fuselage_half,
            cx + tail_half,
            cy + fuselage_half,
            colour,
            thickness=2.0,
        )

    def draw_compass_arrow(
        self,
        draw_list,
        map_x,
        map_y,
        size,
        heading,
    ):
        origin_x = map_x + size - self.COMPASS_MARGIN_PX + 10.0
        origin_y = map_y + self.COMPASS_MARGIN_PX

        forward_east, forward_north = self.heading_relative_vector(
            0.0,
            heading,
            self.COMPASS_ARROW_LENGTH_PX,
        )
        forward_x = origin_x + forward_east
        forward_y = origin_y - forward_north

        back_east, back_north = self.heading_relative_vector(
            180.0,
            heading,
            self.COMPASS_ARROW_LENGTH_PX * 0.45,
        )
        back_x = origin_x + back_east
        back_y = origin_y - back_north

        side_east, side_north = self.heading_relative_vector(
            90.0,
            heading,
            self.COMPASS_ARROW_HALF_WIDTH_PX,
        )
        left_x, left_y = back_x - side_east, back_y + side_north
        right_x, right_y = back_x + side_east, back_y - side_north

        notch_east, notch_north = self.heading_relative_vector(
            180.0,
            heading,
            self.COMPASS_ARROW_LENGTH_PX * 0.15,
        )
        notch_x = back_x + notch_east
        notch_y = back_y - notch_north

        colour = imgui.get_color_u32_rgba(1.0, .35, .35, .95)

        draw_list.add_triangle_filled(
            forward_x,
            forward_y,
            left_x,
            left_y,
            notch_x,
            notch_y,
            colour,
        )
        draw_list.add_triangle_filled(
            forward_x,
            forward_y,
            notch_x,
            notch_y,
            right_x,
            right_y,
            colour,
        )

        text_size = imgui.calc_text_size("N")
        draw_list.add_text(
            origin_x - text_size.x / 2.0,
            origin_y - text_size.y / 2.0,
            imgui.get_color_u32_rgba(1.0, 1.0, 1.0, 1.0),
            "N",
        )

    def draw_wind_barb(
        self,
        draw_list,
        map_x,
        map_y,
        wave_map,
        heading,
    ):
        if wave_map.wind_to_bearing_degrees is None:
            return

        wind_from_bearing = (
            wave_map.wind_to_bearing_degrees + 180.0
        ) % 360.0
        origin_x = map_x + self.WIND_INDICATOR_MARGIN_PX
        origin_y = map_y + self.WIND_INDICATOR_MARGIN_PX
        colour = imgui.get_color_u32_rgba(.95, .95, .95, .90)

        speed_kt = wave_map.wind_speed_mps * self.MPS_TO_KNOTS

        if speed_kt < self.WIND_CALM_SPEED_KT:
            draw_list.add_circle(
                origin_x,
                origin_y,
                5.0,
                colour,
                num_segments=16,
                thickness=1.5,
            )
            return

        shaft_east, shaft_north = self.heading_relative_vector(
            wind_from_bearing,
            heading,
            self.WIND_INDICATOR_LENGTH_PX,
        )
        tip_x = origin_x + shaft_east
        tip_y = origin_y - shaft_north

        draw_list.add_line(
            origin_x,
            origin_y,
            tip_x,
            tip_y,
            colour,
            thickness=1.5,
        )
        draw_list.add_circle_filled(
            origin_x,
            origin_y,
            2.0,
            colour,
            num_segments=10,
        )

        shaft_dir_x = tip_x - origin_x
        shaft_dir_y = tip_y - origin_y
        shaft_length = max(
            1e-6,
            math.hypot(shaft_dir_x, shaft_dir_y),
        )
        unit_x = shaft_dir_x / shaft_length
        unit_y = shaft_dir_y / shaft_length

        feather_angle = math.radians(self.WIND_BARB_ANGLE_DEGREES)
        cos_a, sin_a = math.cos(feather_angle), math.sin(feather_angle)
        feather_x = unit_x * cos_a - unit_y * sin_a
        feather_y = unit_x * sin_a + unit_y * cos_a

        pennants, full_barbs, half_barb = self.barb_tally(speed_kt)

        position = 0.0

        for _ in range(pennants):
            base_x = tip_x - unit_x * position
            base_y = tip_y - unit_y * position
            inner_x = base_x - unit_x * self.WIND_PENNANT_WIDTH_PX
            inner_y = base_y - unit_y * self.WIND_PENNANT_WIDTH_PX
            tip2_x = (
                base_x
                + feather_x * self.WIND_BARB_FULL_LENGTH_PX
            )
            tip2_y = (
                base_y
                + feather_y * self.WIND_BARB_FULL_LENGTH_PX
            )
            draw_list.add_triangle_filled(
                base_x,
                base_y,
                inner_x,
                inner_y,
                tip2_x,
                tip2_y,
                colour,
            )
            position += (
                self.WIND_PENNANT_WIDTH_PX
                + self.WIND_BARB_SPACING_PX
            )

        for _ in range(full_barbs):
            base_x = tip_x - unit_x * position
            base_y = tip_y - unit_y * position
            end_x = (
                base_x
                + feather_x * self.WIND_BARB_FULL_LENGTH_PX
            )
            end_y = (
                base_y
                + feather_y * self.WIND_BARB_FULL_LENGTH_PX
            )
            draw_list.add_line(
                base_x,
                base_y,
                end_x,
                end_y,
                colour,
                thickness=2.0,
            )
            position += self.WIND_BARB_SPACING_PX

        if half_barb:
            base_x = tip_x - unit_x * position
            base_y = tip_y - unit_y * position
            end_x = (
                base_x
                + feather_x * self.WIND_BARB_HALF_LENGTH_PX
            )
            end_y = (
                base_y
                + feather_y * self.WIND_BARB_HALF_LENGTH_PX
            )
            draw_list.add_line(
                base_x,
                base_y,
                end_x,
                end_y,
                colour,
                thickness=2.0,
            )

    def barb_tally(self, speed_kt):
        rounded = int(round(speed_kt / 5.0)) * 5
        pennants, remainder = divmod(rounded, 50)
        full_barbs, remainder = divmod(remainder, 10)
        half_barb = remainder >= 5
        return pennants, full_barbs, half_barb

    def draw_cloud_radar_cells(
        self,
        draw_list,
        x,
        y,
        size,
        cx,
        cy,
        scale,
        cloud_radar,
        heading,
    ):
        """Shade the ground the radar reports cloud over.

        Cells are binned onto a north-aligned lattice fixed to the ground,
        so each square turns with the map and keeps its place as the
        glider moves. Squares stay large and see-through: sparse cloud
        reads as a faint haze, not a grid of dots. Older samples fade.
        """
        spacing_m = min(
            max(
                cloud_radar.observed_spacing_m
                or CLOUD_RADAR_ASSUMED_SPACING_M,
                CLOUD_RADAR_MIN_DRAW_SPACING_M,
            ),
            CLOUD_RADAR_MAX_DRAW_SPACING_M,
        )
        cosine = math.cos(math.radians(cloud_radar.latitude or 0.0))
        glider_east_m = (
            (cloud_radar.longitude or 0.0)
            * METERS_PER_DEGREE_LATITUDE
            * cosine
        )
        glider_north_m = (
            (cloud_radar.latitude or 0.0) * METERS_PER_DEGREE_LATITUDE
        )
        squares = {}
        in_range = 0

        for cell in cloud_radar.relative_cells(
            self.DIAGNOSTIC_MAP_RANGE_M + spacing_m
        ):
            in_range += 1

            if cell["cloud_ratio"] <= 0.0:
                continue

            key = (
                math.floor((cell["east_m"] + glider_east_m) / spacing_m),
                math.floor((cell["north_m"] + glider_north_m) / spacing_m),
            )
            cover = cell["cloud_ratio"] * (
                1.0 - (0.70 * cell["age_fraction"])
            )
            # Tint only cells raining hard enough to matter (the same
            # threshold the thermal gates use), not any trace of rain.
            wet = (
                cell["precipitation_ratio"] > CLOUD_THERMAL_MAX_PRECIPITATION
            )
            old_cover, old_wet = squares.get(key, (0.0, False))
            squares[key] = (max(old_cover, cover), old_wet or wet)

        half_m = spacing_m / 2.0

        for (i, j), (cover, wet) in squares.items():
            east_m = (i + 0.5) * spacing_m - glider_east_m
            north_m = (j + 0.5) * spacing_m - glider_north_m
            alpha = 0.05 + (0.33 * cover)
            colour = (
                imgui.get_color_u32_rgba(.45, .55, .95, alpha)
                if wet
                else imgui.get_color_u32_rgba(.88, .90, .96, alpha)
            )
            corners = [
                self.map_point(
                    cx,
                    cy,
                    east_m + dx * half_m,
                    north_m + dy * half_m,
                    heading,
                    scale,
                )
                for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
            draw_list.add_quad_filled(
                corners[0][0],
                corners[0][1],
                corners[1][0],
                corners[1][1],
                corners[2][0],
                corners[2][1],
                corners[3][0],
                corners[3][1],
                colour,
            )

        self.cloud_overlay_detail = (
            f"Cloud overlay: {len(cloud_radar.cells)} cached, "
            f"{in_range} in range, {len(squares)} squares."
        )

    def draw_wave_scan_coverage(
        self,
        draw_list,
        x,
        y,
        size,
        cx,
        cy,
        scale,
        wave_map,
        heading,
    ):
        pending = imgui.get_color_u32_rgba(1.0, .55, .12, .28)
        sampled = imgui.get_color_u32_rgba(.58, .62, .68, .14)
        dry = imgui.get_color_u32_rgba(.28, .78, .42, .20)
        aircraft_east_m = wave_map.aircraft_east_m
        aircraft_north_m = wave_map.aircraft_north_m
        for cell in wave_map.scan_visual_cells:
            px, py = self.map_point(
                cx,
                cy,
                cell["east_m"] - aircraft_east_m,
                cell["north_m"] - aircraft_north_m,
                heading,
                scale,
            )
            if x <= px <= x + size and y <= py <= y + size:
                colour = (
                    pending
                    if not cell["attempted"]
                    else dry
                    if cell["valid"]
                    else sampled
                )
                draw_list.add_circle_filled(
                    px,
                    py,
                    1.6,
                    colour,
                    num_segments=6,
                )

    def draw_wave_geometry(
        self,
        draw_list,
        cx,
        cy,
        scale,
        wave_map,
        heading,
        force_backend=None,
    ):
        altitude_factor = getattr(
            wave_map,
            "altitude_factor",
            1.0,
        )
        # Fade whichever of rotor and wave lift/sink the glider is not in.
        in_rotor = bool(getattr(force_backend, "rotor_active", False))
        in_wave = (
            not in_rotor
            and getattr(force_backend, "wave_active_zone_kind", "None")
            in ("Lift", "Sink")
        )
        band_fade = 0.25 if in_rotor else 1.0
        rotor_fade = 0.25 if in_wave else 1.0

        for band in wave_map.wave_bands:
            strength = band.get("strength", 0.0) * altitude_factor * band_fade
            colour = (
                imgui.get_color_u32_rgba(
                    .35,
                    .85,
                    1.0,
                    .08 + .87 * strength,
                )
                if band["kind"] == "Lift"
                else imgui.get_color_u32_rgba(
                    1.0,
                    .45,
                    .45,
                    .08 + .87 * strength,
                )
            )
            self.draw_zone_outline(
                draw_list,
                cx,
                cy,
                band,
                heading,
                scale,
                colour,
                .75 + 2.0 * strength,
            )

        for zone in wave_map.rotor_zones:
            strength = zone.get("strength", 0.0) * altitude_factor
            if in_rotor:
                strength = max(strength, 0.6)
            strength *= rotor_fade
            colour = imgui.get_color_u32_rgba(
                1.0,
                .60,
                .10,
                .10 + .80 * strength,
            )
            self.draw_zone_outline(
                draw_list,
                cx,
                cy,
                zone,
                heading,
                scale,
                colour,
                1.25 + 2.0 * strength,
            )

    def draw_lift_heat(
        self,
        draw_list,
        cx,
        cy,
        scale,
        thermal_map,
        wave_map,
        settings,
        aircraft_state,
        heading,
    ):
        """Net lift as warm colour and net sink as cold blue, one shape.

        Thermals and waves add up as the force backend applies them;
        where there is almost no lift or sink the map stays clear.
        """
        now = time.monotonic()

        if (
            self._lift_cache is None
            or now - self._lift_cache[0] >= self.LIFT_FIELD_REFRESH_SECONDS
        ):
            self._lift_cache = (
                now,
                lift_field(
                    thermal_map,
                    wave_map,
                    settings,
                    getattr(aircraft_state, "agl_m", 0.0),
                    self.LIFT_FIELD_RANGE_M,
                    self.LIFT_FIELD_CELL_M,
                ),
            )

        cell_m = self.LIFT_FIELD_CELL_M
        half = math.ceil(2.0 * self.LIFT_FIELD_RANGE_M / cell_m) / 2.0
        reference_mps = max(0.5, settings.thermal_strength_mps)

        for (column, row), value in self._lift_cache[1].items():
            fraction = value / reference_mps

            if abs(fraction) < self.LIFT_HEAT_MIN_FRACTION:
                continue

            red, green, blue = (
                self.lift_heat_colour(fraction)
                if fraction > 0.0
                else self.SINK_HEAT_COLOUR
            )
            alpha = self.LIFT_HEAT_MAX_ALPHA * min(1.0, abs(fraction)) ** 0.7
            colour = imgui.get_color_u32_rgba(red, green, blue, alpha)
            west = (column - half) * cell_m
            east = west + cell_m
            south = (row - half) * cell_m
            north = south + cell_m
            corners = [
                self.map_point(cx, cy, e, n, heading, scale)
                for e, n in (
                    (west, south),
                    (east, south),
                    (east, north),
                    (west, north),
                )
            ]
            draw_list.add_quad_filled(
                corners[0][0], corners[0][1],
                corners[1][0], corners[1][1],
                corners[2][0], corners[2][1],
                corners[3][0], corners[3][1],
                colour,
            )

    def lift_heat_colour(self, fraction):
        """Yellow for weak lift, orange for a good thermal, red beyond."""
        position = min(1.0, fraction / 1.6)
        stops = self.LIFT_HEAT_COLOURS

        for (start, low), (end, high) in zip(stops, stops[1:]):
            if position <= end:
                mix = (position - start) / (end - start)
                return tuple(a + (b - a) * mix for a, b in zip(low, high))

        return stops[-1][1]

    def draw_thermal_drift_lines(
        self,
        draw_list,
        x,
        y,
        size,
        cx,
        cy,
        scale,
        thermal_map,
        heading,
    ):
        colours = {"Eligible": (.25, .90, .40)}

        for item in thermal_map.candidates:
            if item["status"] != "Eligible" and not self.dev_mode:
                continue

            origin_x, origin_y = self.map_point(
                cx,
                cy,
                item["base_relative_east_m"],
                item["base_relative_north_m"],
                heading,
                scale,
            )
            core_x, core_y = self.map_point(
                cx,
                cy,
                item["relative_east_m"],
                item["relative_north_m"],
                heading,
                scale,
            )

            if (
                not (x <= origin_x <= x + size and y <= origin_y <= y + size)
                and not (x <= core_x <= x + size and y <= core_y <= y + size)
            ):
                continue

            red, green, blue = colours.get(
                item["status"],
                (.75, .30, .30),
            )
            alpha = (
                .1
                + .9
                * item.get("lifecycle_factor", 0.0)
                * self.vertical_factor(item)
            ) * self.THERMAL_DRIFT_LINE_DIM_FACTOR * item.get(
                "fade_factor", 1.0
            )
            colour = imgui.get_color_u32_rgba(
                red,
                green,
                blue,
                alpha,
            )
            draw_list.add_line(
                origin_x,
                origin_y,
                core_x,
                core_y,
                colour,
                thickness=1.0,
            )

    def draw_thermal_candidates(
        self,
        draw_list,
        x,
        y,
        size,
        cx,
        cy,
        scale,
        thermal_map,
        heading,
        label,
    ):
        colours = {"Eligible": (.25, .90, .40)}
        for index, item in enumerate(thermal_map.candidates, 1):
            if item["status"] != "Eligible" and not self.dev_mode:
                continue

            px, py = self.map_point(
                cx,
                cy,
                item["relative_east_m"],
                item["relative_north_m"],
                heading,
                scale,
            )
            red, green, blue = colours.get(
                item["status"],
                (.75, .30, .30),
            )
            alpha = (
                .1
                + .9
                * item.get("lifecycle_factor", 0.0)
                * self.vertical_factor(item)
            ) * item.get("fade_factor", 1.0)
            colour = imgui.get_color_u32_rgba(
                red,
                green,
                blue,
                alpha,
            )
            if x <= px <= x + size and y <= py <= y + size:
                for key, thickness in (
                    ("core_radius_m", 1.5),
                    ("sink_ring_inner_radius_m", 1.0),
                    ("sink_ring_outer_radius_m", 1.0),
                ):
                    radius = item.get(key, 0.0) * scale
                    if radius > 0.0:
                        draw_list.add_circle(
                            px,
                            py,
                            radius,
                            colour,
                            num_segments=32,
                            thickness=thickness,
                        )
                draw_list.add_circle_filled(
                    px,
                    py,
                    3.0 + 4.0 * alpha,
                    colour,
                    num_segments=16,
                )
                draw_list.add_text(
                    px + 8.0,
                    py - 8.0,
                    label,
                    f"T{index}",
                )

    def draw_wave_status(self, wave_map):
        wind = (
            "unavailable"
            if wave_map.wind_to_bearing_degrees is None
            else f"{wave_map.wind_sample_label} "
            f"{wave_map.wind_speed_mps:.1f} m/s wind-to "
            f"{wave_map.wind_to_bearing_degrees:.0f} deg"
        )
        self.wrapped(f"Wave {wave_map.status}: {wind}")
        if not wave_map.regional_sources:
            self.dim(
                "No persistent source yet: complete pending scan dots, "
                "or terrain/wind may not meet the ridge criteria."
            )
        for index, source in enumerate(wave_map.regional_sources, 1):
            state = (
                "fading out"
                if source.get("removing", False)
                else source.get("state", "candidate")
            )
            eligibility = source.get(
                "eligibility_message",
                "awaiting wind assessment",
            )
            self.fields(
                [
                    f"W{index}: {state}",
                    f"ridge {source['bearing_degrees']:.0f} deg",
                    f"bar "
                    f"{source.get('half_length_m', 0.0) * 2.0 / 1000.0:.0f} km",
                    f"strength {source['strength'] * 100:.0f}%",
                ]
            )
            self.dim(eligibility)
        self.dim(wave_map.message)

    def draw_map_background(
        self,
        draw_list,
        x,
        y,
        size,
        cx,
        cy,
        scale,
        grid,
    ):
        draw_list.add_rect_filled(
            x,
            y,
            x + size,
            y + size,
            imgui.get_color_u32_rgba(.07, .10, .14, 1.0),
        )
        draw_list.add_rect(
            x,
            y,
            x + size,
            y + size,
            grid,
            thickness=1.0,
        )
        draw_list.add_line(
            cx,
            y,
            cx,
            y + size,
            grid,
            thickness=1.0,
        )
        draw_list.add_line(
            x,
            cy,
            x + size,
            cy,
            grid,
            thickness=1.0,
        )
        for radius in (1000.0, 2000.0, 3000.0):
            draw_list.add_circle(
                cx,
                cy,
                radius * scale,
                grid,
                num_segments=48,
                thickness=1.0,
            )

    def draw_zone_outline(
        self,
        draw_list,
        cx,
        cy,
        zone,
        heading,
        scale,
        colour,
        thickness,
    ):
        """Wave band/rotor outline: the crest-shaped ribbon when the zone
        carries a shape, the plain oriented box otherwise."""
        shape = zone.get("shape")

        if shape and len(shape) >= 2:
            self.draw_oriented_shape(
                draw_list,
                cx,
                cy,
                zone["center_relative_east_m"],
                zone["center_relative_north_m"],
                zone["bearing_degrees"],
                zone.get("half_width_m", 1.0),
                shape,
                heading,
                scale,
                colour,
                thickness,
            )
            return

        self.draw_oriented_box(
            draw_list,
            cx,
            cy,
            zone["center_relative_east_m"],
            zone["center_relative_north_m"],
            zone["bearing_degrees"],
            zone["half_length_m"],
            zone["half_width_m"],
            heading,
            scale,
            colour,
            thickness,
        )

    def draw_oriented_shape(
        self,
        draw_list,
        cx,
        cy,
        east,
        north,
        bearing,
        half_width,
        shape,
        heading,
        scale,
        colour,
        thickness,
    ):
        """Outline of a shaped zone: ``(along, cross, width_factor)``
        stations in the zone frame, widened by half_width per station --
        the same centreline and widths the force containment uses."""
        along_east, along_north = self.vector_for_bearing(bearing, 1.0)
        cross_east, cross_north = self.vector_for_bearing(
            bearing + 90.0,
            1.0,
        )
        upper = []
        lower = []

        for along, cross, width_factor in shape:
            station_east = east + along_east * along + cross_east * cross
            station_north = (
                north + along_north * along + cross_north * cross
            )
            station_half_width = half_width * max(0.05, width_factor)
            upper.append(
                self.map_point(
                    cx,
                    cy,
                    station_east + cross_east * station_half_width,
                    station_north + cross_north * station_half_width,
                    heading,
                    scale,
                )
            )
            lower.append(
                self.map_point(
                    cx,
                    cy,
                    station_east - cross_east * station_half_width,
                    station_north - cross_north * station_half_width,
                    heading,
                    scale,
                )
            )

        outline = upper + lower[::-1]

        for index, start in enumerate(outline):
            end = outline[(index + 1) % len(outline)]
            draw_list.add_line(
                start[0],
                start[1],
                end[0],
                end[1],
                colour,
                thickness=thickness,
            )

    def draw_oriented_box(
        self,
        draw_list,
        cx,
        cy,
        east,
        north,
        bearing,
        half_length,
        half_width,
        heading,
        scale,
        colour,
        thickness,
    ):
        ae, an = self.vector_for_bearing(bearing, half_length)
        ce, cn = self.vector_for_bearing(
            bearing + 90.0,
            half_width,
        )
        corners = [
            self.map_point(
                cx,
                cy,
                east + ae * along + ce * cross,
                north + an * along + cn * cross,
                heading,
                scale,
            )
            for along, cross in (
                (1, 1),
                (1, -1),
                (-1, -1),
                (-1, 1),
            )
        ]
        for index, start in enumerate(corners):
            end = corners[(index + 1) % len(corners)]
            draw_list.add_line(
                start[0],
                start[1],
                end[0],
                end[1],
                colour,
                thickness=thickness,
            )

    def map_point(self, cx, cy, east, north, heading, scale):
        radians = math.radians(heading)
        return (
            cx
            + (
                east * math.cos(radians)
                - north * math.sin(radians)
            )
            * scale,
            cy
            - (
                north * math.cos(radians)
                + east * math.sin(radians)
            )
            * scale,
        )

    def vector_for_bearing(self, bearing_degrees, distance_m):
        bearing = math.radians(bearing_degrees)
        return (
            distance_m * math.sin(bearing),
            distance_m * math.cos(bearing),
        )

    def heading_relative_vector(
        self,
        bearing_degrees,
        heading_degrees,
        length_px,
    ):
        relative_bearing = bearing_degrees - heading_degrees
        return self.vector_for_bearing(
            relative_bearing,
            length_px,
        )

    def vertical_factor(self, candidate):
        height = candidate.get("thermal_height_agl_m")
        maximum = candidate.get("max_height_agl_m")
        if height is None or maximum is None or height >= maximum:
            return 0.0
        start = maximum * self.THERMAL_TOP_FADE_START_FRACTION
        return (
            1.0
            if height <= start
            else 1.0
            - self.smoothstep(
                (height - start) / (maximum - start)
            )
        )

    def smoothstep(self, value):
        value = max(0.0, min(1.0, value))
        return value * value * (3.0 - 2.0 * value)