# -*- coding: utf-8 -*-
"""Explore M2 GP configs to match reported numbers.
Validates: (1) B2-suppression LOO table (H=50..400), (2) H=360 predictions.
"""
import json, math, warnings, time
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor as GPR
from sklearn.gaussian_process.kernels import Matern, ConstantKernel
from sklearn.preprocessing import StandardScaler
warnings.filterwarnings("ignore")
PCM = 1e5

M2_PATH = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"

def load_m2():
    rows = []
    for line in open(M2_PATH, encoding="utf-8"):
        line = line.strip()
        if not line: continue
        d = json.loads(line)
        if d.get("status") == "ok": rows.append(d)
    return rows

rows = load_m2()
n = len(rows)
print("Loaded %d M2 points" % n)
H   = np.array([r["height_cm"] for r in rows])
B2  = np.array([r["B2"] for r in rows])
p   = np.array([r["pitch_cm"] for r in rows])
T   = np.array([r["temp_K"] for r in rows])
e   = np.array([r["enrichment"] for r in rows])
M2  = np.array([r["M2_eff"] for r in rows])
sM2 = np.array([r["M2_eff_std"] for r in rows])
kinf = np.array([r["k_inf"] for r in rows])
keff = np.array([r["k_eff"] for r in rows])

def make_features(use_enrich):
    logB2 = np.log(B2)
    if use_enrich:
        return np.column_stack([logB2, p, T, e])
    return np.column_stack([logB2, p, T])

def fit_predict(Xtr, ytr, sM2_tr, Xte, seed=0, n_restarts=5):
    """Standardize y ourselves so heteroscedastic alpha is correctly scaled."""
    scaler = StandardScaler(); Xs_tr = scaler.fit_transform(Xtr)
    Xs_te = scaler.transform(Xte)
    ym, ys = ytr.mean(), ytr.std()
    yn = (ytr - ym) / ys
    alpha = (sM2_tr / ys) ** 2 + 1e-6
    kern = ConstantKernel(1.0,(1e-2,1e2)) * Matern(length_scale=np.ones(Xtr.shape[1]),
            length_scale_bounds=(1e-2,1e2), nu=2.5)
    gp = GPR(kernel=kern, alpha=alpha, n_restarts_optimizer=n_restarts,
             normalize_y=False, random_state=seed)
    gp.fit(Xs_tr, yn)
    pn, psn = gp.predict(Xs_te, return_std=True)
    return pn*ys+ym, psn*ys

def loo(use_enrich, n_restarts=5):
    X = make_features(use_enrich)
    pred = np.full(n, np.nan); psd = np.full(n, np.nan)
    t0 = time.time()
    for i in range(n):
        mask = np.ones(n, bool); mask[i] = False
        pr, ps = fit_predict(X[mask], M2[mask], sM2[mask], X[i:i+1], seed=i, n_restarts=n_restarts)
        pred[i] = pr[0]; psd[i] = ps[0]
    dt = time.time()-t0
    # ke error using TRUE k_inf (isolate M2 GP quality)
    P_pred = 1.0/(1.0 + B2*pred)
    ke_pred = kinf * P_pred
    ke_err = (ke_pred - keff)*PCM
    ke_ae = np.abs(ke_err)
    P_err = (P_pred - keff/kinf)*PCM
    P_ae = np.abs(P_err)
    return ke_ae, P_ae, psd*PCM, dt

def report_loo(ke_ae, P_ae, psd_pcm, label):
    print("\n=== LOO: %s ===" % label)
    print("%5s %11s %8s %8s %9s %9s" % ("H","B2","P_MAE","Ke_MAE","Ke_max","sig_Ke"))
    for hv in [50,100,200,300,400]:
        m = H==hv
        if m.sum()==0: continue
        print("%5d %11.2e %7.0fpcm %7.0fpcm %8.0fpcm %8.0fpcm" % (
            hv, B2[m][0], P_ae[m].mean(), ke_ae[m].mean(), ke_ae[m].max(), psd_pcm[m].mean()))
    v = ~np.isnan(ke_ae)
    print("  ALL: Ke_MAE %.0fpcm  Ke_max %.0fpcm  sig_Ke %.0fpcm" % (
        ke_ae[v].mean(), ke_ae[v].max(), psd_pcm[v].mean()))

def h360(use_enrich, n_restarts=5):
    """Train on all 32, predict H=360 for 4 material points."""
    X = make_features(use_enrich)
    pr_all, ps_all = fit_predict(X, M2, sM2, X, seed=0, n_restarts=n_restarts)  # self (sanity)
    B2_360 = (math.pi/360)**2
    mats = [(0.045,1.26,300,1.471392),(0.045,1.26,600,1.383416),
            (0.025,1.26,300,1.344082),(0.025,1.26,600,1.273320)]
    print("\n=== H=360 predictions: %s ===" % ("4D(+enrich)" if use_enrich else "3D(no enrich)"))
    print("%10s %9s %9s %9s" % ("mat","M2_pred","P","sig_Ke"))
    for ee,pp,tt,ki in mats:
        logB2 = math.log(B2_360)
        if use_enrich:
            xq = np.array([[logB2,pp,tt,ee]])
        else:
            xq = np.array([[logB2,pp,tt]])
        pr, ps = fit_predict(X, M2, sM2, xq, seed=0, n_restarts=n_restarts)
        M2p = pr[0]; sM2p = ps[0]
        P = 1.0/(1.0+B2_360*M2p)
        sigKe = ki*B2_360*P**2*sM2p*PCM
        print("%4.1f%%/%3dK %9.1f %9.5f %8.0fpcm" % (ee*100,tt,M2p,P,sigKe))

# Run both configs
for ue, lbl in [(False,"3D (logB2,pitch,temp)"), (True,"4D (+enrichment)")]:
    ke_ae, P_ae, psd, dt = loo(ue, n_restarts=3)
    report_loo(ke_ae, P_ae, psd, lbl+"  [LOO %.0fs]"%dt)
    h360(ue, n_restarts=5)

print("\nReported targets: H=50 Ke~483, H=400 Ke~49; H=360 M2=42.0/64.4/43.0/65.5 sigKe~43-45")
