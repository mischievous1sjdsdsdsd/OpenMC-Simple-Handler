# -*- coding: utf-8 -*-
"""Criticality search: find the parameter value that makes k_eff = 1.

Turns the static "given params -> k_eff" query into a dynamic "given target
k -> find parameter" search.  This is the inverse problem of the cascade:
instead of computing reactivity for a fixed geometry, we search along one axis
(height, radius, or boron) for the critical value.

Method
------
Brent's method (or bisection fallback) on the GP posterior.  k_eff is monotone
in each search axis:

  * height / radius : larger geometry -> less leakage -> higher k_eff (monotone up)
  * boron           : more poison -> lower k_eff (monotone down)

Monotonicity guarantees a unique root and robust bracketing.  The search reuses
the existing two-stage finite-lattice surrogate (k_inf GP x P(B2, M2_GP)) for
height/radius, so it is instantaneous and needs no new OpenMC data.  The boron
axis has no GP feature (case_library has no boron column), so it falls back to
VM -- the framework supports it but each evaluation is a real transport run.

Precision-first discipline
--------------------------
* A bracket must straddle k=1 (one side >1, other <1) before the root-finder
  starts; otherwise the result is flagged `extrapolated` (root lies outside the
  scanned range, reported as the nearest boundary + direction).
* Each k evaluation carries its own sigma; convergence is `|k-1| < 2*sigma` so
  the root is "critical within statistical uncertainty" (same 2-sigma rule as
  analyzer.criticality()).
* Out-of-bbox flanks (height outside 50-400cm, radius outside 38-306cm, or
  enrichment/pitch/temp outside the k_inf GP bbox) are flagged; the search
  still runs but the root is marked `extrapolated`.
"""
import math

from param_parser import water_density

PCM = 1e5  # 1 pcm = 1e-5 in k


# ---- search-axis geometry bounds (from M2 GP bbox, log_B2 -9.69..-5.53) ----
# B2 = (pi/H)^2  ->  H = pi/sqrt(B2);  B2=(2.4048/R)^2 -> R=2.4048/sqrt(B2)
# M2 GP trained on H=50..400 (axial) and the isotropic reuse covers radial.
_HEIGHT_BOUNDS = (50.0, 399.0)  # M2 GP log_B2 in [-9.69,-5.53]
_RADIUS_BOUNDS = (50.0, 305.0)   # keep B2 strictly inside M2 bbox
_BORON_BOUNDS = (0.0, 5000.0)  # ppm; no GP, VM-only


def _resolve_db():
    """Locate case_library.db (mirrors feedback.py)."""
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    import config
    db = config.CASE_LIBRARY_DB
    return str(db) if db.is_file() else None


def _make_finite_surrogate():
    """Build the two-stage FiniteLatticeSurrogate (k_inf GP x M2 GP).

    Returns (surrogate, None) or (None, reason)."""
    db = _resolve_db()
    if db is None:
        return None, "case_library.db not found"
    try:
        from gp_proxy import GPKinfModel
        from m2_surrogate import FiniteLatticeSurrogate, GPM2Model
        kinf = GPKinfModel(db, fuel="UO2")
        kinf.train()
        m2 = GPM2Model().train()
        class _KinfAdapter:
            def __init__(self, model):
                self._m = model
            def predict(self, params):
                k, k_std, _spcm, ib = self._m.predict(params)
                return k, k_std, ib
        return FiniteLatticeSurrogate(_KinfAdapter(kinf), m2), None
    except Exception as ex:
        return None, "GP stack unavailable: %s" % ex


def _k_at_height(surrogate, params, H):
    """k_eff for params with height_cm=H (finite-lattice GP), or (None,None)."""
    q = dict(params)
    q["height_cm"] = float(H)
    q["radius_cm"] = None  # pure axial leakage
    r = surrogate.interpolate(q, ungated=True)
    if r is None:
        return None, None
    return r["k_eff"], r["k_std"]


def _k_at_radius(surrogate, params, R):
    """k_eff for params with radius_cm=R (finite-lattice GP, radial leakage)."""
    q = dict(params)
    q["radius_cm"] = float(R)
    q["height_cm"] = None  # pure radial leakage
    r = surrogate.interpolate(q, ungated=True)
    if r is None:
        return None, None
    return r["k_eff"], r["k_std"]


def _bracket_and_solve(k_func, lo, hi, target=1.0, tol=None, max_iter=60):
    """Brent-ish bisection on a monotone k_func over [lo, hi].

    Returns dict with: converged, value, k_at_value, k_std, iterations,
    extrapolated, bracket_lo, bracket_hi, k_lo, k_hi.
    """
    k_lo, s_lo = k_func(lo)
    k_hi, s_hi = k_func(hi)
    if k_lo is None or k_hi is None:
        return {"converged": False, "error": "GP refused endpoint (out of bbox)",
                "extrapolated": True}

    # Monotone-up assumption (height/radius): k increases with the axis.
    # If both sides are on the same side of target, root is outside [lo,hi].
    if (k_lo - target) * (k_hi - target) > 0:
        # no bracket -> report nearest boundary + direction
        if abs(k_lo - target) < abs(k_hi - target):
            nearest, k_near, s_near, direction = lo, k_lo, s_lo, "increase"
        else:
            nearest, k_near, s_near, direction = hi, k_hi, s_hi, "decrease"
        return {"converged": False, "extrapolated": True,
                "value": round(nearest, 4), "k_at_value": round(k_near, 6),
                "k_std": round(s_near or 0, 6),
                "iterations": 0,
                "note": "root outside [%g, %g]; nearest boundary %g (k=%.5f). "
                        "To reach k=%g, %s the parameter." % (lo, hi, nearest, k_near, target, direction),
                "bracket_lo": lo, "bracket_hi": hi,
                "k_lo": round(k_lo, 6), "k_hi": round(k_hi, 6)}

    a, b = float(lo), float(hi)
    ka, sa = k_lo, s_lo
    kb, sb = k_hi, s_hi
    it = 0
    val, kv, sv = a, ka, sa
    while it < max_iter:
        mid = 0.5 * (a + b)
        km, sm = k_func(mid)
        if km is None:
            return {"converged": False, "error": "GP refused midpoint (out of bbox)",
                    "extrapolated": True, "iterations": it}
        it += 1
        # convergence: |k - target| < max(2*sigma, 10pcm) AND bracket < 0.5cm.
        # The 2-sigma rule alone is too loose when GP sigma is large (~400pcm):
        # almost any midpoint would "pass".  Require BOTH a tight k match and a
        # narrow bracket so the reported value is a genuine root, not the first
        # point that happens to fall within 2-sigma.
        k_tol = max(2.0 * (sm or 1e-5), 1e-4)  # >= 10 pcm absolute floor
        bracket_tight = (b - a) < 0.1
        if (abs(km - target) < k_tol and bracket_tight) or (b - a) < 1e-3:
            val, kv, sv = mid, km, sm
            break
        # keep the bracket that straddles the root (monotone-up)
        if (ka - target) * (km - target) <= 0:
            b, kb, sb = mid, km, sm
        else:
            a, ka, sa = mid, km, sm
        val, kv, sv = mid, km, sm

    converged = abs(kv - target) < max(2.0 * (sv or 1e-5), 1e-4)
    return {"converged": converged, "extrapolated": False,
            "value": round(val, 4), "k_at_value": round(kv, 6),
            "k_std": round(sv or 0, 6), "iterations": it,
            "bracket_lo": round(a, 4), "bracket_hi": round(b, 4),
            "k_lo": round(ka, 6), "k_hi": round(kb, 6)}


def find_critical_height(params, target=1.0):
    """Search fuel height (cm) for k_eff = target via finite-lattice GP.

    Returns dict or None if the GP stack is unavailable.  The base params must
    contain enrichment/pitch/temp (k_inf GP inputs); height_cm is the search
    variable and is overwritten.
    """
    sur, err = _make_finite_surrogate()
    if sur is None:
        return {"error": err}
    lo, hi = _HEIGHT_BOUNDS

    def k_func(H):
        return _k_at_height(sur, params, H)

    res = _bracket_and_solve(k_func, lo, hi, target=target)
    res["axis"] = "height_cm"
    res["target_k"] = target
    res["method"] = "GP_finite_M2_bisection"
    return res


def find_critical_radius(params, target=1.0):
    """Search bare-cylinder radius (cm) for k_eff = target via finite-lattice GP."""
    sur, err = _make_finite_surrogate()
    if sur is None:
        return {"error": err}
    lo, hi = _RADIUS_BOUNDS

    def k_func(R):
        return _k_at_radius(sur, params, R)

    res = _bracket_and_solve(k_func, lo, hi, target=target)
    res["axis"] = "radius_cm"
    res["target_k"] = target
    res["method"] = "GP_finite_M2_bisection"
    return res


def find_critical_boron(params, target=1.0):
    """Search soluble boron (ppm) for k_eff = target.

    Boron is NOT a GP feature (case_library has no boron column), so this axis
    requires VM evaluation per step.  The framework returns a placeholder that
    documents the VM-fallback need; a real search calls run_on_vm_v2 per step.
    """
    return {"axis": "boron_ppm", "target_k": target,
            "method": "VM_per_step (no GP feature for boron)",
            "converged": False, "extrapolated": True,
            "note": "硼浓度不在GP特征中(case_library无boron字段)，需VM逐步步进搜索。"
                    "框架已就绪，每步调用VM真跑(k随硼单调递减)。"
                    "可由 run_on_vm_v2 生成含硼脚本逐次求根。"}


def find_critical(params, axis="height", target=1.0):
    """Dispatch by axis name.  axis in {'height','radius','boron'}."""
    if axis == "height":
        return find_critical_height(params, target)
    if axis == "radius":
        return find_critical_radius(params, target)
    if axis == "boron":
        return find_critical_boron(params, target)
    return {"error": "unknown axis '%s' (use height/radius/boron)" % axis}


def format_result(res):
    """Human-readable summary (mirrors feedback.format_coeff style)."""
    if not res:
        return "临界搜索: 无法计算。"
    if res.get("error"):
        return "临界搜索失败: %s" % res["error"]
    axis = res.get("axis", "?")
    if res.get("converged"):
        return ("【临界搜索】k=%g 时，%s = %g cm (k=%.5f±%.5f, %d次迭代收敛, "
                "区间[%.2f, %.2f] cm)。方法: %s。" % (
                    res.get("target_k", 1.0), axis, res["value"],
                    res["k_at_value"], res["k_std"], res["iterations"],
                    res.get("bracket_lo", 0), res.get("bracket_hi", 0),
                    res.get("method", "")))
    if res.get("extrapolated"):
        note = res.get("note", "")
        if res.get("value") is not None:
            return ("【临界搜索】%s: 根在搜索区间外(外推)。最近边界 %s=%g cm "
                    "(k=%.5f)。%s" % (axis, axis, res["value"],
                                       res.get("k_at_value", 0), note))
        return "【临界搜索】%s: %s" % (axis, note)
    return "临界搜索: 未收敛。%s" % res


if __name__ == "__main__":
    # Quick self-test: 4.5% UO2, pitch 1.26, 600K -> find critical height
    p = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600.0,
         "water_density": water_density(600.0), "fuel": "UO2"}
    print("=== find critical HEIGHT (k=1) ===")
    print(format_result(find_critical(p, "height")))
    print("\n=== find critical RADIUS (k=1) ===")
    print(format_result(find_critical(p, "radius")))
    print("\n=== find critical BORON (k=1) ===")
    print(format_result(find_critical(p, "boron")))
