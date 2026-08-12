# -*- coding: utf-8 -*-
"""Reflector savings (albedo) correction for the finite-lattice k_eff surrogate.

Problem
-------
The two-stage finite-lattice surrogate (`m2_surrogate.FiniteLatticeSurrogate`)
computes

    k_eff = k_inf(material) * P(B2, M2_eff),     P = 1 / (1 + B2*M2)

with B2 the *bare* geometric buckling (vacuum boundary).  A reflector is
currently a VM-only configuration (`can_serve_cascade` returns False for any
`reflector_material`): the GP path has no analytic treatment of it.  This module
adds one -- an albedo / reflector-savings correction that folds the reflector
into an *effective* buckling:

    k_eff_refl = k_inf * P(B2_eff, M2_eff)
    B2_eff     = B2_bare * (1 - epsilon)

so the reflector is represented as a reduction of the bare buckling (less
leakage -> higher k_eff), reusing the *same* M2 GP.  No new transport data is
required to run the framework.

Reflector savings prior (physics, NOT yet calibrated)
-----------------------------------------------------
The savings delta (cm) -- the amount by which the reflector effectively
enlarges the extrapolated core dimension -- is modeled with the standard
1-group migration-length form

    delta(material, T) = M_r(material) * tanh( T / M_r(material) )

which has the correct limits:  delta -> T   for a thin reflector (T << M_r,
each cm of reflector buys ~1 cm of savings) and  delta -> M_r  for a thick
reflector (T >> M_r, saturates at the reflector migration length).  M_r is the
reflector migration length (fast+thermal), the quantity that governs how far a
neutron thermalises/diffuses back into the core.

    material   M_r (cm)   note
    --------   --------   ----
    H2O          2.8      weak reflector (strong absorption); ~3 cm savings
    D2O         20.0      excellent reflector; conservative lower-bound prior
    Graphite    17.0      good reflector
    Beryllium   14.0      good reflector + multiplier

IMPORTANT -- placeholder status.  These M_r values are textbook 1-group priors,
NOT fitted to this project's OpenMC library.  The library (`grid_results.jsonl`
504 infinite pts, `m2_results.jsonl` 69 finite-height vacuum pts) contains ZERO
reflector-bearing cases (no h5 statepoints and no reflector fields in any
jsonl), so epsilon/delta CANNOT be calibrated against existing data today.
Every output therefore carries `placeholder=True` and an inflated uncertainty
(half the reflector reactivity gain) until VM reflector cases are generated and
back-fit -- see the calibration recipe in `effective_buckling`.  This mirrors
the honest "framework first, prove when data lands" discipline used by
`critical_search.py`.

Effective buckling
------------------
For a core dimension L (height H or radius R) with n reflected faces:

    L_eff  = L + n * delta
    B2_eff = B2_bare * ( L / L_eff )**2           # = B2_bare * (1 - epsilon)
    epsilon = 1 - ( L / L_eff )**2

Axial: n = number of {top, bottom} faces reflected (0/1/2).  Radial: n = 1 if
the side is reflected else 0.  A 2-D core (H + R) sums the per-component
effective bucklings.
"""
import math

PCM = 1e5  # 1 pcm = 1e-5 in k  (mirrors m2_surrogate.PCM)

CYL_BUCKLING_COEFF = 2.4048255577  # first zero of J0; radial bare buckling

# Reflector migration length M_r (cm) -- 1-group prior, PLACEHOLDER (uncalibrated).
# Thick-reflector savings limit: delta -> M_r.  See module docstring.
REFLECTOR_MIGRATION_LENGTH = {
    "H2O": 2.8,
    "D2O": 20.0,
    "Graphite": 17.0,
    "Beryllium": 14.0,
}

# Conservative fractional uncertainty on the *reflector reactivity gain* while
# delta remains an uncalibrated prior.  Half the gain is added in quadrature to
# the GP propagation sigma, so a placeholder result is explicitly low-confidence.
_PLACEHOLDER_GAIN_SIGMA = 0.5


def _normalize_material(material):
    """Map a reflector_material token to a canonical key, or None if unknown."""
    if material is None:
        return None
    key = str(material).strip()
    low = key.lower()
    aliases = {
        "h2o": "H2O", "water": "H2O", "light water": "H2O", "lightwater": "H2O",
        "d2o": "D2O", "heavy water": "D2O", "heavywater": "D2O",
        "graphite": "Graphite", "carbon": "Graphite", "c": "Graphite",
        "beryllium": "Beryllium", "be": "Beryllium",
    }
    if key in REFLECTOR_MIGRATION_LENGTH:
        return key
    return aliases.get(low)


def reflector_savings_delta(material, thickness_cm):
    """Reflector savings delta (cm) for a reflector material + thickness.

    delta = M_r * tanh(T / M_r), with the thin/thick limits described in the
    module docstring.  Always returns a placeholder (uncalibrated) delta.

    Returns (delta_cm, source, placeholder).  delta_cm is 0.0 for an unknown
    material or non-positive thickness (no reflector -> no savings).
    """
    mat = _normalize_material(material)
    try:
        T = float(thickness_cm)
    except (TypeError, ValueError):
        T = 0.0
    if mat is None or not (T > 0.0):
        return 0.0, "none (no reflector)", False
    Mr = REFLECTOR_MIGRATION_LENGTH[mat]
    delta = Mr * math.tanh(T / Mr)
    return delta, "1-group prior M_r=%gcm (uncalibrated)" % Mr, True


def effective_buckling(B2_bare, core_size_cm, reflector_material,
                       reflector_thickness, n_faces=2):
    """Effective buckling for ONE core dimension with a reflector.

    B2_eff = B2_bare * ( L / (L + n*delta) )**2 ,  epsilon = 1 - B2_eff/B2_bare.

    Args:
        B2_bare: bare buckling of this dimension (e.g. (pi/H)**2).
        core_size_cm: the physical core size L (H for axial, R for radial).
        reflector_material / reflector_thickness: reflector description.
        n_faces: number of reflected faces of this dimension (axial: 0/1/2,
            radial: 0/1).

    Returns a dict: {B2_eff, B2_bare, epsilon, delta_cm, n_faces,
                     placeholder, source, confidence}.  When the dimension is
    not reflected (n_faces==0, no material, or no thickness) B2_eff == B2_bare
    and epsilon == 0 (a no-op pass-through).
    """
    out = {"B2_bare": float(B2_bare), "B2_eff": float(B2_bare),
           "epsilon": 0.0, "delta_cm": 0.0, "n_faces": int(n_faces),
           "placeholder": False, "source": "bare (no reflector)",
           "confidence": "high"}
    if not n_faces or B2_bare <= 0.0:
        return out
    delta, source, placeholder = reflector_savings_delta(
        reflector_material, reflector_thickness)
    if delta <= 0.0:
        return out
    L = float(core_size_cm)
    if L <= 0.0:
        return out
    L_eff = L + n_faces * delta
    ratio = L / L_eff
    B2_eff = float(B2_bare) * ratio * ratio
    epsilon = 1.0 - ratio * ratio
    # Physical guard: epsilon in [0, 0.95); a savings >95% is unphysical and
    # would invert the buckling -- clamp and flag.
    if epsilon >= 0.95:
        epsilon = 0.95
        B2_eff = float(B2_bare) * (1.0 - epsilon)
        source += " (clamped at epsilon=0.95)"
    out.update({"B2_eff": B2_eff, "epsilon": epsilon, "delta_cm": delta,
                "placeholder": placeholder, "source": source,
                "confidence": "placeholder" if placeholder else "high"})
    return out


def reflectored_buckling(height_cm, radius_cm, reflector_material,
                         reflector_thickness, reflector_sides=None):
    """Effective buckling for a (possibly 2-D) finite core with a reflector.

    Decomposes the bare buckling into its axial (pi/H)^2 and radial
    (2.4048/R)^2 components, applies the per-face savings delta to each
    reflected component, and sums.  Reuses the same isotropic M2 GP afterward
    (the savings correction is on B2, not on M2).

    Args:
        height_cm / radius_cm: core dimensions (either may be None).
        reflector_material / reflector_thickness: reflector description.
        reflector_sides: list of reflected faces from {top, bottom, side};
            None/[] means full wrap (top+bottom+side).

    Returns (B2_eff, B2_bare, details) where details has per-component epsilon,
    the delta, placeholder flag, source, and confidence.
    """
    sides = list(reflector_sides) if reflector_sides else []
    full_wrap = not sides
    # Axial faces reflected: top and/or bottom.
    n_axial = 0
    if height_cm is not None:
        n_axial = (1 if (full_wrap or "top" in sides) else 0) \
            + (1 if (full_wrap or "bottom" in sides) else 0)
    side_refl = full_wrap or ("side" in sides)

    B2_bare = 0.0
    B2_eff = 0.0
    comp = {}
    if height_cm is not None:
        H = float(height_cm)
        b2_ax = (math.pi / H) ** 2
        B2_bare += b2_ax
        ax = effective_buckling(b2_ax, H, reflector_material,
                                reflector_thickness, n_faces=n_axial)
        B2_eff += ax["B2_eff"]
        comp["axial"] = ax
    if radius_cm is not None:
        R = float(radius_cm)
        b2_r = (CYL_BUCKLING_COEFF / R) ** 2
        B2_bare += b2_r
        rd = effective_buckling(b2_r, R, reflector_material,
                                reflector_thickness,
                                n_faces=1 if side_refl else 0)
        B2_eff += rd["B2_eff"]
        comp["radial"] = rd
    delta, source, placeholder = reflector_savings_delta(
        reflector_material, reflector_thickness)
    details = {
        "delta_cm": delta, "placeholder": placeholder, "source": source,
        "reflector_material": _normalize_material(reflector_material),
        "reflector_thickness_cm": reflector_thickness,
        "n_axial_faces": n_axial, "side_reflected": side_refl,
        "components": comp,
        "epsilon_total": (1.0 - B2_eff / B2_bare) if B2_bare > 0 else 0.0,
        "confidence": "placeholder" if placeholder else "high",
    }
    return B2_eff, B2_bare, details


def reflectored_k_eff(k_inf, M2, height_cm, radius_cm, refl_params,
                      sig_kinf=0.0, sig_M2=0.0):
    """k_eff with a reflector: k_inf * P(B2_eff, M2), placeholder uncertainty.

    Args:
        k_inf / M2: GP posterior means from the two-stage surrogate.
        height_cm / radius_cm: core dimensions (determine B2).
        refl_params: dict with reflector_material, reflector_thickness_cm,
            reflector_sides.
        sig_kinf / sig_M2: GP posterior stds for first-order propagation.

    Returns (k_eff, k_std, meta).  meta carries B2_eff/B2_bare/epsilon, the
    delta, the bare-vs-reflected k comparison, and a placeholder confidence.
    """
    if not k_inf or k_inf <= 0 or M2 is None or M2 <= 0:
        return None, None, None
    mat = refl_params.get("reflector_material")
    thk = refl_params.get("reflector_thickness_cm")
    sides = refl_params.get("reflector_sides")
    B2_eff, B2_bare, det = reflectored_buckling(
        height_cm, radius_cm, mat, thk, sides)
    if B2_eff <= 0.0:
        return None, None, None
    P = 1.0 / (1.0 + B2_eff * M2)
    if not (0.0 < P < 1.0):
        return None, None, None
    k_eff = k_inf * P
    # First-order propagation (stages independent), same form as the surrogate.
    sig_prop = math.sqrt((P * (sig_kinf or 0.0)) ** 2
                         + (k_inf * B2_eff * P ** 2 * (sig_M2 or 0.0)) ** 2)
    # Bare (no-reflector) k for comparison / reactivity-gain accounting.
    P_bare = 1.0 / (1.0 + B2_bare * M2) if B2_bare > 0 else P
    k_eff_bare = k_inf * P_bare
    gain = k_eff - k_eff_bare
    # Placeholder: add half the reflector reactivity gain in quadrature, so the
    # result is explicitly low-confidence until delta is VM-calibrated.
    sig_gain = abs(gain) * _PLACEHOLDER_GAIN_SIGMA if det.get("placeholder") else 0.0
    k_std = math.sqrt(sig_prop ** 2 + sig_gain ** 2)
    meta = {
        "k_eff": round(k_eff, 6), "k_std": k_std,
        "k_eff_bare": round(k_eff_bare, 6), "reflector_gain": round(gain, 6),
        "B2_eff": B2_eff, "B2_bare": B2_bare,
        "epsilon": det["epsilon_total"], "delta_cm": det["delta_cm"],
        "P_nonleak": round(P, 6), "P_nonleak_bare": round(P_bare, 6),
        "reflector_model": "albedo_savings_prior",
        "placeholder": det.get("placeholder", False),
        "confidence": det.get("confidence", "high"),
        "source": det.get("source"),
        "model_err_pcm": k_std * PCM,
    }
    return k_eff, k_std, meta


# --------------------------------------------------------------------------
# Self-test / demo -- pure computation, no OpenMC, no GP, no data load.
# --------------------------------------------------------------------------
def _demo():
    print("=" * 64)
    print("REFLECTOR SAVINGS (albedo) -- physics-prior demo [PLACEHOLDER]")
    print("=" * 64)
    print("\nSavings delta(material, T) = M_r * tanh(T / M_r):\n")
    print("  material   M_r    T=5cm  T=10cm  T=20cm  T=30cm  T->inf")
    for mat, Mr in REFLECTOR_MIGRATION_LENGTH.items():
        row = "  %-9s %5.1f" % (mat, Mr)
        for T in (5, 10, 20, 30):
            d = Mr * math.tanh(T / Mr)
            row += "  %6.2f" % d
        row += "  %6.2f" % Mr
        print(row)

    print("\nEffective buckling & k_eff for a model core")
    print("(H=360cm UO2+H2O, k_inf=1.30, M2=42 cm^4; bare B2=(pi/360)^2):\n")
    H = 360.0
    k_inf, M2 = 1.30, 42.0
    B2_bare = (math.pi / H) ** 2
    P_bare = 1.0 / (1.0 + B2_bare * M2)
    k_bare = k_inf * P_bare
    print("  bare          : B2=%.4e  P=%.5f  k_eff=%.5f" % (B2_bare, P_bare, k_bare))
    print("  %-13s %7s %10s %9s %9s %9s %9s" %
          ("reflector", "thk(cm)", "delta(cm)", "B2_eff", "eps", "k_eff", "dk(pcm)"))
    for mat in ("H2O", "Graphite", "Beryllium", "D2O"):
        for T in (10.0, 20.0, 30.0):
            B2_eff, B2b, det = reflectored_buckling(
                H, None, mat, T, ["top", "bottom"])
            P = 1.0 / (1.0 + B2_eff * M2)
            k = k_inf * P
            dk = (k - k_bare) * PCM
            print("  %-13s %7.1f %10.2f %9.3e %9.4f %9.5f %9.0f" %
                  (mat, T, det["delta_cm"], B2_eff, det["epsilon_total"], k, dk))
    print("\n  -> Reflectors raise k_eff by reducing leakage (B2_eff < B2_bare).")
    print("     H2O ~3 cm savings (weak); D2O/graphite/Be ~14-20 cm (strong).")
    print("     All delta are 1-group PRIORS (placeholder=True): uncalibrated,")
    print("     +/- ~50% of the shown dk until VM reflector cases are back-fit.")


if __name__ == "__main__":
    _demo()
