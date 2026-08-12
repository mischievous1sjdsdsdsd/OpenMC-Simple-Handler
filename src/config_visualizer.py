# -*- coding: utf-8 -*-
"""Configuration visualizer: draws a 2-D cross-section schematic of the parsed
reactor configuration (lattice arrangement, pin structure, moderator, reflector,
tank). Pure matplotlib -- no OpenMC needed. Called by web_app.py to render the
"analyzed configuration" image for the frontend."""
import math
import os

import matplotlib
matplotlib.use("Agg")
# CJK font: SimHei / Microsoft YaHei cover all Chinese glyphs in the labels.
for _fn in ["Microsoft YaHei", "SimHei"]:
    try:
        matplotlib.rcParams["font.sans-serif"] = [_fn] + matplotlib.rcParams.get("font.sans-serif", [])
        matplotlib.rcParams["axes.unicode_minus"] = False
        break
    except Exception:
        pass
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from matplotlib.patches import Circle, Rectangle, Polygon, FancyBboxPatch
import numpy as np

# ---- color palette ----
C_FUEL = "#d4602a"
C_GAP = "#e8e8e8"
C_CLAD = "#707070"
C_H2O = "#3b82c4"
C_D2O = "#6ba8e0"
C_MIXED = "#4f95c8"
C_GRAPHITE = "#3a3a3a"
C_REFLECTOR = "#8cc6e8"
C_TANK = "#999999"
C_BG = "#1a1a2e"
C_TEXT = "#e0e0e0"
C_GUIDE = "#2b5f8a"      # water-filled guide/instrument tube interior
C_CONTROL = "#2a2a2a"    # Ag-In-Cd control-rod absorber
C_INSTR = "#9ec5db"      # instrument-tube center marker
C_BP = "#7e3f8a"         # Gd burnable-poison marker


def _mod_color(moderator, d2o_fraction=None):
    if moderator == "D2O":
        return C_D2O
    if moderator == "Graphite":
        return C_GRAPHITE
    if moderator == "mixed":
        return C_MIXED
    return C_H2O


def _hex_positions(num_rings, pitch):
    """Axial-coordinate hex lattice positions (x, y) for num_rings rings."""
    positions = [(0.0, 0.0)]
    if num_rings < 1:
        return positions
    # Direction order walks ALONG each edge of the ring (not outward).
    # Starting from (ring, -ring), the first edge goes toward (ring, 0),
    # i.e. direction (0, +1); the old order (1,0),(1,-1),... spiraled
    # outward and scattered pins far outside the tank.
    dirs = [(0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1), (1, 0)]
    for ring in range(1, num_rings + 1):
        q, r = ring, -ring
        for side in range(6):
            for _ in range(ring):
                x = pitch * (q + r / 2.0)
                y = pitch * (math.sqrt(3) / 2.0 * r)
                positions.append((x, y))
                q += dirs[side][0]
                r += dirs[side][1]
    return positions


def _hex_vertices(cx, cy, edge, orientation="x"):
    """Vertices of a hexagon centered at (cx, cy) with given edge length."""
    pts = []
    for i in range(6):
        if orientation == "x":
            ang = math.radians(60 * i)
        else:
            ang = math.radians(60 * i + 30)
        pts.append((cx + edge * math.cos(ang), cy + edge * math.sin(ang)))
    return pts


def _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out, scale=1.0):
    """Draw a single fuel pin (fuel / gap / clad rings) at (cx, cy).
    Filled-tube fuel (r_fuel == r_clad_in, no separate pellet) skips the
    helium-gap ring so the schematic does not show a non-existent gap."""
    s = scale
    ax.add_patch(Circle((cx, cy), r_clad_out * s, facecolor=C_CLAD, edgecolor="none", zorder=3))
    if r_fuel < r_clad_in:
        ax.add_patch(Circle((cx, cy), r_clad_in * s, facecolor=C_GAP, edgecolor="none", zorder=4))
    ax.add_patch(Circle((cx, cy), r_fuel * s, facecolor=C_FUEL, edgecolor="none", zorder=5))


def _draw_assembly_pin(ax, cx, cy, sym, r_fuel, r_clad_in, r_clad_out, mod_color):
    """Draw one assembly cell by pin-type symbol.

    F  UO2 fuel pin; G  Gd burnable-poison fuel (purple center dot);
    T  water-filled guide tube; I  instrument tube; C  Ag-In-Cd control rod.
    Mirrors script_generator._assembly_pin_map so the schematic matches the
    model OpenMC actually runs.
    """
    if sym == "F":
        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)
    elif sym == "G":
        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)
        ax.add_patch(Circle((cx, cy), r_fuel * 0.45, facecolor=C_BP,
                            edgecolor="none", zorder=6))
    elif sym == "T":
        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,
                            edgecolor="none", zorder=3))
        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_GUIDE,
                            edgecolor="none", zorder=4))
    elif sym == "I":
        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,
                            edgecolor="none", zorder=3))
        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_GUIDE,
                            edgecolor="none", zorder=4))
        ax.add_patch(Circle((cx, cy), r_clad_in * 0.45, facecolor=C_INSTR,
                            edgecolor="none", zorder=5))
    elif sym == "C":
        ax.add_patch(Circle((cx, cy), r_clad_out, facecolor=C_CLAD,
                            edgecolor="none", zorder=3))
        ax.add_patch(Circle((cx, cy), r_clad_in, facecolor=C_CONTROL,
                            edgecolor="none", zorder=4))
    else:
        _draw_pin(ax, cx, cy, r_fuel, r_clad_in, r_clad_out)


def _rings_for_n_pins(n):
    """Number of hex rings needed for n pins (1+3r(r+1) >= n)."""
    r = 0
    while 1 + 3 * r * (r + 1) < n:
        r += 1
    return r


def visualize(params, out_path):
    """Render the configuration cross-section to out_path (PNG)."""
    geo = params.get("geometry_type", "square")
    moderator = params.get("moderator", "H2O")
    d2o_frac = params.get("d2o_fraction")
    n_pins = params.get("n_pins")
    lat_type = params.get("lattice_type")
    refl_mat = params.get("reflector_material")
    refl_thick = params.get("reflector_thickness_cm")
    refl_sides = params.get("reflector_sides") or []
    pitch = params.get("pitch_cm") or 1.26
    r_fuel = params.get("r_fuel_cm") or 0.4096
    r_clad_in = params.get("r_clad_in_cm") or 0.418
    r_clad_out = params.get("r_clad_out_cm") or 0.475
    height = params.get("height_cm")
    mod_color = _mod_color(moderator, d2o_frac)
    refl_color = C_REFLECTOR if refl_mat == "H2O" else (
        C_D2O if refl_mat == "D2O" else (C_GRAPHITE if refl_mat == "Graphite" else C_REFLECTOR))

    fig, ax = plt.subplots(1, 1, figsize=(8, 8), facecolor=C_BG)
    ax.set_facecolor(C_BG)
    ax.set_aspect("equal")
    ax.axis("off")

    title = _build_title(params)
    fig.suptitle(title, color=C_TEXT, fontsize=12, y=0.96, fontweight="bold")

    lsize = params.get("lattice_size")
    multi_pin = (n_pins and n_pins > 1) or (lsize and lsize >= 2)
    if geo == "lattice" and multi_pin:
        _draw_lattice(ax, params, n_pins, lat_type, pitch, r_fuel, r_clad_in,
                      r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color)
    elif geo == "sphere":
        _draw_sphere(ax, params, r_fuel, r_clad_in, r_clad_out, mod_color,
                     refl_mat, refl_thick, refl_color)
    elif geo == "plate":
        _draw_plate(ax, params, r_fuel, r_clad_in, r_clad_out, pitch,
                    mod_color, refl_mat, refl_thick, refl_color)
    elif geo == "hex":
        _draw_hex_single(ax, params, r_fuel, r_clad_in, r_clad_out, pitch, mod_color)
    else:
        _draw_square_pin(ax, params, r_fuel, r_clad_in, r_clad_out, pitch, mod_color)

    _draw_legend(ax, moderator, refl_mat,
                clad_material=params.get("clad_material"),
                r_fuel=r_fuel, r_clad_in=r_clad_in, params=params)
    _draw_param_box(ax, params)

    plt.savefig(out_path, dpi=150, bbox_inches="tight", facecolor=C_BG)
    plt.close(fig)
    return out_path


def _build_title(params):
    fuel = params.get("fuel", "UO2")
    enr = params.get("enrichment")
    mod = params.get("moderator", "H2O")
    geo = params.get("geometry_type", "square")
    n = params.get("n_pins")
    parts = [f"{fuel}", f"富集度 {enr*100:.1f}%" if enr else "富集度 ?",
             f"{mod}慢化"]
    if geo == "plate":
        parts.append(f"{n}块板板型组件" if (n and n > 1) else "单板板型栅元")
    elif n and n > 1:
        lat = params.get("lattice_type", "hex")
        parts.append(f"{n}棒{'六角' if lat=='hex' else '方形'}栅格")
    else:
        _lsize = params.get("lattice_size")
        if _lsize and _lsize >= 2:
            lat = params.get("lattice_type", "square")
            parts.append(f"{_lsize}x{_lsize}{'六角' if lat=='hex' else '方形'}组件")
        else:
            parts.append(f"{geo}栅元")
    if params.get("reflector_material"):
        parts.append("有反射层")
    return "  |  ".join(parts)


def _draw_lattice(ax, params, n_pins, lat_type, pitch, r_fuel, r_clad_in,
                  r_clad_out, mod_color, refl_mat, refl_thick, refl_sides, refl_color):
    if lat_type == "hex" and n_pins and n_pins > 1:
        nr = _rings_for_n_pins(n_pins)
        positions = _hex_positions(nr, pitch)
        positions = positions[:n_pins]
        # tank: hex prism containing outermost ring
        tank_edge = nr * pitch + r_clad_out + 0.5 * pitch
        # draw reflector shell first (if side reflector)
        if refl_mat and "side" in refl_sides and refl_thick:
            rv = _hex_vertices(0, 0, tank_edge + refl_thick, "x")
            ax.add_patch(Polygon(rv, closed=True, facecolor=refl_color,
                                 edgecolor="white", linewidth=0.5, zorder=1))
        # tank (moderator fill)
        tv = _hex_vertices(0, 0, tank_edge, "x")
        ax.add_patch(Polygon(tv, closed=True, facecolor=mod_color,
                             edgecolor="white", linewidth=1.0, zorder=2))
        # pins
        for (px, py) in positions:
            _draw_pin(ax, px, py, r_fuel, r_clad_in, r_clad_out)
        # tank outline
        ax.add_patch(Polygon(tv, closed=True, facecolor="none",
                             edgecolor=C_TANK, linewidth=1.5, zorder=6))
        lim = tank_edge + (refl_thick or 0) + 2
    else:
        # square lattice / fuel assembly
        lsize = params.get("lattice_size")
        if lsize and lsize >= 2:
            nx = int(lsize)
        elif n_pins and n_pins > 1:
            nx = max(1, int(math.ceil(math.sqrt(n_pins))))
        else:
            nx = 1
        a = nx * pitch
        if refl_mat and "side" in refl_sides and refl_thick:
            ax.add_patch(Rectangle((-a/2-refl_thick, -a/2-refl_thick),
                                   a+2*refl_thick, a+2*refl_thick,
                                   facecolor=refl_color, edgecolor="white",
                                   linewidth=0.5, zorder=1))
        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor=mod_color,
                               edgecolor="white", linewidth=1.0, zorder=2))
        # Typed pin map (guide tubes / control rods / instrument tube /
        # burnable poison) so the schematic matches the OpenMC model built
        # by script_generator._assembly_pin_map; otherwise every cell is a
        # plain fuel pin.
        n_guide = params.get("n_guide_tubes")
        n_instr = params.get("n_measurement_tubes")
        n_cr = params.get("n_control_rods")
        cr_mat = params.get("control_rod_material")
        n_bp = params.get("n_burnable_poison")
        pmap = None
        if n_guide or n_instr or (n_cr and cr_mat) or n_bp:
            try:
                from script_generator import _assembly_pin_map
                pmap = _assembly_pin_map(nx, n_guide or 0, n_instr or 1,
                                         n_cr or 0, n_bp or 0)
            except Exception:
                pmap = None
        if pmap:
            for iy in range(nx):
                for ix in range(nx):
                    px = -a/2 + pitch/2 + ix * pitch
                    py = -a/2 + pitch/2 + iy * pitch
                    _draw_assembly_pin(ax, px, py, pmap[iy][ix], r_fuel,
                                       r_clad_in, r_clad_out, mod_color)
        else:
            idx = 0
            total = n_pins if (n_pins and n_pins > 0) else nx * nx
            for iy in range(nx):
                for ix in range(nx):
                    if idx >= total:
                        break
                    px = -a/2 + pitch/2 + ix * pitch
                    py = -a/2 + pitch/2 + iy * pitch
                    _draw_assembly_pin(ax, px, py, "F", r_fuel, r_clad_in,
                                       r_clad_out, mod_color)
                    idx += 1
        ax.add_patch(Rectangle((-a/2, -a/2), a, a, facecolor="none",
                               edgecolor=C_TANK, linewidth=1.5, zorder=6))
        lim = a/2 + (refl_thick or 0) + 2

    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)

    # axial annotation
    height = params.get("height_cm")
    if height:
        ax.annotate(f"活性高度 {height:.0f}cm", xy=(0, -lim*0.92),
                    ha="center", color=C_TEXT, fontsize=9)
    if refl_mat and "bottom" in refl_sides:
        ax.annotate(f"底部反射层 {refl_thick:.0f}cm", xy=(0, lim*0.88),
                    ha="center", color=refl_color, fontsize=9, fontweight="bold")


def _draw_square_pin(ax, params, r_fuel, r_clad_in, r_clad_out, pitch, mod_color):
    half = pitch / 2
    ax.add_patch(Rectangle((-half, -half), pitch, pitch, facecolor=mod_color,
                           edgecolor="white", linewidth=1.5, zorder=2))
    _draw_pin(ax, 0, 0, r_fuel, r_clad_in, r_clad_out)
    lim = half + 1.5
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)


def _draw_hex_single(ax, params, r_fuel, r_clad_in, r_clad_out, pitch, mod_color):
    edge = pitch * 0.5773503
    v = _hex_vertices(0, 0, edge, "x")
    ax.add_patch(Polygon(v, closed=True, facecolor=mod_color,
                         edgecolor="white", linewidth=1.5, zorder=2))
    _draw_pin(ax, 0, 0, r_fuel, r_clad_in, r_clad_out)
    lim = edge + 2
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)


def _draw_sphere(ax, params, r_fuel, r_clad_in, r_clad_out, mod_color,
                 refl_mat, refl_thick, refl_color):
    radius = params.get("radius_cm") or 20.0
    if refl_mat and refl_thick:
        ax.add_patch(Circle((0, 0), radius + refl_thick, facecolor=refl_color,
                            edgecolor="white", linewidth=0.5, zorder=1))
    ax.add_patch(Circle((0, 0), radius, facecolor=mod_color,
                        edgecolor="white", linewidth=1.5, zorder=2))
    # scale pin to be visible
    s = radius * 0.15 / max(r_clad_out, 0.01)
    _draw_pin(ax, 0, 0, r_fuel, r_clad_in, r_clad_out, scale=s)
    lim = radius + (refl_thick or 0) + 3
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)


def _draw_plate(ax, params, r_fuel, r_clad_in, r_clad_out, pitch, mod_color,
                refl_mat, refl_thick, refl_color):
    # (#plate-assembly): render the FULL multi-plate assembly, not one
    # slab. Plates repeat in x at the plate pitch (fuel slab + clad, with
    # a water channel between adjacent plates); plate width spans y.
    n_plates = params.get("n_pins") or 1
    plate_width = params.get("plate_width_cm")
    _a = n_plates * pitch                       # assembly width in x
    _y_half = (plate_width / 2) if plate_width else (pitch / 2)
    ext = refl_thick or 0
    # side reflector frames the thin x direction; y is reflective (no
    # y-reflector for a plate assembly).
    if refl_mat and ext and "side" in (params.get("reflector_sides") or ["side"]):
        ax.add_patch(Rectangle((-_a/2 - ext, -_y_half - ext),
                               _a + 2*ext, 2*_y_half + 2*ext,
                               facecolor=refl_color, edgecolor="white",
                               linewidth=0.5, zorder=1))
    # assembly moderator box
    ax.add_patch(Rectangle((-_a/2, -_y_half), _a, 2*_y_half,
                           facecolor=mod_color, edgecolor="white",
                           linewidth=1.5, zorder=2))
    # one plate per pitch cell, centered at x = (-_a/2 + pitch/2) + i*pitch
    x0 = -_a/2 + pitch/2
    for i in range(n_plates):
        cx = x0 + i * pitch
        ax.add_patch(Rectangle((cx - r_clad_out, -_y_half), 2*r_clad_out,
                               2*_y_half, facecolor=C_CLAD,
                               edgecolor="none", zorder=3))
        ax.add_patch(Rectangle((cx - r_fuel, -_y_half), 2*r_fuel,
                               2*_y_half, facecolor=C_FUEL,
                               edgecolor="none", zorder=4))
    lim = _a/2 + ext + 1
    # keep the thin x direction readable by padding y to at least show
    # the assembly; if the plate is very wide vs tall, cap the y view.
    y_lim = max(_y_half + ext + 1, min(lim, _y_half + ext + 1))
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-y_lim, y_lim)


def _draw_legend(ax, moderator, refl_mat, clad_material=None, r_fuel=None,
                 r_clad_in=None, params=None):
    _clad_lbl = {"Zircaloy-4": "Zr-4", "Zirconium": "纯锆", "Zircaloy-2": "Zr-2",
                 "ZIRLO": "ZIRLO", "SS304": "不锈钢SS304", "SS316": "不锈钢SS316",
                 "SiC": "SiC", "Aluminum": "铝", "Magnox": "镁合金"}.get(
        clad_material or "Zircaloy-4", clad_material or "Zr-4")
    _has_gap = r_fuel is not None and r_clad_in is not None and r_fuel < r_clad_in
    handles = [
        mpatches.Patch(color=C_FUEL, label="燃料 (UO2)"),
    ]
    if _has_gap:
        handles.append(mpatches.Patch(color=C_GAP, label="气隙 (He)"))
    handles += [
        mpatches.Patch(color=C_CLAD, label=f"包壳 ({_clad_lbl})"),
        mpatches.Patch(color=_mod_color(moderator), label=f"慢化剂 ({moderator})"),
    ]
    if refl_mat:
        rc = C_REFLECTOR if refl_mat == "H2O" else C_D2O
        handles.append(mpatches.Patch(color=rc, label=f"反射层 ({refl_mat})"))
    if params:
        if params.get("n_burnable_poison"):
            handles.append(mpatches.Patch(color=C_BP, label="可燃毒物 (Gd)"))
        if params.get("n_guide_tubes"):
            handles.append(mpatches.Patch(color=C_GUIDE, label="导向管 (水)"))
        if params.get("n_measurement_tubes"):
            handles.append(mpatches.Patch(color=C_INSTR, label="测量管"))
        n_cr = params.get("n_control_rods")
        if n_cr:
            cr_mat = params.get("control_rod_material") or ""
            handles.append(mpatches.Patch(color=C_CONTROL,
                                          label=f"控制棒 ({cr_mat})"))
    leg = ax.legend(handles=handles, loc="upper left", fontsize=8,
                    framealpha=0.8, facecolor="#2a2a4a", edgecolor="#555",
                    labelcolor=C_TEXT)
    return leg


def _draw_param_box(ax, params):
    lines = []
    enr = params.get("enrichment")
    if enr:
        lines.append(f"富集度: {enr*100:.2f}%")
    pitch = params.get("pitch_cm")
    if pitch:
        lines.append(f"栅距: {pitch:.2f} cm")
    temp = params.get("temp_K")
    if temp:
        lines.append(f"温度: {temp:.0f} K")
    n = params.get("n_pins")
    if params.get("geometry_type") == "plate":
        if n and n > 1:
            lines.append(f"板数: {n}")
        _rf = params.get("r_fuel_cm")
        if _rf is not None:
            lines.append(f"燃料板厚: {_rf*2:.2f} cm")
        _pw = params.get("plate_width_cm")
        if _pw is not None:
            lines.append(f"板宽: {_pw:.1f} cm")
    elif n and n > 1:
        lines.append(f"棒数: {n}")
        _lsize0 = params.get("lattice_size")
        if not _lsize0:
            _lat = params.get('lattice_type', 'hex')
            lines.append(f"栅格: {'六角' if _lat=='hex' else '方形' if _lat=='square' else _lat}")
    d2o = params.get("d2o_fraction")
    if d2o is not None:
        lines.append(f"D2O占比: {d2o*100:.0f}%")
    height = params.get("height_cm")
    if height:
        lines.append(f"堆高: {height:.0f} cm")
    lsize = params.get("lattice_size")
    if lsize:
        lines.append(f"栅格: {lsize}x{lsize}方形")
    n_guide = params.get("n_guide_tubes")
    if n_guide:
        lines.append(f"导向管: {n_guide}")
    n_cr = params.get("n_control_rods")
    if n_cr:
        cr_mat = params.get("control_rod_material") or ""
        lines.append(f"控制棒: {n_cr} {cr_mat}")
    n_bp = params.get("n_burnable_poison")
    if n_bp:
        gd = params.get("gd2o3_wt_pct")
        lines.append(f"可燃毒物: {n_bp}" + (f" (Gd2O3 {gd:.0f}%)" if gd else ""))
    boron = params.get("boron_ppm")
    if boron is not None:
        lines.append(f"硼: {boron:.0f} ppm")
    pressure = params.get("pressure_MPa")
    if pressure:
        lines.append(f"压力: {pressure:.1f} MPa")
    fd = params.get("fuel_density")
    if fd:
        td = params.get("fuel_td_pct")
        lines.append(f"燃料密度: {fd:.2f} g/cm3" + (f" ({td:.0f}%TD)" if td else ""))
    crho = params.get("clad_density")
    if crho:
        lines.append(f"包壳密度: {crho:.2f} g/cm3")
    mod_rho = params.get("moderator_density_explicit")
    if mod_rho:
        lines.append(f"慢化剂密度: {mod_rho:.3f} g/cm3")
    refl = params.get("reflector_material")
    if refl:
        sides = params.get("reflector_sides") or []
        _side_map = {"side": "侧向", "bottom": "底部", "top": "顶部"}
        _sides_cn = ",".join(_side_map.get(x, x) for x in sides) if sides else "全包"
        lines.append(f"反射层: {refl} {refl_thick_str(params)} {_sides_cn}")
    if not lines:
        return
    text = "\n".join(lines)
    ax.text(0.98, 0.02, text, transform=ax.transAxes, fontsize=8,
            color=C_TEXT, verticalalignment="bottom", horizontalalignment="right",
            bbox=dict(boxstyle="round,pad=0.4", facecolor="#2a2a4a",
                      edgecolor="#555", alpha=0.85), family="Microsoft YaHei")


def refl_thick_str(params):
    t = params.get("reflector_thickness_cm")
    return f"{t:.0f}cm" if t else ""


if __name__ == "__main__":
    import sys, json
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
    from param_parser import parse
    q = sys.argv[1] if len(sys.argv) > 1 else "19根燃料棒三角栅格，重水占比70%混合慢化，富集度90%UO2，栅距8.32cm，温度293K，堆高50cm，底部水反射层30cm"
    p = parse(q)
    out = sys.argv[2] if len(sys.argv) > 2 else "test_config.png"
    visualize(p, out)
    print("saved:", out)
