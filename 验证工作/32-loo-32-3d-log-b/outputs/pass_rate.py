# -*- coding: utf-8 -*-
"""Pass-rate analysis: actual error vs posterior sigma vs gate, by height."""
import sys, os, json, math, time, warnings
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor as GPR
from sklearn.gaussian_process.kernels import Matern, ConstantKernel
from sklearn.preprocessing import StandardScaler
warnings.filterwarnings("ignore")
from m2_surrogate import FINITE_GATE_PCM, PCM

M2_PATH = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"
rows = [json.loads(l) for l in open(M2_PATH, encoding="utf-8") if l.strip()]
rows = [d for d in rows if d.get("status")=="ok"]
n=len(rows)
H=np.array([r["height_cm"] for r in rows]); B2=np.array([r["B2"] for r in rows])
p=np.array([r["pitch_cm"] for r in rows]); T=np.array([r["temp_K"] for r in rows])
e=np.array([r["enrichment"] for r in rows]); M2=np.array([r["M2_eff"] for r in rows])
sM2=np.array([r["M2_eff_std"] for r in rows]); kinf=np.array([r["k_inf"] for r in rows])
keff=np.array([r["k_eff"] for r in rows])
X=np.column_stack([np.log(B2),p,T,e])

def loo_fit(i, nr=5):
    m=np.ones(n,bool); m[i]=False
    sc=StandardScaler(); Xs=sc.fit_transform(X[m]); Xte=sc.transform(X[i:i+1])
    kern=ConstantKernel(1.0,(1e-2,1e2))*Matern(length_scale=np.ones(4),length_scale_bounds=(1e-2,1e2),nu=2.5)
    gp=GPR(kernel=kern,alpha=sM2[m]**2+1e-10,n_restarts_optimizer=nr,normalize_y=True,random_state=i)
    gp.fit(Xs,M2[m])
    return gp.predict(Xte,return_std=True)

pred=np.full(n,np.nan); psd=np.full(n,np.nan)
t0=time.time()
for i in range(n):
    pr,ps=loo_fit(i); pred[i]=pr[0]; psd[i]=ps[0]
dt=time.time()-t0

Pp=1.0/(1.0+B2*pred); kep=kinf*Pp
ke_err=(kep-keff)*PCM; ke_ae=np.abs(ke_err)
# posterior sigma_keff (M2 stage only, k_inf exact)
sigKe=kinf*B2*Pp**2*psd*PCM

print("="*82)
print("GATE = %.0f pcm  (sigma_keff < gate -> SERVE; else -> FALLBACK to VM)" % FINITE_GATE_PCM)
print("  NOTE: gate is on posterior SIGMA (model self-reported), not actual error")
print("="*82)
print("%5s %11s %9s %9s %9s %9s %6s %6s" % ("H","B2","Ke_MAE","Ke_max","sigKe","sigKe_max","pass%","verdict"))
print("-"*82)
for hv in [50,100,200,300,400]:
    mm=H==hv
    if mm.sum()==0: continue
    passes = sigKe[mm] < FINITE_GATE_PCM
    verdict = "SERVE" if passes.all() else ("VM" if not passes.any() else "MIX")
    print("%5d %11.2e %8.0fpcm %8.0fpcm %8.0fpcm %8.0fpcm %5.0f%% %8s" % (
        hv,B2[mm][0],ke_ae[mm].mean(),ke_ae[mm].max(),sigKe[mm].mean(),sigKe[mm].max(),
        100*passes.mean(),verdict))
# H=360 (interpolation, no LOO truth — use full-train posterior)
print("-"*82)
print("H=360 (full-train interp, no LOO truth):")
B2q=(math.pi/360)**2
mats=[(0.045,1.26,300,1.471392),(0.045,1.26,600,1.383416),(0.025,1.26,300,1.344082),(0.025,1.26,600,1.273320)]
sc=StandardScaler(); Xs=sc.fit_transform(X)
kern=ConstantKernel(1.0,(1e-2,1e2))*Matern(length_scale=np.ones(4),length_scale_bounds=(1e-2,1e2),nu=2.5)
gp=GPR(kernel=kern,alpha=sM2**2+1e-10,n_restarts_optimizer=5,normalize_y=True,random_state=0)
gp.fit(Xs,M2)
for ee,pp,tt,ki in mats:
    xq=np.array([[math.log(B2q),pp,tt,ee]])
    pr,ps=gp.predict(sc.transform(xq),return_std=True)
    P=1.0/(1.0+B2q*pr[0]); sigK=ki*B2q*P**2*ps[0]*PCM
    print("  %4.1f%%/%3dK: sigKe=%4.0fpcm -> %s" % (ee*100,tt,sigK,"SERVE" if sigK<FINITE_GATE_PCM else "VM"))

# overall
v=~np.isnan(ke_ae)
passes_all = sigKe[v] < FINITE_GATE_PCM
print("-"*82)
print("ALL 32 pts: %d SERVE / %d FALLBACK-VM (%.0f%% pass)" % (
    passes_all.sum(), (~passes_all).sum(), 100*passes_all.mean()))
print("  SERVED pts:  Ke_MAE=%.0fpcm  Ke_max=%.0fpcm" % (ke_ae[v][passes_all].mean(), ke_ae[v][passes_all].max()))
print("  FELL-BACK:   Ke_MAE=%.0fpcm  (these go to real VM, err=MC noise ~24pcm)" % ke_ae[v][~passes_all].mean())

# what if we lower the gate?
print("\n--- gate sensitivity (what % of 32 LOO pts pass) ---")
for g in [50,80,100,120,150,200,300]:
    ps = (sigKe[v] < g).mean()*100
    served_ae = ke_ae[v][sigKe[v]<g]
    ae_str = "%.0fpcm" % served_ae.mean() if len(served_ae) else "n/a"
    print("  gate=%3dpcm: %.0f%% pass, served Ke_MAE=%s" % (g, ps, ae_str))
