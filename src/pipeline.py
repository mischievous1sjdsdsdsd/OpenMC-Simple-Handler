"""Cascade inference pipeline — the main demo entry point.

Flow (mirrors the reference project's cascade + precision-first philosophy):
  parse(NL->params)                  -> rule layer
  validate(physical bounds)          -> P0#1 hard gate (no silent default)
  case_library exact                 -> memory_map layer (fast, cached k-eff)
  case_library tolerance             -> interpolation layer (P0: 容差匹配)
  RAG retrieve                       -> similar cases + API knowledge
  generate script                    -> template (LLM+LoRA refines novel configs later)
  execute on VM  -> writeback        -> real OpenMC run (P0: 反馈回流)
  analyze                            -> criticality + baseline comparison + audit

P0 optimizations (see CHANGES.md):
  扩网格    — dense production grid sweep (grid_sweep.py), feeds this library.
  容差匹配  — 1-D interpolation along a scan axis, gated on <100pcm model error.
  反馈回流  — successful VM runs are written back into the library.
P0/P1 hardening:
  参数边界校验 — out-of-bounds params terminate the flow (no silent fallback).
  富集度模糊匹配 — handled in param_parser (4.5UO2 / 4.5个百分点 / 富集度4.5 ...).
  参数缺失透明化 — missing params + defaults used are listed in the output.
  基准对比参数绑定 — nearest-case comparison prints explicit param pairs.

Usage:
  python pipeline.py "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"
  python pipeline.py "..." --force-run        # always execute on VM
  python pipeline.py "..." --json             # machine-readable audit
"""
import sys, os, json, sqlite3, math, argparse, time, uuid, hashlib
from pathlib import Path

HERE = Path(__file__).resolve().parent   # src/
ROOT = HERE.parent                        # project root
sys.path.insert(0, str(HERE))             # sibling imports (param_parser, etc.)
# paramiko (vendored deps): work/pydeps may sit at root or one level up.
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import config

from param_parser import parse, validate, water_density, moderator_density
from concurrency import openmc_lock, write_lock, db_connect
from script_generator import generate_script
# ---- refactored parse->spec->generate chain (Layers 0-5) ----
from schema import MISSING, is_missing, LLM_LOW_FIELDS, REGISTRY
from regex_extractor import regex_extract
from merge import merge as merge_params
from inference import derive_all
from geometry_spec import GeometrySpec, GeometryError
from preflight import preflight
from analyzer import analyze
from rag_retriever import RagRetriever

# LLM 参数抽取器(千问)：仅当正则弱字段(装量反推/密度归属)缺失或可疑时
# 由 _llm_refine 调用，补全/纠正正则解析不了的字段。可选依赖。
try:
    import llm_extractor as _llm
    _LLM_OK = True
except Exception:
    _LLM_OK = False

# GP surrogate (validated 504-point UO2 k_inf model). Optional: if the sklearn
# stack is absent or the DB has too few points, the cascade transparently falls
# back to Linear1DSurrogate, so pipeline.py stays importable on a minimal host.
try:
    from gp_proxy import GPKinfModel, GP_GATE_PCM, have_sklearn
    _GP_OK = have_sklearn()
except Exception:
    _GP_OK = False
# M2-route finite-lattice surrogate (k_eff = k_inf * P(B2, M2_eff)).
# Optional: same sklearn dependency as gp_proxy; if the 52-point M2 data
# is absent the dispatch silently falls back to the infinite-lattice path.
try:
    from m2_surrogate import FiniteLatticeSurrogate, GPM2Model, FINITE_GATE_PCM
    _M2_OK = _GP_OK
except Exception:
    _M2_OK = False

# Depletion curve surrogate (Phase 1: burnup axis).  Optional: if the module
# is absent the cascade falls back to the fresh-fuel path for burnup queries.
try:
    from depletion_curve import DepletionCurveSurrogate, curve_from_vm_result
    from script_generator import generate_depletion_script
    _DEPL_OK = True
except Exception:
    _DEPL_OK = False

# ---- P0: equivalence gate ------------------------------------------------
EQUIV_PCM = 100.0
PCM = 1e-5
EPS_E, EPS_P, EPS_T = 1e-6, 1e-6, 0.1


def resolve_db():
    """Find case_library.db across the known layouts (robust drop-in resolver).

    Multi-host: set OPENMC_CASE_DB to an absolute path on shared storage
    (e.g. a NFS/SMB mount) so every host reads/writes the same library and the
    'learn-once' feedback is shared.  This is safe because the VM-side flock
    serializes OpenMC runs, so at most one host is writing back at a time, and
    WAL mode lets the others read concurrently.
    """
    db = config.CASE_LIBRARY_DB
    return db if db.exists() else None


def case_library_match(params):
    """Exact match on (fuel, enrichment, pitch, temp). Returns row dict or None.

    Fuel is part of the key so a UO2 query never matches a MOX row (and vice
    versa) even when enrichment/pitch/temp coincide.
    """
    db = resolve_db()
    if not db:
        return None
    conn = db_connect(db); conn.row_factory = sqlite3.Row
    e, p, t = params["enrichment"], params["pitch_cm"], params["temp_K"]
    fuel = params.get("fuel", "UO2")
    if None in (e, p, t):
        conn.close(); return None
    row = conn.execute(
        "SELECT * FROM cases WHERE source LIKE 'openmc%' AND fuel=? AND "
        "ROUND(enrichment,4)=ROUND(?,4) AND ROUND(pitch_cm,3)=ROUND(?,3) AND "
        "ROUND(temp_K,0)=ROUND(?,0) ORDER BY runtime_s DESC LIMIT 1",
        (fuel, e, p, t)).fetchone()
    conn.close()
    return dict(row) if row else None


def _openmc_cases(conn, fuel=None):
    """OpenMC-sourced cases, optionally filtered to one fuel slice."""
    if fuel is None:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM cases WHERE source LIKE 'openmc%' AND k_eff IS NOT NULL "
            "AND enrichment IS NOT NULL AND pitch_cm IS NOT NULL AND temp_K IS NOT NULL")]
    return [dict(r) for r in conn.execute(
        "SELECT * FROM cases WHERE source LIKE 'openmc%' AND k_eff IS NOT NULL "
        "AND enrichment IS NOT NULL AND pitch_cm IS NOT NULL AND temp_K IS NOT NULL "
        "AND fuel=?", (fuel,))]


def _near_eq(a, b, eps):
    return a is not None and b is not None and abs(a - b) <= eps


def _dedup_axis(pts):
    """Dedup points sharing an axis value (keep best statistics, lowest k_std)."""
    best = {}
    for x, k, s in pts:
        key = round(x, 6)
        if key not in best or (s or 9) < (best[key][2] or 9):
            best[key] = (x, k, s)
    return sorted(best.values(), key=lambda z: z[0])


def _interp1d(pts, x):
    """1-D linear interpolation with a curvature-bounded model error.

    pts: sorted, deduped list of (x, k, std). x must lie inside [min, max]
    (no extrapolation). Returns (k_interp, model_err_pcm, stat_std) or None.
    """
    if len(pts) < 2:
        return None  # need >=2 points to bracket; single point cannot interpolate
    xs = [p[0] for p in pts]
    if x < xs[0] or x > xs[-1]:
        return None  # precision-first: never extrapolate
    i = 0
    while i < len(pts) - 1 and not (pts[i][0] <= x <= pts[i + 1][0]):
        i += 1
    x1, k1, s1 = pts[i]
    x2, k2, s2 = pts[i + 1]
    if x2 == x1:
        return None
    f = (x - x1) / (x2 - x1)
    k = k1 + f * (k2 - k1)
    stat = math.sqrt((1 - f) ** 2 * (s1 or 0) ** 2 + f ** 2 * (s2 or 0) ** 2)
    d2 = None
    if i >= 1:
        x0, k0, _ = pts[i - 1]
        h1, h2 = x1 - x0, x2 - x1
        if h1 > 0 and h2 > 0:
            d2 = 2 * (((k2 - k1) / h2) - ((k1 - k0) / h1)) / (h1 + h2)
    elif i + 2 < len(pts):
        x3, k3, _ = pts[i + 2]
        h1, h2 = x2 - x1, x3 - x2
        if h1 > 0 and h2 > 0:
            d2 = 2 * (((k3 - k2) / h2) - ((k2 - k1) / h1)) / (h1 + h2)
    if d2 is None:
        return None
    model_err_k = abs(d2) * (x2 - x1) ** 2 / 8.0
    return k, model_err_k / PCM, stat


def case_library_tolerance(params):
    """P0 容差匹配: 1-D linear interpolation along a scan axis, <100pcm gate."""
    db = resolve_db()
    if not db:
        return None
    e, p, t = params["enrichment"], params["pitch_cm"], params["temp_K"]
    if None in (e, p, t):
        return None
    conn = db_connect(db); conn.row_factory = sqlite3.Row
    try:
        cases = _openmc_cases(conn, fuel=params.get("fuel", "UO2"))
    finally:
        conn.close()
    if not cases:
        return None

    axes = [
        ("enrichment", e, ("pitch_cm", p, EPS_P), ("temp_K", t, EPS_T)),
        ("pitch_cm", p, ("enrichment", e, EPS_E), ("temp_K", t, EPS_T)),
        ("temp_K", t, ("enrichment", e, EPS_E), ("pitch_cm", p, EPS_P)),
    ]
    best = None
    for axis, x, fix1, fix2 in axes:
        f1k, f1v, f1eps = fix1
        f2k, f2v, f2eps = fix2
        pts = [(c[axis], c["k_eff"], c["k_std"]) for c in cases
               if _near_eq(c[f1k], f1v, f1eps) and _near_eq(c[f2k], f2v, f2eps)]
        if len(pts) < 2:
            continue
        pts = _dedup_axis(pts)
        r = _interp1d(pts, x)
        if r is None:
            continue
        k, model_err_pcm, stat = r
        if model_err_pcm >= EQUIV_PCM:
            continue
        cand = {
            "case_id": f"interp_{axis}",
            "source": "case_library_tolerance",
            "k_eff": k, "k_std": stat,
            "model_err_pcm": model_err_pcm, "axis": axis,
            "bracket": [pts[0][0], pts[-1][0]],
            "confidence": "high" if model_err_pcm < 50 else "medium",
        }
        if best is None or model_err_pcm < best["model_err_pcm"]:
            best = cand
    return best


def writeback_case(params, k_eff, k_std, runtime, openmc_version="0.15.3",
                   library="ENDF/B-VIII.0 HDF5"):
    """P0 反馈回流: persist a successful VM result into the case library."""
    db = resolve_db()
    if not db or k_eff is None:
        return None
    e, p, t = params["enrichment"], params["pitch_cm"], params["temp_K"]
    if None in (e, p, t):
        return None
    case_id = "dyn_" + time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6]
    rho = params.get("water_density")
    nl = (f"富集度{e * 100:g}%的{params.get('fuel', 'UO2')}燃料棒，"
          f"{params.get('moderator', 'H2O')}慢化，栅距{p:g}cm，温度{t:g}K，算k-eff")
    cols = ["case_id", "source", "fuel", "enrichment", "moderator", "clad", "pitch_cm",
            "temp_K", "water_density", "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm",
            "geometry", "k_eff", "k_std", "query_nl", "confidence", "citation",
            "run_date", "openmc_version", "library", "runtime_s", "extra_json"]
    vals = [case_id, "openmc_execute_dynamic", params.get("fuel", "UO2"), e,
            params.get("moderator", "H2O"), params.get("clad_material", "Zircaloy-4"), p, t, rho,
            params.get("r_fuel_cm") or 0.4096, params.get("r_clad_in_cm") or 0.418,
            params.get("r_clad_out_cm") or 0.475, params.get("geometry_type", "square"),
            k_eff, k_std, nl, "high",
            "Real OpenMC run (dynamic feedback), ENDF/B-VIII.0",
            time.strftime("%Y-%m-%d"), openmc_version, library, runtime,
            json.dumps({"feedback": True}, ensure_ascii=False)]
    with write_lock():
        conn = db_connect(db)
        try:
            conn.execute(f"INSERT OR REPLACE INTO cases ({','.join(cols)}) "
                         f"VALUES ({','.join('?' * len(cols))})", vals)
            conn.commit()
        except Exception:
            return None
        finally:
            conn.close()
        try:
            logp = config.DYNAMIC_RESULTS
            logp.parent.mkdir(parents=True, exist_ok=True)
            with open(logp, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "case_id": case_id, "enrichment": e, "pitch_cm": p, "temp_K": t,
                    "water_density_gcm3": rho, "k_eff": k_eff, "k_std": k_std,
                    "runtime_s": runtime, "batches": None, "particles": None,
                    "tag": "dynamic", "status": "ok"}, ensure_ascii=False) + "\n")
        except Exception:
            pass
    return case_id


# ---- Surrogate interface (pluggable precision layer) ---------------------
# Abstracts the exact-match / tolerance-interpolation / feedback-writeback
# triple so the precision layer can be swapped (e.g. GP surrogate for expensive
# modalities) without touching the cascade main flow. 做法X: pure refactor,
# Linear1DSurrogate delegates to the existing module-level functions so
# behavior is unchanged; _select_surrogate is the future dispatch hook.


class Surrogate:
    """Precision-layer contract: match / interpolate / ingest.

    A concrete surrogate owns its data source (DB/partition) and its
    uncertainty model. The cascade calls match() first, falls back to
    interpolate(), and calls ingest() after a real VM run.

    match(params)        -> row dict with k_eff/k_std/case_id, or None
    interpolate(params)  -> dict with k_eff/k_std/model_err_pcm/axis/...,
                            or None (rejected: extrapolation / high curvature)
    ingest(params,...)   -> case_id of persisted run, or None
    """

    def match(self, params):
        raise NotImplementedError

    def interpolate(self, params, ungated=False):
        raise NotImplementedError

    def ingest(self, params, k_eff, k_std, runtime):
        raise NotImplementedError


class Linear1DSurrogate(Surrogate):
    """1-D linear interpolation along a scan axis, <100pcm curvature gate.

    Delegates to the existing module-level functions (zero behavior change).
    This is the current pin-cell precision layer; future modalities register
    alternative Surrogate subclasses selected by _select_surrogate().
    """

    def match(self, params):
        return case_library_match(params)

    def interpolate(self, params, ungated=False):
        return case_library_tolerance(params)

    def ingest(self, params, k_eff, k_std, runtime):
        return writeback_case(params, k_eff, k_std, runtime)


class GPSurrogate(Surrogate):
    """GP k_inf surrogate for UO2 square-pin-cell infinite lattices.

    Validated configuration (504-point grid, 5-fold CV; live DB now 508 UO2 points): MAE 32.6 pcm,
    <=100pcm 96.8%, <=200pcm 100%. Uses an anisotropic Matern kernel with
    heteroscedastic noise (each point's real MC variance).

    Safety:
      - match():        exact DB hit first (cheap, zero uncertainty). Falls
                        through to interpolate() otherwise.
      - interpolate():  GP posterior prediction, served only when (a) the query
                        is inside the training bounding box (never extrapolate)
                        and (b) the GP posterior sigma < GP_GATE_PCM. Otherwise
                        returns None -> cascade falls back to a real VM run.
      - ingest():       persists a VM run via writeback_case AND invalidates the
                        GP pickle cache so the model retrains with the new point.

    The GP model is loaded lazily and cached to a pickle next to the DB; the
    first query pays the ~20s training cost, subsequent queries are instant.
    """
    _model_cache = {}   # db_path -> GPKinfModel (process-level singleton)

    @classmethod
    def _get_model(cls, db_path, fuel="UO2"):
        key = str(db_path)
        m = cls._model_cache.get(key)
        if m is None:
            m = GPKinfModel(db_path, fuel=fuel)
            try:
                m.train()
            except Exception:
                return None
            cls._model_cache[key] = m
        return m

    def match(self, params):
        return case_library_match(params)

    def interpolate(self, params, ungated=False):
        db = resolve_db()
        if not db:
            return None
        model = self._get_model(db, fuel=params.get("fuel", "UO2"))
        if model is None:
            return None
        # GP needs all four features; water_density is derived from temp by
        # param_parser, so it should always be present for a validated query.
        if any(params.get(f) is None for f in ("enrichment", "pitch_cm",
                                               "water_density", "temp_K")):
            return None
        k_eff, k_std, sigma_pcm, in_bounds = model.predict(params)
        if k_eff is None or not in_bounds:
            return None  # out of training bounds -> refuse, fall back to VM
        if sigma_pcm > GP_GATE_PCM:
            return None  # posterior too uncertain -> fall back to VM
        # model_err_pcm reported as the GP posterior sigma; the existing cascade
        # treats <EQUIV_PCM(100) as engineering-equivalent. Since the gate is
        # already 200pcm, report sigma directly and let the note explain it is a
        # GP prediction with a quantified posterior uncertainty.
        case_id = "gp_prediction_%s" % params.get("fuel", "UO2").lower()
        return {
            "k_eff": round(k_eff, 6),
            "k_std": k_std,            # GP posterior std (already in k units)
            "model_err_pcm": sigma_pcm,
            "axis": "GP_4d",
            "bracket": "anisotropic_Matern_hetero_noise",
            "case_id": case_id,
            "confidence": "high" if sigma_pcm < EQUIV_PCM else "medium",
        }

    def ingest(self, params, k_eff, k_std, runtime):
        cid = writeback_case(params, k_eff, k_std, runtime)
        # invalidate the GP cache so it retrains with the newly ingested point
        for key in list(GPSurrogate._model_cache.keys()):
            m = GPSurrogate._model_cache.pop(key)
            try:
                m.invalidate_cache()
            except Exception:
                pass
        return cid


class _FiniteKinfProvider:
    """k_inf source for the finite-lattice route.

    Exact library hit first (sigma = real MC std, ~24 pcm); else the
    anisotropic-Matern k_inf GP.  Adapts the (k, sigma, in_bounds)
    contract that FiniteLatticeSurrogate expects.
    """
    _cache = {}

    def __init__(self, db_path, fuel="UO2"):
        self.db_path = db_path
        self.fuel = fuel

    def _model(self):
        key = str(self.db_path)
        m = self._cache.get(key)
        if m is None:
            m = GPKinfModel(self.db_path, fuel=self.fuel)
            try:
                m.train()
            except Exception:
                return None
            self._cache[key] = m
        return m

    def predict(self, params):
        row = case_library_match(params)
        if row:
            return row["k_eff"], row["k_std"], True
        m = self._model()
        if m is None:
            return None, None, False
        k, k_std, _sigma_pcm, in_bounds = m.predict(params)
        return k, k_std, in_bounds


def _get_finite_surrogate(params):
    """Build a FiniteLatticeSurrogate (k_inf lib/GP + M2 GP) or None."""
    if not _M2_OK:
        return None
    db = resolve_db()
    try:
        m2 = GPM2Model()
        m2.train()
    except Exception:
        return None
    if db is None:
        return None
    kinf = _FiniteKinfProvider(db, fuel=params.get("fuel", "UO2"))
    return FiniteLatticeSurrogate(kinf, m2)


def can_serve_cascade(params, allow_reflector_gp=False):
    """Whether the parsed query can be served by the validated GP/case-library
    cascade (UO2+H2O square pin-cell with default PWR dimensions, no burnup).

    Everything else (other fuels/moderators/claddings, non-square geometries,
    custom pin dimensions, burnup queries) parses fine and routes straight to
    a real VM run, but is NOT on the surrogate fast path. This is the front-
    door gate Boss asked for: parse everything -> if not a static UO2+H2O
    config, skip the DB-hit cascade and go directly to script generation +
    VM execution + light writeback.

    Returns (served, reason): served=False reasons route to VM directly.
    """
    fuel = params.get("fuel", "UO2")
    mod = params.get("moderator", "H2O")
    geom = params.get("geometry_type", "square")
    clad = params.get("clad_material", "Zircaloy-4")
    # Burnup axis is a separate cascade (DepletionCurveSurrogate) handled in
    # main before this gate is reached, so we only gate the k-inf/k-eff path.
    if fuel not in ("UO2",):
        return False, f"fuel={fuel}(仅UO2在GP库)"
    if mod != "H2O":
        return False, f"moderator={mod}(仅H2O在GP库)"
    if geom != "square":
        return False, f"geometry={geom}(仅方形栅元在GP库)"
    if clad != "Zircaloy-4":
        return False, f"clad={clad}(仅Zr-4在GP库)"
    if params.get("reflector_material") is not None and not allow_reflector_gp:
        return False, f"reflector={params.get('reflector_material')}(有反射层,非GP构型)"
    # Soluble boron / Gd2O3 burnable poison are VM-only dopants the GP/case
    # library was not trained on; serving them ignores the reactivity
    # hold-down and returns an unbored k_inf. Route to VM. (#boron-gate)
    if params.get("boron_ppm"):
        return False, f"boron={params.get('boron_ppm')}ppm(可溶硼,非GP构型)"
    if params.get("gd2o3_wt_pct"):
        return False, f"gd2o3={params.get('gd2o3_wt_pct')}wt%(可燃毒物,非GP构型)"
    # Multi-pin lattice (e.g. 19 rods in a hex tank): a real lattice geometry,
    # not the single-rod square pin-cell the GP was trained on. Must route to
    # the VM/template lattice branch instead of silently returning a single-pin
    # k_inf. (Gap2 guard; without this a 19-rod query hit served=True.)
    if params.get("n_pins") is not None and params["n_pins"] > 1:
        return False, f"n_pins={params['n_pins']}(多棒栅格,非GP单棒构型)"
    # Custom pin dimensions push off the validated geometry.
    if params.get("r_fuel_cm") is not None or        params.get("r_clad_in_cm") is not None or        params.get("r_clad_out_cm") is not None or        params.get("fuel_density") is not None:
        return False, "custom pin dimensions/fuel density(非验证几何)"
    return True, "UO2+H2O square Zr-4 default"


# Physics-key fields for the non-cascade dynamic cache: two configs match
# only when ALL of these are equal, so an identical re-query returns the
# cached VM k_eff instead of re-running OpenMC (137s). Includes the assembly
# descriptors (lattice_size, guide tubes, control rods, burnable poison,
# boron) that _log_vm_only records so records are fully matchable.
_DYNAMIC_KEY_FIELDS = (
    "fuel", "enrichment", "moderator", "clad_material", "d2o_fraction",
    "geometry_type", "lattice_type", "lattice_size", "pitch_cm", "temp_K",
    "height_cm", "radius_cm", "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm",
    "fuel_density", "clad_density", "water_density", "moderator_density",
    "n_pins", "n_guide_tubes", "n_control_rods", "control_rod_material",
    "n_measurement_tubes", "n_burnable_poison", "gd2o3_wt_pct", "boron_ppm",
    "reflector_material", "reflector_thickness_cm", "reflector_sides",
    "guide_tube_inner_cm", "guide_tube_outer_cm",
)


def _dyn_field_eq(a, b):
    """Equal for cache-key purposes: None==None, float~float(1e-9 rel),
    list compared as sorted string sets (reflector_sides order-independent)."""
    # normalize None <-> [] (empty list): reflector_sides can be either
    # depending on whether the web layer applied `or []`.
    if isinstance(a, list) and not a: a = None
    if isinstance(b, list) and not b: b = None
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if isinstance(a, list) or isinstance(b, list):
        la = a if isinstance(a, list) else [a]
        lb = b if isinstance(b, list) else [b]
        return sorted(str(x) for x in la) == sorted(str(x) for x in lb)
    if isinstance(a, (int, float)) or isinstance(b, (int, float)):
        try:
            fa, fb = float(a), float(b)
            return abs(fa - fb) <= 1e-9 * max(1.0, abs(fa), abs(fb))
        except (TypeError, ValueError):
            return False
    return a == b


def dynamic_exact_match(params):
    """Exact-match lookup against dynamic_results.jsonl (non-cascade VM cache).

    Non-cascade configs (assemblies, MOX, plate, sphere, ...) are written
    back to dynamic_results.jsonl by _log_vm_only but were never queried,
    so an identical re-query re-ran the full VM every time (#dyn-cache).
    This scans the log for the most recent record whose physics-key fields
    ALL match the parsed params, returning it (dict) or None. --force-run
    bypasses this at the call site.
    """
    logp = config.DYNAMIC_RESULTS
    if not logp or not logp.exists():
        return None
    best = None
    try:
        with open(logp, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("status") != "ok" or rec.get("k_eff") is None:
                    continue
                if all(_dyn_field_eq(rec.get(k), params.get(k))
                       for k in _DYNAMIC_KEY_FIELDS):
                    # case_id is timestamped -> lexicographic = recency
                    if best is None or rec.get("case_id", "") > best.get("case_id", ""):
                        best = rec
    except Exception:
        return None
    return best


def _log_vm_only(params, k_eff, k_std, runtime):
    """Light writeback for non-cascade configs: append to the dynamic jsonl
    log WITHOUT inserting into case_library.db, so the GP training set is not
    polluted by configs the surrogates were not trained on."""
    logp = config.DYNAMIC_RESULTS
    logp.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "case_id": "vm_" + time.strftime("%Y%m%d%H%M%S") + "_" + uuid.uuid4().hex[:6],
        "fuel": params.get("fuel"), "moderator": params.get("moderator"),
        "clad_material": params.get("clad_material"),
        "geometry_type": params.get("geometry_type"),
        "enrichment": params.get("enrichment"), "pitch_cm": params.get("pitch_cm"),
        "temp_K": params.get("temp_K"), "height_cm": params.get("height_cm"),
        "radius_cm": params.get("radius_cm"), "r_fuel_cm": params.get("r_fuel_cm"),
        "r_clad_out_cm": params.get("r_clad_out_cm"),
        "fuel_density": params.get("fuel_density"),
        "water_density": params.get("water_density"),
        "moderator_density": params.get("moderator_density"),
        "d2o_fraction": params.get("d2o_fraction"),
        "n_pins": params.get("n_pins"),
        "lattice_type": params.get("lattice_type"),
        "lattice_size": params.get("lattice_size"),
        "r_clad_in_cm": params.get("r_clad_in_cm"),
        "clad_density": params.get("clad_density"),
        "n_guide_tubes": params.get("n_guide_tubes"),
        "n_control_rods": params.get("n_control_rods"),
        "control_rod_material": params.get("control_rod_material"),
        "n_measurement_tubes": params.get("n_measurement_tubes"),
        "n_burnable_poison": params.get("n_burnable_poison"),
        "gd2o3_wt_pct": params.get("gd2o3_wt_pct"),
        "boron_ppm": params.get("boron_ppm"),
        "guide_tube_inner_cm": params.get("guide_tube_inner_cm"),
        "guide_tube_outer_cm": params.get("guide_tube_outer_cm"),
        "reflector_material": params.get("reflector_material"),
        "reflector_thickness_cm": params.get("reflector_thickness_cm"),
        "reflector_sides": params.get("reflector_sides"),
        "k_eff": k_eff, "k_std": k_std, "runtime_s": runtime,
        "tag": "vm_only", "status": "ok",
    }
    try:
        with write_lock():
            # Dedup-on-write: if a record whose physics-key fields ALL
            # match already exists, replace it (keep the newest result);
            # otherwise append. This keeps the log from growing without
            # bound on repeated --force-run re-runs of the same config
            # (#dyn-dedup: 84/134 rows were redundant duplicates).
            existing = []
            replaced = False
            if logp.exists():
                with open(logp, encoding="utf-8") as f:
                    for line in f:
                        s = line.strip()
                        if not s:
                            continue
                        try:
                            prev = json.loads(s)
                        except Exception:
                            existing.append(s)  # keep unparseable as-is
                            continue
                        if (not replaced and all(
                                _dyn_field_eq(prev.get(k), rec.get(k))
                                for k in _DYNAMIC_KEY_FIELDS)):
                            existing.append(json.dumps(rec, ensure_ascii=False))
                            replaced = True
                        else:
                            existing.append(s)
            if not replaced:
                existing.append(json.dumps(rec, ensure_ascii=False))
            with open(logp, "w", encoding="utf-8", newline="\n") as f:
                for s in existing:
                    f.write(s + "\n")
        return rec["case_id"]
    except Exception:
        return None


def _select_surrogate(params):
    """Dispatch hook: pick the precision-layer surrogate for a parsed query.

    UO2 square-pin-cell infinite lattices with the GP stack available use
    GPSurrogate (validated 96.8% <=100pcm on the 504-point CV grid; live DB now 508 UO2 points). Falls back
    to Linear1DSurrogate when sklearn is unavailable. param_parser does not
    emit a geometry key; the default parsed config is a square pin-cell
    reflective lattice, which is exactly what the GP k_inf model covers, so a
    missing geometry is treated as pin-cell. Future: branch on an explicit
    geometry/fuel/moderator to return a geometry-specific surrogate.
    """
    fuel = params.get("fuel", "UO2")
    mod = params.get("moderator", "H2O")
    geo = params.get("geometry", "square_pin_cell_reflective")
    # Finite-lattice (axial and/or radial leakage) query -> M2-route surrogate:
    #   k_eff = k_inf(material) * P(B2, M2_eff).
    # Axial: B2 = (pi/H)^2.  Radial: B2 = (2.4048/R)^2.  Both: sum (2-D).
    # M2 isotropy verified (M2_anisotropy_report.md) -> same GP for all modes.
    # Validated on 52 finite-height points; ~45 pcm typical at H=360.
    if _M2_OK and (params.get("height_cm") or params.get("radius_cm")) \
            and fuel == "UO2" and mod == "H2O":
        fs = _get_finite_surrogate(params)
        if fs is not None:
            return fs
    if _GP_OK and fuel == "UO2" and mod == "H2O" and geo == "square_pin_cell_reflective":
        return GPSurrogate()
    return Linear1DSurrogate()


def _leakage_class(height_cm, radius_cm):
    """Classify leakage mode so baselines compare like-for-like (k_inf vs
    k_inf, leakage vs leakage), not k_inf against a leakage-depressed k."""
    has_h = height_cm is not None
    has_r = radius_cm is not None
    if has_h and has_r:
        return "2d"
    if has_h:
        return "axial"
    if has_r:
        return "radial"
    return "infinite"


def _case_leakage_class(row):
    """Infer a stored case's leakage class from its geometry tag.

    The validated library is reflective pin-cells (infinite lattice); a future
    finite case would carry a non-reflective geometry tag instead. Accepts
    both dict and sqlite3.Row (the latter lacks .get).
    """
    try:
        geo = row.get("geometry") or ""
    except (AttributeError, TypeError):
        try:
            geo = row["geometry"] or ""
        except (KeyError, IndexError, TypeError):
            geo = ""
    geo = (geo or "").lower() if isinstance(geo, str) else ""
    if "reflective" in geo or geo in ("square", "square_pin_cell_reflective"):
        return "infinite"
    return "infinite"


def nearest_case(params, exclude_id=None):
    """Nearest case by normalized parameter distance (for comparison).

    Matches within the same leakage class first (k_inf vs k_inf, leakage vs
    leakage). The prior parametric triple-exclusion was removed: it discarded
    the very same-pitch baseline a leakage query needs to attribute its delta-k
    to leakage rather than to pitch (#baseline). When no same-class case
    exists (the library is mostly infinite pin-cells) it still returns the
    parametrically nearest case; the analyzer then surfaces the geometry diff
    so the gap is attributed to leakage, not silently blamed on pitch.
    """
    db = resolve_db()
    if not db:
        return None
    conn = db_connect(db); conn.row_factory = sqlite3.Row
    e, p, t = params["enrichment"], params["pitch_cm"], params["temp_K"]
    rho = params.get("moderator_density") or params.get("water_density")
    q_leak = _leakage_class(params.get("height_cm"), params.get("radius_cm"))
    best, best_d = None, 1e9
    fuel = params.get("fuel", "UO2")
    for r in conn.execute("SELECT * FROM cases WHERE source LIKE 'openmc%' AND k_eff IS NOT NULL AND fuel=?", (fuel,)):
        d = (((r["enrichment"] or e) - (e or 0)) / 0.03) ** 2 + \
            (((r["pitch_cm"] or p) - (p or 0)) / 0.2) ** 2 + \
            (((r["temp_K"] or t) - (t or 0)) / 200) ** 2
        # water-density term: a 0.1 g/cm3 shift moves k by ~hundreds of pcm,
        # so it must participate in the distance, not only the diff display.
        if rho is not None and r["water_density"] is not None:
            d += (((r["water_density"] or rho) - rho) / 0.1) ** 2
        # geometry/leakage mismatch penalty keeps like-for-like first. The
        # library has no stored finite cases, so a leakage query still falls
        # through to an infinite baseline; the analyzer attributes the gap
        # via the explicit geometry diff (#baseline).
        if _case_leakage_class(r) != q_leak:
            d += 5.0
        if r["case_id"] == exclude_id:
            continue
        if d < best_d:
            best, best_d = dict(r), d
    conn.close()
    return best



def _regex_geometry_consistent(raw):
    """正则-only 几何是否完整自洽，用于把 LLM 假冲突降级为警告。

    LLM 提取器在输入直接给包壳内径时，可能把“外径-内径差”误当壁厚，
    推出 r_clad_in = r_clad_out - 壁厚 偏小，触发 r_fuel>r_clad_in 的
    假几何矛盾。此时若正则已给出自洽几何（validate 通过且
    至少有一个几何字段），判定为 LLM 幻觉，冲突不致命。
    """
    try:
        m0 = merge_params(raw, llm_params=None, llm_available=False)
        d0, _ = derive_all(m0["params"])
        for key, fd in REGISTRY.items():
            if is_missing(d0.get(key)):
                d0[key] = fd.default if fd.default is not MISSING else None
        if validate(d0):
            return False
        return any(d0.get(k) is not None for k in
                    ("r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm"))
    except Exception:
        return False


def _build_derived_params(query, llm_available=False, llm_params=None):
    """New chain: regex_extract -> (LLM) -> merge -> derive_all -> validate.

    Returns (derived_params, audit_steps, merge_notes, llm_step). llm_step
    mirrors the old _llm_refine return (None | {status: ok|error|conflict})
    so main()'s conflict handling works unchanged.

    Schema *soft* defaults (fuel/moderator/clad_material/geometry_type/target)
    are applied for absent fields so the cascade gate + writeback see the same
    defaults old parse() produced; hard-MISSING fields (r_fuel etc.) become
    None and are caught by GeometrySpec/preflight instead of silently defaulted.
    """
    from schema import REGISTRY
    from merge import needs_llm
    steps = []
    llm_step = None
    raw, evd = regex_extract(query)
    steps.append({"step": "parse", "method": "regex_extractor",
                  "confidence": "regex",
                  "fields": sorted(k for k in raw if k != "query")})
    # LLM fallback: trigger when ANY llm_low field is MISSING after regex
    # (replaces the old _needs_llm narrow triggers that never fired for
    # Hcf003, where r_fuel+fuel_mass were both absent). The LLM is used ONLY
    # when its server is already running -- auto-starting a llama.cpp server
    # during parse is slow/unreliable and would hang the pipeline. Inference +
    # preflight handle underspecified fields without it (Hcf003's r_fuel is
    # derived from clad_inner deterministically).
    if llm_params is None and llm_available and needs_llm(raw):
        # (#llm-wait): wait for the LLM server instead of a single 5s
        # probe-and-give-up. llama-server runs -ngl 0 (CPU-only, ~10 t/s,
        # ~40s/inference) on 4 threads; transient unavailability (OS
        # scheduling, brief restart, connection reset) made the old single
        # probe fail, silently skipping LLM extraction and dropping
        # fuel_mass_g -> wrong density. _wait_for_server retries /health
        # through transient failures (common case returns instantly).
        try:
            _alive = _llm._wait_for_server()
        except Exception:
            _alive = False
        if _alive:
            try:
                r = _llm.extract(query, start_server=False)
            except Exception as ex:
                llm_step = {"step": "llm_refine", "method": "llm_qwen",
                            "status": "error", "error": "LLM调用失败: %s" % ex}
            else:
                if r.get("conflict"):
                    # LLM 对几何字段并非权威源：正则几何完整自洽时，LLM 报的
                    # 几何矛盾多为幻觉(如把“外径-内径差”误当壁厚推出 r_clad_in
                    # 偏小)。降级为警告并继续走正则合并；正则几何也不自洽时才保留
                    # 致命冲突要求用户澄清。
                    if _regex_geometry_consistent(raw):
                        llm_step = {"step": "llm_refine", "method": "llm_qwen",
                                    "status": "ok", "downgraded_conflict": True,
                                    "clarification": r.get("clarification"),
                                    "issues": r.get("issues", [])}
                    else:
                        llm_step = {"step": "llm_refine", "method": "llm_qwen",
                                    "status": "conflict",
                                    "clarification": r.get("clarification"),
                                    "issues": r.get("issues", [])}
                elif r.get("params"):
                    llm_params = r["params"]
                    llm_step = {"step": "llm_refine", "method": "llm_qwen",
                                "status": "ok", "issues": r.get("issues", [])}
        else:
            # LLM still down after waiting — make it VISIBLE, not silent.
            # The old code left llm_step=None so the audit trail showed no
            # llm_refine step at all, hiding the skip from the user.
            llm_step = {"step": "llm_refine", "method": "llm_qwen",
                        "status": "unavailable",
                        "error": "LLM服务等待超时未就绪, 跳过(正则兜底)"}
    m = merge_params(raw, llm_params=llm_params, llm_available=llm_available)
    if llm_step is not None and llm_step.get("status") == "ok":
        llm_step["notes"] = m["notes"]
    if llm_step:
        steps.append(llm_step)
    derived, dlog = derive_all(m["params"])
    # MISSING -> None for legacy consumers, but apply schema SOFT defaults
    # (declared, audited) first so fuel/clad/geometry match old parse(). Hard
    # MISSING (r_fuel, fuel_density, ...) -> None; GeometrySpec hard-stops there
    # instead of silently substituting 0.4096.
    applied = []
    _TRACKED = ("fuel", "moderator", "target")  # old parse() tracked these
    for key, fd in REGISTRY.items():
        if is_missing(derived.get(key)):
            if fd.default is not MISSING:
                derived[key] = fd.default
                if key in _TRACKED:
                    applied.append((key, fd.default))
            else:
                derived[key] = None
    for k, v in list(derived.items()):
        if k not in REGISTRY and is_missing(v):
            derived[k] = None
    steps.append({"step": "infer", "method": "inference_rules",
                  "derivations": dlog})
    # pitch_cm is not a requirement for sphere (pebble bed) or plate
    # geometries, which have no rod pitch; only flag it missing for the
    # pin-cell / lattice geometries that actually need it.
    _req = ("enrichment", "temp_K")
    if derived.get("geometry_type") not in ("sphere", "plate"):
        _req = ("enrichment", "pitch_cm", "temp_K")
    derived.setdefault("missing", [k for k in _req if derived.get(k) is None])
    derived.setdefault("defaults_used", applied)
    derived.setdefault("unsupported_config", [])
    verr = validate(derived)
    derived["validation_error"] = verr
    derived["parse_confidence"] = ("high" if len(derived["missing"]) == 0
                                   else "medium" if len(derived["missing"]) == 1
                                   else "low")
    return derived, steps, m["notes"], llm_step


RUN_BATCHES = 200
RUN_PARTICLES = 20000


def run_on_vm_v2(params, query, batches=RUN_BATCHES,
                 inactive=RUN_BATCHES // 3 + 1, particles=RUN_PARTICLES,
                 timeout=900):
    """New-chain VM run: parse->merge->infer->spec->preflight->generate->execute.

    Serves configs that need real geometry (multi-pin, custom dims, reflectors)
    via script_generator, the single faithful generator (single pin / hex /
    square assembly with guide tubes, control rods, burnable poison).
    GeometrySpec + preflight still validate before generation.
    """
    derived, parse_steps, _notes, _llm_step = _build_derived_params(
        query, llm_available=_LLM_OK)
    # Build geometry spec + preflight
    try:
        spec = GeometrySpec.from_params(derived)
    except GeometryError as ex:
        return {"rc": 1, "stderr": str(ex), "parse_steps": parse_steps}
    passed, issues, pf_notes = preflight(spec, derived)
    if not passed:
        errs = "; ".join(i.message for i in issues if i.severity == "error")
        return {"rc": 1, "stderr": "preflight失败: " + errs,
                "parse_steps": parse_steps, "preflight_issues": [i.__dict__ for i in issues]}
    script = generate_script(derived, batches=batches, inactive=inactive,
                             particles=particles,
                             height_cm=derived.get("height_cm"),
                             radius_cm=derived.get("radius_cm"))
    # Persist the EXACT script that runs on the VM, keyed by query, so the
    # web "下载OpenMC脚本" button can hand out the executed file (not a
    # different-stats preview). Persisted even if the run later fails, so a
    # failed job stays reproducible/debuggable. Light prune: keep newest 30.
    try:
        _exec_dir = config.REMOTE_DIR / "executed"
        _exec_dir.mkdir(parents=True, exist_ok=True)
        _qkey = hashlib.sha1((query or "").strip().encode("utf-8")).hexdigest()[:12]
        (_exec_dir / ("openmc_q_%s.py" % _qkey)).write_text(script, encoding="utf-8")
        _execs = sorted(_exec_dir.glob("openmc_q_*.py"),
                        key=lambda _f: _f.stat().st_mtime, reverse=True)
        for _old in _execs[30:]:
            try:
                _old.unlink()
            except OSError:
                pass
    except Exception:
        pass
    run_id = uuid.uuid4().hex[:12]
    tmp = config.REMOTE_DIR / ("_gen_%s.py" % run_id)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(script, encoding="utf-8")
    from openmc_runner import RemoteOpenMC
    _lock = openmc_lock()
    if not _lock.acquire(blocking=False):
        print("[queued] OpenMC \u5355\u5b9e\u4f8b\u7e41\u5fd9\uff0c\u6392\u961f\u7b49\u5f85\u524d\u4e00\u4e2a\u8ba1\u7b97\u5b8c\u6210...",
              file=sys.stderr, flush=True)
        _lock.acquire(blocking=True)
    try:
        with RemoteOpenMC() as r:
            res = r.run_script(str(tmp), run_id=run_id, timeout=timeout)
    finally:
        _lock.release()
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    res["parse_steps"] = parse_steps
    res["preflight"] = {"passed": passed, "notes": pf_notes,
                        "source_fraction": spec.estimate_source_fraction()}
    return res

def run_depletion_on_vm(params, batches=50, inactive=20, particles=10000,
                        burnup_steps=20, specific_power=None, timeout=3600):
    """Generate depletion script, upload, run on VM, return result dict.

    Unlike the k-eff VM run (single transport -> one k), this runs a full depletion
    calculation: CoupledOperator + CECMIntegrator -> k(burnup) curve + isotope
    evolution.  Runtime is hours-level (20 steps x ~30-60s per step).
    """
    sp = specific_power or params.get("specific_power_W_kgHM")
    script = generate_depletion_script(params, batches=batches, inactive=inactive,
                                       particles=particles, burnup_steps=burnup_steps,
                                       specific_power=sp)
    run_id = uuid.uuid4().hex[:12]
    tmp = config.REMOTE_DIR / ("_gen_depl_%s.py" % run_id)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(script, encoding="utf-8")
    from openmc_runner import RemoteOpenMC  # lazy
    _lock = openmc_lock()
    if not _lock.acquire(blocking=False):
        print("[queued] OpenMC \u5355\u5b9e\u4f8b\u7e41\u5fd9\uff0c\u6392\u961f\u7b49\u5f85\u524d\u4e00\u4e2a\u8ba1\u7b97\u5b8c\u6210...",
              file=sys.stderr, flush=True)
        _lock.acquire(blocking=True)
    try:
        with RemoteOpenMC() as r:
            res = r.run_script(str(tmp), run_id=run_id, timeout=timeout)
    finally:
        _lock.release()
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return res


def extract_k(res):
    # A non-zero rc means the VM script crashed; any result.json left on the
    # VM is a STALE leftover from a previous successful run. Trusting it
    # silently returns the old k (#stale-result: a crashed square-assembly
    # run returned the prior hex run's k=0.706). Require rc==0 first, then
    # prefer the fresh RESULT_BEGIN line the script prints on success.
    # 'busy' = the VM-side flock timed out (another host/process is running
    # OpenMC); this is retryable, not a compute failure.
    if res.get("busy"):
        return None, None, None, (
            "busy: OpenMC VM 正在运行其他计算"
            "，请稍后重试")
    if res.get("rc", 1) != 0:
        err = res.get("stderr", "") or res.get("stdout", "")
        tail = "\n".join([ln for ln in err.splitlines() if ln.strip()][-4:])
        return None, None, None, "error: VM script failed (rc=%s): %s" % (res.get("rc"), tail)
    out = res.get("stdout", "")
    import re
    m = re.search(r"RESULT_BEGIN\s*(\{.*?\})\s*RESULT_END", out, re.S)
    if m:
        d = json.loads(m.group(1))
        return d["k_eff"], d["k_std"], d.get("runtime_s"), "ok"
    # result.json fallback, only trustworthy when rc==0
    if "data" in res and "k_eff" in res["data"]:
        d = res["data"]
        return d["k_eff"], d["k_std"], d.get("runtime_s"), "ok"
    return None, None, None, "error: no k_eff in VM output"


def _result_params(params):
    """JSON-safe copy of the parsed params, attached to audit['result'] so the
    web frontend can render a full parameter table from the run output
    (not only from the separate /api/parse call)."""
    out = {}
    for k, v in (params or {}).items():
        if k == "defaults_used":
            out[k] = [{"param": p[0], "value": p[1]} for p in (v or [])]
        elif isinstance(v, (str, int, float, bool, list, dict)) or v is None:
            out[k] = v
    return out


def _emit(audit, args, text):
    if args.json:
        print(json.dumps(audit, ensure_ascii=False, indent=2))
    else:
        print("=" * 60)
        print("输入:", args.query)
        print("=" * 60)
        print("\n" + text)
        print("\n【推理链路】")
        for s in audit["steps"]:
            extra = ""
            if "k_eff" in s and s["k_eff"]:
                extra = f" -> k={s['k_eff']}"
            if "case_id" in s:
                extra = f" -> {s['case_id']}"
            if "model_err_pcm" in s:
                extra += f" (模型误差{s['model_err_pcm']}pcm)"
            if s.get("downgraded_conflict"):
                extra += " [LLM几何矛盾→正则优先]"
            print(f"  [{s['step']}] {s.get('method', '')} ({s.get('confidence', s.get('status', ''))}){extra}")
        print("\n【数据来源】", audit.get("result", {}).get("source") or "无")


# ---- LLM refine: 正则弱字段的千问兜底 -------------------------------
# 正则已知抽不到(装量反推 r_fuel)或易误归(密度归属 clad_density)的字段，
# 交由 LLM 抽取；正则强字段(富集度/栅距/温度/材料/棒数)仍以正则为主。
_LLM_WEAK = {"r_fuel_cm", "fuel_density", "clad_density", "radius_cm"}
_LLM_CORE = ["fuel", "enrichment", "moderator", "d2o_fraction", "clad_material",
    "clad_density", "fuel_density", "pitch_cm", "temp_K", "height_cm", "radius_cm",
    "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm", "fuel_mass_g", "n_pins",
    "lattice_type", "geometry_type", "reflector_material",
    "reflector_thickness_cm", "reflector_sides", "target"]


def _needs_llm(params):
    """正则是否需要 LLM 兜底。返回 (need, reason)。"""
    if params.get("r_fuel_cm") is None and params.get("fuel_mass_g"):
        return True, "缺r_fuel且有装量(可反推)"
    if params.get("fuel_density") is None:
        return True, "缺燃料密度(正则难匹配裸'密度')"
    fd, cd = params.get("fuel_density"), params.get("clad_density")
    if fd is not None and cd is not None and abs(fd - cd) < 1e-6 and fd > 5:
        return True, "包壳密度疑误归燃料密度"
    return False, None


def _llm_refine(params, query):
    """正则解析后，对正则弱字段调千问补全/纠正。

    分工：正则强字段正则为主、LLM 仅补缺；正则弱字段(r_fuel/fuel_density/
    clad_density/radius)LLM 为主——这些正则抽不到或易误归，LLM 语义归属更
    可靠。LLM 触发后弱字段以 LLM 结果为准(含 None=输入未提及)，从而纠正
    正则的错值(如把燃料密度误归为 clad_density)。返回 (params, step|None)。"""
    if not _LLM_OK:
        return params, None
    need, reason = _needs_llm(params)
    if not need:
        return params, None
    try:
        r = _llm.extract(query, start_server=True)
    except Exception as ex:
        return params, {"step": "llm_refine", "method": "llm_qwen",
                        "status": "error", "error": f"LLM调用失败: {ex}", "reason": reason}
    if r.get("conflict"):
        return params, {"step": "llm_refine", "method": "llm_qwen",
                        "status": "conflict",
                        "clarification": r.get("clarification"),
                        "issues": r.get("issues", [])}
    lp = r.get("params") or {}
    covered = []
    for k in _LLM_WEAK:
        if k in lp:
            if params.get(k) != lp[k]:
                covered.append(f"{k}: {params.get(k)}->{lp[k]}")
            params[k] = lp[k]
    for k in _LLM_CORE:
        if k in _LLM_WEAK:
            continue
        if params.get(k) is None and lp.get(k) is not None:
            # n_pins for a square/hex assembly: the LLM frequently mis-assigns
            # it to the guide-tube count (e.g. "24根导向管" -> n_pins=24,
            # 24 appears in the input so verify_evidence passes). The true
            # fuel-rod count is lattice_size^2 minus guide/instrument tubes,
            # derived downstream by geometry_spec/script_generator, so a raw
            # LLM n_pins for an assembly is dropped (#n_pins-vs-guide-tubes).
            # Single-pin / standalone rod counts (no lattice_size) are kept.
            if k == "n_pins" and params.get("lattice_size"):
                continue
            params[k] = lp[k]
            covered.append(f"{k}: 补={lp[k]}")
    # 重算派生密度(温度/慢化剂/燃料密度可能被覆盖)
    try:
        t = params.get("temp_K")
        if t:
            params["water_density"] = water_density(t)
            mod = params.get("moderator", "H2O")
            params["moderator_density"] = moderator_density(mod, t)
            if mod == "mixed" and params.get("d2o_fraction") is not None:
                frc = params["d2o_fraction"]
                params["moderator_density"] = round(
                    water_density(t) * (1 - frc) + moderator_density("D2O", t) * frc, 3)
    except Exception:
        pass
    return params, {"step": "llm_refine", "method": "llm_qwen", "status": "ok",
                    "reason": reason, "covered": covered, "issues": r.get("issues", [])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--force-run", action="store_true", help="always execute on VM even if case library hits")
    ap.add_argument("--json", action="store_true", help="output machine-readable audit JSON")
    ap.add_argument("--batches", type=int, default=RUN_BATCHES)
    ap.add_argument("--particles", type=int, default=RUN_PARTICLES)
    ap.add_argument("--dkdt", action="store_true",
                    help="also compute apparent isothermal dk/dT (feedback)")
    ap.add_argument("--separated", action="store_true",
                    help="compute separated Doppler/MTC coefficients (needs fuel_T stencil)")
    ap.add_argument("--find-critical", default=None, metavar="{height,radius,boron}",
                    help="search the given axis for the value that makes k_eff=1 (criticality search)")
    ap.add_argument("--gp-reflector", action="store_true",
                    help="opt-in: serve a reflector config via the GP albedo-savings correction (placeholder, uncalibrated) instead of VM")
    ap.add_argument("--params", default=None,
                    help="load params from JSON file instead of parsing (web UI structured input)")
    args = ap.parse_args()

    # Register VM-run cancellation so a client disconnect / Ctrl+C / SIGTERM
    # kills the in-flight OpenMC job on the VM instead of orphaning it (an
    # orphaned job holds the flock and blocks every later run). The web layer
    # signals via OPENMC_CANCEL_FILE (cross-platform); signals cover the CLI.
    # (#vm-cleanup)
    try:
        import os as _os, signal as _signal, atexit as _atexit
        import openmc_runner as _or
        _or.set_cancel_file(_os.environ.get("OPENMC_CANCEL_FILE"))
        def _on_cancel(_sig, _frm):
            _or.request_cancel()
        for _sig in (_signal.SIGINT, getattr(_signal, "SIGTERM", None)):
            if _sig is not None:
                try:
                    _signal.signal(_sig, _on_cancel)
                except (ValueError, OSError):
                    pass
        _atexit.register(_or.request_cancel)
    except Exception:
        pass

    audit = {"query": args.query, "steps": [], "ts": time.strftime("%Y-%m-%d %H:%M:%S")}

    # 1. parse — new chain (regex_extract -> LLM -> merge -> derive_all) with
    # old parse()+_llm_refine() kept as a safety fallback. Structured --params
    # input bypasses parsing entirely.
    _llm_step = None
    if getattr(args, "params", None):
        with open(args.params, encoding="utf-8") as _fh:
            params = json.load(_fh)
        params.setdefault("missing", [])
        params["defaults_used"] = []   # structured input: no default tracking
        params.setdefault("unsupported_config", [])
        params.setdefault("validation_error", None)
        params.setdefault("parse_confidence", "high")
        audit["steps"].append({"step": "parse", "method": "json_input", "confidence": "high",
                               "result": {k: params.get(k) for k in ["fuel", "enrichment", "moderator", "pitch_cm", "temp_K", "water_density", "target"]}})
    else:
        try:
            params, _parse_steps, _merge_notes, _llm_step = _build_derived_params(
                args.query, llm_available=_LLM_OK)
            audit["steps"].extend(_parse_steps)  # parse + llm_refine + infer steps
        except Exception as _ex:
            audit["steps"].append({"step": "parse", "method": "rule_regex_fallback",
                                   "status": "error", "error": "new chain failed: %s" % _ex})
            params = parse(args.query)
            params, _llm_step = _llm_refine(params, args.query)
            audit["steps"].append({"step": "parse", "method": "rule_regex", "confidence": params["parse_confidence"],
                                   "result": {k: params[k] for k in ["fuel", "enrichment", "moderator", "pitch_cm", "temp_K", "water_density", "target"]}})
            if _llm_step:
                audit["steps"].append(_llm_step)
    if _llm_step and _llm_step.get("status") == "conflict":
        audit["steps"].append({"step": "validate", "method": "llm_conflict",
                               "status": "error"})
        text = ("【参数矛盾】" + (_llm_step.get("clarification")
                or "输入参数存在物理矛盾，请澄清。"))
        audit["result"] = {"source": None, "analysis": text,
                           "error": "llm_conflict", "params": _result_params(params)}
        _emit(audit, args, text)
        return

    # P1#3 transparency: missing params + defaults used
    if params["missing"] or params.get("defaults_used"):
        audit["steps"].append({"step": "warn", "method": "missing_or_default_params",
                               "missing": params["missing"],
                               "defaults_used": [{"param": k, "default": v} for k, v in params.get("defaults_used", [])]})

    # P0#1 physical-boundary validation (hard gate, no silent fallback)
    verr = params.get("validation_error")
    if verr:
        audit["steps"].append({"step": "validate", "method": "physical_bounds", "status": "error", "error": verr})
        text = (f"【参数校验失败】{verr}。已终止后续流程(禁止静默回退默认值)。\n"
                + (f"未识别参数: {', '.join(params['missing'])}。" if params["missing"] else ""))
        audit["result"] = {"source": None, "analysis": text, "error": verr, "params": _result_params(params)}
        _emit(audit, args, text)
        return
    audit["steps"].append({"step": "validate", "method": "physical_bounds", "status": "ok"})

    # ---- Phase 1: burnup routing ----
    # When burnup is present, the query enters the depletion path: curve
    # interpolation first (fast), falling back to VM depletion (slow, generates
    # a new curve).  This is a separate cascade from the fresh-fuel path --
    # burnup is a time-integrated axis, not a point query.
    burnup = params.get("burnup_GWd_t")
    if burnup is not None and _DEPL_OK and not params.get("validation_error"):
        depl_surrogate = DepletionCurveSurrogate()
        k_eff, k_std, runtime, source = None, None, None, None
        note = None

        # 1. Try exact point match (anchor + burnup step)
        match = depl_surrogate.match(params)
        if match:
            k_eff, k_std = match["k_eff"], match["k_std"]
            source = match["source"]
            audit["steps"].append({"step": "depletion_match", "method": match["source"],
                                   "confidence": "high", "case_id": match["case_id"],
                                   "k_eff": k_eff})
        else:
            # 2. Try curve interpolation (burnup axis + anchor axis)
            interp = depl_surrogate.interpolate(params)
            if interp:
                k_eff, k_std = interp["k_eff"], interp["k_std"]
                source = interp["source"]
                note = (f"[\u71c3\u8017\u66f2\u7ebf\u63d2\u503c] "
                        f"\u6cbf{interp['axis']}\u8f74\u63d2\u503c"
                        f"\uff0cBU={burnup:.2f} GWd/t\uff0c\u672a\u6267\u884cVM\u3002")
                audit["steps"].append({"step": "depletion_interp", "method": interp["source"],
                                       "confidence": interp["confidence"],
                                       "case_id": interp["case_id"],
                                       "k_eff": k_eff, "axis": interp["axis"]})
            else:
                # 3. No curve at anchor -> VM depletion (generate new curve)
                if depl_surrogate.needs_new_curve(params):
                    audit["steps"].append({"step": "depletion_vm", "method": "openmc_deplete",
                                           "status": "generating_curve"})
                    try:
                        sp = params.get("specific_power_W_kgHM")
                        bu_target = params.get("burnup_GWd_t", 20.0)
                        # Scale steps to target burnup (1 step per GWd/t, min 5)
                        n_steps = max(5, min(int(bu_target), 30))
                        res = run_depletion_on_vm(params, batches=50, inactive=20,
                                                  particles=10000, burnup_steps=n_steps,
                                                  specific_power=sp, timeout=7200)
                        if "data" in res and "keff_curve" in res["data"]:
                            curve_data = curve_from_vm_result(
                                res["data"], params, sp or 20000.0)
                            aid = depl_surrogate.ingest(curve_data)
                            audit["steps"].append({"step": "depletion_writeback",
                                                   "method": "curve_ingest",
                                                   "anchor_id": aid,
                                                   "n_points": len(curve_data["keff_curve"])})
                            # Now interpolate from the freshly generated curve
                            interp2 = depl_surrogate.interpolate(params)
                            if interp2:
                                k_eff, k_std = interp2["k_eff"], interp2["k_std"]
                                source = "depletion_vm_generated"
                                note = ("[\u71c3\u8017\u66f2\u7ebf\u751f\u6210] "
                                        "\u672c\u6b21VM\u8d2b\u5316\u751f\u6210\u4e86"
                                        f" {len(curve_data['keff_curve'])} \u70b9\u66f2\u7ebf"
                                        f"\uff0c\u5df2\u5199\u5165depletion_curves.jsonl"
                                        f"\uff0cBU={burnup:.2f} GWd/t\u3002"
                                        "\u4e0b\u6b21\u540c\u951a\u70b9\u53ef\u76f4\u63a5\u63d2\u503c\u3002")
                                audit["steps"].append({"step": "depletion_interp",
                                                       "method": "curve_after_vm",
                                                       "k_eff": k_eff, "source": source})
                        else:
                            err = res.get("stderr", "")[-500:]
                            audit["steps"].append({"step": "depletion_vm",
                                                   "method": "openmc_deplete",
                                                   "status": "error", "error": err})
                    except Exception as ex:
                        audit["steps"].append({"step": "depletion_vm",
                                               "method": "openmc_deplete",
                                               "status": "error", "error": str(ex)})
                else:
                    # Curve exists but burnup out of range
                    note = (f"[\u71c3\u8017\u8d85\u8303] "
                            f"BU={burnup:.2f} GWd/t\u8d85\u51fa\u73b0\u6709\u66f2\u7ebf"
                            "\u8303\u56f4\uff0c\u9700VM\u6269\u5c55\u66f2\u7ebf\u3002")

        # Analyze the depletion result
        if k_eff is not None:
            text, structured = analyze(params, k_eff, k_std or 0, nearest=None,
                                       runtime=runtime, note=note, source=source)
            audit["steps"].append({"step": "analyze", "method": "rule_based",
                                   "source": source})
            audit["result"] = {"k_eff": k_eff, "k_std": k_std, "source": source,
                               "burnup_GWd_t": burnup, "analysis": text,
                               "params": _result_params(params)}
        else:
            text = ("\u672a\u80fd\u83b7\u5f97\u71c3\u8017\u7ed3\u679c"
                    "\uff08VM\u6267\u884c\u5931\u8d25\u6216\u53c2\u6570\u7f3a\u5931\uff09\u3002")
            audit["result"] = {"source": None, "analysis": text, "params": _result_params(params)}
        _emit(audit, args, text)
        return

    # #7: warn on configs the cascade cannot serve faithfully (the script
    # template only covers UO2/MOX+H2O; anything else is silently re-modeled).
    unsupported = params.get("unsupported_config") or []
    if unsupported:
        audit["steps"].append({"step": "warn", "method": "unsupported_config",
                               "unsupported": unsupported})
        unsupported_warn = ("⚠ 配置不支持: " + "；".join(unsupported)
                            + "。脚本生成器仅支持UO2/MOX+H2O，将按UO2+H2O建模，"
                            "结果可能与请求构型不符。\n")
    else:
        unsupported_warn = ""

    k_eff, k_std, runtime, source = None, None, None, None
    model_err_pcm = None
    note = None

    # Front-door cascade gate: the validated GP/case-library cascade only
    # serves UO2+H2O square Zr-4 default-dimension configs. Anything else
    # parses fine but skips the DB-hit/interpolation layers and routes
    # directly to script generation + VM execution + light writeback.
    cascade_ok, cascade_reason = can_serve_cascade(params, allow_reflector_gp=bool(getattr(args, "gp_reflector", False)))
    skip_cascade = (not cascade_ok) and not args.force_run
    if skip_cascade:
        audit["steps"].append({"step": "cascade_gate", "method": "can_serve_cascade",
                               "served": False, "reason": cascade_reason})
        note = (f"【非级联构型】{cascade_reason}，跳过案例库/GP代理，"
                f"直接生成脚本走VM真实计算。")

    # 2. case library exact match (memory_map layer)
    _surrogate = _select_surrogate(params) if not skip_cascade else Linear1DSurrogate()
    match = None if (args.force_run or skip_cascade) else _surrogate.match(params)
    # Non-cascade configs (assemblies, MOX, ...) write back to
    # dynamic_results.jsonl; an identical re-query now hits the cached VM
    # result instead of re-running OpenMC every time (#dyn-cache).
    _dyn_hit = None
    if match is None and skip_cascade and not args.force_run:
        _dyn_hit = dynamic_exact_match(params)
    if match:
        k_eff, k_std, runtime = match["k_eff"], match["k_std"], None
        source = "case_library_exact"
        audit["steps"].append({"step": "case_match", "method": "case_library_exact", "confidence": "high",
                               "case_id": match["case_id"], "k_eff": k_eff})
    elif _dyn_hit:
        k_eff, k_std, runtime = _dyn_hit["k_eff"], _dyn_hit["k_std"], None
        source = "dynamic_results_exact"
        audit["steps"].append({"step": "case_match", "method": "dynamic_results_exact",
                               "confidence": "high", "case_id": _dyn_hit.get("case_id"),
                               "k_eff": k_eff, "k_std": k_std})
        note = ("【缓存命中】参数与已有VM结果完全一致(非级联构型)，"
                "直接返回(未执行VM)。")
    else:
        # 3. P0 容差匹配: tolerance/interpolation layer (<100pcm gate)
        tol = None if (args.force_run or skip_cascade) else _surrogate.interpolate(params, ungated=bool(getattr(args, "gp_reflector", False) and params.get("reflector_material")))
        if tol:
            k_eff, k_std, runtime = tol["k_eff"], tol["k_std"], None
            model_err_pcm = tol["model_err_pcm"]
            if tol["axis"] == "GP_finite_M2":
                source = "gp_finite_surrogate"
                leak = tol.get('leakage', 'axial')
                note = (f"【M²路线】有限堆 k_eff = k_inf × P(B², M²_eff)，未执行VM。"
                        f"两级GP：k_inf(504点库，{('精确命中' if tol.get('sig_kinf_pcm',0) < 30 else '代理插值')})"
                        f" × M²_eff(52点4D GP: log B²/pitch/T/富集度)。"
                        f" 泄漏={leak}, B²={tol['B2']:.2e}, P={tol['P_nonleak']:.5f}, M²={tol['M2_eff']:.1f}。"
                        f" 后验σ≈{model_err_pcm:.0f}pcm "
                        f"(k_inf {tol['sig_kinf_pcm']:.0f}+M² {tol['sig_m2_pcm']:.0f}pcm)"
                        f"<{FINITE_GATE_PCM:.0f}pcm门限。B²压制: 尺度大→B²小→M²误差被衰减。"
                        f" 各向同性已验证(M²_anisotropy_report)。")
                if tol.get("reflector_model"):
                    note += (" [reflector-albedo placeholder] B2_eff=%.2e (bare %.2e, eps=%.3f, delta=%.1fcm); "
                             "1-group prior, UNCALIBRATED (placeholder) -- accuracy pending VM reflector cases."
                             % (tol.get("B2_eff", 0), tol.get("B2_bare", 0), tol.get("epsilon", 0), tol.get("reflector_delta_cm", 0)))
            elif tol["axis"] == "GP_4d":
                source = "gp_surrogate"
                note = (f"【GP代理】各向异性Matern核+异方差噪声(504点训练)，后验σ≈{model_err_pcm:.0f}pcm"
                        f"<{GP_GATE_PCM:.0f}pcm门限，未执行VM；"
                        f"无限栅元k_inf，有限堆需乘泄漏修正P。")
            else:
                source = "case_library_tolerance"
                note = (f"【容差插值】沿{tol['axis']}轴线性插值，模型误差≈{model_err_pcm:.0f}pcm<100pcm，"
                        f"视为工程等价(未执行VM)；统计不确定度±{k_std:.5f}来自端点案例。")
            audit["steps"].append({"step": "case_match", "method": "case_library_tolerance",
                                   "confidence": tol["confidence"], "case_id": tol["case_id"],
                                   "k_eff": k_eff, "model_err_pcm": round(model_err_pcm, 1),
                                   "axis": tol["axis"], "bracket": tol["bracket"]})
        else:
            # 4. RAG retrieve
            try:
                rag = RagRetriever()
                hits = rag.search(args.query, k=5)
                audit["steps"].append({"step": "rag", "method": "tfidf_char_ngram", "topk": [
                    {"id": h["id"], "type": h["type"], "score": h["score"]} for h in hits]})
            except Exception as ex:
                audit["steps"].append({"step": "rag", "method": "tfidf_char_ngram", "status": "error", "error": str(ex)})

            # 5+6. generate + execute on VM
            audit["steps"].append({"step": "generate", "method": "template", "confidence": "high"})
            try:
                res = run_on_vm_v2(params, args.query, batches=args.batches,
                                   inactive=args.batches // 3 + 1,
                                   particles=args.particles, timeout=900)
                k_eff, k_std, runtime, status = extract_k(res)
                source = "openmc_execute"
                audit["steps"].append({"step": "execute", "method": "openmc_vm", "status": status,
                                       "k_eff": k_eff, "k_std": k_std, "runtime_s": runtime})
                # P0 反馈回流: persist successful run into the library
                if k_eff is not None:
                    if cascade_ok:
                        cid = _surrogate.ingest(params, k_eff, k_std, runtime)
                        if cid:
                            audit["steps"].append({"step": "feedback", "method": "writeback",
                                                   "status": "ok", "case_id": cid})
                            source = "openmc_execute_dynamic"
                            note = "【反馈回流】本次VM结果已写入案例库，下次同参数可直接命中。"
                    else:
                        cid = _log_vm_only(params, k_eff, k_std, runtime)
                        audit["steps"].append({"step": "feedback", "method": "vm_only_log",
                                               "status": "ok", "case_id": cid})
                        source = "openmc_vm_noncascade"
                        note = (f"【VM直跑】非级联构型({cascade_reason})，"
                                f"结果已记入dynamic_results.jsonl(不进GP训练库)。")
            except Exception as ex:
                audit["steps"].append({"step": "execute", "method": "openmc_vm", "status": "error", "error": str(ex)})
                print("[execute] VM执行异常: %s" % ex, file=sys.stderr, flush=True)

    # 7. analyze — P1#4: baseline comparison bound to valid parsed params only
    key_params_valid = (not params["missing"]) and not params.get("validation_error")
    nearest = None
    if k_eff is not None and key_params_valid:
        nearest = nearest_case(params, exclude_id=match["case_id"] if match else None)
    if k_eff is not None:
        # Spec-mismatch warning: a bare-reactor / k_eff=1.0 request without a
        # core radius cannot yield a real bare k_eff; the model degrades to a
        # pin-cell k_inf (+axial leakage when height given). Surface this so
        # the pin-cell k is not misread as the requested critical k_eff.
        _q = params.get("query") or ""
        _spec_bare = any(k in _q for k in ("无反射层", "裸堆", "临界基准"))
        _spec_k1 = "k_eff=1.0" in _q.replace(" ", "")
        # (#spec-mode-aware): 提示文本须基于实际泄漏模式(analyzer._leakage)
        # 而非硬编码"无限栅格"。有侧反射层时径向是真空边界(有限)，模型
        # 已含完整径向泄漏，k 远低于 k_inf，不存在"退化为k_inf"的问题。
        from analyzer import _leakage as _leak_mode
        _leak, _hh, _hr = _leak_mode(params)
        if (_spec_bare or _spec_k1):
            if _leak == "none":
                note = (note or "") + (
                    "【规格提示】输入要求临界(k_eff≈1.0)但无有限几何参数，"
                    "模型为无限栅格k_inf(无泄漏)，k接近k_inf而非临界k_eff。")
            elif _leak == "2d":
                _rw = "厚度方向" if params.get("geometry_type") == "plate" else "径向"
                note = (note or "") + (
                    "【规格提示】输入要求临界(k_eff≈1.0)，模型已含完整"
                    f"轴向+{_rw}泄漏(2D)；单组件/单栅元{_rw}泄漏大，k低于k_inf，"
                    f"真实多组件堆芯{_rw}泄漏小、k接近1.0。")
            elif _leak == "axial":
                note = (note or "") + (
                    "【规格提示】输入要求临界(k_eff≈1.0)但未给堆芯半径，"
                    "模型仅含轴向泄漏(径向=无限栅格)，k接近k_inf而非真实k_eff。")
            elif _leak == "sphere":
                note = (note or "") + (
                    "【规格提示】输入要求临界(k_eff≈1.0)，球形堆芯已含全空间"
                    "泄漏(3D有限模型)，k_eff即该球堆的真实值；k偏低源于"
                    "堆芯尺寸/富集度不足，需增大堆芯或加反射层。")
            else:  # radial
                note = (note or "") + (
                    "【规格提示】输入要求临界(k_eff≈1.0)但未给堆芯高度，"
                    "模型仅含径向泄漏(轴向=无限栅格)，k接近k_inf而非真实k_eff。")
        text, structured = analyze(params, k_eff, k_std or 0, nearest=nearest,
                                   runtime=runtime, note=note, source=source)
        audit["steps"].append({"step": "analyze", "method": "rule_based", "source": source,
                               "nearest_case": nearest.get("case_id") if nearest else None})
        audit["result"] = {"k_eff": k_eff, "k_std": k_std, "source": source, "analysis": text, "params": _result_params(params)}
    else:
        miss_hint = ", ".join(params["missing"] or ["VM连接/执行"])
        # surface the actual execute error (extract_k status or raised exception)
        for _s in audit.get("steps", []):
            if _s.get("step") == "execute":
                _err = _s.get("error") or (str(_s.get("status")) if _s.get("status") != "error" else "")
                if _err and _err.strip() and _err.strip() != "error":
                    miss_hint = _err.strip()
                break
        text = "未能获得k-eff结果(执行失败或参数缺失)。请检查: " + miss_hint + "\n【执行详情】见上方stderr输出。"
        audit["result"] = {"source": None, "analysis": text, "params": _result_params(params)}

    # optional: criticality search (find axis value for k_eff=1)
    crit_axis = getattr(args, "find_critical", None)
    if crit_axis and not params.get("validation_error"):
        try:
            from critical_search import find_critical, format_result
            cres = find_critical(params, axis=crit_axis, target=1.0)
            text = text + "\n" + format_result(cres)
            if isinstance(audit.get("result"), dict):
                audit["result"]["critical_search"] = cres
            audit["steps"].append({"step": "critical_search",
                                   "method": cres.get("method", ""),
                                   "axis": cres.get("axis", crit_axis),
                                   "converged": cres.get("converged", False),
                                   "extrapolated": cres.get("extrapolated", False),
                                   "value": cres.get("value"),
                                   "k_at_value": cres.get("k_at_value")})
        except Exception as ex:
            text = text + "\n临界搜索: 计算失败(%s)。" % ex

    # optional: reactivity feedback coefficient (apparent dk/dT or separated Doppler/MTC)
    want_feedback = (getattr(args, "dkdt", False) or getattr(args, "separated", False)
                     or params.get("target") == "feedback")
    want_separated = (getattr(args, "separated", False)
                      or params.get("feedback_mode") == "separated")
    if want_feedback and params.get("temp_K") is not None \
            and not params.get("validation_error"):
        try:
            if want_separated:
                from feedback import separated_coefficients, format_separated
                coeff = separated_coefficients(params)
                if coeff is not None:
                    audit["steps"].append({"step": "feedback",
                                       "method": "gp_separated_doppler_mtc",
                                       "isothermal": coeff["isothermal"]["dk_dT"],
                                       "doppler": coeff["doppler"]["dk_dfuel_T"],
                                       "mtc": coeff["mtc"]["dk_dT"],
                                       "quality": coeff["doppler"]["quality"]})
                    text = text + "\n" + format_separated(coeff)
                    if isinstance(audit.get("result"), dict):
                        audit["result"]["doppler_pcmK"] = coeff["doppler"]["dk_dfuel_T"]
                        audit["result"]["mtc_pcmK"] = coeff["mtc"]["dk_dT"]
                else:
                    text = text + "\n分离系数: 无法计算(需fuel_T探针数据+GP在bbox内)。"
            else:
                from feedback import temperature_coefficient, format_coeff
                coeff = temperature_coefficient(params)
                if coeff is not None:
                    audit["steps"].append({"step": "feedback",
                                       "method": "gp_central_difference",
                                       "dk_dT": coeff["dk_dT"],
                                       "sigma_pcmK": coeff["sigma_pcmK"],
                                       "significant": coeff["significant"],
                                       "mode": coeff["mode"]})
                    text = text + "\n" + format_coeff(coeff)
                    if isinstance(audit.get("result"), dict):
                        audit["result"]["dk_dT_pcmK"] = coeff["dk_dT"]
                        audit["result"]["dk_dT_sigma_pcmK"] = coeff["sigma_pcmK"]
                else:
                    text = text + "\n反馈系数: 无法计算(超bbox或GP不可用，需VM)。"
        except Exception as ex:
            text = text + "\n反馈系数: 计算失败(%s)。" % ex

    if unsupported_warn:
        text = unsupported_warn + text
        if isinstance(audit.get("result"), dict):
            audit["result"]["analysis"] = text
    _emit(audit, args, text)


if __name__ == "__main__":
    main()
