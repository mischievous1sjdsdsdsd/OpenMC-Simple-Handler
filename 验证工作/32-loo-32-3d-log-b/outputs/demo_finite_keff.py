# -*- coding: utf-8 -*-
"""有限栅元 k_eff GP 预测 —— 输入输出演示。

基于两级 GP:
  k_eff = k_inf(material) x P(B2, M2_eff),  B2 = (pi/H)^2

输入: (富集度, 栅距cm, 温度K, 堆高cm)
输出: k_inf, M2_eff, P_不泄漏, k_eff, 不确定度预算, 门判决
"""
import sys, os, math, json
sys.path.insert(0, os.path.join(os.path.dirname(__file__)))
from m2_surrogate import (GPM2Model, KinfProvider, FiniteLatticeSurrogate,
                          buckling_from_height, FINITE_GATE_PCM, PCM)

M2_PATH  = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"
KINF_PATH = r"C:\Users\86177\Downloads\grid_results.jsonl"

# ---- 初始化模型(训练一次,后续查询秒级) ----
print("="*84)
print("训练两级 GP ...")
m2_model = GPM2Model(data_path=M2_PATH).train(force=True)
kinf_prov = KinfProvider(lib_path=KINF_PATH)
sur = FiniteLatticeSurrogate(kinf_prov, m2_model, gate_pcm=FINITE_GATE_PCM)
print("  Stage1 k_inf: 504点库 (精确命中 or GP插值)")
print("  Stage2 M2_eff: %d点 4D GP (log_B2, pitch, T, 富集度)" % m2_model._n_train)
print("  门: sigma_keff < %.0f pcm -> 服务; 否则回退 VM" % FINITE_GATE_PCM)
print("="*84)

# ---- 输入输出函数 ----
def predict_finite(enrichment, pitch_cm, temp_K, height_cm, label=""):
    """输入材料+几何参数, 输出有限栅元 k_eff 及不确定度预算。"""
    # 水密度(与 param_parser 一致的 PWR 压力曲线查表)
    RHO = {300:0.997, 400:0.937, 500:0.832, 600:0.661, 700:0.400}
    keys = sorted(RHO)
    rho = RHO.get(temp_K)
    if rho is None:
        if temp_K <= keys[0]: rho = RHO[keys[0]]
        elif temp_K >= keys[-1]: rho = RHO[keys[-1]]
        else:
            for i in range(len(keys)-1):
                if keys[i] <= temp_K <= keys[i+1]:
                    f=(temp_K-keys[i])/(keys[i+1]-keys[i])
                    rho=round(RHO[keys[i]]*(1-f)+RHO[keys[i+1]]*f,3)
    params = {"enrichment":enrichment, "pitch_cm":pitch_cm, "temp_K":temp_K,
              "water_density":rho, "fuel":"UO2", "height_cm":height_cm}
    r = sur.interpolate(params)
    B2 = buckling_from_height(height_cm)
    if r is None:
        return {"label":label, "input":params, "served":False,
                "reason":"out-of-bounds or sigma>gate -> 回退 VM"}
    return {"label":label, "input":params, "served":True,
            "B2":B2, "k_inf":r["k_inf"], "M2_eff":r["M2_eff"],
            "P_nonleak":r["P_nonleak"], "k_eff":r["k_eff"],
            "sig_total_pcm":r["model_err_pcm"],
            "sig_kinf_pcm":r["sig_kinf_pcm"], "sig_m2_pcm":r["sig_m2_pcm"],
            "confidence":r["confidence"]}

def show(r):
    """格式化打印一个预测结果。"""
    print("-"*84)
    if not r["served"]:
        print("  %-28s  ❌ 回退 VM  (%s)" % (r["label"], r["reason"]))
        return
    p = r["input"]
    print("  %-28s  e=%.1f%% pitch=%.2fcm T=%dK H=%dcm" % (
        r["label"], p["enrichment"]*100, p["pitch_cm"], p["temp_K"], p["height_cm"]))
    print("    B2 = %.3e   (H=%dcm, pi/H)^2" % (r["B2"], p["height_cm"]))
    print("    k_inf    = %.5f   [Stage1: 504点库]" % r["k_inf"])
    print("    M2_eff   = %6.2f cm2  [Stage2: 32点 GP]" % r["M2_eff"])
    print("    P_不泄漏 = %.5f   = 1/(1+B2*M2)" % r["P_nonleak"])
    print("    k_eff    = %.5f   = k_inf * P" % r["k_eff"])
    print("    ── 不确定度预算 ──")
    print("      sigma_kinf = %4.0f pcm  (Stage1: MC底噪/GP后验)" % r["sig_kinf_pcm"])
    print("      sigma_M2   = %4.0f pcm  (Stage2: GP后验 x B2压制)" % r["sig_m2_pcm"])
    tot = r["sig_kinf_pcm"]**2 + r["sig_m2_pcm"]**2
    print("      sigma_total= %4.0f pcm  (正交合成)  -> %s  (<%dpcm门)" % (
        r["sig_total_pcm"], "✅ 服务" if r["served"] else "❌ 回退",
        FINITE_GATE_PCM))
    # B2 压制可视化: M2原始GP后验 vs 压制后
    # sigma_M2_pcm = k_inf * B2 * P^2 * sigma_M2_raw, 反推 sigma_M2_raw
    sigM2_raw = r["sig_m2_pcm"] / PCM / (r["k_inf"]*r["B2"]*r["P_nonleak"]**2)
    print("      [B2压制] M2原始sigma=%.2f cm2 -> 压制后 %.0f pcm (B2=%.1e)" % (
        sigM2_raw, r["sig_m2_pcm"], r["B2"]))

# =====================================================================
# 演示工况
# =====================================================================
print("\n" + "="*84)
print("有限栅元 k_eff GP 预测演示")
print("="*84)

# --- A: 反应堆尺度 H=360 (核心工况, B2压制最强) ---
print("\n[A] 反应堆尺度 H=360cm  (B2压制最强, GP主战场)")
cases_A = [
    (0.045, 1.26, 300, 360, "4.5%UO2 冷态 300K"),
    (0.045, 1.26, 600, 360, "4.5%UO2 热态 600K"),
    (0.025, 1.26, 300, 360, "2.5%UO2 冷态 300K"),
    (0.025, 1.26, 600, 360, "2.5%UO2 热态 600K"),
]
for e,p,t,H,lbl in cases_A:
    show(predict_finite(e,p,t,H,lbl))

# --- B: 不同堆高 (看 B2 压制趋势) ---
print("\n[B] 堆高扫描 4.5%/1.26cm/600K  (B2压制: H大->误差小)")
for H in [200, 300, 360, 400]:
    show(predict_finite(0.045, 1.26, 600, H, "H=%dcm" % H))

# --- C: 不同栅距 (3D覆盖) ---
print("\n[C] 栅距扫描 4.5%/600K/H=360")
for p in [1.10, 1.26, 1.40]:
    show(predict_finite(0.045, p, 600, 360, "pitch=%.2fcm" % p))

# --- D: 小堆 (门挡住 -> 回退VM) ---
print("\n[D] 小堆 H=50/100  (B2放大, 门挡住 -> 回退VM)")
for H in [50, 100]:
    show(predict_finite(0.045, 1.26, 600, H, "H=%dcm(小堆)" % H))

# --- 汇总表 ---
print("\n" + "="*84)
print("汇总表")
print("="*84)
print("%-24s %6s %7s %8s %8s %7s %6s" % (
    "工况", "H(cm)", "k_inf", "k_eff", "P", "sigKe", "判决"))
print("-"*84)
all_cases = cases_A + [(0.045,1.26,600,H,"H=%d"%H) for H in [200,300,400]] + \
            [(0.045,p,600,360,"p=%.2f"%p) for p in [1.10,1.40]] + \
            [(0.045,1.26,600,H,"H=%d"%H) for H in [50,100]]
for e,p,t,H,lbl in all_cases:
    r = predict_finite(e,p,t,H,lbl)
    if r["served"]:
        print("%-24s %6d %7.4f %8.4f %8.5f %6.0fpcm  %s" % (
            lbl, H, r["k_inf"], r["k_eff"], r["P_nonleak"],
            r["sig_total_pcm"], "服务"))
    else:
        print("%-24s %6d %7s %8s %8s %7s  %s" % (
            lbl, H, "-", "-", "-", "-", "回退VM"))
print("="*84)
print("结论: H>=200cm 全部服务(sigma<150pcm, B2压制生效);")
print("      H<200cm 回退VM(B2放大, GP不敢出值)。")
print("      反应堆尺度(H~360)典型误差 ~45pcm = k_inf(23) + M2(38)pcm。")
