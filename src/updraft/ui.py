import math

import imgui

from .constants import (
    CLOUD_RADAR_ASSUMED_SPACING_M,
    CLOUD_RADAR_MAX_DRAW_SPACING_M,
    CLOUD_RADAR_MIN_DRAW_SPACING_M,
    LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
)
from .settings import Settings


class ControlPanel:
    DIAGNOSTIC_MAP_SIZE_PX = 444.0
    DIAGNOSTIC_MAP_RANGE_M = 4000.0
    CLOUD_OVERLAY_BLOCK_PX = 6.0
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

    def __init__(self):
        self.show_calibration = False
        self.render_cloud_stack = False
        self.cloud_overlay_detail = "Cloud overlay: not drawn yet."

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
        heading = float(
            getattr(aircraft_state, "true_heading_degrees", 0.0)
        ) % 360.0
        self.draw_diagnostic_map(
            thermal_map,
            wave_map,
            cloud_radar,
            heading,
        )

        imgui.separator()

        if imgui.collapsing_header("Settings")[0]:
            self.draw_settings(
                settings,
                force_backend,
                thermal_map,
                cloud_radar,
                weather_state,
                status_text,
                settings_message,
                on_reset_settings,
                on_save_settings,
                on_load_settings,
            )

        if imgui.collapsing_header("Debug")[0]:
            self.draw_debug(
                thermal_map,
                wave_map,
                force_backend,
                lenticular_cloud_renderer,
            )

    def draw_settings(
        self,
        settings,
        force_backend,
        thermal_map,
        cloud_radar,
        weather_state,
        status_text,
        settings_message,
        on_reset_settings,
        on_save_settings,
        on_load_settings,
    ):
        if imgui.button("Reset settings"):
            on_reset_settings()
        imgui.same_line()
        if imgui.button("Save settings"):
            on_save_settings()
        imgui.same_line()
        if imgui.button("Load settings"):
            on_load_settings()
        imgui.separator()

        imgui.text("Thermal Controls")
        _, settings.master_enabled = imgui.checkbox(
            "Master enable",
            settings.master_enabled,
        )
        _, settings.thermals_enabled = imgui.checkbox(
            "Enable candidate thermal force",
            settings.thermals_enabled,
        )
        _, settings.thermal_strength_mps = imgui.slider_float(
            "Core lift maximum",
            settings.thermal_strength_mps,
            Settings.THERMAL_STRENGTH_MIN_MPS,
            Settings.THERMAL_STRENGTH_MAX_MPS,
            "%.1f m/s",
        )
        _, settings.thermal_placement_bias_enabled = imgui.checkbox(
            "Terrain and solar placement bias",
            settings.thermal_placement_bias_enabled,
        )
        settings.thermal_gate_mode = "automatic"

        _, settings.cloud_thermals_enabled = imgui.checkbox(
            "Place thermals under detected cumulus",
            settings.cloud_thermals_enabled,
        )
        imgui.text_disabled(
            "Uses X-Plane's weather radar to find real cumulus and roots a "
            "thermal under it. Falls back to terrain placement on blue days."
        )
        _, settings.cloud_thermal_strength_multiplier = imgui.slider_float(
            "Cloud thermal strength",
            settings.cloud_thermal_strength_multiplier,
            1.0,
            2.5,
            "%.2fx",
        )
        imgui.text_disabled(
            "How much stronger a cloud-marked thermal is than a blue one."
        )
        _, settings.cloud_thermal_frequency = imgui.slider_float(
            "Working clouds",
            settings.cloud_thermal_frequency,
            0.0,
            1.0,
            "%.2f",
        )
        imgui.text_disabled(
            "Share of suitable clouds that actually carry lift. Below 1.0 "
            "leaves dead clouds in the sky, as a real field does."
        )
        _, settings.cloud_thermal_storms_enabled = imgui.checkbox(
            "Model thunderstorms",
            settings.cloud_thermal_storms_enabled,
        )
        imgui.text_disabled(
            "Cumulonimbus gives violent lift ringed by violent sink. "
            "Off means no lift under a thunderstorm at all."
        )
        imgui.text_disabled(cloud_radar.message)
        imgui.text_disabled(self.cloud_overlay_detail)
        self.draw_cloud_layers(weather_state)
        imgui.text_disabled(thermal_map.regime_detail)

        imgui.separator()
        imgui.text("Wave Controls")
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
        _, settings.wave_rotor_enabled = imgui.checkbox(
            "Enable first-wave rotor sink zone",
            settings.wave_rotor_enabled,
        )
        _, settings.wave_rotor_strength_fraction = imgui.slider_float(
            "Sink fraction",
            settings.wave_rotor_strength_fraction,
            0.0,
            1.0,
            "%.2f",
        )

        imgui.separator()
        imgui.text("Lenticular Clouds")
        _, settings.lenticular_clouds_enabled = imgui.checkbox(
            "Show clouds for eligible lee waves",
            settings.lenticular_clouds_enabled,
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

    def draw_cloud_layers(self, weather_state):
        """What X-Plane reports, so cloud gating can be judged against it."""
        layers = getattr(weather_state, "cloud_layers", None) or []

        if not layers:
            imgui.text_disabled("Reported cloud layers: none.")
            return

        imgui.text_disabled("Reported cloud layers:")

        for layer in layers:
            base_msl_m = layer.get("base_msl_m")
            top_msl_m = layer.get("top_msl_m")
            extent = (
                f"{base_msl_m:.0f}-{top_msl_m:.0f} m MSL"
                if base_msl_m is not None and top_msl_m is not None
                else "extent unknown"
            )
            imgui.text_disabled(
                f"   {layer.get('type', 'Unknown')} "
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
        imgui.text_colored(force_backend.message, *colour)
        imgui.text(
            f"Applied thermal: normal "
            f"{force_backend.last_normal_force_n:+.0f} N | axial "
            f"{force_backend.last_axial_force_n:+.0f} N | roll "
            f"{force_backend.last_roll_moment_nm:+.0f} Nm"
        )
        if force_backend.active_candidate_key is not None:
            imgui.text(
                f"Active {force_backend.active_effect}: "
                f"{force_backend.active_candidate_key} | profile "
                f"{force_backend.active_candidate_strength_mps:+.2f} m/s"
            )

        imgui.separator()
        imgui.text(
            f"Applied wave: normal "
            f"{force_backend.last_wave_normal_force_n:+.0f} N | axial "
            f"{force_backend.last_wave_axial_force_n:+.0f} N"
        )
        if force_backend.wave_active_zone_kind != "None":
            imgui.text(
                f"Active wave zone: "
                f"{force_backend.wave_active_zone_kind} | profile "
                f"{force_backend.wave_active_strength_mps:+.2f} m/s"
            )

        imgui.separator()
        imgui.text(
            f"Wave altitude factor: "
            f"{wave_map.altitude_factor * 100:.0f}%"
        )
        imgui.text(
            "Wave scan: dim orange dots pending, dim grey dots sampled, "
            "dim green dots sampled dry terrain"
        )
        imgui.text(
            "Lee wave: white wind barb (wind-from, knots), blue lift, "
            "red sink, orange rotor sink; opacity = smoothed source "
            "strength x glider altitude factor"
        )
        self.draw_wave_status(wave_map)
        imgui.separator()
        for index, item in enumerate(thermal_map.candidates, 1):
            imgui.text(
                f"T{index}: {item['status']} — "
                f"{item.get('lifecycle_phase', 'Unknown')} "
                f"{item.get('lifecycle_factor', 0.0) * 100:.0f}% | "
                f"placement {item.get('placement_quality', 1.0):.2f}x"
            )
            imgui.text_disabled(
                item.get(
                    "placement_detail",
                    "Awaiting terrain assessment",
                )
            )
        imgui.text_disabled(thermal_map.message)
        imgui.separator()
        _, self.render_cloud_stack = imgui.checkbox(
            "Render cloud stack for visual inspection",
            self.render_cloud_stack,
        )
        if self.render_cloud_stack and lenticular_cloud_renderer is not None:
            imgui.text_disabled(lenticular_cloud_renderer.message)
            for filename, altitude_msl_m in lenticular_cloud_renderer.stack_layout:
                imgui.text_disabled(
                    f"  {filename} — {altitude_msl_m:.0f} m MSL"
                )
            secondary_layout = getattr(
                lenticular_cloud_renderer,
                "secondary_stack_layout",
                (),
            )
            if secondary_layout:
                imgui.text_disabled(
                    f"Secondary stack "
                    f"(+{LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M:.0f} m E):"
                )
                for filename, altitude_msl_m in secondary_layout:
                    imgui.text_disabled(
                        f"  {filename} — {altitude_msl_m:.0f} m MSL"
                    )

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
        imgui.text("Climb safety limiter — always active")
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
    ):
        x, y = imgui.get_cursor_screen_pos()
        size = self.DIAGNOSTIC_MAP_SIZE_PX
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
        self.draw_wave_geometry(
            draw_list,
            cx,
            cy,
            scale,
            wave_map,
            heading,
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
        """Shade the ground the radar reports cloud over, as one picture.

        Each radar point stands for a cell of ground. They are painted
        into screen-aligned blocks, so neighbouring cells join into a
        cloud shape instead of showing as a grid of separate squares.
        Older samples fade, so a stale picture looks stale rather than
        reading as clear sky.
        """
        spacing_m = min(
            max(
                cloud_radar.observed_spacing_m
                or CLOUD_RADAR_ASSUMED_SPACING_M,
                CLOUD_RADAR_MIN_DRAW_SPACING_M,
            ),
            CLOUD_RADAR_MAX_DRAW_SPACING_M,
        )
        half_px = spacing_m * scale / 2.0
        block_px = self.CLOUD_OVERLAY_BLOCK_PX
        blocks_per_side = int(math.ceil(size / block_px))
        blocks = {}
        in_range = 0

        for cell in cloud_radar.relative_cells(
            self.DIAGNOSTIC_MAP_RANGE_M + spacing_m
        ):
            in_range += 1

            if cell["cloud_ratio"] <= 0.0:
                continue

            px, py = self.map_point(
                cx,
                cy,
                cell["east_m"],
                cell["north_m"],
                heading,
                scale,
            )
            cover = cell["cloud_ratio"] * (
                1.0 - (0.70 * cell["age_fraction"])
            )
            wet = cell["precipitation_ratio"] > 0.0
            first_i = max(0, int((px - half_px - x) // block_px))
            last_i = min(
                blocks_per_side - 1,
                int((px + half_px - x) // block_px),
            )
            first_j = max(0, int((py - half_px - y) // block_px))
            last_j = min(
                blocks_per_side - 1,
                int((py + half_px - y) // block_px),
            )

            for i in range(first_i, last_i + 1):
                for j in range(first_j, last_j + 1):
                    old_cover, old_wet = blocks.get((i, j), (0.0, False))
                    blocks[(i, j)] = (
                        max(old_cover, cover),
                        old_wet or wet,
                    )

        rows = {}

        for (i, j), (cover, wet) in blocks.items():
            # Steps of an eighth, so neighbouring blocks can share one rect.
            rows.setdefault(j, []).append((i, round(cover * 8.0) / 8.0, wet))

        rects = 0

        for j, row in rows.items():
            row.sort()
            top = y + (j * block_px)
            bottom = min(top + block_px, y + size)
            start, previous, level, wet = row[0][0], row[0][0], row[0][1], row[0][2]

            for i, cover, is_wet in row[1:] + [(None, None, None)]:
                if i == previous + 1 and cover == level and is_wet == wet:
                    previous = i
                    continue

                # A floor, so a thin cloud is visible at all.
                alpha = 0.12 + (0.28 * level)
                colour = (
                    imgui.get_color_u32_rgba(.45, .55, .95, alpha)
                    if wet
                    else imgui.get_color_u32_rgba(.88, .90, .96, alpha)
                )
                draw_list.add_rect_filled(
                    x + (start * block_px),
                    top,
                    min(x + ((previous + 1) * block_px), x + size),
                    bottom,
                    colour,
                )
                rects += 1
                start, previous, level, wet = i, i, cover, is_wet

        self.cloud_overlay_detail = (
            f"Cloud overlay: {len(cloud_radar.cells)} cached, "
            f"{in_range} in range, {len(blocks)} blocks in {rects} rects."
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
    ):
        altitude_factor = getattr(
            wave_map,
            "altitude_factor",
            1.0,
        )

        for band in wave_map.wave_bands:
            strength = band.get("strength", 0.0) * altitude_factor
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
            self.draw_oriented_box(
                draw_list,
                cx,
                cy,
                band["center_relative_east_m"],
                band["center_relative_north_m"],
                band["bearing_degrees"],
                band["half_length_m"],
                band["half_width_m"],
                heading,
                scale,
                colour,
                .75 + 2.0 * strength,
            )

        if wave_map.rotor_zone is not None:
            zone = wave_map.rotor_zone
            strength = zone.get("strength", 0.0) * altitude_factor
            colour = imgui.get_color_u32_rgba(
                1.0,
                .60,
                .10,
                .10 + .80 * strength,
            )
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
                1.25 + 2.0 * strength,
            )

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
            ) * self.THERMAL_DRIFT_LINE_DIM_FACTOR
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
            )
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
        imgui.text(f"Wave {wave_map.status}: {wind}")
        if not wave_map.regional_sources:
            imgui.text_disabled(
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
            imgui.text(
                f"W{index}: {state} | ridge "
                f"{source['bearing_degrees']:.0f} deg | bar "
                f"{source.get('half_length_m', 0.0) * 2.0 / 1000.0:.0f} km | "
                f"strength {source['strength'] * 100:.0f}% | {eligibility}"
            )
        imgui.text_disabled(wave_map.message)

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