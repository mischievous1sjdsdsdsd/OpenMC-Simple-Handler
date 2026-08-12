import openmc, json, os, time

enrichment = 0.2
pitch = 0.3
temp = 293.0
fuel_temp = 293.0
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

r_fuel = 0.065
r_clad_in = 0.065
r_clad_out = 0.075

# ---- Variant A: INFINITE plate stripe (reflective ALL sides) = k_inf ----
fuel_or = openmc.XPlane(x0=-r_fuel)
_fuel_or2 = openmc.XPlane(x0=r_fuel)
clad_or = openmc.XPlane(x0=-r_clad_out)
_clad_or2 = openmc.XPlane(x0=r_clad_out)
xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")
xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")
ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")
ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")
zmin = openmc.ZPlane(z0=-30.0, boundary_type="reflective")
zmax = openmc.ZPlane(z0=30.0, boundary_type="reflective")
cells = [
    openmc.Cell(fill=fuel_mat, region=+fuel_or & -_fuel_or2 & +ymin & -ymax & +zmin & -zmax),
    openmc.Cell(fill=water, region=(+xmin & -clad_or | +_clad_or2 & -xmax) & +ymin & -ymax & +zmin & -zmax),
    openmc.Cell(fill=clad, region=+clad_or & -fuel_or & +ymin & -ymax & +zmin & -zmax),
    openmc.Cell(fill=clad, region=+_fuel_or2 & -_clad_or2 & +ymin & -ymax & +zmin & -zmax),
]
geom = openmc.Geometry(openmc.Universe(cells=cells))
mats = openmc.Materials([fuel_mat, gap:=openmc.Material(name="Gap"), clad, water])
gap.add_nuclide("He4",1.0); gap.set_density("g/cm3",0.001); gap.temperature=fuel_temp
settings = openmc.Settings()
settings.batches = batches; settings.inactive = inactive; settings.particles = particles
settings.temperature = {"method": "interpolation"}
settings.source = openmc.IndependentSource(space=openmc.stats.Box([-r_fuel,-pitch/2,-30.0],[r_fuel,pitch/2,30.0],only_fissionable=True))
model = openmc.Model(geometry=geom, materials=mats, settings=settings)
t0=time.time()
sp_path = model.run(output=True)
sp = openmc.StatePoint(sp_path)
k = sp.k_combined
try: k_inf, k_inf_std = float(k.nominal_value), float(k.std_dev)
except: k_inf, k_inf_std = float(k[0]), float(k[1])
print("INFINITE plate k_inf =", k_inf, "+/-", k_inf_std, "elapsed", round(time.time()-t0,1))
with open("result.json","w") as f: json.dump({"variant":"infinite","k_eff":k_inf,"k_std":k_inf_std}, f)
