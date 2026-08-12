import openmc, json, os, time

enrichment = 0.17
pitch = 1.0
# half-width of the active core footprint; overridden by finite-lattice /
# radial branches. Used by the reflector shell sizing (Gap3).
core_half = pitch/2
temp = 873.0
fuel_temp = 873.0
rho_water = 0.136
rho_mod = 1.9
fuel_density = 10.0
batches, inactive, particles = 50, 25, 8000

fuel_mat = openmc.Material(name="UO2 Fuel")
fuel_mat.add_nuclide("U235", enrichment)
fuel_mat.add_nuclide("U238", 1.0 - enrichment)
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

water = openmc.Material(name="Graphite")
water.add_nuclide("C12", 0.9893)
water.add_nuclide("C13", 0.0107)
water.set_density("g/cm3", rho_mod)
water.temperature = temp
water.add_s_alpha_beta("c_Graphite")


refl_mat = openmc.Material(name="Reflector Graphite")
refl_mat.add_nuclide("C12", 0.9893)
refl_mat.add_nuclide("C13", 0.0107)
refl_mat.set_density("g/cm3", 1.90)
refl_mat.temperature = temp
refl_mat.add_s_alpha_beta("c_Graphite")

r_fuel, r_clad_in, r_clad_out = 25.0, 0.418, 0.475
fuel_or = openmc.Sphere(r=r_fuel)
clad_ir = openmc.Sphere(r=r_clad_in)
clad_or = openmc.Sphere(r=r_clad_out)
_outer = openmc.Sphere(r=25.0, boundary_type="transmission")
cells = [
    openmc.Cell(fill=fuel_mat, region=-_outer),
]
_refl_or = openmc.Sphere(r=75.0, boundary_type="vacuum")
cells.append(openmc.Cell(fill=refl_mat, region=+_outer & -_refl_or))
geometry = openmc.Geometry(openmc.Universe(cells=cells))
materials = openmc.Materials([fuel_mat, gap, clad, water, refl_mat])

settings = openmc.Settings()
settings.batches = batches
settings.inactive = inactive
settings.particles = particles
try: settings.temperature = {"method": "interpolation"}
except Exception: pass
settings.source = openmc.IndependentSource(
    space=openmc.stats.Box([-25.0,-25.0,-25.0],[25.0,25.0,25.0],only_fissionable=True))

model = openmc.Model(geometry=geometry, materials=materials, settings=settings)
t0 = time.time()
sp_path = model.run(output=True)
elapsed = time.time() - t0
sp = openmc.StatePoint(sp_path)
k = sp.k_combined
try: k_eff, k_std = float(k.nominal_value), float(k.std_dev)
except Exception: k_eff, k_std = float(k[0]), float(k[1])
result = {"params": {"enrichment":enrichment,"pitch_cm":pitch,"temp_K":temp,"water_density":rho_mod,"moderator":"Graphite","fuel":"UO2","fuel_T":fuel_temp,"reflector_material": "Graphite","reflector_thickness_cm": 50.0,"radius_cm": 25.0,"buckling_B2": 0.010240057980856322},
          "k_eff": round(k_eff,6), "k_std": round(k_std,6),
          "runtime_s": round(elapsed,1), "openmc_version": openmc.__version__}
with open("result.json","w") as f: json.dump(result,f,ensure_ascii=False,indent=2)
print("RESULT_BEGIN", json.dumps(result, ensure_ascii=False), "RESULT_END")
