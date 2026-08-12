# -*- coding: utf-8 -*-
"""Anisotropy test: is M2_axial (along the pin) == M2_transverse (across the pin)?

WHY THIS TEST
  Your 32-point GP was trained on ONE geometry only: a single pin cell with
  REFLECTIVE radial (x,y) boundaries and VACUUM axial (z) planes at +/-H/2,
  B2 = (pi/H)^2.  Leakage is axial, the pin is uniform along z, so the GP's
  M2 is the *axial* migration area M2_axial (diffusion ALONG the pin axis).

  Your radial route reuses that GP for radial leakage, which is only valid if
  M2 is isotropic: M2_transverse (diffusion ACROSS the pin lattice) == M2_axial.
  Nobody has ever tested this -- the 32 training points contain zero transverse-
  leakage geometry.  This script measures it directly.

GEOMETRY (the mirror)
  For each target B2 we run THREE pure-OpenMC cases with IDENTICAL materials:
    I  infinite lattice  : reflective x,y,z                 -> k_inf
    A  axial reference   : reflective x,y, vacuum z         -> k_eff_ax
                           (this reproduces the training geometry; B2=(pi/H)^2)
    R  transverse test   : vacuum x, reflective y,z         -> k_eff_perp
                           a 1-D slab of N_x pins, B2=(pi/a)^2, a=N_x*pitch

  A square lattice is isotropic in the transverse plane (x leakage == y leakage
  == any radial direction), so the 1-D slab measures the SAME M2_transverse a
  2-D bare cylinder (B2=(2.405/R)^2) would feel -- but needs ~79-259 pins
  instead of ~50k-120k.  Pick a slab width a that gives the same B2 as the
  cylinder R you care about and you get the same M2 with a tiny lattice.

  Note: B2=(pi/a)^2 (slab) and B2=(2.405/R)^2 (cylinder) are different formulas
  for different shapes, but the M2 extracted from k_eff is the same material
  transport property; only the leakage magnitude (set by B2) must match.

EXTRACTION (identical convention to your training)
  P = k_eff/k_inf = 1/(1 + B2*M2)   ->   M2 = (k_inf/k_eff - 1)/B2
  M2_axial  = (k_inf/k_eff_ax   - 1)/B2
  M2_transv = (k_inf/k_eff_perp - 1)/B2
  anisotropy = M2_transv / M2_axial        (1.0 = isotropic -> GP reusable)

  No GP, no library: the ratio is a pure OpenMC measurement, so it is an
  unbiased direct check of the isotropy assumption.

RUN ON THE VM
  conda activate openmc-env
  python run_anisotropy.py                 # run all B2 in TARGET_B2
  python run_anisotropy.py 9.8696e-4       # run one custom B2

  Results are written to ./anisotropy_runs/anisotropy_results.json .
"""
import openmc, json, os, time, math, sys

ENRICHMENT = 0.045
PITCH = 1.26
TEMP = 600
RHO_WATER = 0.661
BATCHES, INACTIVE, PARTICLES = 200, 20, 100000

R_FUEL, R_CLAD_IN, R_CLAD_OUT = 0.4096, 0.4180, 0.4750
PCM = 1e5

TARGET_B2 = [9.8696044e-4, 2.4674011e-4]

RUN_BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "anisotropy_runs")


def make_materials():
    fuel = openmc.Material(name="UO2 Fuel")
    fuel.add_nuclide("U235", ENRICHMENT)
    fuel.add_nuclide("U238", 1.0 - ENRICHMENT)
    fuel.add_nuclide("O16", 2.0)
    fuel.set_density("g/cm3", 10.0)
    fuel.temperature = TEMP
    fuel.add_s_alpha_beta("c_U_in_UO2")
    fuel.add_s_alpha_beta("c_O_in_UO2")
    gap = openmc.Material(name="Helium Gap")
    gap.add_nuclide("He4", 1.0)
    gap.set_density("g/cm3", 0.001)
    gap.temperature = TEMP
    clad = openmc.Material(name="Zircaloy-4")
    for n, a in [("Zr90", 0.5145), ("Zr91", 0.1122), ("Zr92", 0.1715),
                 ("Zr94", 0.1738), ("Zr96", 0.0280)]:
        clad.add_nuclide(n, a)
    clad.set_density("g/cm3", 6.5)
    clad.temperature = TEMP
    water = openmc.Material(name="Light Water")
    water.add_nuclide("H1", 2.0)
    water.add_nuclide("O16", 1.0)
    water.set_density("g/cm3", RHO_WATER)
    water.temperature = TEMP
    water.add_s_alpha_beta("c_H_in_H2O")
    return fuel, gap, clad, water


def cylinders():
    return (openmc.ZCylinder(r=R_FUEL),
            openmc.ZCylinder(r=R_CLAD_IN),
            openmc.ZCylinder(r=R_CLAD_OUT))


def pin_universe(fuel, gap, clad, water):
    fuel_or, clad_ir, clad_or = cylinders()
    cells = [
        openmc.Cell(fill=fuel, region=-fuel_or),
        openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),
        openmc.Cell(fill=clad, region=+clad_ir & -clad_or),
        openmc.Cell(fill=water, region=+clad_or),
    ]
    return openmc.Universe(cells=cells)


def make_settings(box):
    s = openmc.Settings()
    s.batches = BATCHES
    s.inactive = INACTIVE
    s.particles = PARTICLES
    try:
        s.temperature = {"method": "interpolation"}
    except Exception:
        pass
    s.source = openmc.IndependentSource(
        space=openmc.stats.Box(box[0], box[1], only_fissionable=True))
    return s


def build_infinite(fuel, gap, clad, water):
    fuel_or, clad_ir, clad_or = cylinders()
    xmin = openmc.XPlane(x0=-PITCH / 2, boundary_type="reflective")
    xmax = openmc.XPlane(x0= PITCH / 2, boundary_type="reflective")
    ymin = openmc.YPlane(y0=-PITCH / 2, boundary_type="reflective")
    ymax = openmc.YPlane(y0= PITCH / 2, boundary_type="reflective")
    zmin = openmc.ZPlane(z0=-25.0, boundary_type="reflective")
    zmax = openmc.ZPlane(z0= 25.0, boundary_type="reflective")
    cells = [
        openmc.Cell(fill=fuel, region=-fuel_or & +zmin & -zmax),
        openmc.Cell(fill=gap, region=+fuel_or & -clad_ir & +zmin & -zmax),
        openmc.Cell(fill=clad, region=+clad_ir & -clad_or & +zmin & -zmax),
        openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax & +zmin & -zmax),
    ]
    geom = openmc.Geometry(openmc.Universe(cells=cells))
    mats = openmc.Materials([fuel, gap, clad, water])
    return openmc.Model(geometry=geom, materials=mats,
                        settings=make_settings(([-PITCH/2, -PITCH/2, -25.0],
                                               [ PITCH/2,  PITCH/2,  25.0])))


def build_axial(fuel, gap, clad, water, B2):
    H = math.pi / math.sqrt(B2)
    fuel_or, clad_ir, clad_or = cylinders()
    xmin = openmc.XPlane(x0=-PITCH / 2, boundary_type="reflective")
    xmax = openmc.XPlane(x0= PITCH / 2, boundary_type="reflective")
    ymin = openmc.YPlane(y0=-PITCH / 2, boundary_type="reflective")
    ymax = openmc.YPlane(y0= PITCH / 2, boundary_type="reflective")
    zmin = openmc.ZPlane(z0=-H / 2, boundary_type="vacuum")
    zmax = openmc.ZPlane(z0= H / 2, boundary_type="vacuum")
    cells = [
        openmc.Cell(fill=fuel, region=-fuel_or & +zmin & -zmax),
        openmc.Cell(fill=gap, region=+fuel_or & -clad_ir & +zmin & -zmax),
        openmc.Cell(fill=clad, region=+clad_ir & -clad_or & +zmin & -zmax),
        openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax & +zmin & -zmax),
    ]
    geom = openmc.Geometry(openmc.Universe(cells=cells))
    mats = openmc.Materials([fuel, gap, clad, water])
    return openmc.Model(geometry=geom, materials=mats,
                        settings=make_settings(([-R_FUEL, -R_FUEL, -H/2],
                                               [ R_FUEL,  R_FUEL,  H/2])))


def build_transverse(fuel, gap, clad, water, B2):
    N_x = int(round(math.pi / (PITCH * math.sqrt(B2))))
    a = N_x * PITCH
    pin_u = pin_universe(fuel, gap, clad, water)
    lat = openmc.RectLattice()
    lat.pitch = (PITCH, PITCH)
    lat.lower_left = (-a / 2, -PITCH / 2)
    lat.universes = [[pin_u] * N_x]
    xmin = openmc.XPlane(x0=-a / 2, boundary_type="vacuum")
    xmax = openmc.XPlane(x0= a / 2, boundary_type="vacuum")
    ymin = openmc.YPlane(y0=-PITCH / 2, boundary_type="reflective")
    ymax = openmc.YPlane(y0= PITCH / 2, boundary_type="reflective")
    zmin = openmc.ZPlane(z0=-25.0, boundary_type="reflective")
    zmax = openmc.ZPlane(z0= 25.0, boundary_type="reflective")
    outer = openmc.Cell(fill=lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax)
    geom = openmc.Geometry(openmc.Universe(cells=[outer]))
    mats = openmc.Materials([fuel, gap, clad, water])
    return openmc.Model(geometry=geom, materials=mats,
                        settings=make_settings(([-a/2, -PITCH/2, -25.0],
                                               [ a/2,  PITCH/2,  25.0]))), N_x, a


def run_model(model, label):
    d = os.path.join(RUN_BASE, label)
    os.makedirs(d, exist_ok=True)
    cwd = os.getcwd()
    os.chdir(d)
    try:
        sp_path = os.path.abspath(model.run(output=True))
    finally:
        os.chdir(cwd)
    sp = openmc.StatePoint(sp_path)
    k = sp.k_combined
    try:
        keff, kstd = float(k.nominal_value), float(k.std_dev)
    except Exception:
        keff, kstd = float(k[0]), float(k[1])
    return keff, kstd


def m2_and_err(kinf, kinf_std, keff, kstd, B2):
    R = kinf / keff
    M2 = (R - 1.0) / B2
    dR = R * math.sqrt((kinf_std / kinf) ** 2 + (kstd / keff) ** 2)
    dM2 = dR / B2
    return M2, dM2


def main():
    b2_list = [float(x) for x in sys.argv[1:]] if len(sys.argv) > 1 else list(TARGET_B2)
    os.makedirs(RUN_BASE, exist_ok=True)
    print("OpenMC %s" % openmc.__version__)
    try:
        print("cross_sections: %s" % openmc.config["cross_sections"])
    except Exception:
        pass
    print("material: %.1f%% / pitch %.2f / %dK / rho_water %.3f" % (
        ENRICHMENT * 100, PITCH, TEMP, RHO_WATER))
    print("MC: batches=%d inactive=%d particles=%d\n" % (BATCHES, INACTIVE, PARTICLES))

    fuel, gap, clad, water = make_materials()

    print("[I] infinite lattice (k_inf) ...")
    t0 = time.time()
    kinf, kinf_std = run_model(build_infinite(fuel, gap, clad, water), "infinite")
    print("    k_inf = %.6f  +- %.6f   (%.0fs)\n" % (kinf, kinf_std, time.time() - t0))

    points = []
    for B2 in b2_list:
        N_x = int(round(math.pi / (PITCH * math.sqrt(B2))))
        a = N_x * PITCH
        B2_act = (math.pi / a) ** 2
        H = math.pi / math.sqrt(B2_act)
        R_cyl_equiv = 2.4048255577 / math.sqrt(B2_act)
        print("=" * 72)
        print("B2 = %.5e  | N_x=%d pins  a=%.2fcm  H_equiv=%.1fcm  R_cyl_equiv=%.1fcm"
              % (B2_act, N_x, a, H, R_cyl_equiv))
        print("=" * 72)

        t0 = time.time()
        keff_ax, kstd_ax = run_model(build_axial(fuel, gap, clad, water, B2_act),
                                     "axial_B2%.3e" % B2_act)
        print("[A] axial  k_eff = %.6f +- %.6f  (%.0fs)" % (
            keff_ax, kstd_ax, time.time() - t0))

        t0 = time.time()
        model_tr, N_x2, a2 = build_transverse(fuel, gap, clad, water, B2_act)
        keff_tr, kstd_tr = run_model(model_tr, "trans_B2%.3e" % B2_act)
        print("[R] trans  k_eff = %.6f +- %.6f  (%.0fs)" % (
            keff_tr, kstd_tr, time.time() - t0))

        M2_ax, dM2_ax = m2_and_err(kinf, kinf_std, keff_ax, kstd_ax, B2_act)
        M2_tr, dM2_tr = m2_and_err(kinf, kinf_std, keff_tr, kstd_tr, B2_act)
        ratio = M2_tr / M2_ax
        dratio = ratio * math.sqrt((dM2_tr / M2_tr) ** 2 + (dM2_ax / M2_ax) ** 2)

        P_ax = 1.0 / (1.0 + B2_act * M2_ax)
        dk_this = -kinf * B2_act * P_ax ** 2 * (M2_tr - M2_ax)
        B2_reac = 9.25e-5
        P_reac = 1.0 / (1.0 + B2_reac * M2_ax)
        dk_reac = -kinf * B2_reac * P_reac ** 2 * (M2_tr - M2_ax)

        print("    M2_axial    = %7.3f +- %.3f cm^4" % (M2_ax, dM2_ax))
        print("    M2_transv   = %7.3f +- %.3f cm^4" % (M2_tr, dM2_tr))
        print("    anisotropy  = %.4f +- %.4f   (1.000 = isotropic)" % (ratio, dratio))
        print("    GP-reuse err (M2_trans/M2_ax-1) = %+.2f%%" % ((ratio - 1.0) * 100))
        print("    dk_eff at this B2          = %+.0f pcm" % (dk_this * PCM))
        print("    dk_eff projected @R=250 B2 = %+.0f pcm\n" % (dk_reac * PCM))

        points.append({
            "B2_target": B2, "B2_actual": B2_act, "N_x": N_x, "a_cm": a,
            "H_equiv_cm": H, "R_cyl_equiv_cm": R_cyl_equiv,
            "k_inf": kinf, "k_inf_std": kinf_std,
            "k_eff_axial": keff_ax, "k_eff_axial_std": kstd_ax,
            "k_eff_transverse": keff_tr, "k_eff_transverse_std": kstd_tr,
            "M2_axial": M2_ax, "M2_axial_std": dM2_ax,
            "M2_transverse": M2_tr, "M2_transverse_std": dM2_tr,
            "anisotropy_ratio": ratio, "anisotropy_ratio_std": dratio,
            "gp_reuse_err_rel": ratio - 1.0,
            "dk_eff_pcm_this_B2": dk_this * PCM,
            "dk_eff_pcm_projected_R250": dk_reac * PCM,
        })

    out = {
        "config": {"enrichment": ENRICHMENT, "pitch_cm": PITCH, "temp_K": TEMP,
                   "water_density": RHO_WATER, "batches": BATCHES,
                   "inactive": INACTIVE, "particles": PARTICLES,
                   "openmc_version": openmc.__version__},
        "k_inf": kinf, "k_inf_std": kinf_std,
        "points": points,
    }
    with open(os.path.join(RUN_BASE, "anisotropy_results.json"), "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)

    print("=" * 72)
    print("VERDICT")
    print("=" * 72)
    for p in points:
        r = p["anisotropy_ratio"]
        verdict = "ISOTROPIC (GP reusable)" if abs(r - 1.0) < 0.03 else "ANISOTROPIC -> do NOT reuse axial GP for radial"
        print("  B2=%.3e : M2_tr/M2_ax = %.4f  -> %s" % (p["B2_actual"], r, verdict))
    print("\nResults -> %s" % os.path.join(RUN_BASE, "anisotropy_results.json"))


if __name__ == "__main__":
    main()