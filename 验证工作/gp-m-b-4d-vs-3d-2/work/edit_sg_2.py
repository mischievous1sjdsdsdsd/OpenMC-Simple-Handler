# -*- coding: utf-8 -*-
p = r'C:\Users\86177\Downloads\openmc-smart-simulator\src\script_generator.py'
s = open(p, encoding='utf-8').read()

# Replace the geometry/cells section of the template to support axial/radial/2D.
# The old block uses {geom_z_lines} and {z_bound}; the new one uses {geom_extra}
# and {region_mod} (set in the patched geometry branch above).
anchor = (
    'r_fuel, r_clad_in, r_clad_out = 0.4096, 0.4180, 0.4750\n'
    'fuel_or = openmc.ZCylinder(r=r_fuel)\n'
    'clad_ir = openmc.ZCylinder(r=r_clad_in)\n'
    'clad_or = openmc.ZCylinder(r=r_clad_out)\n'
    'xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")\n'
    'xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")\n'
    'ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
    'ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
    '{geom_z_lines}\n'
    'cells = [\n'
    '    openmc.Cell(fill=fuel_mat, region=-fuel_or{z_bound}),\n'
    '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir{z_bound}),\n'
    '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or{z_bound}),\n'
    '    openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax{z_bound}),\n'
    ']\n'
    'geometry = openmc.Geometry(openmc.Universe(cells=cells))\n'
)
repl = (
    'r_fuel, r_clad_in, r_clad_out = 0.4096, 0.4180, 0.4750\n'
    'fuel_or = openmc.ZCylinder(r=r_fuel)\n'
    'clad_ir = openmc.ZCylinder(r=r_clad_in)\n'
    'clad_or = openmc.ZCylinder(r=r_clad_out)\n'
    '{geom_extra}\n'
    'if has_r:\n'
    '    # radial / 2-D: 1-D slab lattice with vacuum X-planes\n'
    '    xmin = openmc.XPlane(x0=-_a/2, boundary_type="vacuum")\n'
    '    xmax = openmc.XPlane(x0= _a/2, boundary_type="vacuum")\n'
    '    ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
    '    ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
    '    _outer_region = +xmin & -xmax & +ymin & -ymax{region_mod}\n'
    '    _outer = openmc.Cell(fill=_lat, region=_outer_region)\n'
    '    geometry = openmc.Geometry(openmc.Universe(cells=[_outer]))\n'
    'else:\n'
    '    # axial-only: single pin cell, reflective X/Y, vacuum Z\n'
    '    xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")\n'
    '    xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")\n'
    '    ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
    '    ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
    '    cells = [\n'
    '        openmc.Cell(fill=fuel_mat, region=-fuel_or{region_mod}),\n'
    '        openmc.Cell(fill=gap, region=+fuel_or & -clad_ir{region_mod}),\n'
    '        openmc.Cell(fill=clad, region=+clad_ir & -clad_or{region_mod}),\n'
    '        openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax{region_mod}),\n'
    '    ]\n'
    '    geometry = openmc.Geometry(openmc.Universe(cells=cells))\n'
)
assert anchor in s, 'anchor not found'
s = s.replace(anchor, repl, 1)

# Fix the source box to use src_box variables
anchor2 = (
    'settings.source = openmc.IndependentSource(\n'
    '    space=openmc.stats.Box([-r_fuel,-r_fuel,{z_lo}],[r_fuel,r_fuel,{z_hi}],only_fissionable=True))\n'
)
repl2 = (
    'settings.source = openmc.IndependentSource(\n'
    '    space=openmc.stats.Box([{src_box[0]!r},{src_box[1]!r},{src_box[2]!r}],[{src_box[3]!r},{src_box[4]!r},{src_box[5]!r}],only_fissionable=True))\n'
)
assert anchor2 in s, 'anchor2 not found'
s = s.replace(anchor2, repl2, 1)

open(p, 'w', encoding='utf-8').write(s)
print('script_generator template patch applied OK')