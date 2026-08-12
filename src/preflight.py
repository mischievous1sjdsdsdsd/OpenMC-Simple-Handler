"""preflight.py — VM pre-execution checks.

Catches geometry/material problems BEFORE sending a script to the OpenMC VM,
so the Hcf003 "Too few source sites" crash (5-minute MPI abort) becomes a
sub-second local rejection with an actionable message.

Checks:
  1. source_fraction  — fissionable volume fraction inside the source box.
                        OpenMC rejects below 5% (source_rejection_fraction).
  2. material_coverage— every cell fill references a defined material.
  3. dimension_sanity — r_fuel < r_clad_in < r_clad_out, pitch > 2*r_clad_out.
  4. unsupported      — configs the generator cannot faithfully model are
                        flagged (not silently downgraded).
  5. sphere_scope     — single-pebble (unit-cell) sphere mode only accepts
                        realistic pebble dimensions (1.5~4 cm radius); a
                        small "pebble" is a kernel/lattice model, not a bed.
"""
from schema import is_missing
from geometry_spec import GeometrySpec, Issue

SOURCE_REJECTION_THRESHOLD = 0.05   # OpenMC default

# Sphere single-pebble (unit-cell) mode is only meaningful for realistic
# pebble dimensions; a small sphere is a fuel-kernel/infinite-lattice model,
# not a pebble bed. HTGR pebbles are ~3 cm radius (graphite matrix, no clad).
PEBBLE_R_MIN = 1.5
PEBBLE_R_MAX = 4.0


def preflight(spec, params):
    """Run all preflight checks. Returns (passed, issues, notes)."""
    issues = []
    notes = []

    # 1. geometry spec self-validation
    issues.extend(spec.validate())

    # 2. source fraction
    frac = spec.estimate_source_fraction()
    if frac < SOURCE_REJECTION_THRESHOLD:
        issues.append(Issue("error", "source",
            f"源可裂变分数={frac*100:.2f}% < {SOURCE_REJECTION_THRESHOLD*100:.0f}%阈值。"
            f"这会导致OpenMC 'Too few source sites'崩溃。"
            f"常见原因: r_fuel={spec.pin.r_fuel:.3f}cm 远小于栅格尺寸"
            f"(可能误用了PWR默认0.41cm而非填充管半径)。"))
    elif frac < 0.15:
        issues.append(Issue("warn", "source",
            f"源可裂变分数={frac*100:.1f}% 偏低(<15%), 收敛可能较慢。"))

    # 3. sphere pebble scope: single-pebble unit-cell mode only accepts
    # realistic pebble dimensions. A tiny "pebble" (e.g. 0.5 cm UO2 + clad
    # sphere) is a fuel-kernel infinite lattice, not a pebble bed; the
    # homogenized-core mode (radius_cm given) is unaffected.
    if params.get("geometry_type") == "sphere" and params.get("radius_cm") is None:
        rf = spec.pin.r_fuel
        if rf is not None and not (PEBBLE_R_MIN <= rf <= PEBBLE_R_MAX):
            issues.append(Issue("error", "r_fuel_cm",
                f"球形单胞(pebble)模式燃料半径{rf:.3f}cm超出真实pebble范围"
                f"({PEBBLE_R_MIN}~{PEBBLE_R_MAX}cm, HTGR典型≈3cm)。"
                f"更小的尺寸是燃料芯块/小球的无限栅格而非pebble bed；"
                f"若想要均质球芯，请给堆芯半径(如\"堆芯半径25cm\")。"))

    # 4. pitch vs clad (pin-cell / lattice, and sphere single-pebble mode).
    # plate has no rod pitch (its 'pitch' is a water-channel gap) and a
    # homogenized sphere core (radius_cm given) has no clad, so both stay
    # exempt. Sphere single-pebble mode DOES have a clad sphere + reflective
    # pitch box: an oversized pebble is invalid geometry that would otherwise
    # die in OpenMC with an obscure "lost particles" MPI abort.
    _geom = params.get("geometry_type")
    _pebble_mode = _geom == "sphere" and params.get("radius_cm") is None
    if spec.lattice.pitch and spec.pin.r_clad_out and (
            _geom not in ("plate",) and not (_geom == "sphere" and not _pebble_mode)):
        if spec.lattice.pitch < 2 * spec.pin.r_clad_out:
            if _pebble_mode and params.get("pitch_cm") is None:
                issues.append(Issue("error", "pitch_cm",
                    f"pebble(包壳外径{2*spec.pin.r_clad_out:.3f}cm)装不进默认栅距1.0cm，请显式给出栅距(如\"栅距7cm\")"))
            elif _pebble_mode:
                issues.append(Issue("error", "pitch_cm",
                    f"栅距{spec.lattice.pitch:.3f} < 2×包壳外径{2*spec.pin.r_clad_out:.3f}, pebble装不进栅元(重叠)"))
            else:
                issues.append(Issue("error", "pitch_cm",
                    f"栅距{spec.lattice.pitch:.3f} < 2×包壳外径{2*spec.pin.r_clad_out:.3f}, 燃料棒重叠"))

    # 5. unsupported config (non-silent)
    fuel = params.get("fuel")
    mod = params.get("moderator")
    clad = params.get("clad_material")
    if fuel and fuel not in ("UO2", "MOX"):
        issues.append(Issue("warn", "fuel",
            f"燃料{fuel}不在验证库(UO2/MOX), 结果可能不准确"))
    # The script generator has dedicated material blocks for D2O, Graphite and
    # mixed (H1/H2 blend) moderators, so they are modelled faithfully -- just
    # off the validated GP cascade. Only flag truly-unknown moderators.
    _SUPPORTED_MODS = ("H2O", "D2O", "Graphite", "mixed")
    if mod and mod not in _SUPPORTED_MODS:
        issues.append(Issue("warn", "moderator",
            f"慢化剂{mod}无专属材料块, 将退化为轻水, 结果可能与请求不符"))
    if clad and clad not in ("Zircaloy-4",):
        issues.append(Issue("warn", "clad_material",
            f"包壳{clad}不在验证库(仅Zr-4), 将用对应材料建模"))

    errors = [i for i in issues if i.severity == "error"]
    passed = len(errors) == 0

    if passed:
        notes.append(f"preflight通过: 源分数={frac*100:.1f}%, "
                     f"{len(issues)}个警告(非致命)")
    return passed, issues, notes
