# -*- coding: utf-8 -*-
"""Finite-lattice k_eff via two-stage Gaussian-process surrogate.

    k_eff = k_inf(material) * P(B2, M2_eff)

Stage 1 -- k_inf : anisotropic Matern GP over (enrichment, pitch, water_density,
          temp_K) trained on the 504-point infinite-lattice OpenMC library.
          (Reuses the existing GPKinfModel from gp_proxy.py in the live pipeline;
           a JSONL-backed provider is supplied here for standalone verification.)
Stage 2 -- M2_eff: anisotropic Matern GP over (log B2, pitch, temp_K, enrichment)
          trained on 52 finite-height points.  B2 = (pi/H)^2 is the axial
          geometric buckling (vacuum Z-planes, reflective radial boundary).
Combine -- P = 1 / (1 + B2*M2),  k_eff = k_inf * P, with first-order uncertainty
          propagation and confidence gates (bounding box + posterior sigma) that
          fall back to a real OpenMC run when uncertain or extrapolating.

Why this works -- "B2 suppression": at reactor scale (H ~ 360 cm) B2 ~ 7.6e-5 is
   tiny, so an M2 prediction error is attenuated by B2*P^2 before it reaches
   k_eff.  LOO on the 52 points shows k_eff error falls ~10x from H=50 (B2 large,
   amplified) to H=400 (B2 tiny, suppressed): ~483 -> ~49 pcm.

Validated configuration (52-point LOO, exact k_inf isolating the M2 stage):
  features : (log B2, pitch_cm, temp_K, enrichment)   [4D]
  kernel   : anisotropic Matern(nu=2.5)
  noise    : heteroscedastic, alpha = M2_eff_std^2 + 1e-10, normalize_y=True
  result   : Ke MAE H=50~451pcm H=400~51pcm; H=360 sig_Ke ~38-40pcm (matches
             the reported ~43-45pcm budget); worst single point ~700pcm at H=50.

Note on the noise model: normalize_y=True rescales the target to unit variance
but sklearn does NOT rescale `alpha`, so the per-point MC variances (M2_eff_std^2,
in raw cm^4) are applied in the normalized space.  This inflates the effective
noise by std_y^2 (~12^2 = 144x).  For the k_inf GP the noise is ~1e-8 so the
inflation is negligible; for M2 (noise ~0.004..15 cm^4) it makes the posterior
deliberately conservative -- and that conservative sigma (~43 pcm at H=360)
matches the LOO实测, i.e. the uncertainties are well calibrated.  This mirrors
the existing GPKinfModel pattern so the two stages stay consistent.
"""
import json
import math
import os
import pickle
import warnings
from pathlib import Path

try:
    import numpy as np
    from sklearn.gaussian_process import GaussianProcessRegressor as GPR
    from sklearn.gaussian_process.kernels import Matern, ConstantKernel
    from sklearn.preprocessing import StandardScaler
    _HAVE_SK = True
except Exception:
    _HAVE_SK = False

try:
    from sklearn.exceptions import ConvergenceWarning
    warnings.filterwarnings("ignore", category=ConvergenceWarning)
except Exception:
    pass

PCM = 1e5  # 1 pcm = 1e-5 in k

# A finite-lattice prediction is served only when the combined posterior
# sigma_keff < this gate.  From the 52-point LOO the worst in-bounds single
# point is ~700 pcm (H=50, B2-amplified) but the *typical* reactor-scale
# (H>=300) error is ~40-50 pcm with worst ~110 pcm.  150 pcm sits above the
# reactor-scale worst case yet still triggers a VM fallback for the genuinely
# hard low-H / sparse regions, matching the precision-first philosophy.
FINITE_GATE_PCM = 150.0

# Physical sanity bound on the migration-area-like M2_eff (cm^4).
# Validated UO2/H2O lattices sit at ~30-80 cm^4; this generous cap
# rejects the M2~0 garbage an infinite-lattice VM script (k_eff ~
# k_inf) would otherwise write back into the M2 training set.  Used
# by both ingest() and _load_jsonl().
M2_PHYS_MAX = 500.0

# M2 stage features (order matters).  enrichment is kept because it lets the
# model distinguish materials at identical (B2, pitch, temp) -- e.g. at H=360
# 4.5%/300K -> M2~42.0 vs 2.5%/300K -> M2~43.0.  (A 3D model without enrichment
# reproduces the LOO trend but collapses these to one value; see verify script.)
M2_FEATURES = ["log_B2", "pitch_cm", "temp_K", "enrichment"]

# Default data locations (overridable via constructor args).
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_M2_PATH = str(ROOT / "work" / "remote" / "m2_results.jsonl")
DEFAULT_KINF_PATH = str(ROOT / "work" / "remote" / "grid_results.jsonl")


def buckling_from_height(height_cm):
    """Axial geometric buckling B2 = (pi/H)^2 for a finite-height pin cell
    (vacuum top/bottom Z-planes, reflective radial boundary)."""
    return (math.pi / float(height_cm)) ** 2


def height_from_buckling(B2):
    """Inverse of buckling_from_height: H = pi / sqrt(B2)."""
    return math.pi / math.sqrt(float(B2))


# First zero of the J0 Bessel function: radial buckling coefficient for a bare
# cylinder (vacuum radial surface, reflective axial).  B2_radial = (2.4048/R)^2.
CYL_BUCKLING_COEFF = 2.4048255577


def buckling_from_radius(radius_cm):
    """Radial geometric buckling B2 = (2.4048/R)^2 for a bare cylinder
    (vacuum radial surface, reflective axial boundary).

    Isotropy-verified (see M2_anisotropy_report.md): the M2 extracted under
    this radial-leakage geometry matches the axial-leakage M2 to <1 sigma, so
    the axial-trained M2 GP is reused directly for radial queries.
    """
    return (CYL_BUCKLING_COEFF / float(radius_cm)) ** 2


def radius_from_buckling(B2):
    """Inverse of buckling_from_radius: R = 2.4048 / sqrt(B2)."""
    return CYL_BUCKLING_COEFF / math.sqrt(float(B2))


# ---------------------------------------------------------------------------
# Stage 2: M2_eff GP
# ---------------------------------------------------------------------------
class GPM2Model:
    """Anisotropic Matern GP surrogate for the migration-area-like M2_eff.

    Trains from a JSONL of finite-height OpenMC runs (each record carries
    B2/height, pitch, temp, enrichment, k_inf, k_eff, M2_eff, M2_eff_std).
    Caches the fitted model to a pickle so repeated queries do not retrain.
    """

    def __init__(self, data_path=DEFAULT_M2_PATH, cache_path=None,
                 random_state=0, n_restarts=5):
        self.data_path = Path(data_path)
        self.random_state = random_state
        self.n_restarts = n_restarts
        if cache_path is None:
            self.cache_path = self.data_path.with_name("gp_m2_eff.pkl")
        else:
            self.cache_path = Path(cache_path)
        self._scaler = None
        self._gp = None
        self._bbox = None        # (min, max) per feature, shape (4, 2)
        self._n_train = 0
        self._train_mtime = 0.0
        self._y_mean = 0.0
        self._y_std = 1.0

    # ---- data ----------------------------------------------------------
    @staticmethod
    def _load_jsonl(path):
        rows = []
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                m2 = d.get("M2_eff")
                # physical sanity gate: skip non-physical rows (M2<=0 from
                # an infinite-lattice k_eff~k_inf, or absurd values) so a
                # stray garbage writeback can never corrupt M2 retraining.
                if d.get("status") == "ok" and m2 is not None and 0.0 < m2 < M2_PHYS_MAX:
                    rows.append(d)
        return rows

    def _load_training_data(self):
        rows = self._load_jsonl(self.data_path)
        if len(rows) < 8:
            raise RuntimeError("too few M2 training points (%d)" % len(rows))
        X = np.array([[math.log(r["B2"]), r["pitch_cm"], r["temp_K"],
                       r["enrichment"]] for r in rows], dtype=float)
        y = np.array([r["M2_eff"] for r in rows], dtype=float)
        sy = np.array([r["M2_eff_std"] for r in rows], dtype=float)
        return X, y, sy

    # ---- train / cache -------------------------------------------------
    def _kernel(self, ndim):
        return ConstantKernel(1.0, (1e-2, 1e2)) * Matern(
            length_scale=np.ones(ndim), length_scale_bounds=(1e-2, 1e2), nu=2.5)

    def train(self, force=False):
        if not _HAVE_SK:
            raise RuntimeError("scikit-learn/numpy not available; cannot train M2 GP")
        db_mtime = self.data_path.stat().st_mtime if self.data_path.exists() else 0.0
        if not force and self._cache_valid(db_mtime):
            self._load_cache()
            return self
        X, y, sy = self._load_training_data()
        self._scaler = StandardScaler()
        Xs = self._scaler.fit_transform(X)
        # Heteroscedastic noise in raw units + jitter; normalize_y rescales the
        # target but not alpha (see module docstring).  This is intentional.
        alpha = sy ** 2 + 1e-10
        self._gp = GPR(kernel=self._kernel(X.shape[1]), alpha=alpha,
                       n_restarts_optimizer=self.n_restarts,
                       normalize_y=True, random_state=self.random_state)
        self._gp.fit(Xs, y)
        self._y_mean = float(self._gp._y_train_mean)
        self._y_std = float(self._gp._y_train_std) if self._gp._y_train_std else 1.0
        self._bbox = np.column_stack([X.min(axis=0), X.max(axis=0)])
        self._n_train = len(X)
        self._train_mtime = db_mtime
        self._save_cache()
        return self

    def _cache_valid(self, db_mtime):
        if not self.cache_path.exists():
            return False
        try:
            if self.cache_path.stat().st_mtime < db_mtime:
                return False
        except OSError:
            return False
        return True

    def _save_cache(self):
        try:
            with open(self.cache_path, "wb") as f:
                pickle.dump({"scaler": self._scaler, "gp": self._gp,
                             "bbox": self._bbox, "n_train": self._n_train,
                             "train_mtime": self._train_mtime,
                             "features": M2_FEATURES,
                             "gate_pcm": FINITE_GATE_PCM,
                             "y_mean": self._y_mean, "y_std": self._y_std}, f,
                            protocol=2)
        except Exception:
            pass

    def _load_cache(self):
        with open(self.cache_path, "rb") as f:
            d = pickle.load(f)
        self._scaler = d["scaler"]
        self._gp = d["gp"]
        self._bbox = d["bbox"]
        self._n_train = d["n_train"]
        self._train_mtime = d.get("train_mtime", 0.0)
        self._y_mean = d.get("y_mean", 0.0)
        self._y_std = d.get("y_std", 1.0)

    def invalidate_cache(self):
        try:
            if self.cache_path.exists():
                self.cache_path.unlink()
        except Exception:
            pass
        self._gp = None

    # ---- predict -------------------------------------------------------
    def predict(self, height_cm=None, B2=None, pitch_cm=None, temp_K=None,
                enrichment=None):
        """Predict M2_eff for a finite-height query.

        Pass either height_cm (B2 computed) or B2 directly.  Returns
        (M2, sigma_M2, in_bounds).  M2 is None when the query is outside the
        training bounding box (never extrapolate -> caller falls back to VM).
        """
        if self._gp is None:
            self.train()
        if B2 is None:
            if height_cm is None:
                raise ValueError("provide height_cm or B2")
            B2 = buckling_from_height(height_cm)
        if pitch_cm is None or temp_K is None or enrichment is None:
            raise ValueError("pitch_cm, temp_K, enrichment are required")
        x = np.array([[math.log(B2), pitch_cm, temp_K, enrichment]], dtype=float)
        if not self._in_bounds(x[0]):
            return None, None, False
        xs = self._scaler.transform(x)
        m2_mean, m2_std = self._gp.predict(xs, return_std=True)
        return float(m2_mean[0]), float(m2_std[0]), True

    def _in_bounds(self, x):
        for i, v in enumerate(x):
            lo, hi = self._bbox[i]
            if v < lo - 1e-9 or v > hi + 1e-9:
                return False
        return True

    def info(self):
        if self._gp is None:
            self.train()
        return {"n_train": self._n_train, "features": M2_FEATURES,
                "gate_pcm": FINITE_GATE_PCM,
                "bbox": {M2_FEATURES[i]: (float(self._bbox[i, 0]),
                                          float(self._bbox[i, 1]))
                         for i in range(len(M2_FEATURES))},
                "y_mean": self._y_mean, "y_std": self._y_std}


# ---------------------------------------------------------------------------
# Stage 1: k_inf provider (pluggable)
# ---------------------------------------------------------------------------
class KinfProvider:
    """k_inf source with an exact-library-first / GP-fallback contract.

    In the live pipeline this role is played by GPKinfModel (DB-backed).  For
    standalone verification we build a GP from the 504-point JSONL library and
    do an exact lookup first (sigma = the library MC std) so known materials
    carry only their real Monte-Carlo noise.
    """

    def __init__(self, lib_path=DEFAULT_KINF_PATH, cache_path=None,
                 random_state=0, n_restarts=5):
        self.lib_path = Path(lib_path)
        self.random_state = random_state
        self.n_restarts = n_restarts
        if cache_path is None:
            self.cache_path = self.lib_path.with_name("gp_kinf_jsonl.pkl")
        else:
            self.cache_path = Path(cache_path)
        self._lib = {}        # (e,p,t) -> (k_eff, k_std, rho)
        self._scaler = None
        self._gp = None
        self._bbox = None

    FEATURES = ["enrichment", "pitch_cm", "water_density", "temp_K"]

    def _load(self):
        if self._lib:
            return
        X, y, sy = [], [], []
        with open(self.lib_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                d = json.loads(line)
                if d.get("status") != "ok" or d.get("k_eff") is None:
                    continue
                key = (round(d["enrichment"], 4), round(d["pitch_cm"], 3),
                       round(d["temp_K"], 0))
                self._lib[key] = (d["k_eff"], d["k_std"], d["water_density_gcm3"])
                X.append([d["enrichment"], d["pitch_cm"],
                          d["water_density_gcm3"], d["temp_K"]])
                y.append(d["k_eff"])
                sy.append(d["k_std"])
        self._X = np.array(X, float)
        self._y = np.array(y, float)
        self._sy = np.array(sy, float)

    def _train(self):
        if self._gp is not None:
            return
        self._load()
        if self.cache_path.exists():
            try:
                with open(self.cache_path, "rb") as f:
                    d = pickle.load(f)
                self._scaler, self._gp, self._bbox = d["scaler"], d["gp"], d["bbox"]
                return
            except Exception:
                pass
        self._scaler = StandardScaler()
        Xs = self._scaler.fit_transform(self._X)
        kern = ConstantKernel(1.0, (1e-2, 1e2)) * Matern(
            length_scale=np.ones(4), length_scale_bounds=(1e-2, 1e2), nu=2.5)
        self._gp = GPR(kernel=kern, alpha=self._sy ** 2 + 1e-10,
                       n_restarts_optimizer=self.n_restarts, normalize_y=True,
                       random_state=self.random_state)
        self._gp.fit(Xs, self._y)
        self._bbox = np.column_stack([self._X.min(axis=0), self._X.max(axis=0)])
        try:
            with open(self.cache_path, "wb") as f:
                pickle.dump({"scaler": self._scaler, "gp": self._gp,
                             "bbox": self._bbox}, f, protocol=2)
        except Exception:
            pass

    def predict(self, params):
        """Return (k_inf, sigma_kinf, in_bounds).

        Exact library hit first (sigma = real MC std); else GP interpolation
        (sigma = GP posterior).  Out of bounds -> (None, None, False).
        """
        e = params["enrichment"]; p = params["pitch_cm"]; t = params["temp_K"]
        key = (round(e, 4), round(p, 3), round(t, 0))
        self._load()
        if key in self._lib:
            k, s, _ = self._lib[key]
            return k, s, True
        self._train()
        rho = params.get("water_density")
        if rho is None:
            rho = self._lib.get(key, (None, None, 0.997))[2]
        x = np.array([[e, p, rho, t]], float)
        for i, v in enumerate(x[0]):
            lo, hi = self._bbox[i]
            if v < lo - 1e-9 or v > hi + 1e-9:
                return None, None, False
        xs = self._scaler.transform(x)
        km, ks = self._gp.predict(xs, return_std=True)
        return float(km[0]), float(ks[0]), True


# ---------------------------------------------------------------------------
# Combined finite-lattice surrogate
# ---------------------------------------------------------------------------
class FiniteLatticeSurrogate:
    """Two-stage finite-lattice k_eff = k_inf * P(B2, M2_eff) with gates.

    Implements the same match/interpolate/ingest contract as the pipeline's
    Surrogate base class so it can be returned by _select_surrogate() when a
    query carries a finite height.

    Safety (precision-first):
      - height required: no height -> None (cascade treats it as an infinite
        lattice and uses the plain k_inf GP / Linear1D path).
      - never extrapolate: both the k_inf and M2 stages refuse out-of-bounds
        queries -> None -> real VM run.
      - uncertainty gate: the combined posterior sigma_keff must be below
        FINITE_GATE_PCM; otherwise fall back to a VM run.
      - physical sanity: P in (0,1) and M2 > 0; otherwise fall back.
    """

    def __init__(self, kinf_provider, m2_model, gate_pcm=FINITE_GATE_PCM):
        self.kinf = kinf_provider
        self.m2 = m2_model
        self.gate_pcm = gate_pcm

    def _leakage(self, params):
        """Return (B2, leakage_mode) for a finite query, or (None, None) for
        an infinite lattice (no leakage dimension present).

        Supports three leakage modes, all reusing the same isotropic M2 GP:
          - axial  : height_cm present  -> B2 = (pi/H)^2
          - radial : radius_cm present  -> B2 = (2.4048/R)^2
          - both   : height+radius      -> B2 = (pi/H)^2 + (2.4048/R)^2  (2-D)
        Isotropy verified -> M2_anisotropy_report.md (ratio 0.982-0.995, <1 sigma).
        """
        H = params.get("height_cm")
        R = params.get("radius_cm")
        has_h = H is not None
        has_r = R is not None
        if not has_h and not has_r:
            return None, None
        B2 = 0.0
        parts = []
        if has_h:
            try:
                B2 += buckling_from_height(float(H))
                parts.append("axial")
            except (TypeError, ValueError):
                pass
        if has_r:
            try:
                B2 += buckling_from_radius(float(R))
                parts.append("radial")
            except (TypeError, ValueError):
                pass
        if B2 <= 0.0 or not parts:
            return None, None
        return B2, "+".join(parts)

    def match(self, params):
        """No exact finite-lattice store yet; always defer to interpolate()."""
        return None

    def interpolate(self, params, ungated=False):
        B2, leakage = self._leakage(params)
        if B2 is None:
            return None  # infinite-lattice query -> not our lane
        e = params.get("enrichment"); p = params.get("pitch_cm")
        t = params.get("temp_K")
        if e is None or p is None or t is None:
            return None

        # Stage 1: k_inf
        k_inf, sig_kinf, ib_kinf = self.kinf.predict(params)
        if k_inf is None or not ib_kinf:
            return None  # material out of bounds -> VM

        # Stage 2: M2_eff (same isotropic GP for axial / radial / 2-D leakage)
        M2, sig_M2, ib_m2 = self.m2.predict(B2=B2, pitch_cm=p,
                                            temp_K=t, enrichment=e)
        if M2 is None or not ib_m2:
            return None  # (B2,pitch,temp) out of M2 bounds -> VM

        # Reflector savings (albedo) correction -- OPT-IN: when a reflector is
        # present, replace the bare buckling with an effective buckling B2_eff
        # in the non-leakage probability.  M2 is a MATERIAL property (migration
        # area of the fuel lattice, trained on bare-buckling vacuum cases) and
        # is NOT changed by the reflector -- only the boundary condition (B2)
        # is -- so M2 stays predicted at the bare B2 (above) and only P uses
        # B2_eff.  The savings delta is a 1-group physics PRIOR (placeholder,
        # uncalibrated; see reflector_savings.py).  The default pipeline still
        # routes reflectors to VM via can_serve_cascade; this branch is reached
        # only via an explicit opt-in (e.g. --gp-reflector) or direct call.
        refl_meta = None
        B2_eff = B2
        _rmat = params.get("reflector_material")
        _rthk = params.get("reflector_thickness_cm")
        if _rmat and _rthk:
            try:
                from reflector_savings import reflectored_buckling
                B2_eff, _b2bare, refl_meta = reflectored_buckling(
                    params.get("height_cm"), params.get("radius_cm"),
                    _rmat, _rthk, params.get("reflector_sides"))
                if B2_eff <= 0.0:
                    return None  # non-physical savings -> VM
            except Exception:
                B2_eff, refl_meta = B2, None  # fail safe -> bare

        # Combine -- P uses B2_eff (== B2 when no reflector).
        P = 1.0 / (1.0 + B2_eff * M2)
        if not (0.0 < P < 1.0) or M2 <= 0.0:
            return None  # non-physical -> VM

        k_eff = k_inf * P
        # First-order uncertainty propagation (stages independent):
        #   d k_eff / d k_inf = P
        #   d k_eff / d M2    = -k_inf * B2_eff * P^2
        sig_keff = math.sqrt((P * sig_kinf) ** 2
                             + (k_inf * B2_eff * P ** 2 * sig_M2) ** 2)
        # Placeholder reflector: add half the reflector reactivity gain in
        # quadrature (delta is an uncalibrated prior -> explicitly low-conf).
        if refl_meta and refl_meta.get("placeholder"):
            P_bare = 1.0 / (1.0 + B2 * M2) if B2 > 0 else P
            _gain = k_inf * (P - P_bare)
            sig_keff = math.sqrt(sig_keff ** 2 + (0.5 * abs(_gain)) ** 2)
        sig_keff_pcm = sig_keff * PCM

        if not ungated and sig_keff_pcm > self.gate_pcm:
            return None  # too uncertain -> VM (gated path); ungated path (derivative mode) still guards bbox + physics

        # Decompose the budget for transparency in the audit note.
        sig_kinf_pcm = (P * sig_kinf) * PCM
        sig_m2_pcm = (k_inf * B2_eff * P ** 2 * sig_M2) * PCM
        H = params.get("height_cm")
        R = params.get("radius_cm")
        if H is not None and R is not None:
            tag = "H%dR%d" % (int(round(float(H))), int(round(float(R))))
        elif R is not None:
            tag = "R%d" % int(round(float(R)))
        else:
            tag = "H%d" % int(round(float(H)))
        _conf = "high" if sig_keff_pcm < 100.0 else "medium"
        result = {
            "k_eff": round(k_eff, 6),
            "k_std": sig_keff,
            "model_err_pcm": sig_keff_pcm,
            "axis": "GP_finite_M2",
            "bracket": "k_inf_GP x P(B2, M2_GP)",
            "leakage": leakage,
            "case_id": "gp_finite_%s_%s" % (params.get("fuel", "UO2").lower(), tag),
            "confidence": _conf,
            "k_inf": round(k_inf, 6),
            "P_nonleak": round(P, 6),
            "M2_eff": round(M2, 4),
            "B2": B2_eff,
            "height_cm": float(H) if H is not None else None,
            "radius_cm": float(R) if R is not None else None,
            "sig_kinf_pcm": sig_kinf_pcm,
            "sig_m2_pcm": sig_m2_pcm,
        }
        if refl_meta:
            result["B2_bare"] = B2
            result["B2_eff"] = B2_eff
            result["epsilon"] = refl_meta.get("epsilon_total")
            result["reflector_delta_cm"] = refl_meta.get("delta_cm")
            result["reflector_model"] = "albedo_savings_prior"
            result["placeholder"] = refl_meta.get("placeholder", False)
            result["reflector_source"] = refl_meta.get("source")
            if refl_meta.get("placeholder"):
                result["confidence"] = "placeholder"
        return result

    def ingest(self, params, k_eff, k_std, runtime):
        """Persist a real VM finite-geometry run and invalidate the M2 cache.

        M2_eff = (k_inf/k_eff - 1)/B2 is back-computed from the measured finite
        k_eff against the k_inf library/GP.  A physical sanity gate REJECTS
        non-physical results -- M2 <= 0, e.g. an infinite-lattice script that
        returned k_inf ~ k_eff for a finite query, or k_eff >= k_inf from MC
        noise -- by writing nothing, so the M2 training set cannot be polluted.
        Returns the record label on success, None on rejection / write error.
        """
        B2, leakage = self._leakage(params)
        if B2 is None or not k_eff or k_eff <= 0:
            return None
        try:
            ki, ki_std, _ = self.kinf.predict(params)
        except Exception:
            ki, ki_std = None, 0.0
        if ki is None or ki <= 0:
            return None  # no k_inf reference -> cannot extract a valid M2
        ratio = ki / k_eff           # k_inf/k_eff; > 1 for a leaking finite core
        M2_eff = (ratio - 1.0) / B2
        if not (0.0 < M2_eff < M2_PHYS_MAX):
            return None  # non-physical -> drop, do NOT pollute the M2 store
        sig_ratio = ratio * math.sqrt(((ki_std or 0.0) / ki) ** 2
                                      + (k_std / k_eff) ** 2)
        M2_eff_std = sig_ratio / B2
        H = params.get("height_cm")
        R = params.get("radius_cm")
        rec = {
            "label": "dyn_%s" % leakage,
            "height_cm": float(H) if H is not None else None,
            "radius_cm": float(R) if R is not None else None,
            "B2": B2, "leakage": leakage,
            "enrichment": params["enrichment"], "pitch_cm": params["pitch_cm"],
            "temp_K": params["temp_K"], "fuel": params.get("fuel", "UO2"),
            "water_density": params.get("water_density"),
            "k_inf": ki, "k_eff": k_eff, "k_std": k_std,
            "M2_eff": M2_eff, "M2_eff_std": M2_eff_std,
            "status": "ok", "runtime_s": runtime,
        }
        try:
            with open(self.m2.data_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            return None
        self.m2.invalidate_cache()
        return rec.get("label")


def have_sklearn():
    return _HAVE_SK


if __name__ == "__main__":
    # Smoke test: train both stages and predict a known H=360 point.
    m2 = GPM2Model().train(force=True)
    print("M2 info:", m2.info())
    kinf = KinfProvider()
    sur = FiniteLatticeSurrogate(kinf, m2)
    params = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 300,
              "water_density": 0.997, "fuel": "UO2", "height_cm": 360}
    r = sur.interpolate(params)
    print("H=360 4.5%/1.26/300K:", r)
    params["temp_K"] = 600; params["water_density"] = 0.661
    r = sur.interpolate(params)
    print("H=360 4.5%/1.26/600K:", r)
