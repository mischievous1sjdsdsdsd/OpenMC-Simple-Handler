"""inference.py — explicit derivation rules (the "推导层").

All cross-field derivations that were previously scattered across
param_parser.parse(), script_generator, and _llm_refine are centralized
here as pure, testable functions.  Each returns (value, reason) or
(MISSING, None).  The reason string flows into the audit trail.

Key rules that fix the Hcf003 crash:
  infer_r_fuel   — "filled tube" fuel (no separate pellet) => r_fuel = r_clad_in
                   (was silently defaulted to 0.4096 cm, causing source rejection)
  infer_hex_rings— n_pins=19 => 2 rings (1+6+12), was forced to 5x5 square
  infer_lattice  — regex "三角形" => hex, NOT overridden by n_pins>1
"""
import math
from schema import MISSING, is_missing

# Uranium atomic masses (g/mol) for mass->radius back-calc
_M_U235 = 235.04
_M_U238 = 238.05
_M_U234 = 234.04
_M_U236 = 236.05
_M_O16 = 15.999
_NA = 6.02214076e23


def _val(params, key):
    v = params.get(key, MISSING)
    return None if is_missing(v) else v


def infer_r_fuel(params):
    """Derive fuel pellet/filling radius (cm).

    Priority:
      1. Explicit r_fuel_cm (regex or LLM provided it).
      2. "Filled tube" semantics: if clad dims known but no separate pellet
         radius, AND fuel is a powder/granule fill (HEU-COMP-MIXED style),
         r_fuel = r_clad_in.  Detected by: r_fuel missing + clad_inner known
         + (fuel_mass present OR enrichment>20% + n_pins>1 hex lattice).
      3. Back-calc from fuel_mass + clad_inner + height.
      4. MISSING (preflight will catch; NO silent 0.4096).
    """
    rf = _val(params, "r_fuel_cm")
    if rf is not None:
        return rf, "显式输入"

    ri = _val(params, "r_clad_in_cm")
    if ri is not None:
        # Filled-tube heuristic: large-diameter clad (>1 cm) with no pellet
        # radius stated almost always means powder/granule fill (Hcf003:
        # 8.3 cm OD steel tube filled with UO2 powder).  PWR pellets
        # (OD ~0.82 cm) always state the pellet diameter explicitly.
        if ri > 1.0:
            return ri, ("填充型燃料: 无独立芯块半径且包壳内径%.2fcm>1cm, "
                        "判定为粉末/颗粒填充, r_fuel=r_clad_in" % ri)
        # Back-calc from mass if available
        mass = _val(params, "fuel_mass_g")
        h = _val(params, "height_cm")
        if mass is not None and h is not None and h > 0:
            # UO2 volume = mass / rho; r = sqrt(V / (pi*h))
            rho = _val(params, "fuel_density") or 10.0
            vol = mass / rho
            r_calc = math.sqrt(vol / (math.pi * h))
            if r_calc <= ri:
                return r_calc, ("由装量%.1fg反推 r_fuel=%.3fcm (rho=%.2f, h=%.1f)"
                                % (mass, r_calc, rho, h))
            return ri, ("装量反推r=%.3fcm>包壳内径, 取r_clad_in=%.2fcm" % (r_calc, ri))
    return MISSING, None


def infer_fuel_density(params):
    """Derive fuel density from fuel mass when r_fuel and height are known.

    Closes the gap where fuel_mass_g was extracted (e.g. ICSBEP Hcf003
    10811 g/tube) but orphaned: infer_r_fuel only back-calcs r_fuel FROM
    mass (when r_fuel is missing), never density FROM mass (when r_fuel
    is already known, e.g. via the filled-tube heuristic r_fuel=r_clad_in).
    Without this rule the mass is silently dropped and script_generator
    falls back to the default density (10.0 g/cm3), overstating fuel
    loading by up to ~60 percent.

    n_eff disambiguation mirrors llm_extractor.check_consistency: ICSBEP
    loading is often per-tube, so if total-mass density is implausible,
    fall back to a single-tube interpretation.
    """
    rho = _val(params, "fuel_density")
    if rho is not None:
        return rho, "显式输入"

    mass = _val(params, "fuel_mass_g")
    rf = _val(params, "r_fuel_cm")
    h = _val(params, "height_cm")
    n = _val(params, "n_pins") or 1
    if mass is None or rf is None or rf <= 0 or h is None or h <= 0:
        return MISSING, None

    vol_per_rod = math.pi * rf * rf * h

    # plausibility window relative to theoretical density
    fuel = _val(params, "fuel") or "UO2"
    _TD = {"UO2": 10.97, "MOX": 11.0, "Metal": 19.1, "UN": 14.3, "UC": 13.6}
    td = _TD.get(fuel, 10.0)
    lo, hi = td * 0.15, td * 1.10

    # total-mass interpretation (mass covers all n pins)
    rho_total = mass / (vol_per_rod * n)
    if lo <= rho_total <= hi:
        return round(rho_total, 4), \
            "由装量%.1fg除以%d棒反推密度=%.3f g/cm3" % (mass, n, rho_total)

    # single-tube interpretation (ICSBEP per-tube mass, e.g. Hcf003)
    if n > 1:
        rho_single = mass / vol_per_rod
        if lo <= rho_single <= hi:
            return round(rho_single, 4), \
                "装量%.1fg按单管反推密度=%.3f g/cm3" \
                " (按%d棒总装量密度=%.3f不合理)" % (mass, rho_single, n, rho_total)

    return MISSING, None


def infer_hex_rings(params):
    """Derive number of hex lattice rings from n_pins.

    Hex ring count r: total pins = 1 + 3*r*(r+1).
      1->r=0, 7->r=1, 19->r=2, 37->r=3, ...
    Returns (rings, reason) or (MISSING, None) if not a hex multi-pin lattice.
    """
    n = _val(params, "n_pins")
    lat = _val(params, "lattice_type")
    if n is None or n <= 1:
        return MISSING, None
    if lat != "hex":
        return MISSING, None
    r = 0
    while 1 + 3 * r * (r + 1) < n:
        r += 1
    return r, "n_pins=%d -> %d环六角栅格 (1+3r(r+1)=%d)" % (n, r, 1 + 3 * r * (r + 1))


def infer_lattice_type(params):
    """Confirm lattice_type is NOT overridden by n_pins>1.

    The old parse() did ``if n_pins>1 and lat_type is None: lat_type='square'``
    which was correct (only fills None), but the *geometry_type* was forced to
    'lattice' unconditionally.  Here we keep the regex-extracted lattice_type
    (hex/square) and set geometry_type='lattice' only when n_pins>1.
    Returns (lattice_type, geometry_type, reason).
    """
    lat = _val(params, "lattice_type")
    n = _val(params, "n_pins")
    lsize = _val(params, "lattice_size")
    geom = _val(params, "geometry_type")

    if lsize is not None:
        lat = "square"
        geom = "lattice"
        return lat, geom, "显式N×N=%d -> 方形栅格" % lsize
    # (#plate-route): plate geometry is its own multi-element assembly --
    # the plate count rides in n_pins but must NOT collapse geometry_type
    # into a pin "lattice". Without this guard a 15-plate / 20 cm-wide
    # MTR assembly was rerouted to the square pin-lattice branch
    # (ignoring plate width, modelling 0.065 cm pins -> k~0.09). Keep
    # geometry_type=plate; the plate branch builds a RectLattice of N
    # fuel slabs itself.
    if geom == "plate":
        if lat is None:
            lat = "square"
        return lat, geom, "板型几何: 保留geometry_type=plate (板数=%s)" % n
    # (#sphere-guard): 球形(均质球芯/pebble单胞)同样不能被 n_pins>1 覆盖成
    # lattice——sphere 无棒数概念, LLM 幻觉的 n_pins 会触发 n>1 分支把几何
    # 从 sphere 改成 lattice, 导致下游按棒栅格建模并报 r_fuel 缺失。
    if geom == "sphere":
        if lat is None:
            lat = "square"
        return lat, geom, "球型几何: 保留geometry_type=sphere (芯半径=%s)" % _val(params, "radius_cm")
    if n is not None and n > 1:
        geom = "lattice"
        if lat is None:
            lat = "square"
            return lat, geom, "n_pins=%d>1, 无栅格类型 -> 默认方形" % n
        return lat, geom, "n_pins=%d>1 -> lattice几何, 保留regex栅格类型=%s" % (n, lat)
    # single pin-cell
    if lat is None:
        lat = "hex" if geom == "hex" else "square"
    # 单棒被LLM误标为 lattice (把燃料棒+栅距当成多棒组件) 实为pin-cell;
    # 归一化为 lattice_type 几何, 保留 sphere 自身几何。LLM 给出的非规范
    # geometry_type("pin"/"assembly"等)同样归一化为单棒栅元, 防止下游
    # script_generator 的几何分发落空(geo_block 未定义)。
    if geom not in ("square", "hex", "plate", "sphere", "lattice"):
        geom = None
    if geom in (None, "lattice", "square"):
        geom = "hex" if lat == "hex" else "square"
    return lat, geom, "单棒栅元, lattice_type=%s" % lat


def infer_water_density(params):
    """Water density: explicit moderator density wins over the temp table.

    When the spec states a moderator density (e.g. PWR17 0.66 g/cm3), that
    IS the water density for an H2O system; the temp-table value (0.661 at
    600K) would silently override it and desync from moderator_density.
    """
    explicit = _val(params, "moderator_density_explicit")
    if explicit is not None:
        return explicit, "显式输入(%s)" % explicit
    import param_parser as _pp
    t = _val(params, "temp_K")
    return _pp.water_density(t), "温度%.0fK查表" % (t or 0)


def infer_moderator_density(params):
    """Moderator density: explicit override > type+temp table > mixed blend."""
    import param_parser as _pp
    explicit = _val(params, "moderator_density_explicit")
    if explicit is not None:
        return explicit, "显式输入"
    mod = _val(params, "moderator") or "H2O"
    t = _val(params, "temp_K")
    if mod == "mixed":
        frac = _val(params, "d2o_fraction")
        if frac is not None:
            rh = _pp.water_density(t)
            rd = _pp.moderator_density("D2O", t)
            return round(rh * (1 - frac) + rd * frac, 3), \
                "混合: %.1f%%重水+轻水, 按份额混合" % (frac * 100)
        return _pp.water_density(t), "混合(缺份额,退化为轻水)"
    return _pp.moderator_density(mod, t), "%s@%.0fK查表" % (mod, t or 0)


def infer_pu_grade(params):
    """MOX plutonium grade (only when fuel is MOX).

    Matches old parse(): MOX defaults to PU_GRADE reactor_grade when not
    explicitly stated; non-MOX -> MISSING (left as None downstream).
    """
    fuel = _val(params, "fuel")
    if fuel == "MOX" and _val(params, "pu_grade") is None:
        import param_parser as _pp
        return _pp.PU_GRADE, "MOX reactor_grade"
    return MISSING, None


def infer_enrichment_from_isotopics(params):
    """Derive U235 atom-fraction enrichment from explicit U isotopics.

    When the user states the full uranium vector (e.g. '234U 1.0 wt%,
    235U 89.4 wt%, 238U 9.6 wt%') but not a bare enrichment, derive it so
    the cascade gate / case-library match see a value and the 'missing
    enrichment' warning is silenced. The VM script still honours the
    explicit isotopic vector (script_generator._fuel_block), so this only
    affects routing/matching. Requires u235 AND u238 (so the normalisation
    is meaningful); a lone u235 wt% is ambiguous and left to other rules.
    """
    iso = _val(params, "u_isotopics") or {}
    if not isinstance(iso, dict):
        return MISSING, None
    u234 = iso.get("u234"); u235 = iso.get("u235")
    u236 = iso.get("u236"); u238 = iso.get("u238")
    if u235 is None or u238 is None:
        return MISSING, None
    try:
        u234 = float(u234 or 0.0); u235 = float(u235); u238 = float(u238)
    except (TypeError, ValueError):
        return MISSING, None
    if u235 <= 0 or u238 <= 0:
        return MISSING, None
    # wt% -> atom fraction: n_i = w_i / M_i ; enrichment = n235 / sum(n)
    n234 = u234 / _M_U234
    n235 = u235 / _M_U235
    n236 = (u236 or 0.0) / _M_U236
    n238 = u238 / _M_U238
    enr = n235 / (n234 + n235 + n236 + n238)
    if not (0.0 < enr < 1.0):
        return MISSING, None
    return round(enr, 6), "from u_isotopics (U235 atom fraction)"


def derive_all(params):
    """Run all inference rules, returning (derived_params, derivation_log).

    derived_params starts as a copy of merged params; derived fields are
    filled in.  Each derivation is recorded in derivation_log as
    {field, value, reason}.
    """
    out = dict(params)
    log = []

    def _set(key, val, reason):
        if not is_missing(val) and val is not None:
            out[key] = val
            log.append({"field": key, "value": val, "reason": reason})

    # r_fuel
    v, r = infer_r_fuel(params)
    _set("r_fuel_cm", v, r)

    # (#radius-vs-pellet): LLM frequently mis-extracts the pellet/clad
    # radius as core radius (radius_cm). A real core radius must exceed a
    # single fuel rod's outer radius; radius_cm <= r_clad_out_cm (or
    # r_fuel_cm) is a misextraction -> drop it before validate()'s 1cm floor
    # aborts the run. Checked here (post-merge) so regex r_fuel/r_clad_out
    # are available even when the LLM left r_fuel_cm=None.
    _rc = out.get("radius_cm")
    if _rc is not None and not is_missing(_rc):
        _rod = [x for x in (out.get("r_fuel_cm"), out.get("r_clad_out_cm"))
                if x is not None and not is_missing(x)]
        _rod_max = max(_rod) if _rod else None
        if _rod_max is not None and _rc <= _rod_max:
            out["radius_cm"] = None
            log.append({"field": "radius_cm", "value": None,
                        "reason": f"radius_cm={_rc}<={_rod_max}(棒尺寸), 疑为芯块/包壳半径误抽, 已剔除"})

    # fuel density from mass (needs derived r_fuel -> read from out)
    v, r = infer_fuel_density(out)
    _set("fuel_density", v, r)

    # enrichment from explicit uranium isotopics (silences the
    # missing-enrichment warning when the full U vector is given; the VM
    # script still uses the explicit vector for materials)
    v, r = infer_enrichment_from_isotopics(params)
    if not is_missing(v):
        cur = out.get("enrichment")
        if is_missing(cur) or cur is None:
            _set("enrichment", v, r)

    # hex rings
    v, r = infer_hex_rings(params)
    _set("hex_rings", v, r)

    # lattice type / geometry type
    lat, geom, r = infer_lattice_type(params)
    out["lattice_type"] = lat
    out["geometry_type"] = geom
    log.append({"field": "lattice_type", "value": lat, "reason": r})
    log.append({"field": "geometry_type", "value": geom, "reason": r})

    # densities
    v, r = infer_water_density(params)
    _set("water_density", v, r)
    v, r = infer_moderator_density(params)
    _set("moderator_density", v, r)

    # pu grade
    v, r = infer_pu_grade(params)
    if not is_missing(v):
        _set("pu_grade", v, r)

    return out, log
