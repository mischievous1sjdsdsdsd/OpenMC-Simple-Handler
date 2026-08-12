# -*- coding: utf-8 -*-
"""Compare the measured transverse M2 against the AXIAL GP's prediction.

Runs locally on your Windows machine (where the 32-point GP and m2_results.jsonl
live).  It:

  1. Trains the M2 GP with the EXACT config of your pipeline (4D anisotropic
     Matern, alpha=M2_std^2, normalize_y=True) on all 32 points -- same as
     verify_integration.py.
  2. Reads anisotropy_results.json produced by run_anisotropy.py on the VM.
  3. For each measured point, predicts M2_axial from the GP at the SAME B2
     (log B2, pitch, temp, enrichment) and compares to the MEASURED transverse
     M2.  The deviation (M2_transv - M2_axial_GP)/M2_axial_GP is the real error
     of the "reuse the axial GP for radial" assumption -- with the GP's own
     posterior sigma shown alongside.

USAGE
  # put anisotropy_results.json next to this script (copy it back from the VM)
  python compare_anisotropy_gp.py

  # or point at the files explicitly:
  python compare_anisotropy_gp.py <anisotropy_results.json> <m2_results.jsonl>
"""
import json, os, sys, math
import numpy as np

M2_PATH = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\work\remote\m2_results.jsonl"
HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS_JSON = os.path.join(HERE, "anisotropy_results.json")
PCM = 1e5

try:
    from sklearn.gaussian_process import GaussianProcessRegressor as GPR
    from sklearn.gaussian_process.kernels import Matern, ConstantKernel
    from sklearn.preprocessing import StandardScaler
except Exception as e:
    raise SystemExit("sklearn not available: %s" % e)


def load_m2(path):
    rows = [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    return [d for d in rows if d.get("status") == "ok"]


def fit_gp(rows):
    B2 = np.array([r["B2"] for r in rows])
    p = np.array([r["pitch_cm"] for r in rows])
    T = np.array([r["temp_K"] for r in rows])
    e = np.array([r["enrichment"] for r in rows])
    y = np.array([r["M2_eff"] for r in rows])
    sy = np.array([r["M2_eff_std"] for r in rows])
    X = np.column_stack([np.log(B2), p, T, e])
    sc = StandardScaler()
    Xs = sc.fit_transform(X)
    kern = ConstantKernel(1.0, (1e-2, 1e2)) * Matern(
        length_scale=np.ones(X.shape[1]), length_scale_bounds=(1e-2, 1e2), nu=2.5)
    gp = GPR(kernel=kern, alpha=sy ** 2 + 1e-10, n_restarts_optimizer=5,
             normalize_y=True, random_state=0)
    gp.fit(Xs, y)
    return gp, sc


def main():
    res_path = sys.argv[1] if len(sys.argv) > 1 else RESULTS_JSON
    m2_path = sys.argv[2] if len(sys.argv) > 2 else M2_PATH
    if not os.path.exists(res_path):
        raise SystemExit("missing %s -- copy anisotropy_results.json from the VM next to this script" % res_path)
    if not os.path.exists(m2_path):
        raise SystemExit("missing %s" % m2_path)

    rows = load_m2(m2_path)
    gp, sc = fit_gp(rows)
    res = json.load(open(res_path, encoding="utf-8"))
    cfg = res["config"]

    print("=" * 78)
    print("GP vs MEASURED TRANSVERSE M2  (axial GP reused for radial?)")
    print("material: %.1f%% / pitch %.2f / %dK   |  GP trained on %d axial pts"
          % (cfg["enrichment"] * 100, cfg["pitch_cm"], cfg["temp_K"], len(rows)))
    print("=" * 78)
    print("%11s %9s %9s %9s %9s %9s %8s" % (
        "B2", "M2_trans", "M2_ax_GP", "sig_GP", "ratio", "GPerr%", "dk@R250"))
    print("-" * 78)

    B2_reac = 9.25e-5
    for pt in res["points"]:
        B2 = pt["B2_actual"]
        xq = sc.transform(np.array([[math.log(B2), cfg["pitch_cm"],
                                     cfg["temp_K"], cfg["enrichment"]]]))
        M2_gp, sig_gp = gp.predict(xq, return_std=True)
        M2_gp, sig_gp = float(M2_gp[0]), float(sig_gp[0])
        M2_tr = pt["M2_transverse"]
        ratio = M2_tr / M2_gp
        err = (M2_tr - M2_gp) / M2_gp
        P_reac = 1.0 / (1.0 + B2_reac * M2_gp)
        dk_reac = -res["k_inf"] * B2_reac * P_reac ** 2 * (M2_tr - M2_gp)
        print("%11.4e %9.3f %9.3f %9.3f %9.4f %+8.2f %+7.0f" % (
            B2, M2_tr, M2_gp, sig_gp, ratio, err * 100, dk_reac * PCM))

    print("-" * 78)
    print("ratio = M2_transverse / M2_axial_GP   (1.00 = GP reusable for radial)")
    print("GPerr%% = (M2_trans - M2_ax_GP)/M2_ax_GP   sig_GP = GP posterior std")
    print("dk@R250 = k-eff bias if the axial GP is used for an R=250 radial core\n")

    print("INTERPRETATION")
    print("  - If |ratio-1| < ~0.03 AND within ~2x sig_GP: isotropic enough ->")
    print("    reuse the axial GP for radial (Option A), no new training needed.")
    print("  - If |ratio-1| clearly > 0.03 (esp. beyond GP sigma): anisotropic ->")
    print("    train a separate transverse M2 GP or apply the measured ratio as a")
    print("    correction factor (Option B).  dk@R250 is the k-eff you would get WRONG.")


if __name__ == "__main__":
    main()