"""Result analyzer: k-eff + stats + criticality + comparison to nearest case.

Produces the natural-language analysis text (Tier-1 rule-based; the LLM+LoRA
layer later enriches phrasing). Mirrors the reference project's audit + report.

P1#4: the baseline comparison is explicitly bound to the parsed parameters —
it prints the param pair (query vs case) so a parsing error cannot silently
produce a comparison to an unrelated baseline.
"""
import math

_SIDE_LABELS = {"side": "侧向", "bottom": "底部", "top": "顶部"}


def _geo_term(params):
    """Geometry noun for the leakage-model sentence.  sphere is handled
    separately by criticality()/analyze(); plate and multi-pin lattices get
    their own nouns so the model line never says "单栅元" for an assembly."""
    if not params:
        return "单栅元"
    if params.get("geometry_type") == "plate":
        return "板型组件"
    if (params.get("geometry_type") == "lattice"
            or (params.get("n_pins") is not None and params["n_pins"] > 1)):
        return "燃料组件"
    return "单栅元"


def _radial_word(params):
    """'径向' for cylinders/lattices; a plate's finite direction is its thin
    dimension (x), so describe it as '厚度方向' instead."""
    return "厚度方向" if params and params.get("geometry_type") == "plate" else "径向"


def _side_label(params, side):
    """Reflector-side label; the plate's 'side' faces are its thin x faces."""
    if side == "side" and params and params.get("geometry_type") == "plate":
        return "厚度方向"
    return _SIDE_LABELS.get(side, side)

def _leakage(params):
    """Infer the leakage mode from which finite-geometry params are present.

      height only  -> 'axial'
      radius only  -> 'radial'
      both         -> '2d'
      neither      -> 'none' (infinite lattice)
    Returns (leakage, has_h, has_r).

    (#refl-finite): a side reflector uses a vacuum outer boundary (finite
    radial leakage), NOT reflective (infinite). Without this, a single
    assembly + side reflector is misclassified as 'axial' (infinite radial)
    when the script actually has vacuum radial -> k drops far below k_inf,
    contradicting the "k接近k_inf" text. Treat a side reflector as implicit
    finite-radial (has_r=True) so the mode becomes '2d'.

    NOTE: this is INTENTIONALLY broader than script_generator's has_r
    (which is `radius_cm is not None` only). The two have different jobs:
    analyzer._leakage classifies the *physical* leakage mode for the
    user-facing text, where a side reflector IS finite-radial (vacuum
    outside the shell). script_generator's has_r selects a *geometry
    branch* (N_x vacuum slab) and computes B2_radial=(2.4048/R)^2 -- a
    side-reflector pin-cell instead builds a reflector shell via refl_geo
    (pin-cell stays reflective, shell-out is vacuum), so it must NOT set
    has_r (that would wrongly jump to the slab branch and break the
    shell model). The B2 mismatch is harmless: any reflector query is
    gated off the GP cascade by can_serve_cascade, so B2 is never used
    for k on the side-reflector ath. Do not "fix" by aligning the two.
    """
    has_h = params.get("height_cm") is not None
    has_r = params.get("radius_cm") is not None
    refl_sides = params.get("reflector_sides") or []
    if "side" in refl_sides and params.get("reflector_material"):
        has_r = True
    # (#plate-leak): 多板组件的厚度方向(x)恒为真空/透射边界，不随 radius_cm
    # 变化 —— script_generator 的 plate 分支在 n_plates>1 时始终建真空 X
    # 平面。仅按 height/radius 判定会把它误报成"轴向泄漏/无限栅格"。
    if params.get("geometry_type") == "plate" and (params.get("n_pins") or 1) > 1:
        has_r = True
    # 球形堆芯(显式半径): 全空间三维有限模型(真空外边界)。"径向/轴向"是
    # 柱/板栅格的概念, 球在全部方向泄漏, 不能归为"径向泄漏"。
    # 无半径=pebble单胞: 反射盒内建模, height/radius/反射层均被模型忽略
    # (script_generator 的 _sphere_no_refl), 恒为无限球栅 k_inf。
    if params.get("geometry_type") == "sphere":
        if params.get("radius_cm") is not None:
            return "sphere", has_h, True
        return "none", False, False
    if has_h and has_r:
        return "2d", has_h, has_r
    if has_h:
        return "axial", has_h, has_r
    if has_r:
        return "radial", has_h, has_r
    return "none", has_h, has_r

# Per-mode description of what the finite-lattice model actually computes.
# Kept in sync with script_generator.generate_script's geometry branches and
# m2_surrogate._leakage so the user-facing text never claims a leakage mode
# the model did not compute.
_FINITE_DESC = {
    "axial": ("单栅元+轴向泄漏模型(堆高{h}cm，{b_desc})",
              "因仅含轴向泄漏，k_eff低于k_inf(单方向泄漏，降幅小于2D)"),
    "radial": ("单栅元+{radial_word}泄漏模型({r_desc})",
               "因仅含{radial_word}泄漏，k_eff低于k_inf(单方向泄漏，降幅小于2D)"),
    "sphere": ("球形堆芯({r_desc})",
               "球形几何含全空间(三维)泄漏，无未建模边界(该值即该小球堆的真实k_eff)"),
    "2d": ("单栅元+二维泄漏模型(堆高{h}cm，{b_desc})",
           "含轴向+{radial_word}泄漏，k_eff低于k_inf(非全堆k_eff)"),
}

def _2d_boundary_desc(params):
    """Boundary phrase for the 2-D finite-leakage model, kept consistent
    with criticality()'s reflector-side enumeration.

    The fuel's outer faces are vacuum (leakage); a reflector slab sits
    between the fuel and that vacuum on whichever faces reflector_sides
    lists, reducing -- not eliminating -- leakage. Replaces the old
    wording that hardcoded a radial reflector + bare axial vacuum, which
    contradicted the criticality line when bottom/top reflectors were
    also present.
    """
    _r = params.get("radius_cm")
    rsides = params.get("reflector_sides") or []
    has_refl = bool(params.get("reflector_material")
                    and params.get("reflector_thickness_cm"))
    rthick = params.get("reflector_thickness_cm")
    parts = []
    _rw = _radial_word(params)
    if _r is not None:
        parts.append(f"堆芯半径{_r}cm")
    if has_refl and rsides:
        _refl = "/".join(_side_label(params, s) for s in rsides)
        parts.append(f"{_refl}设{rthick}cm反射层(层外真空边界)")
    if not parts:
        return f"轴向+{_rw}真空边界(裸堆)"
    if not has_refl:
        parts.append(f"轴向+{_rw}真空边界")
    return "，".join(parts)

def _radial_boundary_desc(params):
    """Boundary phrase for the radial-only finite-leakage model.

    Two trigger paths reach radial mode in _leakage: an explicit core
    radius (bare cylinder, B2=(2.4048/R)^2), or a side reflector with no
    height (pin-cell + reflector shell, vacuum outside the shell). Both
    are finite-radial; this describes each honestly so the text never
    shows "堆芯半径Nonecm" and stays consistent with criticality().
    """
    _r = params.get("radius_cm")
    rsides = params.get("reflector_sides") or []
    has_refl = bool(params.get("reflector_material")
                    and params.get("reflector_thickness_cm"))
    rthick = params.get("reflector_thickness_cm")
    _rw = _radial_word(params)
    if _r is not None:
        return f"堆芯半径{_r}cm，{_rw}真空边界"
    if has_refl and rsides:
        _refl = "/".join(_side_label(params, s) for s in rsides)
        return f"{_refl}设{rthick}cm反射层(层外真空边界)"
    return f"{_rw}真空边界(裸堆)"


def _sphere_boundary_desc(params):
    """Boundary phrase for the sphere-core model (3-D leakage in all
    directions).  A bare sphere is a genuine finite core: k_eff already
    includes every leakage path, so no '非全堆外推' wording applies."""
    _r = params.get("radius_cm")
    rsides = params.get("reflector_sides") or []
    has_refl = bool(params.get("reflector_material")
                    and params.get("reflector_thickness_cm"))
    rthick = params.get("reflector_thickness_cm")
    parts = []
    if _r is not None:
        parts.append(f"半径{_r}cm")
    if has_refl and rsides:
        _refl = "/".join(_SIDE_LABELS.get(s, s) for s in rsides)
        parts.append(f"{_refl}设{rthick}cm反射层(层外真空边界)")
    else:
        parts.append("真空外边界(裸堆)")
    return "，".join(parts)


def _axial_boundary_desc(params):
    """Boundary phrase for the axial-only finite-leakage model.

    Triggered by a finite height with no radius/side-reflector: vacuum
    Z-planes (axial leakage), reflective radial (infinite lattice). A
    bottom/top reflector slab (if present) sits between the fuel and the
    vacuum Z-plane; the radial boundary stays reflective either way.
    """
    rsides = params.get("reflector_sides") or []
    has_refl = bool(params.get("reflector_material")
                    and params.get("reflector_thickness_cm"))
    rthick = params.get("reflector_thickness_cm")
    _rw = _radial_word(params)
    # {_rw}始终反射(无限栅格); 只描述轴向边界
    if has_refl and rsides:
        _axial = [s for s in rsides if s in ("bottom", "top")]
        if _axial:
            _refl = "/".join(_side_label(params, s) for s in _axial)
            return f"{_refl}设{rthick}cm反射层(层外真空边界)，{_rw}反射边界=无限栅格"
    return f"{_rw}反射边界=无限栅格，轴向真空边界"

def _reflector_leak_phrase(params, mode):
    """Criticality-line leakage phrase for a finite mode, enumerating which
    faces have a reflector (reduced leakage) vs bare vacuum.

    Shared by all three finite modes so criticality() and the per-mode
    desc/tail stay consistent. Returns e.g.:
      "轴向+径向泄漏(底部/顶部/侧向有反射层减泄)"  (2d, with reflector)
      "轴向+径向泄漏(裸堆)"                        (2d, bare)
      "径向泄漏(侧向有反射层减泄)"                  (radial, side reflector)
      "径向泄漏(裸堆)"                             (radial, bare)
      "轴向泄漏(底部有反射层减泄)"                  (axial, bottom reflector)
      "轴向泄漏(裸堆)"                             (axial, bare)
    """
    rsides = (params.get("reflector_sides") or []) if params else []
    has_refl = bool(params and params.get("reflector_material")
                    and params.get("reflector_thickness_cm"))
    if has_refl and rsides:
        _refl = "/".join(_side_label(params, s) for s in rsides)
        suffix = f"({_refl}有反射层减泄)"
    else:
        suffix = "(裸堆)"
    _rw = _radial_word(params)
    if mode == "sphere":
        return f"全空间(三维)泄漏{suffix}"
    if mode == "2d":
        return f"轴向+{_rw}泄漏{suffix}"
    if mode == "radial":
        return f"{_rw}泄漏{suffix}"
    return f"轴向泄漏{suffix}"

def criticality(k_eff, k_std, finite=False, params=None, leakage=None):
    if k_eff is None:
        return "未知"
    delta = k_eff - 1.0
    sigma = abs(delta) / (k_std or 1e-9)
    if finite:
        # Pin-cell or assembly + leakage model only: the unmodeled boundary is
        # reflective (infinite lattice), so k stays near k_inf and is NOT a
        # full-core k_eff. Do not read it as a real criticality verdict -- a
        # real finite reactor is pulled down to ~1.0 by the missing leakage +
        # control. (#3/#4)
        geo_term = _geo_term(params)
        if params and params.get("geometry_type") == "sphere":
            _leak = _reflector_leak_phrase(params, "sphere")
            return (f"小堆芯k_eff：球形堆芯含{_leak}，"
                    "该值即为小球堆的真实k_eff(全空间泄漏已计入)")
        if leakage == "2d":
            # 两方向均有限(真空外边界): 单组件/单栅元本身泄漏过大，
            # 非临界堆芯。反射层会减泄但不消除泄漏(外层仍真空)，按
            # reflector_sides 标明哪些方位有反射层减泄，避免把"底部反射"
            # 的算例误述为"完整泄漏(轴向+径向)"。
            _rw = _radial_word(params)
            _many = "多板堆芯" if (params and params.get("geometry_type") == "plate") else "多组件堆芯"
            _leak = _reflector_leak_phrase(params, "2d")
            return (f"非全堆k_eff：{geo_term}含{_leak}，"
                    f"单组件{_rw}泄漏大、非临界堆芯；真实{_many}{_rw}泄漏小")
        if leakage == "radial":
            _rw = _radial_word(params)
            _many = "多板堆芯" if (params and params.get("geometry_type") == "plate") else "多组件堆芯"
            _leak = _reflector_leak_phrase(params, "radial")
            return (f"非全堆k_eff：{geo_term}含{_leak}，"
                    f"单组件{_rw}泄漏大、非临界堆芯；真实{_many}{_rw}泄漏小")
        # axial
        _leak = _reflector_leak_phrase(params, "axial")
        return (f"非全堆k_eff：{geo_term}含{_leak}，"
                "真实反应堆经完整泄漏与控制抑制至~1.0")
    if k_std and sigma < 2:
        return f"临界(k-1={delta:+.5f}, <2σ)"
    if delta > 0:
        return f"超临界(k_inf>1，无限栅元无泄漏属正常)"
    return f"次临界(k<1, 偏离{sigma:.1f}σ)"

def pct(e):
    return f"{e*100:g}%" if e is not None else "?"

def _fuel_name(fuel):
    """Display name for the fuel-interpretation sentence; defaults to UO2."""
    return fuel if fuel in ("UO2", "MOX") else "UO2"

def _leakage_label(params):
    """Short label for the query's leakage mode, for bound comparison."""
    has_h = params.get("height_cm") is not None
    has_r = params.get("radius_cm") is not None
    # (#refl-finite): 与 _leakage 同步——侧反射层=>径向有限(真空)
    if "side" in (params.get("reflector_sides") or []) and params.get("reflector_material"):
        has_r = True
    # 与 _leakage 同步: 多板组件厚度方向恒有限
    if params.get("geometry_type") == "plate" and (params.get("n_pins") or 1) > 1:
        has_r = True
    if params.get("geometry_type") == "sphere":
        return "三维泄漏" if params.get("radius_cm") is not None else "无限栅格"
    if has_h and has_r:
        return "二维泄漏"
    if has_h:
        return "轴向泄漏"
    if has_r:
        return "径向泄漏"
    return "无限栅格"


def _case_leakage_label(nearest):
    """Short label for a stored case's leakage mode."""
    geo = (nearest.get("geometry") or "").lower()
    if "reflective" in geo or geo in ("square", "square_pin_cell_reflective"):
        return "无限栅格"
    return "无限栅格"


def _baseline_comparable(params):
    """案例库仅含 UO2+H2O方形栅元 k_inf(无泄漏).
    非同类构型(板/球/组件/非UO2等)与之物理量不同
    (k_eff含泄漏 vs k_inf无泄漏), Δk无意义, 应跳过对比."""
    fuel = params.get("fuel") or "UO2"
    mod = params.get("moderator") or "H2O"
    clad = params.get("clad_material") or "Zircaloy-4"
    geom = params.get("geometry_type") or "square"
    n = params.get("n_pins")
    if fuel != "UO2": return False
    if mod != "H2O": return False
    if clad != "Zircaloy-4": return False
    if geom in ("plate", "sphere", "lattice"): return False
    if n is not None and n > 1: return False
    return True


def _param_diffs(params, nearest):
    """Build explicit 'query vs case' param pairs for bound comparison.

    Includes leakage mode and water density so a delta-k between a leakage
    query and an infinite-lattice baseline is attributed to leakage, not
    silently blamed on pitch (#baseline).
    """
    diffs = []
    if params.get("enrichment") is not None and nearest.get("enrichment") is not None:
        diffs.append(f"富集度{params['enrichment']*100:g}%vs{nearest['enrichment']*100:g}%")
    if params.get("pitch_cm") is not None and nearest.get("pitch_cm") is not None:
        diffs.append(f"栅距{params['pitch_cm']:g}vs{nearest['pitch_cm']:g}cm")
    if params.get("temp_K") is not None and nearest.get("temp_K") is not None:
        diffs.append(f"温度{params['temp_K']:g}vs{nearest['temp_K']:g}K")
    # geometry/leakage: the dominant k driver when comparing a finite query
    # against an infinite-lattice case; must surface in the bound diff.
    q_lab = _leakage_label(params)
    c_lab = _case_leakage_label(nearest)
    if q_lab != c_lab:
        diffs.append(f"几何{q_lab}vs{c_lab}")
    # water density: a 0.01 g/cm3 shift moves k by tens of pcm.
    qw = params.get("moderator_density") or params.get("water_density")
    cw = nearest.get("water_density")
    if qw is not None and cw is not None and abs(qw - cw) >= 0.005:
        diffs.append(f"水密度{qw:g}vs{cw:g}g/cm³")
    return "，".join(diffs)

def _mat_name(mat):
    """Human-readable name for a material code."""
    return {"H2O": "轻水", "D2O": "重水", "Graphite": "石墨",
            "Beryllium": "铍", "mixed": "轻水/重水混合"}.get(mat, mat or "")


def config_summary(params):
    """Build a complete, human-readable description of the parsed configuration.

    Covers every field param_parser can extract so the analysis text always
    states what was actually modeled: fuel/enrichment/isotopics, moderator/
    boron, cladding, geometry/lattice, pin dimensions, densities, guide &
    instrument tubes, control rods, burnable poison, reflector, height,
    temperature and pressure.  Returns a single semicolon-delimited string.
    """
    p = params or {}
    segs = []
    is_plate = p.get("geometry_type") == "plate"
    is_sphere = p.get("geometry_type") == "sphere"
    sphere_r = p.get("radius_cm") if is_sphere else None
    is_lattice = (p.get("geometry_type") == "lattice"
                  or (p.get("n_pins") is not None and p["n_pins"] > 1))
    lat_type = p.get("lattice_type")
    lat_size = p.get("lattice_size")
    if is_sphere:
        segs.append(f"球形堆芯(半径{sphere_r:g}cm)" if sphere_r is not None
                    else "球形燃料单胞(反射边界)")
    elif is_plate:
        _np = p.get("n_pins")
        _pw = p.get("plate_width_cm")
        head = (f"{_np}块板" if _np and _np > 1 else "单板") + "燃料组件"
        if _pw is not None:
            head += f"(板宽{_pw:g}cm)"
        segs.append(head)
    elif is_lattice:
        head = f"{lat_size}×{lat_size}" if lat_size else "多棒"
        _lat_lbl = {"hex": "六角", "square": "正方形"}.get(lat_type, lat_type or "正方形")
        head += "正方形燃料组件" if (lat_type or "square") == "square" else f"{_lat_lbl}栅格燃料组件"
        segs.append(head)
    else:
        segs.append("单栅元(单根燃料棒)")

    fuel = _fuel_name(p.get("fuel", "UO2"))
    fb = [fuel + "燃料"]
    if fuel == "MOX":
        if p.get("enrichment") is not None:
            fb.append(f"Pu份额{pct(p['enrichment'])}")
        elif p.get("pu_grade"):
            fb.append(f"Pu品位{p['pu_grade']}")
    elif p.get("enrichment") is not None:
        fb.append(f"富集度{pct(p['enrichment'])}")
    iso = p.get("u_isotopics") or {}
    if iso:
        fb.append("同位素" + "/".join(
            f"{k.upper()} {v:g}wt%" for k, v in sorted(iso.items())))
    if p.get("fuel_density") is not None:
        fb.append(f"密度{p['fuel_density']:g} g/cm³")
    if p.get("fuel_td_pct") is not None:
        fb.append(f"{p['fuel_td_pct']:g}%TD")
    segs.append("、".join(fb))

    clad = p.get("clad_material") or "Zircaloy-4"
    _CLAD_LABEL = {
        "Zircaloy-4": "锆合金(Zr-4)", "Zirconium": "纯锆",
        "Zircaloy-2": "锆合金(Zr-2)", "ZIRLO": "ZIRLO",
        "SS304": "不锈钢SS304", "SS316": "不锈钢SS316", "SiC": "碳化硅SiC",
        "Aluminum": "铝", "Magnox": "镁合金",
    }
    # 均质球形堆芯(显式半径)没有棒/包壳; 球形燃料单胞(pebble)才有包壳。
    cb = []
    if not (is_sphere and sphere_r is not None):
        cb.append(_CLAD_LABEL.get(clad, clad) + "包壳")
        if p.get("clad_density") is not None:
            cb.append(f"密度{p['clad_density']:g} g/cm³")
    dims = []
    _rf = p.get("r_fuel_cm")
    if is_sphere:
        if _rf is not None:
            dims.append(f"燃料球直径{_rf*2:g}cm")
    elif is_plate:
        if _rf is not None:
            dims.append(f"燃料板厚{_rf*2:g}cm")
        if p.get("r_clad_out_cm") is not None:
            dims.append(f"板总厚{p['r_clad_out_cm']*2:g}cm")
    else:
        if _rf is not None:
            _is_fill = _rf == p.get("r_clad_in_cm")
            dims.append(("燃料填充直径" if _is_fill else "芯块直径") + f"{_rf*2:g}cm")
        if p.get("r_clad_out_cm") is not None:
            dims.append(f"包壳外径{p['r_clad_out_cm']*2:g}cm")
        elif p.get("r_clad_in_cm") is not None:
            dims.append(f"包壳内径{p['r_clad_in_cm']*2:g}cm")
    if cb:
        if dims:
            cb.append("、".join(dims))
        segs.append("、".join(cb))
    elif dims:
        segs.append("、".join(dims))

    if p.get("pitch_cm") is not None and not is_sphere:
        segs.append((f"板间距(水道){p['pitch_cm']:g}cm" if is_plate else f"栅距{p['pitch_cm']:g}cm"))

    mod = p.get("moderator") or "H2O"
    mb = [_mat_name(mod) + "慢化剂"]
    rho = p.get("moderator_density_explicit")
    if rho is None:
        rho = p.get("moderator_density")
    if rho is not None:
        mb.append(f"密度{rho:g} g/cm³")
    if p.get("boron_ppm") is not None:
        mb.append(f"硼浓度{p['boron_ppm']:g} ppm")
    segs.append("、".join(mb))

    asm = []
    ng = p.get("n_guide_tubes")
    if ng is not None:
        gtd = []
        if p.get("guide_tube_inner_cm") is not None:
            gtd.append(f"内径{p['guide_tube_inner_cm']*2:g}cm")
        if p.get("guide_tube_outer_cm") is not None:
            gtd.append(f"外径{p['guide_tube_outer_cm']*2:g}cm")
        asm.append(f"{ng}根导向管" + ("(" + "、".join(gtd) + ")" if gtd else ""))
    ncr = p.get("n_control_rods")
    crmat = p.get("control_rod_material")
    if ncr is not None and crmat:
        asm.append(f"{ncr}根{crmat}控制棒")
    elif ncr is not None:
        asm.append(f"{ncr}根控制棒")
    elif crmat:
        asm.append(f"{crmat}控制棒")
    nbp = p.get("n_burnable_poison")
    gd = p.get("gd2o3_wt_pct")
    if nbp is not None and gd is not None:
        asm.append(f"{nbp}根可燃毒物棒(Gd2O3 {gd:g}wt%)")
    elif nbp is not None:
        asm.append(f"{nbp}根可燃毒物棒")
    elif gd is not None:
        asm.append(f"Gd2O3 {gd:g}wt%可燃毒物")
    if p.get("n_measurement_tubes") is not None:
        asm.append(f"{p['n_measurement_tubes']}根中心测量管")
    if asm:
        segs.append("、".join(asm))

    rmat = p.get("reflector_material")
    rthick = p.get("reflector_thickness_cm")
    # A reflector is actually modeled only when BOTH material AND thickness
    # are present (mirrors script_generator has_refl). A reflector_material
    # set without thickness (e.g. LLM hallucination from moderator text)
    # produces NO reflector cell - the boundary stays reflective (infinite
    # lattice) - so claiming a reflector here would contradict the leakage
    # text. (#analyzer-refl-consistency)
    if rmat and rthick is not None and rthick > 0:
        rsides = p.get("reflector_sides") or []
        side_str = "/".join(_side_label(p, s) for s in rsides) if rsides else "全包"
        rseg = _mat_name(rmat) + "反射层"
        rseg += f"厚{rthick:g}cm"
        rseg += f"({side_str})"
        segs.append(rseg)
    else:
        # 无限栅格(无泄漏)场景边界是反射的, 不是"裸堆"——"裸堆"特指真空
        # 外边界, 与"反射边界=无限栅格"矛盾。
        if _leakage(p)[0] == "none":
            segs.append("无反射层(反射边界=无限栅格)")
        else:
            segs.append("无反射层(裸堆)")

    env = []
    if p.get("height_cm") is not None:
        env.append(f"活性高度{p['height_cm']:g}cm")
    if p.get("temp_K") is not None:
        env.append(f"温度{p['temp_K']:g}K")
    if p.get("pressure_MPa") is not None:
        env.append(f"压力{p['pressure_MPa']:g}MPa")
    if env:
        segs.append("、".join(env))

    return "；".join(segs) + "。"

def _source_method(source):
    """Human-readable description of how k_eff was obtained, so the
    analysis text never claims a method (e.g. "两级GP") that contradicts
    the actual data source (e.g. VM直跑)."""
    if source in ("gp_finite_surrogate",):
        return "由k_inf×P(B²,M²_eff)两级GP给出"
    if source in ("gp_surrogate",):
        return "由GP k_inf代理给出"
    if source in ("case_library_exact",):
        return "由案例库精确命中给出"
    if source in ("case_library_tolerance",):
        return "由案例库容差插值给出"
    if source in ("openmc_vm_noncascade", "openmc_execute",
                  "openmc_execute_dynamic", "depletion_vm_generated"):
        return "由OpenMC VM真实蒙卡直接计算"
    if source:
        return f"由{source}给出"
    return "由OpenMC VM真实蒙卡直接计算"


def analyze(params, k_eff, k_std, nearest=None, runtime=None, note=None, source=None):
    """Return (analysis_text, structured_result).

    note: optional source-aware line (tolerance-interpolation or feedback
    writeback notice) prepended after the headline, supplied by the pipeline.
    """
    leakage, has_h, has_r = _leakage(params)
    finite = leakage != "none"
    crit = criticality(k_eff, k_std, finite=finite, params=params, leakage=leakage)
    if finite and leakage == "sphere":
        # 球形堆芯(显式半径)是三维有限模型, 不存在未建模边界: k_eff 就是
        # 该小球堆的真实值, 不套用"真实有限堆因完整泄漏降至~1.0"的说法。
        desc, tail = _FINITE_DESC["sphere"]
        b_desc = _sphere_boundary_desc(params)
        desc = desc.format(r_desc=b_desc)
        parts = [f"k-eff = {k_eff:.5f} ± {k_std:.5f}（{crit}）。"]
        parts.append(f"该结果为{desc}，{_source_method(source)}。{tail}。")
    elif finite:
        desc, tail = _FINITE_DESC[leakage]
        if leakage == "axial":
            b_desc = _axial_boundary_desc(params)
        elif leakage == "radial":
            b_desc = _radial_boundary_desc(params)
        else:
            b_desc = _2d_boundary_desc(params)
        desc = desc.format(h=params.get("height_cm"),
                           b_desc=b_desc,
                           r_desc=b_desc,
                           radial_word=_radial_word(params))
        tail = tail.format(radial_word=_radial_word(params))
        # plate / multi-pin assemblies are not a "单栅元"; use the geometry
        # noun so the description matches the actual model (#lattice-desc).
        geo = _geo_term(params)
        if geo != "单栅元":
            desc = desc.replace("单栅元", geo)
        parts = [f"k-eff = {k_eff:.5f} ± {k_std:.5f}（{crit}）。"]
        parts.append(f"该结果为{desc}，{_source_method(source)}。"
                     f"{tail}；真实有限堆因完整泄漏+控制会降至~1.0。")
    else:
        _multi = (params.get("geometry_type") in ("lattice", "plate", "sphere")
                  or (params.get("n_pins") is not None and params["n_pins"] > 1))
        _inf_word = "无限栅格" if _multi else "无限栅元"
        parts = [f"k-eff = {k_eff:.5f} ± {k_std:.5f}，系统处于{crit}。"]
        parts.append(f"该结果为{_inf_word}(反射边界，无泄漏)k_inf，{_source_method(source)}；真实有限堆因泄漏会降低。")
    if note:
        parts.append(note)

    # convergence report for real MC runs (#convergence): the user expects a
    # converged result, not a single under-sampled run. Report the statistical
    # sigma in pcm and whether it meets the <100pcm target; flag under-sampled
    # runs so a too-noisy k is not read as a precise verdict.
    _vm_sources = ("openmc_execute", "openmc_vm_noncascade",
                   "openmc_execute_dynamic", "depletion_vm_generated")
    if source in _vm_sources and k_std:
        sigma_pcm = k_std * 1e5
        if sigma_pcm < 50:
            conv = "统计收敛良好"
        elif sigma_pcm < 100:
            conv = "统计收敛"
        else:
            conv = "未充分收敛(可增大--batches/粒子数)"
        parts.append(f"【收敛性】蒙卡统计不确定度±{sigma_pcm:.0f}pcm，{conv}。")

    # full configuration description (P2: complete field coverage)
    cfg = config_summary(params)
    parts.append("【构型】" + cfg)

    # physics interpretation of the config
    fuel = _fuel_name(params.get("fuel", "UO2"))
    enr_label = "Pu份额" if fuel == "MOX" else "富集度"
    if params.get("enrichment") is not None:
        _e = params["enrichment"]
        _fissile = "裂变材料充足。" if _e >= 0.04 else "裂变材料相对较少。"
        if fuel == "MOX":
            parts.append(f"{enr_label}{pct(_e)}的{fuel}，{_fissile}")
        else:
            if _e >= 0.20:
                _grade = "高浓铀(HEU)"
            elif _e >= 0.05:
                _grade = "高Assay低浓铀(HALEU)"
            else:
                _grade = "低浓铀(LEU)"
            parts.append(f"{enr_label}{pct(_e)}的{fuel}({_grade})，{_fissile}")
    
    if params.get("temp_K") is not None and params["temp_K"] >= 600:
        parts.append(f"温度{params['temp_K']:g}K较高，多普勒与慢化负反馈使k相对冷态降低。")

    # comparison to nearest case (P1#4: explicit param binding)
    if nearest and nearest.get("k_eff") is not None and _baseline_comparable(params):
        nk = nearest["k_eff"]
        dk = k_eff - nk
        diff_str = _param_diffs(params, nearest)
        bind = f"参数绑定[{diff_str}]" if diff_str else "参数绑定[无]"
        # Cross-geometry check BEFORE the delta-k line so the phrasing is
        # consistent: saying "偏高/偏低" (a param-driven
        # verdict) then "不可归因于参数" is
        # self-contradictory. (#analyzer-xgeom)
        _q_is_lat = (params.get("geometry_type") == "lattice"
                     or (params.get("n_pins") is not None and params["n_pins"] > 1))
        _c_geo = (nearest.get("geometry") or "").lower()
        _c_is_lat = ("lattice" in _c_geo) and ("pin" not in _c_geo)
        _cross_geom = _q_is_lat != _c_is_lat
        if _cross_geom:
            _attr = "几何差异(组件vs栅元)为主"
            if diff_str:
                _attr += "，参数差异亦有贡献"
            parts.append(f"基准对比({bind}): 与{nearest.get('case_id','')}(k={nk:.5f})相比，"
                         f"Δk = {dk:+.5f}（{_attr}，不可直接归因于单一参数）。")
        else:
            parts.append(f"基准对比({bind}): 与{nearest.get('case_id','')}(k={nk:.5f})相比，"
                         f"Δk = {dk:+.5f}({'偏高' if dk>0 else '偏低'})。")
        if abs(dk) < 0.001:
            parts.append("差异在统计不确定度内，可视为一致。")
    elif nearest and nearest.get("k_eff") is not None:
        parts.append("基准对比: 无可比基准案例（案例库仅含UO2+H2O方形栅元k_inf；"
                     "当前构型物理量不同，Δk无意义，已跳过）。")

    text = "".join(parts)
    structured = {"k_eff": k_eff, "k_std": k_std, "criticality": crit,
                  "nearest_case": nearest, "runtime_s": runtime, "note": note,
                  "leakage": leakage, "config": cfg, "source": source}
    return text, structured

if __name__ == "__main__":
    print(analyze({"enrichment":0.045,"temp_K":600,"pitch_cm":1.26}, 1.385795, 0.001784,
                  nearest={"case_id":"grid_003","query_nl":"富集度4%...","k_eff":1.363789,
                           "enrichment":0.04,"pitch_cm":1.26,"temp_K":600}))