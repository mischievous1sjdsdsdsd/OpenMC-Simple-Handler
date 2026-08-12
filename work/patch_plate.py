# -*- coding: utf-8 -*-
import io, sys
path = "src/geometry_spec.py"
src = io.open(path, encoding="utf-8-sig").read()

old = (
'            # Standard PWR pin dimensions apply to any cylindrical-rod\n'
'            # lattice (square pin-cell, hex pin-cell, or square/hex\n'
'            # assembly): the fuel rod geometry is independent of the\n'
'            # lattice arrangement, so a query that differs from\n'
'            # GP-eligibility only in geometry (hex) or pin count (17x17\n'
'            # assembly) still gets the canonical defaults. sphere is\n'
'            # handled above; plate is non-cylindrical and falls through.\n'
'            if ri is None and ro is None and geom in ("square", "hex", "lattice"):\n'
'                return PinCellSpec(r_fuel=0.4096, r_clad_in=0.418,\n'
'                                   r_clad_out=0.475)\n'
)
new = (
'            # Standard PWR pin dimensions apply to any cylindrical-rod\n'
'            # lattice (square pin-cell, hex pin-cell, or square/hex\n'
'            # assembly): the fuel rod geometry is independent of the\n'
'            # lattice arrangement, so a query that differs from\n'
'            # GP-eligibility only in geometry (hex) or pin count (17x17\n'
'            # assembly) still gets the canonical defaults. sphere is\n'
'            # handled above. plate reuses the same three values as slab\n'
'            # half-thicknesses (fuel meat / clad inner / clad outer),\n'
'            # matching the script_generator plate branch which applies\n'
'            # r_fuel=0.4096 / r_clad_in=0.418 / r_clad_out=0.475 for any\n'
'            # geometry when dims are absent (#plate-default). Without this\n'
'            # a plate query with no explicit slab dims hard-stopped here\n'
'            # even though the generator would have defaulted them.\n'
'            if ri is None and ro is None and geom in (\n'
'                    "square", "hex", "lattice", "plate"):\n'
'                return PinCellSpec(r_fuel=0.4096, r_clad_in=0.418,\n'
'                                   r_clad_out=0.475)\n'
)
cnt = src.count(old)
if cnt != 1:
    print("FAIL: found %d occurrences" % cnt); sys.exit(1)
src = src.replace(old, new, 1)
io.open(path, "w", encoding="utf-8").write(src)
print("patched OK")
