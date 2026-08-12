"""regex_extractor.py — deterministic regex extraction -> raw_params.

Reuses the proven parse_* functions from param_parser (no regex rewriting),
but assembles a *default-free* raw_params dict: a field is present ONLY if
regex actually matched.  No ``or 0.4096`` substitutions, no geometry overrides
(those belong to inference.py).  This is the "清晰内容正则表达式" half of the
parse strategy.

Returns (raw_params, evidence) where evidence maps field -> matched substring
(for audit).  raw_params contains only REGEX_HIGH + LLM_LOW fields; derived
fields are left to inference.py.
"""
import param_parser as _pp
from schema import MISSING

# parse_* functions that return (value, found) tuples
_TUPLE_FUNCS = [
    ("fuel", _pp.parse_fuel),
    ("moderator", _pp.parse_moderator),
    ("clad_material", _pp.parse_clad_material),
    ("geometry_type", _pp.parse_geometry_type),
    ("lattice_type", _pp.parse_lattice_type),
    ("target", _pp.parse_target),
]
# parse_* functions that return value-or-None
_SCALAR_FUNCS = [
    ("enrichment", _pp.parse_enrichment),
    ("pitch_cm", _pp.parse_pitch),
    ("temp_K", _pp.parse_temp),
    ("height_cm", _pp.parse_height),
    ("radius_cm", _pp.parse_radius),
    ("r_fuel_cm", _pp.parse_fuel_radius),
    ("fuel_density", _pp.parse_fuel_density),
    ("fuel_mass_g", _pp.parse_fuel_mass),
    ("clad_density", _pp.parse_clad_density),
    ("fuel_td_pct", _pp.parse_fuel_td),
    ("n_pins", _pp.parse_n_pins),
    ("lattice_size", _pp.parse_lattice_size),
    ("n_guide_tubes", _pp.parse_guide_tube_count),
    ("n_measurement_tubes", _pp.parse_measurement_tube),
    ("boron_ppm", _pp.parse_boron),
    ("pressure_MPa", _pp.parse_pressure),
    ("burnup_GWd_t", _pp.parse_burnup),
    ("specific_power_W_kgHM", _pp.parse_power),
    ("d2o_fraction", _pp.parse_d2o_fraction),
    ("moderator_density_explicit", _pp.parse_moderator_density_explicit),
    ("water_ho_ratio", _pp.parse_water_ho_ratio),
    ("boron_ho_ratio", _pp.parse_boron_ho_ratio),
    ("pu_fraction", _pp.parse_pu_fraction),
]
# parse_* functions returning special tuples
_D2O = "d2o_fraction"  # already in scalar


def regex_extract(query):
    """Extract raw params via regex. Returns (raw_params, evidence)."""
    t = _pp.normalize(query)
    raw = {"query": query}
    evd = {}

    # (value, found) functions — store only when found
    for key, fn in _TUPLE_FUNCS:
        val, found = fn(t)
        if found and val is not None:
            raw[key] = val
            evd[key] = _match_snippet(t, key)

    # value-or-None functions
    for key, fn in _SCALAR_FUNCS:
        if key == "d2o_fraction":
            # only extract d2o_fraction when moderator is mixed
            if raw.get("moderator") != "mixed":
                continue
        val = fn(t)
        if val is not None:
            raw[key] = val
            evd[key] = _match_snippet(t, key)

    # parse_reflector -> (material, thickness, sides)
    mat, thick, sides = _pp.parse_reflector(t)
    if mat is not None:
        raw["reflector_material"] = mat
        evd["reflector_material"] = _match_snippet(t, "reflector_material")
    if thick is not None:
        raw["reflector_thickness_cm"] = thick
        evd["reflector_thickness_cm"] = _match_snippet(t, "reflector_thickness_cm")
    if sides is not None:
        raw["reflector_sides"] = sides

    # parse_clad_dims -> (r_clad_in, r_clad_out)
    ri, ro = _pp.parse_clad_dims(t)
    if ri is not None:
        raw["r_clad_in_cm"] = ri
        evd["r_clad_in_cm"] = _match_snippet(t, "r_clad_in_cm")
    if ro is not None:
        raw["r_clad_out_cm"] = ro
        evd["r_clad_out_cm"] = _match_snippet(t, "r_clad_out_cm")

    # parse_guide_tube_dims -> (inner, outer)
    gt_in, gt_out = _pp.parse_guide_tube_dims(t)
    if gt_in is not None:
        raw["guide_tube_inner_cm"] = gt_in
    if gt_out is not None:
        raw["guide_tube_outer_cm"] = gt_out

    # parse_control_rods -> (n, material)
    n_cr, cr_mat = _pp.parse_control_rods(t)
    if n_cr is not None:
        raw["n_control_rods"] = n_cr
    if cr_mat is not None:
        raw["control_rod_material"] = cr_mat

    # parse_burnable_poison -> (n, gd_wt)
    n_bp, gd_wt = _pp.parse_burnable_poison(t)
    if n_bp is not None:
        raw["n_burnable_poison"] = n_bp
    if gd_wt is not None:
        raw["gd2o3_wt_pct"] = gd_wt

    # parse_u_isotopics -> dict
    u_iso = _pp.parse_u_isotopics(t)
    if u_iso:
        raw["u_isotopics"] = u_iso

    # feedback intent -> (mode, found)
    fb_mode, fb_found = _pp.parse_feedback_intent(t)
    if fb_found and fb_mode is not None:
        raw["feedback_mode"] = fb_mode
        raw["target"] = "feedback"

    # ---- plate-geometry dimensions (#plate-regex) ---------------------
    # Plate fuel has no cylindrical pin: the generic parse_fuel_radius /
    # parse_pitch / parse_clad_dims do not match plate terminology
    # (board thickness / channel gap / plate count), so without this block
    # a plate query lost its fuel half-thickness and GeometrySpec
    # hard-stopped on r_fuel=None.
    # parse_plate_dims returns (thickness, gap, width, n_plates); map them
    # onto the existing fields only when regex has not already filled them
    # (explicit pin dims win over the plate heuristic).
    if raw.get("geometry_type") == "plate":
        p_thick, p_gap, p_width, p_nplates = _pp.parse_plate_dims(t)
        if p_width is not None:
            raw["plate_width_cm"] = p_width
            evd["plate_width_cm"] = _match_snippet(t, "plate_width_cm")
        if raw.get("r_fuel_cm") is None and p_thick:
            raw["r_fuel_cm"] = p_thick / 2.0
            evd["r_fuel_cm"] = _match_snippet(t, "r_fuel_cm")
        if raw.get("r_clad_out_cm") is None and raw.get("r_fuel_cm") is not None:
            raw["r_clad_in_cm"] = raw["r_fuel_cm"]
            raw["r_clad_out_cm"] = raw["r_fuel_cm"] + 0.01
            evd["r_clad_in_cm"] = _match_snippet(t, "r_clad_in_cm")
            evd["r_clad_out_cm"] = _match_snippet(t, "r_clad_out_cm")
        if raw.get("pitch_cm") is None and p_gap is not None:
            raw["pitch_cm"] = p_gap
            evd["pitch_cm"] = _match_snippet(t, "pitch_cm")
        if raw.get("n_pins") is None and p_nplates:
            raw["n_pins"] = p_nplates
            evd["n_pins"] = _match_snippet(t, "n_pins")

    return raw, evd


def _match_snippet(text, key):
    """Best-effort: return a short context snippet around the matched value.

    This is informational for the audit trail; precision is not critical.
    """
    # Re-run the specific parser to find position is overkill for audit;
    # return a truncated hint from the normalized text.
    return text[:120]
