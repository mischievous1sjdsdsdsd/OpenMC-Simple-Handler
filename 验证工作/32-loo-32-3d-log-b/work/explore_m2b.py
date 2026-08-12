# -*- coding: utf-8 -*-
"""Test unified config: normalize_y=True + raw alpha (matches GPKinfModel style).
Inflated noise should give: large LOO H=50 (B2 amplification), small H=400
(B2 suppression), sigma_Ke~43pcm at H=360, and 4D enrichment distinction.
"""
import json, math, warnings, time
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor as GPR
from sklearn.gaussian_process.kernels import Matern, ConstantKernel
from sklearn.preprocessing import StandardScaler
warnings.filterwarnings("ignore")
PCM = 1e5
M2_PATH = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"

rows = [json.loads(l) for l in open(M2_PATH, encoding="utf-8") if l.strip()]
rows = [d for d in rows if d.get("status")=="ok"]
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

def feats(use_enrich):
    logB2 = np.log(B2)
    return np.column_stack([logB2,p,T,e]) if use_enrich else np.column_stack([logB2,p,T])

def fit(Xtr,ytr,sM2_tr,Xte,seed,nr):
    sc = StandardScaler(); Xs=sc.fit_transform(Xtr); Xte_s=sc.transform(Xte)
    kern = ConstantKernel(1.0,(1e-2,1e2))*Matern(length_scale=np.ones(Xtr.shape[1]),
            length_scale_bounds=(1e-2,1e2),nu=2.5)
    # normalize_y=True + RAW alpha (GPKinfModel style) -- noise inflated by std_y^2
    gp = GPR(kernel=kern, alpha=sM2_tr**2+1e-10, n_restarts_optimizer=nr,
             normalize_y=True, random_state=seed)
    gp.fit(Xs,ytr)
    pr,ps = gp.predict(Xte_s, return_std=True)
    return pr,ps

def loo(use_enrich,nr=3):
    X=feats(use_enrich); pred=np.full(n,np.nan); psd=np.full(n,np.nan)
    t0=time.time()
    for i in range(n):
        m=np.ones(n,bool); m[i]=False
        pr,ps=fit(X[m],M2[m],sM2[m],X[i:i+1],i,nr); pred[i]=pr[0]; psd[i]=ps[0]
    dt=time.time()-t0
    Pp=1.0/(1.0+B2*pred); kep=kinf*Pp
    ke_ae=np.abs((kep-keff)*PCM); P_ae=np.abs((Pp-keff/kinf)*PCM)
    return ke_ae,P_ae,psd,dt

def rep(ke_ae,P_ae,psd,lbl):
    print("\n=== %s ===" % lbl)
    print("%5s %11s %8s %8s %9s %10s" % ("H","B2","P_MAE","Ke_MAE","Ke_max","sigM2"))
    for hv in [50,100,200,300,400]:
        m=H==hv
        if m.sum()==0: continue
        # sig_Ke from posterior sigma_M2
        sigKe=(kinf[m]*B2[m]*(1.0/(1.0+B2[m]*0))**2*psd[m]*PCM)  # approx P~1
        print("%5d %11.2e %7.0fpcm %7.0fpcm %8.0fpcm %9.2fcm2" % (
            hv,B2[m][0],P_ae[m].mean(),ke_ae[m].mean(),ke_ae[m].max(),psd[m].mean()))
    v=~np.isnan(ke_ae)
    print("  ALL Ke_MAE %.0f Ke_max %.0f" % (ke_ae[v].mean(),ke_ae[v].max()))

def h360(use_enrich,nr=5):
    X=feats(use_enrich); B2q=(math.pi/360)**2
    mats=[(0.045,1.26,300,1.471392),(0.045,1.26,600,1.383416),
          (0.025,1.26,300,1.344082),(0.025,1.26,600,1.273320)]
    print("\n=== H=360 %s ===" % ("4D" if use_enrich else "3D"))
    print("%10s %9s %9s %9s" % ("mat","M2_pred","P","sig_Ke"))
    for ee,pp,tt,ki in mats:
        xq=np.array([[math.log(B2q),pp,tt,ee]] if use_enrich else [[math.log(B2q),pp,tt]])
        pr,ps=fit(X,M2,sM2,xq,0,nr); M2p=pr[0]; sM2p=ps[0]
        P=1.0/(1.0+B2q*M2p); sigKe=ki*B2q*P**2*sM2p*PCM
        print("%4.1f%%/%3dK %9.1f %9.5f %8.0fpcm" % (ee*100,tt,M2p,P,sigKe))

for ue,lbl in [(False,"3D norm_y+raw_alpha"),(True,"4D norm_y+raw_alpha")]:
    ke,P,psd,dt=loo(ue,3); rep(ke,P,psd,lbl+" [%.0fs]"%dt); h360(ue,5)
print("\nTargets: LOO H=50~483 H=100~166 H=200~33 H=300~43 H=400~49")
print("H=360: M2=42.0/64.4/43.0/65.5 sigKe~43-45pcm")
