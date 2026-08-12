# -*- coding: utf-8 -*-
"""Criticality-search verification: closed-loop (round-trip) consistency.

Item 1 (criticality search) turns the static forward query (params -> k_eff)
into an inverse search (target k -> find parameter).  The strongest no-new-data
proof is a self-consistency round trip through the SAME finite-lattice GP:

    forward : H0  ->  k0 = k_inf * P(B2(H0), M2)         [GP, instantaneous]
    inverse : k0  ->  H* = find_critical_height(target=k0)  [Brent/bisect]
    error   : |H* - H0|  should be at the search-convergence floor

If the search correctly inverts the forward model, the round-trip error is the
Brent tolerance, NOT a model error.  This is the GP-domain analogue of the
methodology's "forward H->k, inverse k->H, closed-loop error < 1 cm" claim,
executed entirely on existing data (case_library.db + m2_results.jsonl) with
NO new OpenMC runs.

Three checks:
  1. Monotonicity  -- k_eff(H) monotone increasing over the M2-GP bbox
                      (physical guarantee for Brent/bisect convergence).
  2. Round trip    -- for several H0 in [60,380] cm, forward k0 then inverse
                      search back; |H* - H0| < 0.5 cm (self-consistency floor).
  3. Bracket logic -- a target k outside the k(lo..hi) range is correctly
                      flagged extrapolated (not a spurious root).

Run locally (sklearn + the simulator's GP stack):
    python verify_critical_search.py
"""
import sys, os, json, math, warnings
warnings.filterwarnings("ignore")

SIM_SRC = r"C:\Users\86177\Downloads\openmc-smart-simulator\src"
sys.path.insert(0, SIM_SRC)

from critical_search import (_make_finite_surrogate, find_critical_height,
                             _k_at_height, _HEIGHT_BOUNDS)

PASS = 0; FAIL = 0
def check(name, cond, detail=""):
    global PASS, FAIL
    if cond: PASS += 1; print("  [PASS] %s%s" % (name, ("  "+detail) if detail else ""))
    else: FAIL += 1; print("  [FAIL] %s  %s" % (name, detail))


def main():
    print("=" * 64)
    print("CRITICALITY SEARCH -- closed-loop verification (no new OpenMC)")
    print("=" * 64)
    sur, err = _make_finite_surrogate()
    if sur is None:
        print("GP stack unavailable:", err); return 1
    print("finite-lattice GP stack built OK (k_inf GP x M2 GP)\n")

    base = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600.0,
            "water_density": 0.649, "fuel": "UO2", "moderator": "H2O",
            "height_cm": 200.0, "radius_cm": None}

    # ---- 1. Monotonicity of k_eff(H) over the M2-GP bbox ----
    print("[1] Monotonicity: k_eff increases with H over [%g, %g] cm"
          % _HEIGHT_BOUNDS)
    Hs = [60, 100, 150, 200, 260, 320, 380]
    ks = []
    for H in Hs:
        k, _ = _k_at_height(sur, base, float(H))
        ks.append(k)
    mono = all(ks[i] is not None and ks[i+1] is not None and ks[i+1] > ks[i]
               for i in range(len(ks)-1))
    check("k_eff(H) strictly monotone increasing", mono,
          "k=%s" % [round(k,5) if k else None for k in ks])

    # ---- 2. Round-trip: forward k0, inverse search back ----
    print("\n[2] Round trip: H0 -> k0 (forward GP) -> H* (inverse search)")
    rt = []
    for H0 in [80.0, 150.0, 220.0, 300.0, 360.0]:
        k0, s0 = _k_at_height(sur, base, H0)
        if k0 is None:
            check("round trip H0=%g" % H0, False, "forward k=None (out of bbox)"); continue
        res = find_critical_height(dict(base), target=k0)
        Hstar = res.get("value")
        conv = res.get("converged")
        err_cm = abs(Hstar - H0) if Hstar is not None else float("inf")
        rt.append({"H0": H0, "k0": round(k0,6), "H_found": Hstar,
                   "converged": conv, "err_cm": round(err_cm,4),
                   "iterations": res.get("iterations")})
        check("round trip H0=%gcm -> H*=%s" % (H0, ("%.3f" % Hstar) if Hstar else "None"),
              conv and err_cm < 0.5,
              "|H*-H0|=%.4fcm conv=%s" % (err_cm, conv))

    # ---- 3. Extrapolation flag: target outside the k(lo..hi) range ----
    print("\n[3] Bracket logic: out-of-range target flagged extrapolated")
    klo, _ = _k_at_height(sur, base, _HEIGHT_BOUNDS[0])
    khi, _ = _k_at_height(sur, base, _HEIGHT_BOUNDS[1])
    res_ex = find_critical_height(dict(base), target=khi + 0.05)
    check("target > k(hi) flagged extrapolated",
          res_ex.get("extrapolated") is True and res_ex.get("converged") is False,
          "extrapolated=%s converged=%s" % (res_ex.get("extrapolated"), res_ex.get("converged")))

    print("\n" + "=" * 64)
    print("RESULTS: %d passed, %d failed" % (PASS, FAIL))
    print("=" * 64)
    proof = {"item": "criticality_search", "method": "closed_loop_round_trip",
             "monotone": mono, "round_trip": rt,
             "k_at_lo": round(klo,6), "k_at_hi": round(khi,6),
             "height_bounds": list(_HEIGHT_BOUNDS),
             "note": ("forward GP and inverse search share the finite-lattice "
                      "GP stack; round-trip error is the search convergence "
                      "floor, not a model error.")}
    with open("proof_roundtrip_height.json", "w", encoding="utf-8") as f:
        json.dump(proof, f, ensure_ascii=False, indent=2)
    print("proof -> proof_roundtrip_height.json")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
