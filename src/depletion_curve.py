"""Depletion curve storage + interpolation surrogate (Phase 1).

Maps the "cache-first" philosophy of the cascade onto burnup: instead of a
global 6D GP over (enrichment, pitch, temp, burnup) -- which would fail the
same way the fuel_T 5D GP did (length-scale degeneracy, LOPO blow-up) -- we
store complete k(burnup) curves at anchor points and interpolate:

  - burnup axis:  1-D linear interpolation *along* a single curve
  - anchor axis:  1-D linear interpolation *across* curves (enrichment/pitch)

Data model: depletion_curves.jsonl, one JSON object per curve.  This mirrors
the existing m2_results / fuel_T_results / grid_results jsonl pattern.

  {"anchor_id": "e4.5_p1.26_T600",
   "enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600, "fuel": "UO2",
   "specific_power_W_kgHM": 20000,
   "chain_file": "chain_casl_pwr.xml",
   "transport": {"batches": 50, "inactive": 20, "particles": 10000},
   "keff_curve": [{"step":0,"t_days":0,"burnup_GWd_t":0,"k_eff":1.389,"k_std":0.003}, ...],
   "isotope_evolution": {"U235": [...], "Pu239": [...], ...},
   "elapsed_s": 498.3, "run_date": "2026-08-03"}

The surrogate follows the pipeline.Surrogate contract (match/interpolate/ingest)
so _select_surrogate can dispatch to it transparently.
"""
import json
import math
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent   # src/
ROOT = HERE.parent                        # project root
import sys as _sys
if str(ROOT) not in _sys.path:
    _sys.path.insert(0, str(ROOT))
import config
CURVES_FILE = config.DEPLETION_CURVES

PCM = 1e-5

# Model interpolation errors (pcm), measured by leave-one-out validation
# on the 2%/3%/4% UO2 PWR pin-cell depletion curves (2026-08-04):
#   burnup axis:     ~700-850 pcm RMS  (linear, sparse-gap dominated)
#   enrichment axis: ~1600 pcm (linear); quadratic reduces to ~MC noise,
#                    but keep the linear-LOO value as conservative bound
#   pitch axis:      no LOO data (only 1.26 cm anchor); inherited estimate
MODEL_ERR_BURNUP_PCM = 800.0
MODEL_ERR_ENRICHMENT_PCM = 1600.0
MODEL_ERR_PITCH_PCM = 50.0


def _load_curves(path=CURVES_FILE):
    """Load all depletion curves from the jsonl file. Returns list of dicts."""
    if not path.exists():
        return []
    curves = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    curves.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return curves


def _save_curve(curve_data, path=CURVES_FILE):
    """Append a single curve (dict) to the jsonl file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    from concurrency import write_lock
    with write_lock():
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(curve_data, ensure_ascii=False) + "\n")


def _geom_sig(params):
    """Compact geometry signature for depletion-curve anchoring.

    Two queries share a depletion curve only if their geometry produces the
    same k(burnup) -- same geometry type, pin count / lattice size, and
    finite height / radius.  Returns a short stable string that becomes part
    of the anchor_id and is checked by _find_curve so a pin-cell curve is
    never mistakenly served for an assembly (or sphere) query.

    Backward compat: stored curves that predate this field default to
    "square" (all legacy curves are single pin-cells).
    """
    geo = params.get("geometry_type", "square")
    n_pins = params.get("n_pins")
    lat_type = params.get("lattice_type", "hex")
    lat_size = params.get("lattice_size")
    height = params.get("height_cm")
    radius = params.get("radius_cm")

    if geo == "sphere":
        sig = "sphere_r%s" % ("%.1f" % radius if radius is not None else "0")
    elif geo == "lattice":
        if lat_type == "hex" and n_pins and n_pins > 1:
            sig = "lattice_hex%d" % n_pins
        else:
            nx = lat_size if (lat_size and lat_size >= 2) else "n"
            sig = "lattice_sq%s" % nx
    elif geo == "plate":
        sig = "plate_n%d" % (n_pins or 1)
    elif geo == "hex":
        sig = "hex_pincell"
    else:
        sig = "square"               # default single pin-cell
    if height is not None:
        sig += "_h%d" % round(float(height))
    return sig


def _anchor_key(enrichment, pitch, temp, fuel="UO2", geom_sig="square"):
    """Generate a stable anchor identifier from the geometric parameters.

    The geom_sig encodes the geometry type (pin-cell / lattice / sphere / ...)
    so curves from different geometries never collide.  For sphere the pitch
    axis is meaningless, so it is omitted from the key.
    """
    base = f"e{enrichment:.4f}_T{int(temp)}_{fuel}_{geom_sig}"
    if not geom_sig.startswith("sphere"):
        base = f"e{enrichment:.4f}_p{pitch:.3f}_T{int(temp)}_{fuel}_{geom_sig}"
    return base


def _find_curve(curves, enrichment, pitch, temp, fuel="UO2", geom_sig="square",
                eps_e=1e-4, eps_p=1e-3, eps_t=0.5):
    """Find a curve matching the given anchor. Returns the curve dict or None.

    Matches on fuel + enrichment + temp + geometry signature.  Pitch is
    checked only for non-sphere geometries (sphere encodes its radius in the
    geom_sig and has no rod pitch).  Stored curves without a geom_sig field
    default to "square" for backward compatibility with legacy pin-cell data.
    """
    for c in curves:
        if c.get("fuel", "UO2") != fuel:
            continue
        if c.get("geom_sig", "square") != geom_sig:
            continue
        if not (abs(c["enrichment"] - enrichment) < eps_e
                and abs(c["temp_K"] - temp) < eps_t):
            continue
        if geom_sig.startswith("sphere"):
            return c                    # radius already in geom_sig
        cp = c.get("pitch_cm")
        if cp is not None and pitch is not None and abs(cp - pitch) < eps_p:
            return c
    return None


def _interp_burnup(curve, burnup):
    """1-D linear interpolation along the burnup axis of a single curve.

    Returns (k_eff, k_std) or None if burnup is outside the curve range
    (no extrapolation -- precision-first, same as _interp1d in pipeline).
    """
    pts = curve["keff_curve"]
    if not pts:
        return None
    bus = [p["burnup_GWd_t"] for p in pts]
    if burnup < bus[0] or burnup > bus[-1]:
        return None  # never extrapolate
    for i in range(len(pts) - 1):
        if bus[i] <= burnup <= bus[i + 1]:
            b1, k1, s1 = pts[i]["burnup_GWd_t"], pts[i]["k_eff"], pts[i]["k_std"]
            b2, k2, s2 = pts[i + 1]["burnup_GWd_t"], pts[i + 1]["k_eff"], pts[i + 1]["k_std"]
            if b2 == b1:
                return k1, s1
            f = (burnup - b1) / (b2 - b1)
            k = k1 + f * (k2 - k1)
            stat = math.sqrt((1 - f) ** 2 * (s1 or 0) ** 2 + f ** 2 * (s2 or 0) ** 2)
            return k, stat
    return None


def _interp_anchor(curves_on_axis, burnup, query_val, val_key):
    """1-D linear interpolation across curves along an anchor axis.

    curves_on_axis: list of (val, curve) sorted by val.
    query_val: the target value on the anchor axis.
    val_key: "enrichment" or "pitch_cm".

    Returns (k_eff, k_std) or None.
    """
    vals = [v for v, _ in curves_on_axis]
    if query_val < vals[0] or query_val > vals[-1]:
        return None  # no extrapolation across anchors
    for i in range(len(vals) - 1):
        if vals[i] <= query_val <= vals[i + 1]:
            v1, c1 = curves_on_axis[i]
            v2, c2 = curves_on_axis[i + 1]
            r1 = _interp_burnup(c1, burnup)
            r2 = _interp_burnup(c2, burnup)
            if r1 is None or r2 is None:
                return None
            if v2 == v1:
                return r1
            f = (query_val - v1) / (v2 - v1)
            k = r1[0] + f * (r2[0] - r1[0])
            stat = math.sqrt((1 - f) ** 2 * (r1[1] or 0) ** 2 + f ** 2 * (r2[1] or 0) ** 2)
            return k, stat
    return None


def _interp_anchor_quadratic(curves_on_axis, burnup, query_val):
    """Quadratic (3-point parabolic) interpolation across curves along an axis.

    Uses the three anchor curves bracketing query_val: the two nearest on
    each side (or the three nearest if query_val is at an edge).  Captures
    the concavity of k(enrichment) -- diminishing returns -- that linear
    interpolation misses (~1500 pcm systematic low-bias per LOO validation).

    curves_on_axis: list of (val, curve) sorted by val.
    Returns (k_eff, k_std) or None (falls back to caller's linear path).
    """
    vals = [v for v, _ in curves_on_axis]
    n = len(vals)
    if n < 3:
        return None  # need >=3 anchors for a parabola
    if query_val < vals[0] or query_val > vals[-1]:
        return None  # no extrapolation

    # Pick the 3 anchors closest to query_val that bracket it
    # Find the interval [i, i+1] containing query_val
    idx = None
    for i in range(n - 1):
        if vals[i] <= query_val <= vals[i + 1]:
            idx = i
            break
    if idx is None:
        return None

    # Choose a third point to form a parabola: prefer one on each side
    if idx > 0 and idx + 1 < n - 1:
        # query in middle: use idx-1, idx, idx+1  (spans across)
        # but if query is closer to idx+1, use idx, idx+1, idx+2
        if (query_val - vals[idx]) < (vals[idx + 1] - query_val):
            tri = [idx - 1, idx, idx + 1]
        else:
            tri = [idx, idx + 1, idx + 2]
    elif idx == 0:
        tri = [0, 1, 2]
    else:  # idx+1 == n-1 (last interval)
        tri = [n - 3, n - 2, n - 1]

    x0, x1, x2 = vals[tri[0]], vals[tri[1]], vals[tri[2]]
    c0, c1, c2 = curves_on_axis[tri[0]][1], curves_on_axis[tri[1]][1], curves_on_axis[tri[2]][1]

    r0 = _interp_burnup(c0, burnup)
    r1 = _interp_burnup(c1, burnup)
    r2 = _interp_burnup(c2, burnup)
    if r0 is None or r1 is None or r2 is None:
        return None

    y0, y1, y2 = r0[0], r1[0], r2[0]
    s0, s1, s2 = r0[1] or 0, r1[1] or 0, r2[1] or 0

    # Lagrange 3-point interpolation
    d01 = x0 - x1
    d02 = x0 - x2
    d12 = x1 - x2
    if d01 == 0 or d02 == 0 or d12 == 0:
        return None  # degenerate (duplicate anchors)

    l0 = (query_val - x1) * (query_val - x2) / (d01 * d02)
    l1 = (query_val - x0) * (query_val - x2) / (d01 * (-d12))
    l2 = (query_val - x0) * (query_val - x1) / (d02 * d12)

    k = l0 * y0 + l1 * y1 + l2 * y2
    stat = math.sqrt((l0 * s0) ** 2 + (l1 * s1) ** 2 + (l2 * s2) ** 2)
    return k, stat



class DepletionCurveSurrogate:
    """Surrogate for k(burnup) queries via curve interpolation.

    Follows the pipeline.Surrogate contract (match/interpolate/ingest) so the
    cascade can dispatch to it transparently.

    match():       exact anchor hit at the requested burnup point
    interpolate(): curve interpolation (burnup axis + anchor axis)
    ingest():      store a freshly computed curve into depletion_curves.jsonl
    """

    def __init__(self):
        self._curves = None

    def _curves_loaded(self):
        if self._curves is None:
            self._curves = _load_curves()
        return self._curves

    def match(self, params):
        """Exact anchor + burnup hit. Returns dict or None."""
        e = params.get("enrichment")
        p = params.get("pitch_cm")
        t = params.get("temp_K")
        bu = params.get("burnup_GWd_t")
        fuel = params.get("fuel", "UO2")
        gs = _geom_sig(params)
        # sphere has no rod pitch; all other geometries require it
        need_pitch = not gs.startswith("sphere")
        if e is None or t is None or bu is None or (need_pitch and p is None):
            return None
        curves = self._curves_loaded()
        curve = _find_curve(curves, e, p, t, fuel, gs)
        if curve is None:
            return None
        # Check if burnup is an exact point on the curve
        for pt in curve["keff_curve"]:
            if abs(pt["burnup_GWd_t"] - bu) < 1e-4:
                return {
                    "case_id": curve["anchor_id"] + f"_bu{bu:.2f}",
                    "source": "depletion_curve_exact",
                    "k_eff": pt["k_eff"],
                    "k_std": pt["k_std"],
                    "confidence": "high",
                    "anchor_id": curve["anchor_id"],
                }
        return None

    def interpolate(self, params):
        """Curve interpolation. Returns dict or None.

        Strategy (in priority order):
        1. Single-curve burnup interpolation (anchor exact hit, burnup in range)
        2. Cross-curve interpolation along enrichment axis (pitch/temp fixed)
        3. Cross-curve interpolation along pitch axis (enrichment/temp fixed)
        """
        e = params.get("enrichment")
        p = params.get("pitch_cm")
        t = params.get("temp_K")
        bu = params.get("burnup_GWd_t")
        fuel = params.get("fuel", "UO2")
        gs = _geom_sig(params)
        need_pitch = not gs.startswith("sphere")
        if e is None or t is None or bu is None or (need_pitch and p is None):
            return None
        curves = self._curves_loaded()

        # 1. Exact anchor hit -> burnup-axis interpolation
        curve = _find_curve(curves, e, p, t, fuel, gs)
        if curve is not None:
            r = _interp_burnup(curve, bu)
            if r is not None:
                k, stat = r
                return {
                    "case_id": curve["anchor_id"] + f"_bu{bu:.2f}",
                    "source": "depletion_curve_interp_burnup",
                    "k_eff": round(k, 6),
                    "k_std": stat,
                    "model_err_pcm": MODEL_ERR_BURNUP_PCM,  # within-curve LOO RMS
                    "axis": "burnup",
                    "anchor_id": curve["anchor_id"],
                    "confidence": "high",
                }

        # 2. Cross-curve along enrichment axis (pitch + temp fixed)
        #    Quadratic (parabolic) when >=3 anchors bracket the query --
        #    captures k(enrichment) concavity (diminishing returns) that
        #    linear misses.  LOO-validated bias: linear ~-1547 pcm,
        #    quadratic residual ~MC noise.  Falls back to linear for 2 anchors.
        e_curves = sorted(
            [(c["enrichment"], c) for c in curves
             if c.get("fuel", "UO2") == fuel
             and c.get("geom_sig", "square") == gs
             and (gs.startswith("sphere") or
                  (c.get("pitch_cm") is not None and p is not None
                   and abs(c["pitch_cm"] - p) < 1e-3))
             and abs(c["temp_K"] - t) < 0.5],
            key=lambda x: x[0])
        if len(e_curves) >= 3:
            r = _interp_anchor_quadratic(e_curves, bu, e)
            if r is not None:
                k, stat = r
                return {
                    "case_id": f"depl_interp_e_bu{bu:.2f}",
                    "source": "depletion_curve_interp_enrichment_quadratic",
                    "k_eff": round(k, 6),
                    "k_std": stat,
                    "model_err_pcm": MODEL_ERR_ENRICHMENT_PCM,
                    "axis": "enrichment+burnup",
                    "confidence": "medium",
                }
        if len(e_curves) >= 2:
            r = _interp_anchor(e_curves, bu, e, "enrichment")
            if r is not None:
                k, stat = r
                return {
                    "case_id": f"depl_interp_e_bu{bu:.2f}",
                    "source": "depletion_curve_interp_enrichment",
                    "k_eff": round(k, 6),
                    "k_std": stat,
                    "model_err_pcm": MODEL_ERR_ENRICHMENT_PCM,
                    "axis": "enrichment+burnup",
                    "confidence": "medium",
                }

        # 3. Cross-curve along pitch axis (enrichment + temp fixed)
        # pitch-axis interpolation is meaningless for sphere (no rod pitch)
        if not gs.startswith("sphere"):
            p_curves = sorted(
                [(c["pitch_cm"], c) for c in curves
                 if c.get("fuel", "UO2") == fuel
                 and c.get("geom_sig", "square") == gs
                 and abs(c["enrichment"] - e) < 1e-4
                 and abs(c["temp_K"] - t) < 0.5],
                key=lambda x: x[0])
        if len(p_curves) >= 2:
            r = _interp_anchor(p_curves, bu, p, "pitch_cm")
            if r is not None:
                k, stat = r
                return {
                    "case_id": f"depl_interp_p_bu{bu:.2f}",
                    "source": "depletion_curve_interp_pitch",
                    "k_eff": round(k, 6),
                    "k_std": stat,
                    "model_err_pcm": MODEL_ERR_PITCH_PCM,
                    "axis": "pitch+burnup",
                    "confidence": "medium",
                }

        return None

    def ingest(self, curve_data):
        """Store a freshly computed curve into depletion_curves.jsonl.

        Unlike the point-based Surrogate.ingest (which takes params + k_eff),
        this takes the full curve dict from the VM depletion run.
        """
        if "anchor_id" not in curve_data:
            e = curve_data["enrichment"]
            p = curve_data.get("pitch_cm")
            t = curve_data["temp_K"]
            gs = curve_data.get("geom_sig", "square")
            curve_data["anchor_id"] = _anchor_key(e, p, t,
                                                  curve_data.get("fuel", "UO2"), gs)
        curve_data["run_date"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save_curve(curve_data)
        self._curves = None  # invalidate cache
        return curve_data["anchor_id"]

    def needs_new_curve(self, params):
        """Check whether a VM depletion run is needed for this query.

        Returns True if no curve exists at the anchor (enrichment, pitch, temp)
        -- meaning a new curve must be generated.  Returns False if a curve
        exists (interpolation should handle it).
        """
        e = params.get("enrichment")
        p = params.get("pitch_cm")
        t = params.get("temp_K")
        fuel = params.get("fuel", "UO2")
        gs = _geom_sig(params)
        need_pitch = not gs.startswith("sphere")
        if e is None or t is None or (need_pitch and p is None):
            return True
        curves = self._curves_loaded()
        return _find_curve(curves, e, p, t, fuel, gs) is None


def curve_from_vm_result(vm_result, params, specific_power):
    """Convert a VM depletion result dict into a curve_data dict for ingest.

    vm_result: the 'data' field from openmc_runner.run_script() output
               (the JSON written by the depletion script).
    params:    the parsed params dict
    specific_power: W/kgHM used for the run
    """
    e = params["enrichment"]
    p = params.get("pitch_cm")
    t = params["temp_K"]
    fuel = params.get("fuel", "UO2")
    gs = _geom_sig(params)
    curve_data = {
        "anchor_id": _anchor_key(e, p, t, fuel, gs),
        "enrichment": e,
        "pitch_cm": p,
        "temp_K": t,
        "fuel": fuel,
        "geom_sig": gs,
        "water_density": params.get("water_density",
                          vm_result.get("anchor", {}).get("water_density")),
        "specific_power_W_kgHM": specific_power,
        "chain_file": vm_result.get("chain_file", "chain_casl_pwr.xml"),
        "transport": vm_result.get("transport", {}),
        "keff_curve": vm_result.get("keff_curve", []),
        "isotope_evolution": vm_result.get("isotope_evolution", {}),
        "elapsed_s": vm_result.get("elapsed_s", 0),
        "openmc_version": vm_result.get("openmc_version", ""),
        "power_W": vm_result.get("power_W", 0),
        "timesteps_days": vm_result.get("timesteps_days", []),
    }
    return curve_data


if __name__ == "__main__":
    # Quick self-test: load curves, print summary
    curves = _load_curves()
    print(f"Loaded {len(curves)} depletion curve(s) from {CURVES_FILE}")
    for c in curves:
        print(f"  {c['anchor_id']}: {len(c['keff_curve'])} points, "
              f"BU range {c['keff_curve'][0]['burnup_GWd_t']:.1f}"
              f"-{c['keff_curve'][-1]['burnup_GWd_t']:.1f} GWd/t")
