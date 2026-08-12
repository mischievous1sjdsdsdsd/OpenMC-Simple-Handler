import openmc, json, os, time

enrichment = 0.895048
pitch = 1.0
# half-width of the active core footprint; overridden by finite-lattice /
# radial branches. Used by the reflector shell sizing (Gap3).
core_half = pitch/2
temp = 291.0
fuel_temp = 291.0
rho_water = 1.0
rho_mod = 1.0
fuel_density = 10.0
batches, inactive, particles = 50, 20, 10000

fuel_mat = openmc.Material(name="UO2 Fuel")
fuel_mat.add_nuclide("U234", 0.01)
fuel_mat.add_nuclide("U235", 0.894)
fuel_mat.add_nuclide("U238", 0.096)
fuel_mat.add_nuclide("O16", 2.0)
fuel_mat.set_density("g/cm3", fuel_density)
fuel_mat.temperature = fuel_temp
fuel_mat.add_s_alpha_beta("c_U_in_UO2")
fuel_mat.add_s_alpha_beta("c_O_in_UO2")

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
t0 = time.time()
sp_path = model.run(output=True)
elapsed = time.time() - t0
sp = openmc.StatePoint(sp_path)
k = sp.k_combined
try: k_eff, k_std = float(k.nominal_value), float(k.std_dev)
except Exception: k_eff, k_std = float(k[0]), float(k[1])
result = {"params": {"enrichment":enrichment,"pitch_cm":pitch,"temp_K":temp,"water_density":rho_mod,"moderator":"H2O","fuel":"UO2","fuel_T":fuel_temp},
          "k_eff": round(k_eff,6), "k_std": round(k_std,6),
          "runtime_s": round(elapsed,1), "openmc_version": openmc.__version__}
with open("result.json","w") as f: json.dump(result,f,ensure_ascii=False,indent=2)
print("RESULT_BEGIN", json.dumps(result, ensure_ascii=False), "RESULT_END")
