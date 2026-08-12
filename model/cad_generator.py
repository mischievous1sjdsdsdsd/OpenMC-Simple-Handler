# -*- coding: utf-8 -*-
"""cad_generator.py -- engineering-usable CAD export for the parsed reactor config.

The 2-D schematic (config_visualizer.py) is illustrative only.  This module emits
*dimensionally faithful* CAD geometry -- the same pin radii, pitch, lattice
layout, reflector thickness and axial height the simulator actually builds -- in
three portable formats, all pure-stdlib (no OpenMC / no CAD library needed):

  * STL  (binary)        -- watertight triangulated solids; import into any CAD
                            tool (FreeCAD / Fusion / SolidWorks / Blender).
  * SCAD (parametric)    -- OpenSCAD source; human-readable, fully editable, a
                            living spec of the geometry.
  * DXF  (R12)           -- 2-D cross-section (top view); the engineering drawing
                            layer, dimensioned, for reports / 2-D CAD.

All three reuse the geometry the pipeline builds: single pin-cell (square/hex),
multi-pin hex lattice, square assembly (with the same guide/control/poison pin
map as script_generator._assembly_pin_map), plate, sphere, and the reflector
shell.  Dimensions are real centimetres.

Output is cached by a geometry signature so the same configuration returns the
existing file instead of regenerating (the second request hits).  The image
schematic gets the same caching so repeated identical requests skip matplotlib.
"""
import json
import math
import os
import struct
import hashlib
from pathlib import Path

try:
    from script_generator import _assembly_pin_map, _count_fuel_and_gd_pins
except Exception:
    _assembly_pin_map = None
    _count_fuel_and_gd_pins = None

MODEL_DIR = Path(__file__).resolve().parent

# ---- default PWR pin dimensions (match config_visualizer / script_generator) ----
DEFAULT_R_FUEL = 0.4096
DEFAULT_R_CLAD_IN = 0.418
DEFAULT_R_CLAD_OUT = 0.475
DEFAULT_PITCH = 1.26
# wall thickness (cm) of the hollow moderator tank shell in exported CAD so
# pins stay visible in depth-tested 3-D viewers (WebGL STL view, FreeCAD...)
TANK_WALL = 0.2


# --------------------------------------------------------------------------- #
#  Geometry signature + cache
# --------------------------------------------------------------------------- #
def geom_sig(params):
    """Stable signature of the geometry-bearing subset of params.

    Only fields that change the *geometry* (not labels / temperatures / density)
    enter the hash, so two queries with the same geometry but different
    enrichment/temperature share a CAD file -- the cross-section is identical.
    """
    keys = ("geometry_type", "lattice_type", "lattice_size", "n_pins",
            "pitch_cm", "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm",
            "height_cm", "radius_cm", "reflector_material",
            "reflector_thickness_cm", "reflector_sides",
            "n_guide_tubes", "n_control_rods", "control_rod_material",
            "n_burnable_poison", "n_measurement_tubes", "gd2o3_wt_pct",
            "plate_width_cm")
    parts = []
    for k in keys:
        v = params.get(k)
        if v is None:
            continue
        if isinstance(v, float):
            v = round(v, 5)
        if isinstance(v, list):
            v = sorted(str(x) for x in v)
        parts.append("%s=%s" % (k, v))
    blob = "|".join(parts)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def _out_dir():
    d = MODEL_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def cached_path(sig, ext):
    return _out_dir() / ("%s.%s" % (sig, ext))


def get_or_build(sig, ext, builder):
    """Return (path, hit_bool).  builder(path) runs only on a miss."""
    p = cached_path(sig, ext)
    if p.exists() and p.stat().st_size > 0:
        return p, True
    builder(p)
    return p, False


# --------------------------------------------------------------------------- #
#  STL mesh primitives (binary, little-endian, watertight enough for CAD import)
# --------------------------------------------------------------------------- #
def _norm(a, b, c):
    nx = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
    ny = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])
    nz = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-12:
        return (0.0, 0.0, 0.0)
    return (nx / L, ny / L, nz / L)


def _cyl(z_lo, z_hi, r, cx=0.0, cy=0.0, nseg=48):
    """Triangle list (outward normals) for a closed finite cylinder."""
    tris = []
    ang = [2 * math.pi * i / nseg for i in range(nseg)]
    pts = [(cx + r * math.cos(a), cy + r * math.sin(a)) for a in ang]
    bl, tl = [(x, y, z_lo) for (x, y) in pts], [(x, y, z_hi) for (x, y) in pts]
    for i in range(nseg):
        j = (i + 1) % nseg
        tris.append((tl[i], bl[i], bl[j]))   # side (CCW from outside)
        tris.append((tl[i], bl[j], tl[j]))
    # bottom + top caps
    bc, tc = (cx, cy, z_lo), (cx, cy, z_hi)
    for i in range(nseg):
        j = (i + 1) % nseg
        tris.append((bc, bl[i], bl[j]))      # bottom (normal -Z)
        tris.append((tc, tl[j], tl[i]))      # top    (normal +Z)
    return tris


def _hex_prism(z_lo, z_hi, edge, cx=0.0, cy=0.0):
    """Closed hexagonal prism (flat-top orientation, matches OpenMC HexagonalPrism)."""
    pts = []
    for i in range(6):
        ang = math.radians(60 * i)
        pts.append((cx + edge * math.cos(ang), cy + edge * math.sin(ang)))
    bl = [(x, y, z_lo) for (x, y) in pts]
    tl = [(x, y, z_hi) for (x, y) in pts]
    tris = []
    for i in range(6):
        j = (i + 1) % 6
        tris.append((tl[i], bl[i], bl[j]))
        tris.append((tl[i], bl[j], tl[j]))
    bc, tc = (cx, cy, z_lo), (cx, cy, z_hi)
    for i in range(6):
        j = (i + 1) % 6
        tris.append((bc, bl[i], bl[j]))
        tris.append((tc, tl[j], tl[i]))
    return tris


def _box(x0, x1, y0, y1, z0, z1):
    """Axis-aligned box (12 triangles)."""
    V = {
        "blf": (x0, y0, z0), "brf": (x1, y0, z0),
        "blb": (x0, y1, z0), "brb": (x1, y1, z0),
        "tlf": (x0, y0, z1), "trf": (x1, y0, z1),
        "tlb": (x0, y1, z1), "trb": (x1, y1, z1),
    }
    f = [
        ("blf", "brf", "brb", "blb"),  # bottom
        ("tlf", "tlb", "trb", "trf"),  # top
        ("blf", "blb", "tlb", "tlf"),  # -X
        ("brf", "trf", "trb", "brb"),  # +X
        ("blf", "tlf", "trf", "brf"),  # -Y
        ("blb", "brb", "trb", "tlb"),  # +Y
    ]
    tris = []
    for (a, b, c, d) in f:
        tris.append((V[a], V[b], V[c]))
        tris.append((V[a], V[c], V[d]))
    return tris


def _sphere(cx, cy, cz, r, nlat=16, nlon=24):
    tris = []
    for i in range(nlat):
        t0 = math.pi * i / nlat - math.pi / 2
        t1 = math.pi * (i + 1) / nlat - math.pi / 2
        for j in range(nlon):
            p0 = 2 * math.pi * j / nlon
            p1 = 2 * math.pi * (j + 1) / nlon
            def P(t, p):
                return (cx + r * math.cos(t) * math.cos(p),
                        cy + r * math.cos(t) * math.sin(p),
                        cz + r * math.sin(t))
            a, b = P(t0, p0), P(t1, p0)
            c, d = P(t1, p1), P(t0, p1)
            tris.append((a, b, c))
            tris.append((a, c, d))
    return tris


def _ring_annulus_extruded(z_lo, z_hi, r_in, r_out, cx=0.0, cy=0.0, nseg=64):
    """Annular prism (extruded ring) -- reflector shell around a pin-cell/assembly."""
    tris = []
    ang = [2 * math.pi * i / nseg for i in range(nseg)]
    Po = [(cx + r_out * math.cos(a), cy + r_out * math.sin(a)) for a in ang]
    Pi = [(cx + r_in * math.cos(a), cy + r_in * math.sin(a)) for a in ang]
    blo = [(x, y, z_lo) for (x, y) in Po]
    tlo = [(x, y, z_hi) for (x, y) in Po]
    bli = [(x, y, z_lo) for (x, y) in Pi]
    tli = [(x, y, z_hi) for (x, y) in Pi]
    for i in range(nseg):
        j = (i + 1) % nseg
        # outer side (+outward), inner side (-outward)
        tris.append((tlo[i], blo[i], blo[j]))
        tris.append((tlo[i], blo[j], tlo[j]))
        tris.append((tli[i], bli[j], bli[i]))
        tris.append((tli[i], tli[j], bli[j]))
        # top + bottom annulus rings
        tris.append((tlo[i], tlo[j], tli[j]))
        tris.append((tlo[i], tli[j], tli[i]))
        tris.append((blo[i], bli[i], bli[j]))
        tris.append((blo[i], bli[j], blo[j]))
    return tris



def _hex_pts(edge, cx=0.0, cy=0.0):
    """Six vertices of a hexagon with circumradius edge (flat-top
    orientation, matches OpenMC HexagonalPrism edge_length semantics)."""
    return [(cx + edge * math.cos(math.radians(60 * i)),
             cy + edge * math.sin(math.radians(60 * i)))
            for i in range(6)]


def _hex_annulus_extruded(z_lo, z_hi, edge_in, edge_out, cx=0.0, cy=0.0):
    """Hexagonal ring prism (outer hex minus inner hex) -- moderator tank
    shell / side reflector around a hex lattice or hex pin-cell."""
    Po = _hex_pts(edge_out, cx, cy)
    Pi = _hex_pts(edge_in, cx, cy)
    blo = [(x, y, z_lo) for (x, y) in Po]
    tlo = [(x, y, z_hi) for (x, y) in Po]
    bli = [(x, y, z_lo) for (x, y) in Pi]
    tli = [(x, y, z_hi) for (x, y) in Pi]
    tris = []
    for i in range(6):
        j = (i + 1) % 6
        tris.append((tlo[i], blo[i], blo[j]))
        tris.append((tlo[i], blo[j], tlo[j]))
        tris.append((tli[i], bli[j], bli[i]))
        tris.append((tli[i], tli[j], bli[j]))
        tris.append((tlo[i], tlo[j], tli[j]))
        tris.append((tlo[i], tli[j], tli[i]))
        tris.append((blo[i], bli[i], bli[j]))
        tris.append((blo[i], bli[j], blo[j]))
    return tris


def _box_annulus_extruded(z_lo, z_hi, half_in, half_out):
    """Square ring prism (outer box minus inner box) -- moderator tank shell
    / side reflector around a square pin-cell or square assembly."""
    Po = [(half_out, half_out), (half_out, -half_out),
          (-half_out, -half_out), (-half_out, half_out)]
    Pi = [(half_in, half_in), (half_in, -half_in),
          (-half_in, -half_in), (-half_in, half_in)]
    blo = [(x, y, z_lo) for (x, y) in Po]
    tlo = [(x, y, z_hi) for (x, y) in Po]
    bli = [(x, y, z_lo) for (x, y) in Pi]
    tli = [(x, y, z_hi) for (x, y) in Pi]
    tris = []
    for i in range(4):
        j = (i + 1) % 4
        tris.append((tlo[i], blo[i], blo[j]))
        tris.append((tlo[i], blo[j], tlo[j]))
        tris.append((tli[i], bli[j], bli[i]))
        tris.append((tli[i], tli[j], bli[j]))
        tris.append((tlo[i], tlo[j], tli[j]))
        tris.append((tlo[i], tli[j], tli[i]))
        tris.append((blo[i], bli[i], bli[j]))
        tris.append((blo[i], bli[j], blo[j]))
    return tris


def _write_stl(path, tris, name="reactor"):
    """Write a binary STL (80-byte header + uint32 count + 50 B/triangle)."""
    buf = bytearray()
    hdr = name.encode("ascii", "replace")[:80]
    buf += hdr + b"\x00" * (80 - len(hdr))
    buf += struct.pack("<I", len(tris))
    for (a, b, c) in tris:
        n = _norm(a, b, c)
        buf += struct.pack("<3f", *n)
        buf += struct.pack("<3f", *a)
        buf += struct.pack("<3f", *b)
        buf += struct.pack("<3f", *c)
        buf += b"\x00\x00"
    with open(path, "wb") as f:
        f.write(buf)

# --------------------------------------------------------------------------- #
#  Geometry layout helpers (mirror config_visualizer / geometry_spec exactly)
# --------------------------------------------------------------------------- #
def _hex_rings_for_n(n):
    r = 0
    while 1 + 3 * r * (r + 1) < n:
        r += 1
    return r


def _hex_positions(n_rings, pitch):
    """Axial-coordinate hex positions (flat-top grid, matches OpenMC HexLattice)."""
    positions = [(0.0, 0.0)]
    dirs = [(0, 1), (-1, 1), (-1, 0), (0, -1), (1, -1), (1, 0)]
    for ring in range(1, n_rings + 1):
        q, r = ring, -ring
        for side in range(6):
            for _ in range(ring):
                x = pitch * (q + r / 2.0)
                y = pitch * (math.sqrt(3) / 2.0 * r)
                positions.append((x, y))
                q += dirs[side][0]
                r += dirs[side][1]
    return positions


def _resolve_dims(params):
    """Resolve fuel/clad radii, defaulting each to the same canonical PWR
    values script_generator uses (r_fuel 0.4096 / clad_in 0.418 / clad_out
    0.475) whenever the parsed config omits it -- for ANY geometry type, so a
    17x17 lattice is not drawn with clad == fuel radius."""
    rf = params.get("r_fuel_cm")
    ri = params.get("r_clad_in_cm")
    ro = params.get("r_clad_out_cm")
    if rf is None:
        rf = DEFAULT_R_FUEL
    if ri is None:
        ri = DEFAULT_R_CLAD_IN
    if ro is None:
        ro = DEFAULT_R_CLAD_OUT
    return rf, ri, ro


def _guide_radii(params, r_clad_out):
    """Guide-tube / control-rod radii matching script_generator's assembly
    build: gt_ir = r_clad_out (default), gt_or = gt_ir + 0.02,
    cr_or = gt_or * 0.98.  Parsed guide-tube dims win when present."""
    gt_in = params.get("guide_tube_inner_cm")
    gt_out = params.get("guide_tube_outer_cm")
    gt_ir = float(gt_in) if gt_in else r_clad_out
    gt_or = float(gt_out) if gt_out else (gt_ir + 0.02)
    gt_or = max(gt_or, gt_ir + 0.01)
    cr_or = gt_or * 0.98
    return gt_or, cr_or


def _axial_extent(params):
    """Half-height for the modelled cylinder/slab.  Infinite (reflective) -> 50 cm
    representative extent so the STL is bounded; SCAD notes it as infinite."""
    h = params.get("height_cm")
    if h is not None and h > 0:
        return h / 2.0, h, False
    return 50.0, 100.0, True   # representative


def _reflector_info(params):
    mat = params.get("reflector_material")
    if not mat:
        return None
    thk = params.get("reflector_thickness_cm") or 30.0
    sides = params.get("reflector_sides") or ["side", "bottom", "top"]
    return {"material": mat, "thickness": float(thk), "sides": sides}


def _hex_tank_edge(n_rings, pitch, r_clad_out):
    return n_rings * pitch + r_clad_out + 0.5 * pitch
def _pin_at(pinmap, r, cc, N):
    """Safe pin-symbol accessor: pinmap may be list-of-lists, flat list, or str."""
    if pinmap is None:
        return "F"
    if isinstance(pinmap, str):
        return pinmap[r * N + cc] if r * N + cc < len(pinmap) else "F"
    try:
        row = pinmap[r]
        if isinstance(row, str):
            return row[cc] if cc < len(row) else "F"
        return row[cc]
    except (IndexError, TypeError):
        return "F"
# --------------------------------------------------------------------------- #
#  STL builder -- dispatch by geometry, accumulate triangle soup
# --------------------------------------------------------------------------- #
def build_stl_tris(params):
    """Return (tris, metadata_dict) for the parsed config."""
    rf, ri, ro = _resolve_dims(params)
    geo = params.get("geometry_type", "square")
    lat = params.get("lattice_type") or ("hex" if geo == "hex" else "square")
    pitch = params.get("pitch_cm") or DEFAULT_PITCH
    zh, height_full, inf_z = _axial_extent(params)
    z_lo, z_hi = -zh, zh
    refl = _reflector_info(params)
    tris = []
    foot = None
    meta = {"geometry_type": geo, "lattice_type": lat,
            "r_fuel_cm": rf, "r_clad_in_cm": ri, "r_clad_out_cm": ro,
            "pitch_cm": pitch, "height_cm": params.get("height_cm"),
            "height_note": "infinite(reflective); modelled as 100cm" if inf_z else None,
            "reflector": refl, "components": []}

    def add_pin(cx, cy):
        tris.extend(_cyl(z_lo, z_hi, ro, cx, cy, nseg=32))   # clad outer
        # gap + fuel as nested cylinders (visible in a section view)
        tris.extend(_cyl(z_lo, z_hi, ri, cx, cy, nseg=32))
        tris.extend(_cyl(z_lo, z_hi, rf, cx, cy, nseg=32))

    if geo == "sphere":
        rad = params.get("radius_cm") or rf
        tris.extend(_sphere(0, 0, 0, rad))
        # the whole ball is fuel: report its radius as the fuel radius so the
        # 3-D viewer's fuel colour band covers the entire sphere surface.
        meta["r_fuel_cm"] = rad
        meta["components"].append({"type": "fuel_sphere", "r_cm": rad})
        # side reflector shell (if any)
        if refl and "side" in refl["sides"]:
            tris.extend(_ring_annulus_extruded(z_lo, z_hi, rad,
                         rad + refl["thickness"], nseg=64))
            meta["components"].append(
                {"type": "reflector_shell", "r_in": rad,
                 "r_out": rad + refl["thickness"],
                 "material": refl["material"]})

    elif geo == "plate":
        # fuel slab half-thickness = r_fuel; pitch is the plate-to-plate spacing.
        n = params.get("n_pins") or 1
        pw = params.get("plate_width_cm") or 10.0
        for k in range(n):
            cx = -((n - 1) * pitch) / 2.0 + k * pitch
            # fuel slab
            tris.extend(_box(cx - rf, cx + rf, -pw / 2, pw / 2, z_lo, z_hi))
            # clad sheath (thin)
            t = 0.02
            tris.extend(_box(cx - rf - t, cx + rf + t, -pw / 2 - t,
                             pw / 2 + t, z_lo, z_hi))
        foot = {"kind": "box",
                "half": max(pw / 2.0 + 0.02,
                            ((n - 1) * pitch) / 2.0 + rf + 0.02)}
        meta["components"].append(
            {"type": "plate", "n_plates": n, "half_thickness_cm": rf,
             "plate_width_cm": pw, "pitch_cm": pitch})

    elif geo in ("lattice", "hex") and (params.get("n_pins") or 1) > 1 \
            and lat == "hex":
        n_pins = params.get("n_pins") or 7
        nr = _hex_rings_for_n(n_pins)
        positions = _hex_positions(nr, pitch)[:n_pins]
        for (cx, cy) in positions:
            add_pin(cx, cy)
        # hex tank (boundary) -- hollow shell so pins stay visible in the
        # 3-D view (viewer renders with depth test).
        edge = _hex_tank_edge(nr, pitch, ro)
        tris.extend(_hex_annulus_extruded(z_lo, z_hi, edge - TANK_WALL, edge))
        foot = {"kind": "hex", "edge": edge}
        if refl and "side" in refl["sides"]:
            tris.extend(_hex_annulus_extruded(
                z_lo, z_hi, edge, edge + refl["thickness"]))
            meta["components"].append(
                {"type": "reflector_shell", "r_in": edge,
                 "r_out": edge + refl["thickness"],
                 "material": refl["material"]})
        meta["components"].append(
            {"type": "hex_lattice", "n_pins": n_pins, "n_rings": nr,
             "pin_positions": positions, "tank_edge_cm": edge})

    elif geo == "lattice" and lat == "square" and \
            (params.get("lattice_size") or 0) >= 2:
        # square assembly with guide/control/poison/instrument pin map
        N = params.get("lattice_size") or 17
        pinmap = None
        if _assembly_pin_map is not None:
            n_guide = params.get("n_guide_tubes")
            n_instr = params.get("n_measurement_tubes")
            n_cr = params.get("n_control_rods")
            n_bp = params.get("n_burnable_poison")
            pinmap = _assembly_pin_map(N, n_guide, n_instr, n_cr, n_bp)
        half = (N - 1) * pitch / 2.0
        gt_or, cr_or = _guide_radii(params, ro)
        counts = {}
        for r in range(N):
            for cc in range(N):
                sym = _pin_at(pinmap, r, cc, N)
                cx = -half + cc * pitch
                cy = -half + r * pitch
                counts[sym] = counts.get(sym, 0) + 1
                if sym in ("C",):            # control rod (absorber, no fuel)
                    tris.extend(_cyl(z_lo, z_hi, cr_or, cx, cy, nseg=24))
                elif sym in ("T", "I"):      # guide / instrument tube (water)
                    tris.extend(_cyl(z_lo, z_hi, gt_or, cx, cy, nseg=24))
                else:                        # F / G fuel pin
                    add_pin(cx, cy)
        a = N * pitch / 2.0                  # assembly box
        tris.extend(_box_annulus_extruded(z_lo, z_hi, a - TANK_WALL, a))
        foot = {"kind": "box", "half": a}
        if refl and "side" in refl["sides"]:
            tris.extend(_box_annulus_extruded(
                z_lo, z_hi, a, a + refl["thickness"]))
            meta["components"].append(
                {"type": "reflector_shell", "r_in": a,
                 "r_out": a + refl["thickness"],
                 "material": refl["material"]})
        meta["components"].append(
            {"type": "square_assembly", "lattice_size": N, "pitch_cm": pitch,
             "pin_map": pinmap, "pin_counts": counts,
             "assembly_half_width_cm": a})

    elif geo == "hex":
        # single hex pin-cell
        add_pin(0, 0)
        edge = pitch
        tris.extend(_hex_annulus_extruded(z_lo, z_hi, edge - TANK_WALL, edge))
        foot = {"kind": "hex", "edge": edge}
        if refl and "side" in refl["sides"]:
            tris.extend(_hex_annulus_extruded(
                z_lo, z_hi, edge, edge + refl["thickness"]))
            meta["components"].append(
                {"type": "reflector_shell", "r_in": edge,
                 "r_out": edge + refl["thickness"],
                 "material": refl["material"]})
        meta["components"].append(
            {"type": "hex_pin_cell", "tank_edge_cm": edge})

    else:
        # single square pin-cell (the default)
        add_pin(0, 0)
        a = pitch / 2.0
        tris.extend(_box_annulus_extruded(z_lo, z_hi, a - TANK_WALL, a))
        foot = {"kind": "box", "half": a}
        if refl and "side" in refl["sides"]:
            tris.extend(_box_annulus_extruded(
                z_lo, z_hi, a, a + refl["thickness"]))
            meta["components"].append(
                {"type": "reflector_shell", "r_in": a,
                 "r_out": a + refl["thickness"],
                 "material": refl["material"]})
        meta["components"].append(
            {"type": "square_pin_cell", "pitch_cm": pitch})

    # axial reflectors (top/bottom slabs) bounded by the model footprint,
    # mirroring the OpenMC cells (e.g. +_rzbot & -zmin & -_rtank).  The old
    # code rendered these as unbounded +/-999 boxes.
    if refl and height_full and foot is not None:
        thk = refl["thickness"]
        if "bottom" in refl["sides"]:
            if foot["kind"] == "hex":
                tris.extend(_hex_prism(z_lo - thk, z_lo, foot["edge"] + thk))
            else:
                tris.extend(_box(-foot["half"] - thk, foot["half"] + thk,
                                 -foot["half"] - thk, foot["half"] + thk,
                                 z_lo - thk, z_lo))
            meta["components"].append(
                {"type": "bottom_reflector", "thickness_cm": thk,
                 "material": refl["material"]})
        if "top" in refl["sides"]:
            if foot["kind"] == "hex":
                tris.extend(_hex_prism(z_hi, z_hi + thk, foot["edge"] + thk))
            else:
                tris.extend(_box(-foot["half"] - thk, foot["half"] + thk,
                                 -foot["half"] - thk, foot["half"] + thk,
                                 z_hi, z_hi + thk))
            meta["components"].append(
                {"type": "top_reflector", "thickness_cm": thk,
                 "material": refl["material"]})
    return tris, meta


def build_stl(params, path):
    tris, meta = build_stl_tris(params)
    _write_stl(path, tris, name="openmc_smart_reactor")
    return meta

# --------------------------------------------------------------------------- #
#  SCAD builder -- parametric OpenSCAD source (human-readable living spec)
# --------------------------------------------------------------------------- #
def build_scad(params, path):
    rf, ri, ro = _resolve_dims(params)
    geo = params.get("geometry_type", "square")
    lat = params.get("lattice_type") or ("hex" if geo == "hex" else "square")
    pitch = params.get("pitch_cm") or DEFAULT_PITCH
    zh, height_full, inf_z = _axial_extent(params)
    refl = _reflector_info(params)
    L = []
    L.append("// OpenMC Smart Simulator -- parametric CAD model (OpenSCAD)")
    L.append("// All dimensions in centimetres. Generated from parsed params.")
    L.append("// This is the SAME geometry the OpenMC script builds.")
    L.append("$fn = 48;")
    L.append("r_fuel = %.4f;       // fuel pellet/fill radius" % rf)
    L.append("r_clad_in = %.4f;    // clad inner radius" % ri)
    L.append("r_clad_out = %.4f;   // clad outer radius" % ro)
    L.append("pitch = %.4f;        // lattice pitch" % pitch)
    if height_full:
        L.append("H = %.4f;         // active height" % height_full)
    else:
        L.append("H = 100;          // infinite(reflective); modelled extent")
    L.append("")
    L.append("module pin() {")
    L.append("  translate([0,0,-H/2]) {")
    L.append("    cylinder(h=H, r=r_fuel);")
    L.append("    difference() {")
    L.append("      cylinder(h=H, r=r_clad_out);")
    L.append("      cylinder(h=H, r=r_clad_in);")
    L.append("    }")
    L.append("  }")
    L.append("}")

    def refl_comment():
        if refl:
            L.append("// reflector: %s %.1fcm sides=%s" % (
                refl["material"], refl["thickness"], ",".join(refl["sides"])))
    refl_comment()

    if geo == "sphere":
        rad = params.get("radius_cm") or rf
        L.append("R_core = %.4f;" % rad)
        L.append("sphere(R_core);")
    elif geo == "plate":
        n = params.get("n_pins") or 1
        pw = params.get("plate_width_cm") or 10.0
        L.append("n_plates = %d;" % n)
        L.append("plate_width = %.4f;" % pw)
        L.append("for (k = [0:n_plates-1])")
        L.append("  translate([-(n_plates-1)*pitch/2 + k*pitch, 0, 0])")
        L.append("    cube([2*r_fuel, plate_width, H], center=true);")
    elif geo in ("lattice", "hex") and (params.get("n_pins") or 1) > 1 \
            and lat == "hex":
        n_pins = params.get("n_pins") or 7
        nr = _hex_rings_for_n(n_pins)
        positions = _hex_positions(nr, pitch)[:n_pins]
        edge = _hex_tank_edge(nr, pitch, ro)
        L.append("n_rings = %d; n_pins = %d;" % (nr, n_pins))
        L.append("tank_edge = %.4f;" % edge)
        L.append("module hex_tank(edge, h, wall) {")
        L.append("  translate([0,0,-h/2])")
        L.append("    difference() {")
        L.append("      cylinder(h=h, r=edge, $fn=6);")
        L.append("      cylinder(h=h+2*wall, r=edge-wall, $fn=6);")
        L.append("    }")
        L.append("}")
        for (cx, cy) in positions:
            L.append("translate([%.4f, %.4f, 0]) pin();" % (cx, cy))
        L.append("hex_tank(tank_edge, H, 0.2);")
        if refl and "side" in refl["sides"]:
            thk = refl["thickness"]
            L.append("module refl_side() { translate([0,0,-H/2])")
            L.append("  difference() {")
            L.append("    cylinder(h=H, r=tank_edge+%.4f, $fn=6);" % thk)
            L.append("    cylinder(h=H, r=tank_edge, $fn=6);")
            L.append("  } }")
            L.append("refl_side();")
        if refl and "bottom" in refl["sides"]:
            thk = refl["thickness"]
            L.append("module refl_bottom() { translate([0,0,-H/2-%.4f])" % thk)
            L.append("  cylinder(h=%.4f, r=tank_edge+%.4f, $fn=6); }" % (thk, thk))
            L.append("refl_bottom();")
        if refl and "top" in refl["sides"]:
            thk = refl["thickness"]
            L.append("module refl_top() { translate([0,0,H/2])")
            L.append("  cylinder(h=%.4f, r=tank_edge+%.4f, $fn=6); }" % (thk, thk))
            L.append("refl_top();")
    elif geo == "lattice" and lat == "square" and \
            (params.get("lattice_size") or 0) >= 2:
        N = params.get("lattice_size") or 17
        gt_or, cr_or = _guide_radii(params, ro)
        pinmap = None
        if _assembly_pin_map is not None:
            pinmap = _assembly_pin_map(N, params.get("n_guide_tubes"),
                params.get("n_measurement_tubes"),
                params.get("n_control_rods"), params.get("n_burnable_poison"))
        L.append("N = %d;" % N)
        L.append("a = N*pitch/2;")
        L.append("// pin map: F=fuel, G=Gd poison fuel, T=guide tube, "
                 "I=instrument, C=control rod")
        L.append("module guide() { translate([0,0,-H/2]) cylinder(h=H, r=%.4f); }" % gt_or)
        L.append("module control() { translate([0,0,-H/2]) cylinder(h=H, r=%.4f); }" % cr_or)
        half = (N - 1) * pitch / 2.0
        for r in range(N):
            for cc in range(N):
                sym = _pin_at(pinmap, r, cc, N)
                cx = -half + cc * pitch
                cy = -half + r * pitch
                if sym in ("C",):
                    L.append("translate([%.4f, %.4f, 0]) control();  // C" % (cx, cy))
                elif sym in ("T", "I"):
                    L.append("translate([%.4f, %.4f, 0]) guide();  // %s" % (cx, cy, sym))
                else:
                    L.append("translate([%.4f, %.4f, 0]) pin();  // %s" % (cx, cy, sym))
        L.append("module tank_box(a, h, wall) { translate([0,0,-h/2]")
        L.append("  difference() { cube([2*a, 2*a, h], center=true);")
        L.append("    cube([2*(a-wall), 2*(a-wall), h+2*wall], center=true); } }")
        L.append("tank_box(a, H, 0.2);")
    elif geo == "hex":
        L.append("module hex_tank(edge, h, wall) { translate([0,0,-h/2])")
        L.append("  difference() { cylinder(h=h, r=edge, $fn=6);")
        L.append("    cylinder(h=h+2*wall, r=edge-wall, $fn=6); } }")
        L.append("hex_tank(pitch, H, 0.2);")
        L.append("pin();")
    else:
        L.append("a = pitch/2;")
        L.append("module tank_box(a, h, wall) { translate([0,0,-h/2]")
        L.append("  difference() { cube([2*a, 2*a, h], center=true);")
        L.append("    cube([2*(a-wall), 2*(a-wall), h+2*wall], center=true); } }")
        L.append("tank_box(a, H, 0.2);")
        L.append("pin();")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


# --------------------------------------------------------------------------- #
#  DXF builder -- 2-D top-view cross-section (AutoCAD R12)
# --------------------------------------------------------------------------- #
def _dxf_pairs(code, value):
    return "%3d\n%s\n" % (code, value)


def build_dxf(params, path):
    rf, ri, ro = _resolve_dims(params)
    geo = params.get("geometry_type", "square")
    lat = params.get("lattice_type") or ("hex" if geo == "hex" else "square")
    pitch = params.get("pitch_cm") or DEFAULT_PITCH
    refl = _reflector_info(params)
    ents = []   # list of (layer, polyline_points)

    def circle(layer, cx, cy, r, nseg=48):
        pts = [(cx + r * math.cos(2 * math.pi * i / nseg),
                cy + r * math.sin(2 * math.pi * i / nseg))
               for i in range(nseg)]
        ents.append((layer, pts))

    def polygon(layer, pts):
        ents.append((layer, pts))

    if geo == "sphere":
        circle("FUEL", 0, 0, params.get("radius_cm") or rf)
        if refl and "side" in refl["sides"]:
            circle("REFLECTOR", 0, 0,
                   (params.get("radius_cm") or rf) + refl["thickness"])
    elif geo == "plate":
        n = params.get("n_pins") or 1
        pw = params.get("plate_width_cm") or 10.0
        for k in range(n):
            cx = -((n - 1) * pitch) / 2.0 + k * pitch
            polygon("FUEL", [(cx - rf, -pw / 2), (cx + rf, -pw / 2),
                              (cx + rf, pw / 2), (cx - rf, pw / 2)])
    elif geo in ("lattice", "hex") and (params.get("n_pins") or 1) > 1 \
            and lat == "hex":
        n_pins = params.get("n_pins") or 7
        nr = _hex_rings_for_n(n_pins)
        for (cx, cy) in _hex_positions(nr, pitch)[:n_pins]:
            circle("CLAD", cx, cy, ro)
            circle("FUEL", cx, cy, rf)
        edge = _hex_tank_edge(nr, pitch, ro)
        ang = [math.radians(60 * i) for i in range(6)]
        polygon("TANK", [(edge * math.cos(a), edge * math.sin(a)) for a in ang])
        if refl and "side" in refl["sides"]:
            oedge = edge + refl["thickness"]
            polygon("REFLECTOR", [(oedge * math.cos(a), oedge * math.sin(a))
                                   for a in ang])
    elif geo == "lattice" and lat == "square" and \
            (params.get("lattice_size") or 0) >= 2:
        N = params.get("lattice_size") or 17
        pinmap = None
        if _assembly_pin_map is not None:
            pinmap = _assembly_pin_map(N, params.get("n_guide_tubes"),
                params.get("n_measurement_tubes"),
                params.get("n_control_rods"), params.get("n_burnable_poison"))
        half = (N - 1) * pitch / 2.0
        gt_or, cr_or = _guide_radii(params, ro)
        for r in range(N):
            for cc in range(N):
                sym = _pin_at(pinmap, r, cc, N)
                cx = -half + cc * pitch
                cy = -half + r * pitch
                if sym in ("C",):
                    circle("CONTROL", cx, cy, cr_or)
                elif sym in ("T", "I"):
                    circle("GUIDE", cx, cy, gt_or)
                else:
                    circle("CLAD", cx, cy, ro)
                    circle("FUEL", cx, cy, rf)
        a = N * pitch / 2.0
        polygon("TANK", [(-a, -a), (a, -a), (a, a), (-a, a)])
        if refl and "side" in refl["sides"]:
            b = a + refl["thickness"]
            polygon("REFLECTOR", [(-b, -b), (b, -b), (b, b), (-b, b)])
    elif geo == "hex":
        circle("CLAD", 0, 0, ro)
        circle("FUEL", 0, 0, rf)
        ang = [math.radians(60 * i) for i in range(6)]
        polygon("TANK", [(pitch * math.cos(a), pitch * math.sin(a)) for a in ang])
        if refl and "side" in refl["sides"]:
            oe = pitch + refl["thickness"]
            polygon("REFLECTOR", [(oe * math.cos(a), oe * math.sin(a))
                                   for a in ang])
    else:
        circle("CLAD", 0, 0, ro)
        circle("FUEL", 0, 0, rf)
        a = pitch / 2.0
        polygon("TANK", [(-a, -a), (a, -a), (a, a), (-a, a)])
        if refl and "side" in refl["sides"]:
            b = a + refl["thickness"]
            polygon("REFLECTOR", [(-b, -b), (b, -b), (b, b), (-b, b)])

    with open(path, "w", encoding="utf-8") as f:
        f.write("0\nSECTION\n2\nENTITIES\n")
        for (layer, pts) in ents:
            n = len(pts)
            f.write("0\nLWPOLYLINE\n8\n%s\n" % layer)
            f.write(_dxf_pairs(90, n))
            f.write(_dxf_pairs(70, 1))   # closed
            for (x, y) in pts:
                f.write(_dxf_pairs(10, "%.4f" % x))
                f.write(_dxf_pairs(20, "%.4f" % y))
        f.write("0\nENDSEC\n0\nEOF\n")

# --------------------------------------------------------------------------- #
#  Public API
# --------------------------------------------------------------------------- #
def generate_cad(params, formats=None):
    """Generate (cached) CAD files for the parsed config.

    Returns dict: {sig, formats: {stl/scad/dxf: {path, hit, size}},
                   out_dir, meta}.
    """
    if formats is None:
        formats = ("stl", "scad", "dxf")
    sig = geom_sig(params)
    out = {}
    builders = {"stl": build_stl, "scad": build_scad, "dxf": build_dxf}
    meta = None
    for ext in formats:
        b = builders[ext]

        def make(path, _b=b, _p=params):
            return _b(_p, path)
        path, hit = get_or_build(sig, ext, make)
        if ext == "stl" and meta is None:
            # rebuild meta for the caller (cheap, geometry only)
            _tris, meta = build_stl_tris(params)
        out[ext] = {"path": str(path), "hit": hit,
                    "size": path.stat().st_size if path.exists() else 0}
    return {"sig": sig, "formats": out, "out_dir": str(_out_dir()),
            "meta": meta or {}}


# --------------------------------------------------------------------------- #
#  CLI
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    from param_parser import parse
    q = sys.argv[1] if len(sys.argv) > 1 else (
        "17×17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，"
        "24根导向管，8根Ag-In-Cd控制棒，16根可燃毒物棒Gd2O3含量8wt%，"
        "活性高度365.76cm，温度600K，算k-eff")
    p = parse(q)
    # apply the same PWR-default inference the pipeline does
    from inference import derive_all
    p, _dlog = derive_all(p)
    res = generate_cad(p)
    print("geometry sig:", res["sig"])
    print("out_dir:", res["out_dir"])
    for ext, info in res["formats"].items():
        print("  %-5s %s  %d bytes  %s"
              % (ext, "hit " if info["hit"] else "gen ", info["size"], info["path"]))
    print("meta:", json.dumps(res["meta"], ensure_ascii=False,
                              default=lambda o: list(o) if isinstance(o, set)
                              else str(o)))