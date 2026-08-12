import openmc, json, os, time

enrichment = 0.2
pitch = 0.3
# half-width of the active core footprint; overridden by finite-lattice /
# radial branches. Used by the reflector shell sizing (Gap3).
core_half = pitch/2
temp = 293.0
fuel_temp = 293.0
rho_water = 1.0
rho_mod = 1.0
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

clad = openmc.Material(name="SS-304")
for n, a in [("Fe56",0.695*0.9175),("Fe57",0.695*0.0212),("Fe58",0.695*0.0028),("Cr52",0.19*0.8379),("Cr53",0.19*0.0950),("Ni58",0.095*0.6808),("Ni60",0.095*0.2622)]:
    clad.add_nuclide(n, a)
clad.set_density("g/cm3", 8.0)
clad.temperature = fuel_temp

water = openmc.Material(name="Light Water")
water.add_nuclide("H1", 2.0)
water.add_nuclide("O16", 1.0)
water.set_density("g/cm3", rho_mod)
water.temperature = temp
water.add_s_alpha_beta("c_H_in_H2O")


refl_mat = openmc.Material(name="Reflector Water")
refl_mat.add_nuclide("H1", 2.0)
refl_mat.add_nuclide("O16", 1.0)
refl_mat.set_density("g/cm3", rho_mod)
refl_mat.temperature = temp
refl_mat.add_s_alpha_beta("c_H_in_H2O")

r_fuel, r_clad_in, r_clad_out = 0.065, 0.065, 0.075
fuel_or = openmc.XPlane(x0=-r_fuel)
clad_ir = openmc.XPlane(x0=-r_clad_in)
clad_or = openmc.XPlane(x0=-r_clad_out)
_fuel_or2 = openmc.XPlane(x0=r_fuel)
_clad_ir2 = openmc.XPlane(x0=r_clad_in)
_clad_or2 = openmc.XPlane(x0=r_clad_out)
_n_plates = 15
_a = 4.5
_y_half = 10.0
core_half = _a/2
_plate_u = openmc.Universe(cells=[
    openmc.Cell(fill=fuel_mat, region=+fuel_or & -_fuel_or2),
    openmc.Cell(fill=gap, region=+clad_ir & -fuel_or),
    openmc.Cell(fill=gap, region=+_fuel_or2 & -_clad_ir2),
    openmc.Cell(fill=clad, region=+clad_or & -clad_ir),
    openmc.Cell(fill=clad, region=+_clad_ir2 & -_clad_or2),
    openmc.Cell(fill=water, region=-clad_or | +_clad_or2),
])
_lat = openmc.RectLattice()
_lat.pitch = (0.3, 20.0)
_lat.lower_left = (-_a/2, -_y_half)
_lat.universes = [[_plate_u]*_n_plates]
_lat.outer = openmc.Universe(cells=[openmc.Cell(fill=water)])
xmin = openmc.XPlane(x0=-_a/2, boundary_type="transmission")
xmax = openmc.XPlane(x0= _a/2, boundary_type="transmission")
ymin = openmc.YPlane(y0=-_y_half, boundary_type="reflective")
ymax = openmc.YPlane(y0= _y_half, boundary_type="reflective")
zmin = openmc.ZPlane(z0=-30.0, boundary_type="vacuum")
zmax = openmc.ZPlane(z0=30.0, boundary_type="vacuum")
cells = [
    openmc.Cell(fill=_lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),
]

_rxmin = openmc.XPlane(x0=-22.25, boundary_type="vacuum")
_rxmax = openmc.XPlane(x0=22.25, boundary_type="vacuum")
cells.append(openmc.Cell(fill=refl_mat, region=+_rxmin & -xmin & +ymin & -ymax & +zmin & -zmax))
cells.append(openmc.Cell(fill=refl_mat, region=+xmax & -_rxmax & +ymin & -ymax & +zmin & -zmax))
geometry = openmc.Geometry(openmc.Universe(cells=cells))
materials = openmc.Materials([fuel_mat, gap, clad, water, refl_mat])

settings = openmc.Settings()
settings.batches = batches
settings.inactive = inactive
settings.particles = particles
try: settings.temperature = {"method": "interpolation"}
except Exception: pass
settings.source = openmc.IndependentSource(
    space=openmc.stats.Box([-_a/2,-_y_half,-30.0],[_a/2,_y_half,30.0],only_fissionable=True))

model = openmc.Model(geometry=geometry, materials=materials, settings=settings)
t0 = time.time()
sp_path = model.run(output=True)
elapsed = time.time() - t0
sp = openmc.StatePoint(sp_path)
k = sp.k_combined
try: k_eff, k_std = float(k.nominal_value), float(k.std_dev)
except Exception: k_eff, k_std = float(k[0]), float(k[1])
result = {"params": {"enrichment":enrichment,"pitch_cm":pitch,"temp_K":temp,"water_density":rho_mod,"moderator":"H2O","fuel":"UO2","fuel_T":fuel_temp,"reflector_material": "H2O","reflector_thickness_cm": 20.0,"height_cm": 60.0,"plate_width_cm": 20.0,"n_plates": 15,"buckling_B2": 0.002741556778080377},
          "k_eff": round(k_eff,6), "k_std": round(k_std,6),
          "runtime_s": round(elapsed,1), "openmc_version": openmc.__version__}
with open("result.json","w") as f: json.dump(result,f,ensure_ascii=False,indent=2)
print("RESULT_BEGIN", json.dumps(result, ensure_ascii=False), "RESULT_END")
