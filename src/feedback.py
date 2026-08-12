# -*- coding: utf-8 -*-
"""Apparent reactivity feedback coefficients from the existing GP surrogates.

First step of the dynamic-analysis roadmap: turn the static `temp_K` query
parameter into a reactivity coefficient dk/dT, reusing the already-trained
k_inf GP (infinite lattice) and the two-stage finite-lattice surrogate.  No new
OpenMC data is required -- this is a pure post-processing of the GP posterior.

Physics / scope
---------------
With a single `temp_K` the fuel and moderator are at the same temperature, so
the computed coefficient is the **isothermal (apparent)** temperature
coefficient: it folds together the Doppler broadening effect and the
moderator-density (MTC-like) effect.  The two cannot be separated until an
independent `fuel_T` dimension is added (a later roadmap item).  Because
water density is physically tied to temperature, `water_density` is recomputed
from `water_density(T)` at each flank point -- this co-variation is what makes
the result the *apparent* rather than a partial coefficient.

Method
------
Central finite difference on the GP posterior mean at T +/- delta_K:

    dk/dT  ~=  ( k(T+delta) - k(T-delta) ) / (2*delta)

Uncertainty (conservative -- ignores the positive correlation between two nearby
GP predictions, which would *reduce* the derivative variance):

    sigma_dk/dT  ~=  sqrt( sigma(T+delta)^2 + sigma(T-delta)^2 ) / (2*delta)

Precision-first discipline
--------------------------
* infinite route  : the raw k_inf GP `predict` is used (it already refuses
  out-of-bbox queries via `in_bounds`); no sigma gate, but the derivative's
  own sigma is reported and a 2-sigma significance flag is set.
* finite route    : flanks use `interpolate(ungated=True)` so the per-point
  150 pcm sigma gate is bypassed in derivative mode (the central difference
  cancels constant bias, and the derivative's own sigma -- divided by 2*delta
  -- is far tighter than the per-point sigma).  Bbox and physical-sanity
  gates still apply; a flank that is out-of-bbox still falls back.  This
  mirrors the infinite route, which never applies a sigma gate either.
"""
import math

from param_parser import water_density

PCM = 1e5  # 1 pcm = 1e-5 in k


def _resolve_db():
    """Locate case_library.db relative to this file (mirrors pipeline.resolve_db).

    Honors OPENMC_CASE_DB for multi-host shared-storage deployments.
    """
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    import config
    db = config.CASE_LIBRARY_DB
    return db if db.exists() else None


def _resolve_m2_jsonl():
    """Locate m2_results.jsonl (finite-lattice VM results) for truth lookup."""
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    import config
    p = config.M2_RESULTS
    return p if p.exists() else None


# Minimum temperature points to fit a local truth derivative.
MIN_TRUTH_POINTS = 3


def _truth_points_infinite(params):
    """Real OpenMC k_inf temperature points for this (fuel, enrichment, pitch).

    Sorted list of (temp_K, k_eff, k_std) from case_library.db, or [] if the
    (enrichment, pitch) combination has no temperature scan.  Duplicate
    temp_K entries (e.g. a low-precision dynamic writeback beside a grid
    point) are collapsed to the smallest-k_std row so the truth derivative
    rests on the high-precision MC run.
    """
    import sqlite3
    db = _resolve_db()
    if db is None:
        return []
    fuel = params.get("fuel", "UO2")
    e = params.get("enrichment")
    p = params.get("pitch_cm")
    if e is None or p is None:
        return []
    try:
        from concurrency import db_connect
        conn = db_connect(str(db))
        rows = conn.execute(
            "SELECT temp_K, k_eff, k_std FROM cases "
            "WHERE source LIKE 'openmc%' AND fuel=? AND enrichment=? "
            "AND pitch_cm=? AND k_eff IS NOT NULL AND k_std IS NOT NULL "
            "ORDER BY temp_K, k_std",
            (fuel, float(e), float(p))).fetchall()
        conn.close()
    except Exception:
        return []
    by_t = {}
    for t, k, ks in rows:
        if t not in by_t or ks < by_t[t][2]:
            by_t[t] = (float(t), float(k), float(ks))
    return sorted(by_t.values())


def _truth_points_finite(params):
    """Real OpenMC finite-lattice k_eff temperature points for this run line.

    Mirrors _truth_points_infinite against m2_results.jsonl, matching on
    (fuel, enrichment, pitch, height_cm).  Returns [] when the line has no
    scan (only 4.5%/1.26 has finite temperature scans today).
    """
    import json
    path = _resolve_m2_jsonl()
    if path is None:
        return []
    fuel = params.get("fuel", "UO2")
    e = params.get("enrichment")
    p = params.get("pitch_cm")
    H = params.get("height_cm")
    if e is None or p is None or H is None:
        return []
    by_t = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if r.get("status") != "ok":
                    continue
                if (r.get("fuel", "UO2") != fuel
                        or abs(float(r.get("enrichment", 0)) - float(e)) > 1e-6
                        or abs(float(r.get("pitch_cm", 0)) - float(p)) > 1e-6
                        or abs(float(r.get("height_cm", 0)) - float(H)) > 1e-6):
                    continue
                t = float(r["temp_K"]); k = float(r["k_eff"])
                ks = float(r.get("k_eff_std", 0.0))
                if t not in by_t or ks < by_t[t][2]:
                    by_t[t] = (t, k, ks)
    except Exception:
        return []
    return sorted(by_t.values())


def _truth_deriv(points, T, delta_K):
    """Local truth derivative dk/dT from real OpenMC points.

    3-point quadratic fit on the points nearest T evaluates the derivative at
    T, absorbing the temperature curvature that a plain two-point difference
    would alias.  Uncertainty propagates the MC k_std of the flanking points.
    Returns (dk_dT_pcmK, sigma_pcmK, k0, k0_std, kp, km) or None when the
    truth scan cannot bracket T.
    """
    if len(points) < MIN_TRUTH_POINTS:
        return None
    near = sorted(points, key=lambda pt: abs(pt[0] - T))[:3]
    near.sort()
    if not (near[0][0] - 1e-6 <= T <= near[-1][0] + 1e-6):
        return None  # T outside nearest triplet; cannot bracket
    ts = [pt[0] for pt in near]
    ks = [pt[1] for pt in near]
    sts = [pt[2] for pt in near]
    try:
        import numpy as _np
        coef = _np.polyfit(ts, ks, 2)
    except Exception:
        lo = near[0]; hi = near[-1]
        dk_dT = (hi[1] - lo[1]) / (hi[0] - lo[0]) * PCM
        k0 = (lo[1] + hi[1]) / 2.0
        kp = k0 + dk_dT * delta_K / PCM
        km = k0 - dk_dT * delta_K / PCM
        s_avg = max(sts[0], sts[-1])
        sig = math.sqrt(2.0) * s_avg / (2.0 * delta_K) * PCM
        return dk_dT, sig, k0, s_avg, kp, km
    dk_dT = (2.0 * coef[0] * T + coef[1]) * PCM
    k0 = float(coef[0] * T * T + coef[1] * T + coef[2])
    kp = float(coef[0] * (T + delta_K) ** 2 + coef[1] * (T + delta_K) + coef[2])
    km = float(coef[0] * (T - delta_K) ** 2 + coef[1] * (T - delta_K) + coef[2])
    s_avg = max(sts[0], sts[-1])
    sig = math.sqrt(2.0) * s_avg / (2.0 * delta_K) * PCM
    return dk_dT, sig, k0, s_avg, kp, km


class _PureGPKinf:
    """Adapter exposing the (k, k_std, in_bounds) contract the finite surrogate
    expects, backed by the raw k_inf GP (no exact-match shortcut).

    For a *derivative* we want a smooth predictor at every flank point; jumping
    between library-sigma (exact hit) and GP-sigma would inject discontinuities
    into the finite difference, so the exact-match layer is bypassed here.
    """
    def __init__(self, model):
        self._m = model

    def predict(self, params):
        k, k_std, _sigma_pcm, in_bounds = self._m.predict(params)
        return k, k_std, in_bounds


def _k_at_temp(builder, params, temp_K):
    """Return (k, k_std) for a copy of params at `temp_K` (water_density
    co-varied), or (None, None) if the surrogate refuses the point."""
    q = dict(params)
    q["temp_K"] = float(temp_K)
    q["water_density"] = water_density(float(temp_K))
    return builder(q)


def temperature_coefficient(params, delta_K=25.0):
    """Apparent isothermal temperature coefficient dk/dT.

    Returns a dict (mode/T/delta_K/k/k_std/dk_dT/sigma_pcmK/significant/
    k_plus/k_minus/note) or None if a flank point is refused (out of bbox /
    GP stack unavailable / surrogate gate fails).
    """
    T = params.get("temp_K")
    if T is None:
        return None
    T = float(T)
    d = float(delta_K)
    has_finite = params.get("height_cm") is not None or params.get("radius_cm") is not None
    if has_finite:
        return _coeff_finite(params, T, d)
    return _coeff_infinite(params, T, d)


def _coeff_infinite(params, T, d):
    # Truth-first: prefer the real OpenMC temperature scan already in
    # case_library (9 points per enrichment/pitch on a 50 K stencil) over the
    # GP posterior.  A central difference on the GP mean systematically
    # under-estimates the slope because the GP smooths the between-grid
    # curvature (validated: +8.5 pcm/K bias at T=600).  The truth scan has no
    # such bias -- it IS the physics -- so it is used whenever it can bracket
    # T.  The GP path remains the fallback when no truth scan exists.
    truth = _truth_deriv(_truth_points_infinite(params), T, d)
    if truth is not None:
        dk_dT, sig, k0, s0, kp, km = truth
        return _assemble("infinite", T, d, k0, s0, kp, km, dk_dT, sig,
                         source="truth_scan")

    from gp_proxy import GPKinfModel
    db = _resolve_db()
    if db is None:
        return None
    fuel = params.get("fuel", "UO2")
    try:
        m = GPKinfModel(db, fuel=fuel)
        m.train()  # loads the pickle cache on repeat calls
    except Exception:
        return None

    def builder(q):
        k, k_std, _spcm, ib = m.predict(q)
        if not ib:
            return None, None
        return k, k_std

    kp, sp = _k_at_temp(builder, params, T + d)
    km, sm = _k_at_temp(builder, params, T - d)
    k0, s0 = _k_at_temp(builder, params, T)
    if kp is None or km is None or k0 is None:
        return None
    dk_dT = (kp - km) / (2.0 * d)
    sig = math.sqrt((sp or 0.0) ** 2 + (sm or 0.0) ** 2) / (2.0 * d)
    return _assemble("infinite", T, d, k0, s0, kp, km, dk_dT * PCM, sig * PCM,
                     source="gp_surrogate")


def _coeff_finite(params, T, d):
    # Truth-first on the finite temperature scan (m2_results.jsonl) when this
    # run line has one.  Only 4.5%/1.26 has finite temperature scans today; all
    # other run lines fall through to the GP surrogate.
    truth = _truth_deriv(_truth_points_finite(params), T, d)
    if truth is not None:
        dk_dT, sig, k0, s0, kp, km = truth
        return _assemble("finite", T, d, k0, s0, kp, km, dk_dT, sig,
                         source="truth_scan")

    from gp_proxy import GPKinfModel
    from m2_surrogate import FiniteLatticeSurrogate, GPM2Model
    db = _resolve_db()
    if db is None:
        return None
    fuel = params.get("fuel", "UO2")
    try:
        kinf_model = GPKinfModel(db, fuel=fuel)
        kinf_model.train()
        m2 = GPM2Model()
        m2.train()
        sur = FiniteLatticeSurrogate(_PureGPKinf(kinf_model), m2)
    except Exception:
        return None

    def builder(q):
        # Derivative mode: bypass the per-point 150 pcm sigma gate.
        # The central difference cancels constant bias and the derivative's
        # own sigma (= sqrt(sp^2+sm^2)/(2*delta)) is far tighter than the
        # per-point sigma, so a per-point gate would over-reject.  Bbox and
        # physical-sanity gates still guard each flank.  Mirrors the
        # infinite route, which applies no sigma gate either.
        r = sur.interpolate(q, ungated=True)
        if r is None:
            return None, None
        return r["k_eff"], r.get("k_std")

    kp, sp = _k_at_temp(builder, params, T + d)
    km, sm = _k_at_temp(builder, params, T - d)
    k0, s0 = _k_at_temp(builder, params, T)
    if kp is None or km is None or k0 is None:
        return None
    dk_dT = (kp - km) / (2.0 * d)
    sig = math.sqrt((sp or 0.0) ** 2 + (sm or 0.0) ** 2) / (2.0 * d)
    return _assemble("finite", T, d, k0, s0, kp, km, dk_dT * PCM, sig * PCM,
                     source="gp_surrogate",
                     note_extra="?????????(???????)?GP???????????????(?+7~+15 pcm/K??)?")


def _assemble(mode, T, d, k0, s0, kp, km, pcmK, sig_pcmK,
                 source="gp_surrogate", note_extra=""):
    significant = abs(pcmK) > 2.0 * sig_pcmK
    if not significant:
        sign = "方向在不确定度内不显著"
    elif pcmK < 0:
        sign = "负反馈(稳定，固有安全特性)"
    else:
        sign = "正反馈(需关注)"
    note = ("表观等温温度系数：燃料与慢化剂同温，Doppler与慢化剂密度(MTC类)效应合并；"
            "负值代表温度升高k降低。")
    if source == "truth_scan":
        note += " 数值来自真实OpenMC温度扫描局部二次拟合(零GP偏差)。"
    elif source == "gp_surrogate":
        note += " 数值来自GP后验中心差分(导数模式，侧翼绕过单点sigma门)。"
    if note_extra:
        note += " " + note_extra
    return {
        "mode": mode, "T": T, "delta_K": d,
        "k": round(k0, 6), "k_std": s0,
        "dk_dT": round(pcmK, 3), "sigma_pcmK": round(sig_pcmK, 3),
        "significant": significant, "sign": sign,
        "k_plus": round(kp, 6), "k_minus": round(km, 6),
        "source": source, "note": note,
    }


def format_coeff(coeff):
    """Human-readable summary of a coefficient dict (or N/A string)."""
    if coeff is None:
        return "反馈系数: 无法计算(需VM或参数缺失/超bbox)。"
    sig = "" if coeff["significant"] else "(方向不显著)"
    src_tag = "[真值]" if coeff.get("source") == "truth_scan" else "[GP]"
    return ("反馈系数 dk/dT = %.2f ± %.2f pcm/K %s [%s]，k(T=%gK)=%.5f，Δ=%gK，模式=%s。%s" % (
        coeff["dk_dT"], coeff["sigma_pcmK"], src_tag, coeff["sign"],
        coeff["T"], coeff["k"], coeff["delta_K"], coeff["mode"], sig))


# ---- Route A: separated Doppler / MTC via local fuel_T stencil ----------
# Uses the fuel_T_results.jsonl probe data (fuel_T != moderator_T) to get a
# local Doppler slope at the nearest operating point, then subtracts it from
# the apparent isothermal coefficient to isolate the moderator (MTC-like) term.
#
# Scope (honest): the stencil covers 15 operating points -- 7 enrichment
# levels at the canonical pitch (1.26 cm, 600 K) plus a 3x3 (pitch x mod_T)
# fan at 4.5%.  Well-served for typical PWR queries where geometry is fixed
# and only temperature moves (the dynamic-analysis case); weakly served for
# off-pitch geometry sweeps.  The nearest-anchor distance is reported so
# callers can flag extrapolation.


def _resolve_fuel_T_data():
    """Locate fuel_T_results.jsonl; pick the candidate with the most
    records so a stale partial copy never shadows a newer fuller one."""
    import sys
    from pathlib import Path
    _root = Path(__file__).resolve().parents[1]
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))
    import config
    cands = [config.FUEL_T_RESULTS,
             Path.home() / "Downloads" / "fuel_T_results.jsonl"]
    best = None; best_n = 0
    for c in cands:
        if not c.exists():
            continue
        try:
            n = sum(1 for _ in c.read_text(encoding="utf-8").splitlines() if _.strip())
        except Exception:
            continue
        if n > best_n:
            best = c; best_n = n
    return best
def _load_doppler_slopes(path=None):
    """Return {(enrichment, pitch, mod_T): (slope_pcmK, sigma_pcmK, n)} or None.

    slope = weighted-least-squares slope of k vs fuel_T at each operating
    point (moderator held fixed) = the Doppler coefficient in pcm/K.
    """
    import json
    from collections import defaultdict
    p = path or _resolve_fuel_T_data()
    if p is None or not p.exists():
        return None
    groups = defaultdict(list)
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("status") != "ok" or d.get("k_eff") is None:
            continue
        key = (round(d["enrichment"], 4), round(d["pitch_cm"], 3),
               round(d.get("moderator_T", d.get("temp_K")), 0))
        groups[key].append((float(d["fuel_T"]), float(d["k_eff"]),
                            float(d.get("k_std", 0.0))))
    slopes = {}
    for key, pts in groups.items():
        if len(pts) < 2:
            continue
        ft0 = pts[0][0]
        Sw = Sx = Sy = Sxx = Sxy = 0.0
        for f, k, s in pts:
            w = 1.0 / (s * s + 1e-12)
            Sw += w; Sx += (f - ft0) * w; Sy += k * w
            Sxx += (f - ft0) ** 2 * w; Sxy += (f - ft0) * k * w
        det = Sw * Sxx - Sx * Sx
        if det == 0:
            continue
        slope = (Sw * Sxy - Sx * Sy) / det
        sig_slope = math.sqrt(Sw / det)
        slopes[key] = (slope * PCM, sig_slope * PCM, len(pts))
    return slopes


def _nearest_operating_point(params, slopes):
    """Return (key, normalized_distance, slope_pcmK, sigma_pcmK) or None."""
    if not slopes:
        return None, float("inf"), None, None
    keys = list(slopes.keys())
    import numpy as np
    arr = np.array(keys, dtype=float)
    lo = arr.min(axis=0); hi = arr.max(axis=0); rng = hi - lo
    rng[rng == 0] = 1.0
    q = np.array([params.get("enrichment") or 0.045,
                  params.get("pitch_cm") or 1.26,
                  params.get("temp_K") or 600.0], dtype=float)
    d = np.sqrt((((arr - lo) / rng - (q - lo) / rng) ** 2).sum(axis=1))
    i = int(d.argmin())
    key = keys[i]
    sl, sg, n = slopes[key]
    return key, float(d[i]), sl, sg


def doppler_coefficient(params):
    """Doppler dk/d(fuel_T) (moderator fixed) from the local fuel_T stencil.

    Returns dict (dk_dfuel_T/sigma/anchor/anchor_distance/quality/n_points)
    or None if no probe data.  quality: on_anchor / near_anchor / extrapolated.
    """
    slopes = _load_doppler_slopes()
    if not slopes:
        return None
    key, dist, sl, sg = _nearest_operating_point(params, slopes)
    if key is None:
        return None
    flag = ("on_anchor" if dist < 0.05 else
            "near_anchor" if dist < 0.15 else "extrapolated")
    return {"dk_dfuel_T": round(sl, 3), "sigma_pcmK": round(sg, 3),
            "anchor": {"enrichment": key[0], "pitch_cm": key[1],
                       "moderator_T": key[2]},
            "anchor_distance": round(dist, 3), "quality": flag,
            "n_points": slopes[key][2]}


def separated_coefficients(params, delta_K=25.0):
    """Separate the apparent isothermal coefficient into Doppler + MTC.

    isothermal : apparent dk/dT from the existing k_inf GP (fuel = mod = T)
    doppler    : dk/d(fuel_T) from the local fuel_T stencil (mod fixed)
    mtc        : isothermal - doppler  (moderator-density / MTC-like term)

    First-order additivity (Doppler x mod_T cross-term is small: the probe
    data show the Doppler slope is nearly flat across mod_T 500/600/700).
    Infinite-lattice only; the finite route waits on more M2 data.
    """
    iso = temperature_coefficient(params, delta_K=delta_K)
    dop = doppler_coefficient(params)
    if iso is None or dop is None:
        return None
    mtc = iso["dk_dT"] - dop["dk_dfuel_T"]
    mtc_sig = math.sqrt((iso["sigma_pcmK"] or 0) ** 2
                        + (dop["sigma_pcmK"] or 0) ** 2)
    return {
        "isothermal": iso, "doppler": dop,
        "mtc": {"dk_dT": round(mtc, 3), "sigma_pcmK": round(mtc_sig, 3),
                "note": "moderator-density (MTC-like) term = isothermal - Doppler"},
        "mode": "infinite_separated", "T": iso["T"],
    }


def format_separated(sep):
    """Human-readable summary of the separated coefficients (or N/A string)."""
    if sep is None:
        return ("分离系数: 无法计算(需fuel_T探针数据 + 等温GP)。"
                "确认 work/remote/fuel_T_results.jsonl 存在且查询在GP bbox内。")
    iso = sep["isothermal"]; dop = sep["doppler"]; mtc = sep["mtc"]
    q = {"on_anchor": "命中锚点", "near_anchor": "近锚点",
         "extrapolated": "外推(谨慎)"}.get(dop["quality"], dop["quality"])
    return ("分离反应性系数 [T=%gK, 无限栅元]:\n" % sep["T"] +
            "  等温表观 dk/dT    = %+.2f ± %.2f pcm/K\n" % (
                iso["dk_dT"], iso["sigma_pcmK"]) +
            "  Doppler dk/dfuelT = %+.2f ± %.2f pcm/K  [%s, 锚点e=%.3f p=%.2f T=%.0f 距%.3f]\n" % (
                dop["dk_dfuel_T"], dop["sigma_pcmK"], q,
                dop["anchor"]["enrichment"], dop["anchor"]["pitch_cm"],
                dop["anchor"]["moderator_T"], dop["anchor_distance"]) +
            "  慢化剂 MTC        = %+.2f ± %.2f pcm/K  (= 等温 - Doppler)\n" % (
                mtc["dk_dT"], mtc["sigma_pcmK"]) +
            "  说明: Doppler来自fuel_T探针(慢化剂固定); MTC=等温-Doppler, 一阶可加近似。")


if __name__ == "__main__":
    import sys, json
    from param_parser import parse
    if len(sys.argv) < 2:
        print('用法: python feedback.py "<查询>" [--delta 25] [--json]')
        sys.exit(1)
    query = sys.argv[1]
    delta = 25.0
    as_json = False
    separated = False
    args = sys.argv[2:]
    i = 0
    while i < len(args):
        if args[i] == "--json":
            as_json = True
        elif args[i] == "--separated":
            separated = True
        elif args[i] == "--delta" and i + 1 < len(args):
            delta = float(args[i + 1]); i += 1
        i += 1
    p = parse(query)
    if separated:
        c = separated_coefficients(p, delta_K=delta)
        if as_json:
            print(json.dumps(c, ensure_ascii=False, indent=2))
        else:
            print(format_separated(c))
    else:
        c = temperature_coefficient(p, delta_K=delta)
        if as_json:
            print(json.dumps(c, ensure_ascii=False, indent=2))
        else:
            print(format_coeff(c))
