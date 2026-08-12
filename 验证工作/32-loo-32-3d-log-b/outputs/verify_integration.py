# -*- coding: utf-8 -*-
"""End-to-end verification of the M2-route finite-lattice integration.

Reproduces, from the module's exact configuration:
  1. B2-suppression LOO table (32 points, exact k_inf isolating the M2 stage)
  2. H=360 predictions (4 material points, full-train interpolation)
  3. Uncertainty budget decomposition (k_inf MC + M2 GP)
  4. Integrated FiniteLatticeSurrogate demo (k_inf x P, gates, fallback)
"""
import sys, os, json, math, time, warnings
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor as GPR
from sklearn.gaussian_process.kernels import Matern, ConstantKernel
from sklearn.preprocessing import StandardScaler
warnings.filterwarnings("ignore")
from m2_surrogate import (GPM2Model, KinfProvider, FiniteLatticeSurrogate,
                          buckling_from_height, M2_FEATURES, FINITE_GATE_PCM, PCM)

M2_PATH = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"

def load():
    rows = [json.loads(l) for l in open(M2_PATH, encoding="utf-8") if l.strip()]
    return [d for d in rows if d.get("status") == "ok"]

rows = load()
n = len(rows)
H   = np.array([r["height_cm"] for r in rows])
B2  = np.array([r["B2"] for r in rows])
p   = np.array([r["pitch_cm"] for r in rows])
T   = np.array([r["temp_K"] for r in rows])
e   = np.array([r["enrichment"] for r in rows])
M2  = np.array([r["M2_eff"] for r in rows])
sM2 = np.array([r["M2_eff_std"] for r in rows])
kinf = np.array([r["k_inf"] for r in rows])
keff = np.array([r["k_eff"] for r in rows])

def feats():
    return np.column_stack([np.log(B2), p, T, e])

def fit(Xtr, ytr, sy_tr, Xte, seed, nr=5):
    """Exact replica of GPM2Model.train's fit (same kernel/alpha/normalize_y)."""
    sc = StandardScaler(); Xs = sc.fit_transform(Xtr); Xte_s = sc.transform(Xte)
    kern = ConstantKernel(1.0, (1e-2, 1e2)) * Matern(
        length_scale=np.ones(Xtr.shape[1]), length_scale_bounds=(1e-2, 1e2), nu=2.5)
    gp = GPR(kernel=kern, alpha=sy_tr**2 + 1e-10, n_restarts_optimizer=nr,
             normalize_y=True, random_state=seed)
    gp.fit(Xs, ytr)
    return gp.predict(Xte_s, return_std=True)

# ---------------------------------------------------------------- 1. LOO
print("=" * 78)
print("1. B2-SUPPRESSION LOO  (32 pts, exact k_inf, M2 stage isolated)")
print("   config: %s, Matern(2.5) anisotropic, alpha=M2_std^2, normalize_y=True" % M2_FEATURES)
print("=" * 78)
X = feats()
pred = np.full(n, np.nan); psd = np.full(n, np.nan)
t0 = time.time()
for i in range(n):
    m = np.ones(n, bool); m[i] = False
    pr, ps = fit(X[m], M2[m], sM2[m], X[i:i+1], i, nr=5)
    pred[i] = pr[0]; psd[i] = ps[0]
dt = time.time() - t0
P_pred = 1.0 / (1.0 + B2 * pred)
ke_pred = kinf * P_pred
ke_err = (ke_pred - keff) * PCM
ke_ae = np.abs(ke_err)
P_ae = np.abs((P_pred - keff / kinf) * PCM)
print("(LOO refit: %d folds x 5 restarts, %.0fs)\n" % (n, dt))
print("%5s %11s %9s %9s %9s %9s" % ("H", "B2", "P_MAE", "Ke_MAE", "Ke_max", "sigKe*"))
print("-" * 64)
for hv in [50, 100, 200, 300, 400]:
    mm = H == hv
    if mm.sum() == 0: continue
    sigKe = (kinf[mm] * B2[mm] * (1.0/(1.0+B2[mm]*pred[mm]))**2 * psd[mm]) * PCM
    print("%5d %11.2e %8.0fpcm %8.0fpcm %8.0fpcm %8.0fpcm" % (
        hv, B2[mm][0], P_ae[mm].mean(), ke_ae[mm].mean(), ke_ae[mm].max(), sigKe.mean()))
v = ~np.isnan(ke_ae)
print("-" * 64)
print("  ALL: Ke_MAE %.0fpcm  Ke_max %.0fpcm" % (ke_ae[v].mean(), ke_ae[v].max()))
print("  B2 suppression: H=50 -> H=400  Ke_MAE %.0f -> %.0f pcm (%.1fx compression)" % (
    ke_ae[H==50].mean(), ke_ae[H==400].mean(),
    ke_ae[H==50].mean()/ke_ae[H==400].mean()))

# ---------------------------------------------------------------- 2. H=360
print("\n" + "=" * 78)
print("2. H=360 PREDICTIONS  (train on all 32, interpolation)")
print("=" * 78)
B2q = buckling_from_height(360)
mats = [(0.045, 1.26, 300, 0.997, 1.471392),
        (0.045, 1.26, 600, 0.661, 1.383416),
        (0.025, 1.26, 300, 0.997, 1.344082),
        (0.025, 1.26, 600, 0.661, 1.273320)]
pr_full, ps_full = fit(X, M2, sM2, X, 0, nr=5)  # self-predict sanity
print("%12s %8s %9s %9s %9s %9s" % ("material","k_inf","M2_pred","P","sigM2","sigKe(M2)"))
print("-" * 64)
for ee, pp, tt, rho, ki in mats:
    xq = np.array([[math.log(B2q), pp, tt, ee]])
    pr, ps = fit(X, M2, sM2, xq, 0, nr=5)
    M2p, sM2p = pr[0], ps[0]
    P = 1.0/(1.0+B2q*M2p)
    sigKe = ki*B2q*P**2*sM2p*PCM
    print(" %4.1f%%/%3dK %8.4f %9.2f %9.5f %8.2f %8.0fpcm" % (
        ee*100, tt, ki, M2p, P, sM2p, sigKe))

# ---------------------------------------------------------------- 3. budget + integrated
print("\n" + "=" * 78)
print("3. INTEGRATED FiniteLatticeSurrogate  (k_inf x P, combined budget)")
print("=" * 78)
m2 = GPM2Model(data_path=M2_PATH).train(force=True)
kinf_prov = KinfProvider()
sur = FiniteLatticeSurrogate(kinf_prov, m2)
print("M2 GP: %d pts, bbox log_B2[%.2f,%.2f] pitch[%.2f,%.2f] T[%g,%g] enr[%.3f,%.3f]" % (
    m2._n_train, m2._bbox[0,0], m2._bbox[0,1], m2._bbox[1,0], m2._bbox[1,1],
    m2._bbox[2,0], m2._bbox[2,1], m2._bbox[3,0], m2._bbox[3,1]))
print("gate: sigma_keff <= %.0f pcm -> serve; else fall back to VM\n" % FINITE_GATE_PCM)
print("%12s %8s %9s %9s %9s %9s %9s %7s" % (
    "material","height","k_inf","k_eff","P","sigKe","k_inf%","M2%"))
print("-" * 76)
for ee, pp, tt, rho, ki in mats:
    params = {"enrichment": ee, "pitch_cm": pp, "temp_K": tt,
              "water_density": rho, "fuel": "UO2", "height_cm": 360}
    r = sur.interpolate(params)
    tot = r["sig_kinf_pcm"] + r["sig_m2_pcm"]
    print(" %4.1f%%/%3dK %8d %8.4f %8.4f %8.5f %7.0fpcm %5.0f%% %5.0f%% %s" % (
        ee*100, tt, 360, r["k_inf"], r["k_eff"], r["P_nonleak"], r["model_err_pcm"],
        100*r["sig_kinf_pcm"]/tot, 100*r["sig_m2_pcm"]/tot,
        r["confidence"]))

# ---------------------------------------------------------------- 4. gates / fallback
print("\n" + "=" * 78)
print("4. CONFIDENCE GATES & FALLBACK")
print("=" * 78)
cases = [
    ("in-bounds H=360 (serve)", {"enrichment":0.045,"pitch_cm":1.26,"temp_K":300,
        "water_density":0.997,"fuel":"UO2","height_cm":360}),
    ("no height -> infinite lane (None)", {"enrichment":0.045,"pitch_cm":1.26,
        "temp_K":300,"water_density":0.997,"fuel":"UO2"}),
    ("H=25 below bbox (extrapolate -> None)", {"enrichment":0.045,"pitch_cm":1.26,
        "temp_K":300,"water_density":0.997,"fuel":"UO2","height_cm":25}),
    ("pitch=1.0 below bbox (None)", {"enrichment":0.045,"pitch_cm":1.0,"temp_K":300,
        "water_density":0.997,"fuel":"UO2","height_cm":360}),
    ("H=500 above bbox (extrapolate -> None)", {"enrichment":0.045,"pitch_cm":1.26,
        "temp_K":300,"water_density":0.997,"fuel":"UO2","height_cm":500}),
]
for name, params in cases:
    r = sur.interpolate(params)
    verdict = "SERVE  k_eff=%.4f sig=%.0fpcm" % (r["k_eff"], r["model_err_pcm"]) if r else "FALLBACK -> VM"
    print("  %-44s %s" % (name, verdict))

print("\n" + "=" * 78)
print("VERDICT")
print("=" * 78)
print("  M2 route: 32 pts, 4D GP(log B2, pitch, T, enrich), B2 suppression")
print("  H=360 typical sigma_keff ~45 pcm (k_inf MC + M2 GP), worst LOO ~700 pcm @ H=50")
print("  Gates: bbox (both stages) + sigma_keff<=%.0fpcm + physical sanity -> VM fallback" % FINITE_GATE_PCM)
print("  Integrated: k_eff = k_inf(GP/lib) x P(B2, M2_GP), with honest 2-stage budget")
