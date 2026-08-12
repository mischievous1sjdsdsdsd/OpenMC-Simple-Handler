# -*- coding: utf-8 -*-
"""GP 全局参数空间扫描 —— 只算数据,输出 CSV,不画图。

输出3个CSV到 work/ 目录:
  sweep_height.csv    — 堆高扫描(看B2压制曲线、不确定度、门)
  sweep_pitch.csv     — 栅距扫描(看参数敏感度)
  sweep_enrich.csv    — 富集度扫描
  sweep_temp.csv      — 温度扫描
  sweep_2d_H_pitch.csv — 2D网格(H x pitch),用于热力图
  sweep_2d_H_temp.csv  — 2D网格(H x temp)
  sweep_2d_H_enrich.csv— 2D网格(H x enrich)

每行: 输入参数 + k_inf + M2_eff + P + k_eff + sigma分项 + 是否过门
"""
import sys, os, math, csv, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, r"C:\Users\86177\Documents\Codex\2026-07-29\32-loo-32-3d-log-b\outputs")
from m2_surrogate import (GPM2Model, KinfProvider, FiniteLatticeSurrogate,
                          buckling_from_height, FINITE_GATE_PCM, PCM)

M2_PATH  = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"
KINF_PATH = r"C:\Users\86177\Downloads\grid_results.jsonl"
OUT_DIR = r"C:\Users\86177\Documents\Codex\2026-07-29\32-loo-32-3d-log-b\work"
os.makedirs(OUT_DIR, exist_ok=True)

# ---- 初始化 ----
print("训练两级 GP ...", flush=True)
m2 = GPM2Model(data_path=M2_PATH).train(force=True)
kinf_prov = KinfProvider(lib_path=KINF_PATH)
sur = FiniteLatticeSurrogate(kinf_prov, m2, gate_pcm=FINITE_GATE_PCM)
print("done. n_train=%d, gate=%.0fpcm" % (m2._n_train, FINITE_GATE_PCM), flush=True)

RHO = {300:0.997, 400:0.937, 500:0.832, 600:0.661, 700:0.400}
def rho_of(T):
    keys = sorted(RHO)
    if T in RHO: return RHO[T]
    if T <= keys[0]: return RHO[keys[0]]
    if T >= keys[-1]: return RHO[keys[-1]]
    for i in range(len(keys)-1):
        if keys[i] <= T <= keys[i+1]:
            f = (T-keys[i])/(keys[i+1]-keys[i])
            return round(RHO[keys[i]]*(1-f)+RHO[keys[i+1]]*f, 3)
    return 0.661

def query(e, p, T, H):
    params = {"enrichment":e, "pitch_cm":p, "temp_K":T,
              "water_density":rho_of(T), "fuel":"UO2", "height_cm":H}
    r = sur.interpolate(params)
    if r is None:
        return {"enrichment":e, "pitch_cm":p, "temp_K":T, "height_cm":H,
                "B2":buckling_from_height(H),
                "k_inf":None, "M2_eff":None, "P_nonleak":None, "k_eff":None,
                "sig_total_pcm":None, "sig_kinf_pcm":None, "sig_m2_pcm":None,
                "served":False}
    return {"enrichment":e, "pitch_cm":p, "temp_K":T, "height_cm":H,
            "B2":r["B2"], "k_inf":r["k_inf"], "M2_eff":r["M2_eff"],
            "P_nonleak":r["P_nonleak"], "k_eff":r["k_eff"],
            "sig_total_pcm":round(r["model_err_pcm"],1),
            "sig_kinf_pcm":round(r["sig_kinf_pcm"],1),
            "sig_m2_pcm":round(r["sig_m2_pcm"],1),
            "served":True}

FIELDS = ["enrichment","pitch_cm","temp_K","height_cm","B2",
          "k_inf","M2_eff","P_nonleak","k_eff",
          "sig_total_pcm","sig_kinf_pcm","sig_m2_pcm","served"]

def write_csv(fname, rows):
    path = os.path.join(OUT_DIR, fname)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print("  %s: %d rows" % (fname, len(rows)), flush=True)

# ============================================================
# 1. 堆高扫描 (核心: B2压制曲线)
# ============================================================
print("\n[1] 堆高扫描 ...", flush=True)
rows = []
for H in range(50, 501, 10):  # 50-500cm, 步长10
    for (e,p,T) in [(0.045,1.26,600),(0.025,1.26,300)]:
        rows.append(query(e,p,T,H))
write_csv("sweep_height.csv", rows)

# ============================================================
# 2. 栅距扫描
# ============================================================
print("[2] 栅距扫描 ...", flush=True)
rows = []
for p_i in range(105, 141):  # 1.05-1.40cm, 步长0.01
    p = p_i / 100.0
    for (e,T,H) in [(0.045,600,360),(0.025,300,360)]:
        rows.append(query(e,p,T,H))
write_csv("sweep_pitch.csv", rows)

# ============================================================
# 3. 富集度扫描
# ============================================================
print("[3] 富集度扫描 ...", flush=True)
rows = []
for e_i in range(20, 51):  # 2.0%-5.0%, 步长0.1%
    e = e_i / 1000.0
    for (p,T,H) in [(1.26,600,360),(1.26,300,360)]:
        rows.append(query(e,p,T,H))
write_csv("sweep_enrich.csv", rows)

# ============================================================
# 4. 温度扫描
# ============================================================
print("[4] 温度扫描 ...", flush=True)
rows = []
for T in range(300, 601, 10):
    for (e,p,H) in [(0.045,1.26,360),(0.025,1.26,360)]:
        rows.append(query(e,p,T,H))
write_csv("sweep_temp.csv", rows)

# ============================================================
# 5. 2D 网格: H x pitch (4.5%/600K)
# ============================================================
print("[5] 2D 网格 H x pitch ...", flush=True)
rows = []
for H in range(50, 501, 10):
    for p_i in range(110, 141):
        p = p_i / 100.0
        rows.append(query(0.045, p, 600, H))
write_csv("sweep_2d_H_pitch.csv", rows)

# ============================================================
# 6. 2D 网格: H x temp (4.5%/1.26cm)
# ============================================================
print("[6] 2D 网格 H x temp ...", flush=True)
rows = []
for H in range(50, 501, 10):
    for T in range(300, 601, 10):
        rows.append(query(0.045, 1.26, T, H))
write_csv("sweep_2d_H_temp.csv", rows)

# ============================================================
# 7. 2D 网格: H x enrich (1.26cm/600K)
# ============================================================
print("[7] 2D 网格 H x enrich ...", flush=True)
rows = []
for H in range(50, 501, 10):
    for e_i in range(25, 46):
        e = e_i / 1000.0
        rows.append(query(e, 1.26, 600, H))
write_csv("sweep_2d_H_enrich.csv", rows)

# ============================================================
# 汇总
# ============================================================
print("\n" + "="*60)
print("done. 7个CSV写入 work/ 目录:")
print("  sweep_height.csv      — 堆高扫描(B2压制曲线)")
print("  sweep_pitch.csv       — 栅距扫描")
print("  sweep_enrich.csv      — 富集度扫描")
print("  sweep_temp.csv        — 温度扫描")
print("  sweep_2d_H_pitch.csv  — 2D热力图(H x pitch)")
print("  sweep_2d_H_temp.csv   — 2D热力图(H x temp)")
print("  sweep_2d_H_enrich.csv — 2D热力图(H x enrich)")
print("="*60)
print("列: enrichment, pitch_cm, temp_K, height_cm, B2,")
print("     k_inf, M2_eff, P_nonleak, k_eff,")
print("     sig_total_pcm, sig_kinf_pcm, sig_m2_pcm, served")
print("\nserved=False 的行 = 门挡住(sigma>150pcm) -> 回退VM")
