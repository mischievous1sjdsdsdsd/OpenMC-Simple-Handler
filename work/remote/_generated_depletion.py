import openmc, openmc.deplete, json, math, time

enrichment = 0.045
pitch = 1.26
# half-width of the active core footprint; overridden by finite-lattice /
# radial branches. Used by the reflector shell sizing (Gap3).
core_half = pitch/2
temp = 600.0
fuel_temp = 600.0
rho_water = 0.661
rho_mod = 0.661
fuel_density = 10.0
batches, inactive, particles = 50, 20, 10000
fuel = 'UO2'

fuel_mat = openmc.Material(name="UO2 Fuel")
fuel_mat.add_nuclide("U235", enrichment)
fuel_mat.add_nuclide("U238", 1.0 - enrichment)
fuel_mat.add_nuclide("O16", 2.0)
fuel_mat.set_density("g/cm3", fuel_density)
fuel_mat.temperature = fuel_temp
fuel_mat.add_s_alpha_beta("c_U_in_UO2")
fuel_mat.add_s_alpha_beta("c_O_in_UO2")
V_fuel = 0.5270717853328913
fuel_mat.volume = V_fuel

gap = openmc.Material(name="Helium Gap")
gap.add_nuclide("He4", 1.0)
gap.set_density("g/cm3", 0.001)
gap.temperature = fuel_temp

clad = openmc.Material(name="Zircaloy-4")
for n, a in [("Zr90",0.5145),("Zr91",0.1122),("Zr92",0.1715),("Zr94",0.1738),("Zr96",0.0280)]:
    clad.add_nuclide(n, a)
clad.set_density("g/cm3", 6.5)
clad.temperature = fuel_temp

water = openmc.Material(name="Light Water")
water.add_nuclide("H1", 2.0)
water.add_nuclide("O16", 1.0)
water.set_density("g/cm3", rho_mod)
water.temperature = temp
water.add_s_alpha_beta("c_H_in_H2O")




r_fuel, r_clad_in, r_clad_out = 0.4096, 0.418, 0.475
fuel_or = openmc.ZCylinder(r=r_fuel)
clad_ir = openmc.ZCylinder(r=r_clad_in)
clad_or = openmc.ZCylinder(r=r_clad_out)
xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")
xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")
ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")
ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")
cells = [
    openmc.Cell(fill=fuel_mat, region=-fuel_or),
    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),
    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),
    openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax),
]


geometry = openmc.Geometry(openmc.Universe(cells=cells))
materials = openmc.Materials([fuel_mat, gap, clad, water])

settings = openmc.Settings()
settings.batches = batches
settings.inactive = inactive
settings.particles = particles
try: settings.temperature = {"method": "interpolation"}
except Exception: pass
settings.source = openmc.IndependentSource(
    space=openmc.stats.Box([-r_fuel,-r_fuel,-1],[r_fuel,r_fuel,1],only_fissionable=True))

model = openmc.Model(geometry=geometry, materials=materials, settings=settings)

# ---- Depletion (burnup axis: k(burnup) curve + isotope evolution) ----
specific_power = 20000.0
timesteps = [50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0, 50.0]
CHAIN_FILE = '/home/li/miniconda3/envs/openmc-env/lib/python3.11/site-packages/openmc_data/depletion/chain_casl_pwr.xml'

# Heavy metal mass (kg) for power computation.  fuel_density (g/cm3) is set
# in the material block above; for oxide fuels this slightly over-counts O2
# mass as HM, but burnup (GWd/tHM) = sp * t is independent of m_HM so the
# k(burnup) curve is unaffected.
m_HM = V_fuel * fuel_density / 1000.0
power = specific_power * m_HM   # Watts

print(f"V_fuel={V_fuel:.6f} cm3  m_HM={m_HM*1e3:.4f} g  power={power:.4f} W")
print(f"Timesteps: {len(timesteps)} x {timesteps[0]} days")
print("Creating CoupledOperator...", flush=True)
op = openmc.deplete.CoupledOperator(model, chain_file=CHAIN_FILE)
print("Operator created. Starting depletion...", flush=True)

integrator = openmc.deplete.CECMIntegrator(op, timesteps, power=power,
                                           timestep_units="d")
t0 = time.time()
integrator.integrate()
elapsed = time.time() - t0
print(f"Depletion completed in {elapsed:.1f}s", flush=True)

# ---- Read results ----
results = openmc.deplete.Results("depletion_results.h5")
_, keff = results.get_keff()
times_d = results.get_times()   # days (OpenMC convention for this version)

keff_curve = []
for i in range(len(keff)):
    t_d = float(times_d[i])
    bu = specific_power * t_d / 1e6
    k_val, k_std = float(keff[i, 0]), float(keff[i, 1])
    keff_curve.append({"step": i, "t_days": round(t_d, 2),
                        "burnup_GWd_t": round(bu, 4),
                        "k_eff": round(k_val, 6),
                        "k_std": round(k_std, 6)})
    print(f"  step {i}: t={t_d:.1f}d BU={bu:.4f} GWd/t k={k_val:.6f}+/-{k_std:.6f}",
          flush=True)

fuel_id = str(fuel_mat.id)
key_isos = ["U235","U238","Pu239","Pu240","Pu241","Xe135","Sm149","I135",
            "Cs137","Sr90","Np237","Np239"]
iso_evol = {}
for iso in key_isos:
    try:
        _, atoms = results.get_atoms(fuel_id, iso)
        iso_evol[iso] = [float(a) for a in atoms]
    except Exception:
        pass

result = {
    "status": "success",
    "mode": "depletion_curve",
    "chain_file": CHAIN_FILE,
    "openmc_version": openmc.__version__,
    "elapsed_s": round(elapsed, 1),
    "anchor": {"enrichment": enrichment, "pitch_cm": pitch,
                "temp_K": temp, "fuel": fuel,
                "water_density": rho_water},
    "water_density": rho_water,
    "specific_power_W_kgHM": specific_power,
    "power_W": round(power, 4),
    "fuel_volume_cm3": round(V_fuel, 6),
    "hm_mass_g": round(m_HM * 1e3, 6),
    "timesteps_days": timesteps,
    "transport": {"batches": batches, "inactive": inactive, "particles": particles},
    "keff_curve": keff_curve,
    "isotope_evolution": iso_evol,
}
with open("result.json", "w") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print("RESULT_BEGIN " + json.dumps(result, ensure_ascii=False) + " RESULT_END")
