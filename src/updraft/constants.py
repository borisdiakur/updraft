MPS_TO_KNOTS = 1.94384
METERS_PER_NAUTICAL_MILE = 1852.0
METERS_PER_DEGREE_LATITUDE = 111320.0

SETTINGS_SCHEMA_VERSION = 1
SETTINGS_FILENAME = "Updraft_settings.json"

AIRCRAFT_UPDATE_INTERVAL_SECONDS = 0.25
ENVIRONMENT_SAMPLE_INTERVAL_SECONDS = 1.0
NEARBY_WEATHER_SAMPLE_DISTANCE_NM = 1.0
SURFACE_WIND_SAMPLE_AGL_M = 10.0
RIDGE_TOP_PROXY_AGL_M = 1000.0
WAVE_WIND_HISTORY_SECONDS = 30.0
WAVE_WIND_MIN_HISTORY_SECONDS = 20.0
WAVE_WIND_MAX_SPEED_RANGE_MPS = 4.0
WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES = 20.0
# Steadiness ignores this share of the most extreme wind samples at each
# end of the window, so a single gust, ridge crossing or weather reload
# cannot close the gate on its own. The gate only opens with enough
# samples for the trimmed spread to mean something.
WAVE_WIND_ROBUST_FRACTION = 0.10
WAVE_WIND_ROBUST_MIN_SAMPLES = 8
# A jump this large between two one-second samples is a weather reload or
# a reposition, not a wind trend, so the history restarts instead of
# complaining about gusty wind.
WAVE_WIND_JUMP_SPEED_MPS = 6.0
WAVE_WIND_JUMP_DIRECTION_DEGREES = 45.0
# A ridge reference must move this much before its wind history restarts.
# The altitude tolerance matches the terrain crest band, so ordinary
# re-detection noise does not look like a different ridge.
WAVE_WIND_REFERENCE_ALTITUDE_TOLERANCE_M = 300.0
WAVE_WIND_REFERENCE_DISTANCE_TOLERANCE_M = 1000.0
# A bad or missing weather report is tolerated this long before the wave
# data is thrown away. One missed query used to stop wave lift for the
# whole 30 s wind window.
WEATHER_SAMPLE_FAILURE_GRACE_SECONDS = 3.0
# A gate that is already open keeps applying lift until a new reason to
# close has lasted this long. This stops a single precipitation sample or
# an outlier in the wind window from flashing the wave on and off.
WAVE_ENVIRONMENT_CONFIRM_SECONDS = 4.0

TERRAIN_GRID_HALF_SIZE = 1
TERRAIN_GRID_SPACING_M = 250.0
TERRAIN_GRID_RECENTER_DISTANCE_M = 250.0

PLUGIN_NAME = "Updraft"
PLUGIN_SIGNATURE = "de.borisdiakur.updraft"
PLUGIN_DESCRIPTION = "Thermal and mountain lee-wave soaring assistance for X-Plane 12"

THERMAL_OVERCAST_COVERAGE_PERCENT = 70.0
THERMAL_MIN_SUN_ELEVATION_DEGREES = 5.0
# Surface heating grows with sun height and with the ground temperature.
# Thermals reach full strength at the first value of each; the sun factor
# is zero at the minimum elevation, the temperature factor never drops
# below its floor.
THERMAL_SUN_FULL_ELEVATION_DEGREES = 40.0
THERMAL_TEMPERATURE_FULL_C = 25.0
THERMAL_TEMPERATURE_NONE_C = 0.0
THERMAL_TEMPERATURE_MIN_FACTOR = 0.2
THERMAL_ATMOSPHERE_LAPSE_C_PER_M = 0.0065
# Share of sunlight left after cloud cover. Thermals are unaffected
# above the first value and stop at the second; cirrus passes most light.
THERMAL_SKY_FULL_TRANSMISSION = 0.5
THERMAL_SKY_BLOCKED_TRANSMISSION = 0.15
THERMAL_SKY_CIRRUS_BLOCKING = 0.25
THERMAL_DRIFT_REFERENCE_CLIMB_MPS = 2.0
THERMAL_DRIFT_MAX_TRANSPORT_SECONDS = 180.0
THERMAL_DRIFT_MAX_DISTANCE_M = 1500.0
THERMAL_LIFECYCLE_GROW_SECONDS = 180.0
THERMAL_LIFECYCLE_MATURE_SECONDS = 600.0
THERMAL_LIFECYCLE_DECAY_SECONDS = 180.0
THERMAL_LIFECYCLE_DORMANT_SECONDS = 240.0

# A cumulus carries one lifecycle for all thermals beneath it. X-Plane
# clouds never change visibly, so a dormant cloud keeps a floor of lift.
CLOUD_LIFECYCLE_GROW_SECONDS = 300.0
CLOUD_LIFECYCLE_MATURE_SECONDS = 1200.0
CLOUD_LIFECYCLE_DECAY_SECONDS = 300.0
CLOUD_LIFECYCLE_DORMANT_SECONDS = 180.0
CLOUD_LIFECYCLE_DORMANT_FLOOR = 0.25
# How far a single thermal under a cloud may pulse below the cloud's level.
CLOUD_LIFECYCLE_PULSE_DEPTH = 0.25

# Cloud shadow cools the ground; thermals thin out there and in the
# cooled trail behind the shadow.
CLOUD_SHADE_RECOVERY_SECONDS = 600.0
CLOUD_SHADE_LAG_SAMPLES = 3
CLOUD_SHADE_MAX_OFFSET_M = 5000.0
CLOUD_SHADE_MIN_ELEVATION_DEGREES = 10.0
CLOUD_SHADE_FULL_OPACITY_DEPTH_M = 800.0
CLOUD_SHADE_MAX_SUPPRESSION = 0.85
# Thermals favour the windward edge of a cloud once the wind is strong:
# none below the first speed, full bias at the second.
CLOUD_WINDWARD_MIN_WIND_MPS = 3.0
CLOUD_WINDWARD_FULL_WIND_MPS = 10.0
CLOUD_WINDWARD_PROBE_DISTANCE_M = 900.0
CLOUD_WINDWARD_BIAS = 0.5

STANDARD_GRAVITY_MPS2 = 9.80665
THERMAL_FORCE_MINIMUM_AIRSPEED_MPS = 15.0
THERMAL_FORCE_FALLBACK_MASS_KG = 500.0

THERMAL_CORE_RADIUS_MIN_M = 180.0
THERMAL_CORE_RADIUS_MAX_M = 350.0
THERMAL_SINK_RING_INNER_RADIUS_MULTIPLIER = 1.35
THERMAL_SINK_RING_OUTER_RADIUS_MULTIPLIER = 2.25
THERMAL_MAX_HEIGHT_AGL_M = 2200.0
THERMAL_TOP_FADE_START_FRACTION = 0.85

THERMAL_MICROCLIMATE_FINE_SCALE_M = 800.0
THERMAL_MICROCLIMATE_MID_SCALE_M = 2400.0
THERMAL_MICROCLIMATE_COARSE_SCALE_M = 6400.0
THERMAL_MICROCLIMATE_FINE_WEIGHT = 0.08
THERMAL_MICROCLIMATE_MID_WEIGHT = 0.14
THERMAL_MICROCLIMATE_COARSE_WEIGHT = 0.06
THERMAL_MICROCLIMATE_MIN_FACTOR = 0.75
THERMAL_MICROCLIMATE_MAX_FACTOR = 1.22
THERMAL_MICROCLIMATE_FINE_WIND_REDUCTION_MPS = 8.0
THERMAL_CANDIDATE_RETENTION_MARGIN_M = 1200.0
# A candidate that stops being selected, crosses retention, or loses its
# regime/rain footing fades out over this long instead of vanishing in
# one tick while the glider can still see it. Lifecycle decay and the
# environment gate still apply on top of the fade.
THERMAL_CANDIDATE_FADE_SECONDS = 12.0
# The environment gate (rain on the airframe, overcast, missing weather
# or sun data) used to flip every candidate's status in one tick, so a
# single 1 s weather sample vanishing and returning thermals at full
# strength. A rejection now has to persist for the confirm window, and
# the shared environment factor then eases to zero (and back) over the
# fade instead: thermals die and return over seconds, not in a tick.
# The status only reads "Rejected" once the factor has reached zero.
THERMAL_ENVIRONMENT_CONFIRM_SECONDS = 4.0
THERMAL_ENVIRONMENT_FADE_SECONDS = 12.0
# Placement quality (cloud shade, cloud vigour) is re-measured every few
# seconds from radar samples that arrive and expire; easing the applied
# value toward the measured target (see `_update_drifted_positions`)
# stops one shade sample from cutting a thermal's strength in a step.
THERMAL_PLACEMENT_TRANSITION_SECONDS = 10.0
# Core/sink radii and the thermal top are likewise re-measured at every
# cloud re-derive (and the top at every weather sample for terrain
# thermals). Carrying the old values over and easing toward the new
# measurements stops a radius shrinking past the glider (lift flipping
# to sink in a tick) or a ceiling dropping below it between re-derives.
THERMAL_GEOMETRY_TRANSITION_SECONDS = 8.0

CLOUD_RADAR_XPLANE_HOST = "127.0.0.1"
CLOUD_RADAR_XPLANE_PORT = 49000
CLOUD_RADAR_REQUEST_POINTS = 8
CLOUD_RADAR_REQUEST_RETRY_SECONDS = 5.0
CLOUD_RADAR_CACHE_MAX_AGE_SECONDS = 600.0
CLOUD_RADAR_RETENTION_M = 12000.0
CLOUD_RADAR_KEY_DECIMALS = 4
CLOUD_RADAR_ASSUMED_SPACING_M = 1500.0
CLOUD_RADAR_SAMPLE_NEAREST = 4
CLOUD_RADAR_MAX_SAMPLE_DISTANCE_M = 2500.0
CLOUD_RADAR_SAMPLE_WEIGHT_FLOOR_M = 250.0
CLOUD_RADAR_BUCKET_DEGREES = 0.011
CLOUD_RADAR_MERGE_SPACING_FRACTION = 0.35
CLOUD_RADAR_MERGE_DISTANCE_M = 250.0
CLOUD_RADAR_MERGE_DISTANCE_MIN_M = 150.0
CLOUD_RADAR_MERGE_DISTANCE_MAX_M = 600.0
CLOUD_RADAR_MAX_CELLS = 800
CLOUD_RADAR_TRIM_SLACK_CELLS = 64
CLOUD_RADAR_MAINTENANCE_INTERVAL_SECONDS = 1.0
CLOUD_RADAR_MAX_POINTS_PER_TICK = 400
CLOUD_RADAR_SPACING_SAMPLES = 48
CLOUD_RADAR_MIN_DRAW_SPACING_M = 1000.0
CLOUD_RADAR_MAX_DRAW_SPACING_M = 4000.0

CLOUD_THERMAL_MIN_COVER = 0.05
CLOUD_THERMAL_MAX_COVER = 0.97
CLOUD_THERMAL_MIN_BASE_AGL_M = 250.0
CLOUD_THERMAL_MIN_DEPTH_M = 80.0
CLOUD_THERMAL_MAX_DEPTH_M = 5000.0
# The one precipitation threshold for the thermal gates: radar cell
# ratio (cloud thermals) and precipitation-on-aircraft ratio (thermal
# gate) both compare against this. (The wave gate has no precipitation
# check at all: lee waves coexist with rain and snow.) A separate 0.05
# threshold on the on-aircraft ratio falsely reported rain in skies the
# radar correctly judged dry.
CLOUD_THERMAL_MAX_PRECIPITATION = 0.35
# Surface heating lifts air to about 125 m per degree of temperature
# minus dewpoint; cloud far above that, or above a few km, is not fed
# from the surface. Lift fades between the full and none heights.
CLOUD_THERMAL_BASE_FULL_AGL_M = 2500.0
CLOUD_THERMAL_BASE_NONE_AGL_M = 4000.0
CLOUD_THERMAL_LCL_MARGIN_M = 500.0
CLOUD_THERMAL_LCL_FADE_M = 1500.0
CLOUD_THERMAL_LCL_MIN_FACTOR = 0.4
# RADR carries no cloud type and getWeatherAtLocation carries no
# position, so a cell is matched to the reported layer whose altitude
# band it overlaps. The margin absorbs the disagreement between them.
CLOUD_THERMAL_LAYER_MATCH_MARGIN_M = 600.0
# A thunderstorm: violent lift beside violent sink, and deeper than any
# working cumulus.
CLOUD_THERMAL_STORM_MAX_DEPTH_M = 14000.0
CLOUD_THERMAL_STORM_VIGOUR_FACTOR = 1.35
CLOUD_THERMAL_STORM_SINK_FRACTION = 1.10
CLOUD_THERMAL_STORM_SINK_RING_OUTER_MULTIPLIER = 2.60
CLOUD_THERMAL_STRONG_DEPTH_M = 1800.0
# Inside a cloud, lift grows as sqrt(1 + height above base / scale):
# the updraft of a parcel with constant buoyancy. A smaller scale
# means stronger buoyancy, so storms gain lift faster. The cap keeps
# the lift of a very deep cloud flyable.
CLOUD_THERMAL_IN_CLOUD_LIFT_SCALE_HEIGHT_M = 1500.0
CLOUD_THERMAL_STORM_IN_CLOUD_LIFT_SCALE_HEIGHT_M = 500.0
CLOUD_THERMAL_IN_CLOUD_LIFT_MAX_FACTOR = 2.5
CLOUD_THERMAL_FULL_CELL_COVER = 0.60
CLOUD_THERMAL_PLACEMENT_SPACING_M = 300.0
CLOUD_THERMAL_PLACEMENT_RADIUS_M = 2600.0
CLOUD_THERMAL_PLACEMENT_JITTER = 0.45
CLOUD_THERMAL_REDERIVE_DISTANCE_M = 1200.0
CLOUD_THERMAL_REDERIVE_INTERVAL_SECONDS = 5.0
CLOUD_THERMAL_MINIMUM_SPACING_M = 330.0
# Cores overlap on the placement grid, so the share of a cloud's
# footprint they cover rises as 1 - exp(-rate * keep chance). Fitted
# by simulating a cloud at keep chances from 0.1 to 1.
CLOUD_THERMAL_COVERAGE_RATE = 5.0
CLOUD_THERMAL_SOURCE_HOLD_SECONDS = 8.0
CLOUD_THERMAL_CORE_RADIUS_MIN_M = 320.0
CLOUD_THERMAL_CORE_RADIUS_MAX_M = 700.0
CLOUD_THERMAL_CORE_EDGE_FADE_FRACTION = 0.80
CLOUD_THERMAL_SINK_RING_INNER_MULTIPLIER = 1.15
CLOUD_THERMAL_SINK_RING_OUTER_MULTIPLIER = 1.70
CLOUD_THERMAL_MAX_CORES = 400
CLOUD_THERMAL_MIN_VIGOUR = 0.60
CLOUD_THERMAL_MAX_VIGOUR = 1.40
# How much a cloud of each reported type is worth as a thermal source.
# X-Plane reports only cirrus, stratus, cumulus and cumulonimbus, so
# broken low convective cloud - stratocumulus in the real sky - arrives
# labelled stratus and must not be refused outright.
CLOUD_THERMAL_TYPE_FACTOR_UNCLASSIFIED = 0.85
CLOUD_THERMAL_TYPE_FACTOR_STRATUS_MAX = 0.50
# Stratus counts only where it looks convective rather than layered.
CLOUD_THERMAL_STRATUS_MIN_BASE_AGL_M = 600.0
CLOUD_THERMAL_STRATUS_MIN_DEPTH_M = 400.0
# Stratus is worth most while scattered and nothing once overcast,
# fading between here and THERMAL_OVERCAST_COVERAGE_PERCENT. That one
# threshold now means overcast everywhere; a second, higher one used to
# let the cloud regime place thermals that the environment gate then
# rejected.
CLOUD_THERMAL_STRATUS_SCATTERED_COVERAGE_PERCENT = 40.0

WAVE_REGIONAL_HALF_SIZE_CELLS = 20
WAVE_REGIONAL_SPACING_M = 500.0
WAVE_REGIONAL_PROBES_PER_TICK = 6
# A probe can miss while scenery is still loading. Retry the cell on the
# next pass instead of writing it off as "no terrain" forever.
WAVE_REGIONAL_PROBE_MAX_ATTEMPTS = 3
# How far a source's crest may be from the glider before it expires.
# Must cover the whole train: six bands at the maximum spacing reach
# 30 km downwind of the crest, so 25 km expired established sources
# under a glider riding the far bands.
WAVE_REGIONAL_RETENTION_M = 45000.0
WAVE_MAX_SOURCES = 3
# A crest is a line, so the same ridge keeps being the same source
# however far the scanned window slides along it. Matching on centroid
# distance alone lost the source when flying along a long ridge, and the
# lenticular clouds went with it.
WAVE_SOURCE_CROSS_CREST_MATCH_M = 1600.0
WAVE_SOURCE_ALONG_CREST_MATCH_M = 20000.0
WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES = 25.0
WAVE_SOURCE_FOOTPRINT_ALONG_RIDGE_M = 4800.0
WAVE_SOURCE_FOOTPRINT_CROSS_RIDGE_M = 700.0
WAVE_BAND_MERGE_AXIS_DIFFERENCE_DEGREES = 35.0
WAVE_BAND_MERGE_ALONG_MARGIN_M = 1200.0
WAVE_BAND_MERGE_CROSS_MARGIN_M = 900.0

# Source lifecycle: terrain scanning is deliberately allowed to be noisy,
# while cloud-facing geometry changes only after sustained evidence.
WAVE_SOURCE_POSITION_TRANSITION_SECONDS = 25.0
WAVE_SOURCE_BEARING_TRANSITION_SECONDS = 37.5
WAVE_SOURCE_REPLACEMENT_CROSSFADE_SECONDS = 45.0
WAVE_SOURCE_PROMOTION_CONFIDENCE = 0.75
WAVE_SOURCE_PROMOTION_SECONDS = 12.0
WAVE_SOURCE_CONFIDENCE_RISE_PER_SECOND = 0.12
WAVE_SOURCE_CONFIDENCE_FALL_PER_SECOND = 0.04
# An established (active) source is sticky: detection churn (a wind
# veer re-partitioning crest lines, the scan window sliding) must not
# kill a wave the pilot is flying toward. Observable misses now have
# to accumulate this long before fading begins, and misses while the
# crest is outside the scanned window do not count at all (see
# WaveMap._source_observable). Candidates still die on confidence.
WAVE_SOURCE_MISSING_GRACE_SECONDS = 120.0
WAVE_SOURCE_INELIGIBLE_GRACE_SECONDS = 15.0
# On top of the base ineligible grace, an established source whose
# environment gate is open gets this much extra hold per unit of its
# current render strength (up to +90 s at full strength) before it
# fades. A closed environment gate (storms, unsteady wind) keeps only
# the base grace, so genuinely bad weather still shuts a wave down.
WAVE_SOURCE_INELIGIBLE_ESTABLISHED_GRACE_SECONDS = 90.0
WAVE_SOURCE_RENDER_FADE_OUT_SECONDS = 20.0
WAVE_SOURCE_RENDER_FADE_IN_SECONDS = 8.0
WAVE_SOURCE_RELOCATION_DISTANCE_M = 1500.0
WAVE_SOURCE_RELOCATION_CONFIRM_SECONDS = 30.0
WAVE_SOURCE_MAX_TARGET_SHIFT_M = 750.0
WAVE_SOURCE_MAX_TARGET_TURN_DEGREES = 10.0

WAVE_MIN_CREST_DROP_M = 60.0
WAVE_MIN_CREST_POINTS = 6
WAVE_MIN_CONTIGUOUS_RIDGE_SPAN_M = 1500.0
WAVE_CREST_ELEVATION_BAND_M = 300.0
WAVE_CREST_UPWIND_TOLERANCE_M = 50.0
WAVE_CREST_BAND_RELIEF_FRACTION = 0.5
WAVE_CREST_MAX_GAP_ROWS = 4
WAVE_LEE_PROFILE_CELLS = 8
WAVE_CREST_LINE_MAX_ALONG_WIND_GAP_M = 3000.0
WAVE_CREST_CANDIDATES_PER_LINE = 6
WAVE_CREST_CANDIDATE_SEPARATION_M = 2000.0
WAVE_CREST_CHAIN_DRIFT_PENALTY_M = 30.0
WAVE_CREST_SHADOW_M = 6000.0
WAVE_REPOSITION_JUMP_M = 2000.0
WAVE_REPOSITION_GRACE_SECONDS = 60.0
# Strength and eligibility use the wind component across the ridge
# (total wind times sin of the crosswind angle): none at the minimum,
# full at the strong value.
WAVE_MIN_CROSSWIND_MPS = 7.7
WAVE_MIN_CROSSWIND_ANGLE_DEGREES = 60.0
# Hysteresis for source wind eligibility: establishing eligibility
# needs the values above, but an already-eligible source keeps it
# until the wind falls to these lower values. Without the band, wind
# samples oscillating around a threshold flap eligibility (and with
# it the explainer's reason) every few seconds.
WAVE_MIN_CROSSWIND_MPS_DROP = 6.2
WAVE_MIN_CROSSWIND_ANGLE_DROP_DEGREES = 52.0
WAVE_STRONG_CROSSWIND_MPS = 25.0
WAVE_STRONG_RELIEF_M = 600.0
WAVE_SPAN_STRENGTH_FLOOR = 0.6
WAVE_GROUP_MAX_GAP_M = 6000.0
WAVE_GROUP_MAX_CROSS_M = 5000.0
WAVE_PRIMARY_DECAY_FACTOR = 0.72
# A downstream crest near a whole wavelength from an upwind crest is
# re-forced by the incoming wave (see WaveMap._upstream_reinforcement):
# the decayed upstream contribution is added to the downstream train.
# Capping the total at the single-ridge envelope keeps re-forcing
# inside the force range the settings were tuned for.
WAVE_REINFORCED_STRENGTH_MAX = 1.0
WAVE_MAX_CONVECTIVE_CLIMB_MPS = 2.5
# Low-level wave envelope: this share near the ground (where X-Plane's
# own ridge lift also acts), then a smoothstep ramp from
# WAVE_ALTITUDE_MINIMUM_AGL_M to full strength. The floor is applied with
# max(), so the envelope stays monotonic.
WAVE_ALTITUDE_MINIMUM_AGL_M = 150.0
WAVE_ALTITUDE_GROUND_FLOOR = 0.20
WAVE_ALTITUDE_FULL_STRENGTH_AGL_M = 750.0
WAVE_ALTITUDE_TOP_FADE_START_MSL_M = 8000.0
WAVE_ALTITUDE_TOP_M = 12000.0
WAVE_BAND_COUNT = 6
WAVE_BAND_SPACING_MIN_M = 2500.0
WAVE_BAND_SPACING_MAX_M = 5000.0
# Band centres sit at multiples of the spacing, so a wind change would
# otherwise teleport the far bands by kilometres in one tick. The spacing
# used for geometry eases toward the wind-derived value over this time.
WAVE_BAND_SPACING_TRANSITION_SECONDS = 8.0
# Band centres sit downwind of the crest along the wind, so a wind
# direction jump (a weather-region step, or the sampler switching
# between the ridge reference, the ridge proxy and the aircraft wind)
# would otherwise teleport every band in one tick. The bearing used
# for geometry eases toward the sampled wind over this long, like the
# spacing above; eligibility and detection keep the raw sampled wind.
WAVE_GEOMETRY_WIND_TRANSITION_SECONDS = 8.0
# Emitted bands/rotors are rebuilt from scratch each tick, so a discrete
# switch (a merge winner flipping between two overlapping trains, a
# blocker truncating the chain, a re-detected ridge handing a source a
# new half-length or crest shape) used to teleport the zones under the
# glider in one tick. The emitted geometry now eases toward each tick's
# rebuilt targets over this transition (matched by kind and nearest
# centre), new zones fade in and vanished zones fade out as ghosts over
# WAVE_BAND_FADE_SECONDS. The first build snaps, like spacing and wind.
WAVE_BAND_TRANSITION_SECONDS = 8.0
WAVE_BAND_FADE_SECONDS = 12.0
WAVE_BAND_MATCH_DISTANCE_M = 8000.0
# Appearance is deliberately quicker than disappearance (the source
# render fade is already τ=8 s in vs. τ=20 s out): new zones grow in
# over this short window rather than the full ghost fade, and a rising
# band strength eases over this transition while a falling one keeps
# the slower WAVE_BAND_TRANSITION_SECONDS. Geometry easing stays
# symmetric — position teleport protection must work both ways.
WAVE_BAND_FADE_IN_SECONDS = 4.0
WAVE_BAND_STRENGTH_RISE_SECONDS = 3.0
# A vanished zone's ghost fade lengthens with its strength at
# vanishing: a full-strength band ghosts out over fade + this much,
# a faint one over about the plain fade. Killing an established wave
# must take noticeably longer than killing a marginal one.
WAVE_BAND_FADE_ESTABLISHED_SECONDS = 18.0
WAVE_BAND_HALF_WIDTH_FRACTION = 0.44
# Share of a lift/sink zone, along and across it, that has full strength.
WAVE_ZONE_CORE_ALONG_FRACTION = 0.5
WAVE_ZONE_CORE_CROSS_FRACTION = 0.4
WAVE_BAND_HALF_LENGTH_M = 1500.0
WAVE_BAND_MAX_HALF_LENGTH_M = 10000.0
# Zone outline shape: stations along the crest that forced the wave, so a
# band/rotor follows the bend of its ridge instead of a straight rectangle.
# A station is (along_m, cross_m, width_factor) in the crest axis frame,
# relative to the zone centre; every band of a train shares the shape, as
# the bands are the crest shape translated downwind. The width factor
# narrows where the crest's lee drop is weak, and the ends taper: the
# existing along/cross fades already make the rectangle's corners and ends
# nearly strengthless, so the drawn outline tapers to match the force.
WAVE_SHAPE_MAX_STATIONS = 17
WAVE_SHAPE_STRENGTH_WIDTH_MIN = 0.65
WAVE_SHAPE_END_TAPER_START_FRACTION = 0.70
WAVE_SHAPE_END_WIDTH_FRACTION = 0.25
WAVE_BLOCKING_ABOVE_CREST_M = 150.0
# A newly scanned cell must keep blocking the first lift band this long
# before the wave is dropped. New terrain appears while the regional scan
# slides, and a single cell used to delete the whole wave instantly.
WAVE_BLOCKING_CONFIRM_SECONDS = 6.0
# An established source (rendering at a substantial share) gets this
# longer first-band confirm: its blocking cell may only have been
# probed late, while the pilot was already flying into this wave, and
# a wave being flown toward must not be withdrawn on a few seconds of
# evidence. Bands beyond a blocker are cut from the rebuilt geometry
# but fade out in place as ghosts; bands before the blocker are valid
# wave and are not faded for a far-downwind blocker.
WAVE_BLOCKING_CONFIRM_SECONDS_ESTABLISHED = 60.0
# Margin around the scanned window within which an active source's
# crest still counts as observable for detection-miss purposes.
WAVE_SOURCE_OBSERVABLE_MARGIN_M = 2000.0
WAVE_DETECTION_WIND_CHANGE_DEGREES = 15.0
WAVE_DETECTION_MIN_INTERVAL_SECONDS = 10.0
WAVE_DETECTION_MAX_ELAPSED_SECONDS = 10.0
# A rotor sits under each wave crest (a quarter wavelength downwind of a
# lift band centre), as wide as this share of the band spacing.
WAVE_ROTOR_HALF_WIDTH_FRACTION = 0.25
# Rotors are low-level: full strength up to the first height, none above
# the second (metres above ground).
WAVE_ROTOR_FULL_AGL_M = 1500.0
WAVE_ROTOR_TOP_AGL_M = 3000.0
# Vertical gust, m/s, at full turbulence setting in the middle of a rotor.
WAVE_ROTOR_GUST_PEAK_MPS = 5.0

LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M = 2500.0
LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M = 800.0
# Clouds fade with their wave by sinking: at this render strength a
# cloud is at the full cloud level, below it sinks toward this far
# under the crest (hidden by the terrain, then removed). The sink
# depth must clear even low lee terrain far downwind of the crest,
# or a distant cloud pops out still visible against the valley.
# There is no separate creation threshold any more — instances emerge
# from under the crest as the source renders in.
LENTICULAR_FULL_ALTITUDE_MIN_SOURCE_STRENGTH = 0.20
# Fade-out endpoint is below the terrain under the cloud itself (the
# crest is the wrong reference: lee terrain sits far below it), by
# this margin. With no terrain sample near the cloud, fall back to
# this far under the crest instead.
LENTICULAR_SUNK_BELOW_TERRAIN_M = 500.0
LENTICULAR_FALLBACK_SUNK_BELOW_CREST_M = 3500.0
LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH = 0.005
LENTICULAR_INSPECTION_BASE_OFFSET_M = 600.0
LENTICULAR_INSPECTION_ALTITUDE_STEP_M = 900.0
LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M = 5000.0

# Shape variants generated by tools/generate_lenticular_variants.py. Each
# has a main cloud, lenticular_<name>.obj, and a small, dim companion,
# lenticular_<name>_second.obj.
LENTICULAR_VARIANT_NAMES = (
    "ragged",
    "chain",
    "comma",
    "fragments",
    "cluster",
    "lump",
    "pair",
    "tandem",
    "satellite",
    "stagger",
)
# Shapes a wave's clouds are picked from. "particle" is the hand-made
# original; its companion is lenticular_particle_second.obj.
LENTICULAR_CLOUD_NAMES = ("particle", *LENTICULAR_VARIANT_NAMES)
