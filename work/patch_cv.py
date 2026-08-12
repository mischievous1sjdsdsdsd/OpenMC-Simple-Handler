# -*- coding: utf-8 -*-
import io, sys

path = "src/config_visualizer.py"
src = io.open(path, encoding="utf-8-sig").read()

repls = []

# R1: color palette
repls.append((
'C_TANK = "#999999"\nC_BG = "#1a1a2e"\nC_TEXT = "#e0e0e0"\n',
'C_TANK = "#999999"\nC_BG = "#1a1a2e"\nC_TEXT = "#e0e0e0"\n'
'C_GUIDE = "#2b5f8a"      # water-filled guide/instrument tube interior\n'
'C_CONTROL = "#2a2a2a"    # Ag-In-Cd control-rod absorber\n'
'C_INSTR = "#9ec5db"      # instrument-tube center marker\n'
'C_BP = "#7e3f8a"         # Gd burnable-poison marker\n'
))

# R2: insert _draw_assembly_pin helper after _draw_pin
new_helper = (
'    ax.add_patch(Circle((cx, cy), r_fuel * s, facecolor=C_FUEL, edgecolor="none", zorder=5))\n'
'\n'
'\n'
'def _draw_assembly_pin(ax, cx, cy, sym, r_fuel, r_clad_in, r_clad_out, mod_color):\n'
'    """Draw one assembly cell by pin-type symbol.\n'
'\n'
'    F  UO2 fuel pin; G  Gd burnable-poison fuel (purple center dot);\n'
'    T  water-filled guide tube; I  instrument tube; C  Ag-In-Cd control rod.\n'
'    Mirrors script_generator._assembly_pin_map so the schematic matches the\n'
'    model OpenMC actually runs.\n'
'    """\n'
'    if sym == "F":\n'
'        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)\n'
'    elif sym == "G":\n'
'        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)\n'
'        ax.add_patch(Circle((cx, cy), r_fuel * 0.45, facecolor=C_BP,\n'
'                            edgecolor="none", zorder=6))\n'
'    elif sym == "T":\n'
'        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,\n'
'                            edgecolor="none", zorder=3))\n'
'        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_GUIDE,\n'
'                            edgecolor="none", zorder=4))\n'
'    elif sym == "I":\n'
'        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,\n'
'                            edgecolor="none", zorder=3))\n'
'        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_GUIDE,\n'
'                            edgecolor="none", zorder=4))\n'
'        ax.add_patch(Circle((cx, cy), r_clad_in * 0.45, facecolor=C_INSTR,\n'
'                            edgecolor="none", zorder=5))\n'
'    elif sym == "C":\n'
'        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,\n'
'                            edgecolor="none", zorder=3))\n'
'        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_CONTROL,\n'
'                            edgecolor="none", zorder=4))\n'
'    else:\n'
'        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)\n'
'\n'
'\n'
'def _rings_for_n_pins(n):\n'
)
repls.append((
'    ax.add_patch(Circle((cx, cy), r_fuel * s, facecolor=C_FUEL, edgecolor="none", zorder=5))\n'
'\n'
'\n'
'def _rings_for_n_pins(n):\n',
new_helper
))

# R3: dispatch
repls.append((
'    if geo == "lattice" and n_pins and n_pins > 1:\n'
'        _draw_lattice(ax, params, n_pins, lat_type, pitch, r_fuel, r_clad_in,\n'
'                      r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color)\n',
'    lsize = params.get("lattice_size")\n'
'    multi_pin = (n_pins and n_pins > 1) or (lsize and lsize >= 2)\n'
'    if geo == "lattice" and multi_pin:\n'
'        _draw_lattice(ax, params, n_pins, lat_type, pitch, r_fuel, r_clad_in,\n'
'                      r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color)\n'
))

# R4: legend call
repls.append((
'    _draw_legend(ax, moderator, refl_mat,\n'
'                clad_material=params.get("clad_material"),\n'
'                r_fuel=r_fuel, r_clad_in=r_clad_in)\n',
'    _draw_legend(ax, moderator, refl_mat,\n'
'                clad_material=params.get("clad_material"),\n'
'                r_fuel=r_fuel, r_clad_in=r_clad_in, params=params)\n'
))

# R5: title else
repls.append((
'    elif n and n > 1:\n'
'        lat = params.get("lattice_type", "hex")\n'
'        parts.append(f"{n}棒{\'六角\' if lat==\'hex\' else \'方形\'}栅格")\n'
'    else:\n'
'        parts.append(f"{geo}栅元")\n'
'    if params.get("reflector_material"):\n',
'    elif n and n > 1:\n'
'        lat = params.get("lattice_type", "hex")\n'
'        parts.append(f"{n}棒{\'六角\' if lat==\'hex\' else \'方形\'}栅格")\n'
'    else:\n'
'        _lsize = params.get("lattice_size")\n'
'        if _lsize and _lsize >= 2:\n'
'            lat = params.get("lattice_type", "square")\n'
'            parts.append(f"{_lsize}x{_lsize}{\'六角\' if lat==\'hex\' else \'方形\'}组件")\n'
'        else:\n'
'            parts.append(f"{geo}栅元")\n'
'    if params.get("reflector_material"):\n'
))

# R6a: hex condition
repls.append((
'                  r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color):\n'
'    if lat_type == "hex":\n'
'        nr = _rings_for_n_pins(n_pins)\n',
'                  r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color):\n'
'    if lat_type == "hex" and n_pins and n_pins > 1:\n'
'        nr = _rings_for_n_pins(n_pins)\n'
))

# R6b: square branch
old_sq = (
'        lim = tank_edge + (refl_thick or 0) + 2\n'
'    else:\n'
'        # square lattice\n'
'        nx = max(1, int(math.ceil(math.sqrt(n_pins))))\n'
'        a = nx * pitch\n'
'        if refl_mat and "side" in refl_sides and refl_thick:\n'
'            ax.add_patch(Rectangle((-a/2-refl_thick, -a/2-refl_thick),\n'
'                                   a+2*refl_thick, a+2*refl_thick,\n'
'                                   facecolor=refl_color, edgecolor="white",\n'
'                                   linewidth=0.5, zorder=1))\n'
'        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor=mod_color,\n'
'                               edgecolor="white", linewidth=1.0, zorder=2))\n'
'        idx = 0\n'
'        for iy in range(nx):\n'
'            for ix in range(nx):\n'
'                if idx >= n_pins:\n'
'                    break\n'
'                px = -a/2 + pitch/2 + ix * pitch\n'
'                py = -a/2 + pitch/2 + iy * pitch\n'
'                _draw_pin(ax, px, py, r_fuel, r_clad_in, r_clad_out)\n'
'                idx += 1\n'
'        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor="none",\n'
'                               edgecolor=C_TANK, linewidth=1.5, zorder=6))\n'
'        lim = a/2 + (refl_thick or 0) + 2\n'
)
new_sq = (
'        lim = tank_edge + (refl_thick or 0) + 2\n'
'    else:\n'
'        # square lattice / fuel assembly\n'
'        lsize = params.get("lattice_size")\n'
'        if lsize and lsize >= 2:\n'
'            nx = int(lsize)\n'
'        elif n_pins and n_pins > 1:\n'
'            nx = max(1, int(math.ceil(math.sqrt(n_pins))))\n'
'        else:\n'
'            nx = 1\n'
'        a = nx * pitch\n'
'        if refl_mat and "side" in refl_sides and refl_thick:\n'
'            ax.add_patch(Rectangle((-a/2-refl_thick, -a/2-refl_thick),\n'
'                                   a+2*refl_thick, a+2*refl_thick,\n'
'                                   facecolor=refl_color, edgecolor="white",\n'
'                                   linewidth=0.5, zorder=1))\n'
'        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor=mod_color,\n'
'                               edgecolor="white", linewidth=1.0, zorder=2))\n'
'        # Typed pin map (guide tubes / control rods / instrument tube /\n'
'        # burnable poison) so the schematic matches the OpenMC model built\n'
'        # by script_generator._assembly_pin_map; otherwise every cell is a\n'
'        # plain fuel pin.\n'
'        n_guide = params.get("n_guide_tubes")\n'
'        n_instr = params.get("n_measurement_tubes")\n'
'        n_cr = params.get("n_control_rods")\n'
'        cr_mat = params.get("control_rod_material")\n'
'        n_bp = params.get("n_burnable_poison")\n'
'        pmap = None\n'
'        if n_guide or n_instr or (n_cr and cr_mat) or n_bp:\n'
'            try:\n'
'                from script_generator import _assembly_pin_map\n'
'                pmap = _assembly_pin_map(nx, n_guide or 0, n_instr or 1,\n'
'                                         n_cr or 0, n_bp or 0)\n'
'            except Exception:\n'
'                pmap = None\n'
'        if pmap:\n'
'            for iy in range(nx):\n'
'                for ix in range(nx):\n'
'                    px = -a/2 + pitch/2 + ix * pitch\n'
'                    py = -a/2 + pitch/2 + iy * pitch\n'
'                    _draw_assembly_pin(ax, px, py, pmap[iy][ix], r_fuel,\n'
'                                       r_clad_in, r_clad_out, mod_color)\n'
'        else:\n'
'            idx = 0\n'
'            total = n_pins if (n_pins and n_pins > 0) else nx * nx\n'
'            for iy in range(nx):\n'
'                for ix in range(nx):\n'
'                    if idx >= total:\n'
'                        break\n'
'                    px = -a/2 + pitch/2 + ix * pitch\n'
'                    py = -a/2 + pitch/2 + iy * pitch\n'
'                    _draw_assembly_pin(ax, px, py, "F", r_fuel, r_clad_in,\n'
'                                       r_clad_out, mod_color)\n'
'                    idx += 1\n'
'        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor="none",\n'
'                               edgecolor=C_TANK, linewidth=1.5, zorder=6))\n'
'        lim = a/2 + (refl_thick or 0) + 2\n'
)
repls.append((old_sq, new_sq))

# R7a: legend signature
repls.append((
'def _draw_legend(ax, moderator, refl_mat, clad_material=None, r_fuel=None, r_clad_in=None):\n',
'def _draw_legend(ax, moderator, refl_mat, clad_material=None, r_fuel=None,\n'
'                 r_clad_in=None, params=None):\n'
))

# R7b: legend assembly entries
repls.append((
'    if refl_mat:\n'
'        rc = C_REFLECTOR if refl_mat == "H2O" else C_D2O\n'
'        handles.append(mpatches.Patch(color=rc, label=f"反射层 ({refl_mat})"))\n'
'    leg = ax.legend(handles=handles, loc="upper left", fontsize=8,\n',
'    if refl_mat:\n'
'        rc = C_REFLECTOR if refl_mat == "H2O" else C_D2O\n'
'        handles.append(mpatches.Patch(color=rc, label=f"反射层 ({refl_mat})"))\n'
'    if params:\n'
'        if params.get("n_burnable_poison"):\n'
'            handles.append(mpatches.Patch(color=C_BP, label="可燃毒物 (Gd)"))\n'
'        if params.get("n_guide_tubes"):\n'
'            handles.append(mpatches.Patch(color=C_GUIDE, label="导向管 (水)"))\n'
'        if params.get("n_measurement_tubes"):\n'
'            handles.append(mpatches.Patch(color=C_INSTR, label="测量管"))\n'
'        n_cr = params.get("n_control_rods")\n'
'        if n_cr:\n'
'            cr_mat = params.get("control_rod_material") or ""\n'
'            handles.append(mpatches.Patch(color=C_CONTROL,\n'
'                                          label=f"控制棒 ({cr_mat})"))\n'
'    leg = ax.legend(handles=handles, loc="upper left", fontsize=8,\n'
))

for i, (old, new) in enumerate(repls, 1):
    cnt = src.count(old)
    if cnt != 1:
        print("FAIL R%d: found %d occurrences" % (i, cnt))
        sys.exit(1)
    src = src.replace(old, new, 1)

io.open(path, "w", encoding="utf-8").write(src)
print("patched OK, %d replacements" % len(repls))
