"""geometry_spec.py — intermediate representation (IR) for OpenMC geometry.

The IR decouples "what to build" (this module) from "how to emit OpenMC code"
(script_generator.py).  All geometry decisions — source-box bounds, tank
size, lattice ring count, reflector side-clipping — are made HERE in one
place, so the generator becomes a linear walk over the spec.

GeometrySpec.from_params(derived_params) is the single constructor.  It
raises GeometryError with a human-readable message when the configuration
is inconsistent or incomplete (replacing the silent ``or 0.4096`` defaults
that crashed Hcf003).

validate() returns a list of Issue objects (severity, field, message).
estimate_source_fraction() computes the fissionable-volume fraction inside
the source box — the preflight gate that catches source-rejection before
the VM ever runs.
"""
import math
from dataclasses import dataclass, field as dc_field
from typing import Optional
from schema import MISSING, is_missing


def _v(params, key):
    v = params.get(key, MISSING)
    return None if is_missing(v) else v


@dataclass
class PinCellSpec:
    r_fuel: float
    r_clad_in: float
    r_clad_out: float
    # materials are referenced by name; generator resolves them
    fuel_mat: str = "fuel_mat"
    clad_mat: str = "clad"
    gap_mat: str = "gap"


@dataclass
class LatticeSpec:
    lattice_type: str          # "hex" | "square"
    pitch: float
    n_pins: int
    rings: Optional[int] = None   # hex: number of rings
    nx: Optional[int] = None      # square: array size
    # pin_map: None = uniform fuel; otherwise list-of-lists of symbols
    pin_map: Optional[list] = None


@dataclass
class BoundarySpec:
    tank_shape: str            # "hex" | "box" | "pin_cell"
    tank_edge: Optional[float] = None   # hex: edge length; box: half-width
    bc: str = "vacuum"         # boundary condition on tank wall


@dataclass
class ReflectorSpec:
    material: str
    thickness: float
    sides: list                # ["bottom","top","side"]


@dataclass
class AxialSpec:
    height: Optional[float]    # None = infinite (reflective z)
    z_lo: float = -25.0
    z_hi: float = 25.0
    z_lo_bc: str = "reflective"
    z_hi_bc: str = "reflective"


@dataclass
class SourceSpec:
    box_lo: list    # [x, y, z]
    box_hi: list    # [x, y, z]
    only_fissionable: bool = True


@dataclass
class Issue:
    severity: str   # "error" | "warn"
    field: str
    message: str


class GeometryError(Exception):
    pass


@dataclass
class GeometrySpec:
    pin: PinCellSpec
    lattice: LatticeSpec
    boundary: BoundarySpec
    axial: AxialSpec
    reflector: Optional[ReflectorSpec] = None
    source: Optional[SourceSpec] = None
    geometry_type: str = "square"

    # ------------------------------------------------------------------ #
    #  Construction
    # ------------------------------------------------------------------ #
    @classmethod
    def from_params(cls, p):
        """Build a complete GeometrySpec from derived params.

        Raises GeometryError if a hard requirement is missing.
        """
        pin = cls._build_pin(p)
        lattice = cls._build_lattice(p)
        boundary = cls._build_boundary(p, lattice)
        axial = cls._build_axial(p)
        reflector = cls._build_reflector(p)
        source = cls._build_source(p, pin, lattice, boundary, axial)
        geom_type = _v(p, "geometry_type") or "square"
        return cls(pin=pin, lattice=lattice, boundary=boundary,
                   axial=axial, reflector=reflector, source=source,
                   geometry_type=geom_type)

    @staticmethod
    def _build_pin(p):
        rf = _v(p, "r_fuel_cm")
        ri = _v(p, "r_clad_in_cm")
        ro = _v(p, "r_clad_out_cm")
        # sphere / pebble-bed: the core radius IS the fuel region radius; there
        # is no clad and no pin pitch. Fall back to radius_cm so a sphere query
        # (which only states core radius + reflector) does not hard-stop on a
        # missing pellet radius. The sphere script branch uses radius_cm as the
        # fuel sphere outer boundary regardless, so r_fuel here is only needed
        # to pass the preflight source-fraction gate.
        if rf is None and _v(p, "geometry_type") == "sphere":
            rc = _v(p, "radius_cm")
            if rc is not None:
                return PinCellSpec(r_fuel=rc, r_clad_in=rc, r_clad_out=rc)
        if rf is None:
            # Standard PWR pin-cell (square, no rod dims given): the canonical
            # PWR dimensions are not a "guess" -- they are the industry-default
            # pin the GP fast path uses and script_generator falls back to at
            # emit time (r_fuel=0.4096/r_clad_in=0.418/r_clad_out=0.475 cm). A
            # query that only differs from GP-eligibility in fuel/moderator/
            # clad (e.g. a MOX PWR pin) or in pin count (a 17x17 assembly) still
            # has a standard PWR geometry, so apply the defaults here too
            # instead of hard-stopping. (#pin-dims-default)
            # Filled-tube fuels (r_clad_in>1cm) never reach here: infer_r_fuel
            # already set r_fuel=r_clad_in upstream; partial clad specs (some
            # dims given but no pellet radius) fall through to the error below.
            geom = _v(p, "geometry_type") or "square"
            # Standard PWR pin dimensions apply to any cylindrical-rod
            # lattice (square pin-cell, hex pin-cell, or square/hex
            # assembly): the fuel rod geometry is independent of the
            # lattice arrangement, so a query that differs from
            # GP-eligibility only in geometry (hex) or pin count (17x17
            # assembly) still gets the canonical defaults. sphere is
            # handled above. plate reuses the same three values as slab
            # half-thicknesses (fuel meat / clad inner / clad outer),
            # matching the script_generator plate branch which applies
            # r_fuel=0.4096 / r_clad_in=0.418 / r_clad_out=0.475 for any
            # geometry when dims are absent (#plate-default). Without this
            # a plate query with no explicit slab dims hard-stopped here
            # even though the generator would have defaulted them.
            if ri is None and ro is None and geom in (
                    "square", "hex", "lattice", "plate"):
                return PinCellSpec(r_fuel=0.4096, r_clad_in=0.418,
                                   r_clad_out=0.475)
            # Non-standard / underspecified VM geometry: a real geometry is
            # built and must not silently guess pin dims (the Hcf003 filled
            # tube must not fall back to a 0.4096 cm pellet). infer_r_fuel
            # already handled filled tubes and mass back-calc, so reaching here
            # means a non-square / partial-dim config that is genuinely
            # underspecified. Surface a clear, actionable error.
            raise GeometryError(
                "r_fuel_cm 缺失: 无法确定燃料半径(正则/LLM/推理均未提供)。"
                "VM路径需显式棒尺寸, 请给出芯块半径(或包壳内径+装量反推)。"
                "标准方形单棒/组件PWR栅元(未给棒尺寸)已自动套用默认尺寸"
                "(r_fuel=0.4096/r_clad_in=0.418/r_clad_out=0.475 cm);"
                "本查询为非标准/部分棒尺寸构型, 无法自动默认。")
        if ri is None:
            ri = rf  # bare fuel (no clad) — rare but valid
        if ro is None:
            ro = ri  # degenerate; validate() will warn
        return PinCellSpec(r_fuel=rf, r_clad_in=ri, r_clad_out=ro)

    @staticmethod
    def _build_lattice(p):
        lat_type = _v(p, "lattice_type") or "square"
        pitch = _v(p, "pitch_cm")
        # sphere (pebble bed) and plate geometries have no lattice pitch; use a
        # neutral placeholder so GeometrySpec/preflight succeed. The sphere and
        # plate script branches key off geometry_type, not lattice.pitch.
        if pitch is None and _v(p, "geometry_type") in ("sphere", "plate"):
            pitch = 1.0
        if pitch is None:
            raise GeometryError("pitch_cm 缺失: 栅距是必需参数。")
        n_pins = _v(p, "n_pins") or 1
        rings = _v(p, "hex_rings")
        lsize = _v(p, "lattice_size")
        if lat_type == "hex" and n_pins > 1:
            return LatticeSpec(lattice_type="hex", pitch=pitch,
                               n_pins=n_pins, rings=rings)
        if lsize is not None:
            # Fuel-rod count for a square assembly = lattice_size^2 minus the
            # non-fuel positions (guide tubes incl. control rods + instrument
            # tube). Mirrors script_generator._assembly_pin_map, which builds
            # the pin map from (lattice_size, n_guide_tubes) and counts 'F'.
            # Do NOT trust a raw n_pins: the LLM can mis-assign it to the
            # guide-tube count (#n_pins-vs-guide-tubes), making
            # estimate_source_fraction use 24 instead of 264 fuel rods and
            # trip the 5% source gate.
            n_gt = _v(p, "n_guide_tubes") or 0
            n_mt = _v(p, "n_measurement_tubes") or 0
            if n_mt == 0:
                n_mt = 1  # _assembly_pin_map defaults center to instrument
            fuel_pins = max(1, lsize * lsize - n_gt - n_mt)
            return LatticeSpec(lattice_type="square", pitch=pitch,
                               n_pins=fuel_pins, nx=lsize)
        if n_pins > 1:
            nx = max(1, math.ceil(math.sqrt(n_pins)))
            return LatticeSpec(lattice_type="square", pitch=pitch,
                               n_pins=n_pins, nx=nx)
        # single pin-cell
        return LatticeSpec(lattice_type=lat_type, pitch=pitch, n_pins=1)

    @staticmethod
    def _build_boundary(p, lattice):
        geom = _v(p, "geometry_type") or "square"
        has_side_refl = (_v(p, "reflector_material") is not None
                         and "side" in (_v(p, "reflector_sides") or []))
        has_r = _v(p, "radius_cm") is not None
        # tank wall BC mirrors the leakage mode (analyzer._leakage /
        # _FINITE_DESC): side reflector -> transmission into the shell;
        # explicit core radius (2-D/radial leakage) -> vacuum; otherwise
        # (axial-only or infinite) -> reflective radial (infinite lattice),
        # matching the documented 'axial leakage = x/y reflective + z vacuum'.
        # (#bare-lattice): vacuum radial on a bare multi-pin assembly leaks
        # catastrophically (D2O migration area -> k=0.035 for a 19-rod hex).
        if has_side_refl:
            tank_bc = "transmission"
        elif has_r:
            tank_bc = "vacuum"
        else:
            tank_bc = "reflective"

        if lattice.lattice_type == "hex" and lattice.n_pins > 1:
            r_clad_out = _v(p, "r_clad_out_cm") or 0.475
            rings = lattice.rings or 1
            # hex tank edge: must contain outermost ring (vertex radius =
            # rings*pitch) plus pin radius + moderator margin
            tank_edge = rings * lattice.pitch + r_clad_out + 0.5 * lattice.pitch
            return BoundarySpec(tank_shape="hex", tank_edge=tank_edge, bc=tank_bc)
        if lattice.nx is not None and lattice.nx > 1:
            a = lattice.nx * lattice.pitch
            return BoundarySpec(tank_shape="box", tank_edge=a / 2, bc=tank_bc)
        # single pin-cell: reflective box at +/- pitch/2
        return BoundarySpec(tank_shape="pin_cell",
                            tank_edge=lattice.pitch / 2, bc="reflective")

    @staticmethod
    def _build_axial(p):
        h = _v(p, "height_cm")
        refl_sides = _v(p, "reflector_sides") or []
        has_refl = _v(p, "reflector_material") is not None
        has_bottom = has_refl and "bottom" in refl_sides
        has_top = has_refl and "top" in refl_sides
        if h is not None:
            zl, zh = -h / 2, h / 2
            zlo_bc = "transmission" if has_bottom else "vacuum"
            zhi_bc = "transmission" if has_top else "vacuum"
            return AxialSpec(height=h, z_lo=zl, z_hi=zh,
                             z_lo_bc=zlo_bc, z_hi_bc=zhi_bc)
        # infinite lattice
        return AxialSpec(height=None, z_lo=-25.0, z_hi=25.0,
                         z_lo_bc="reflective", z_hi_bc="reflective")

    @staticmethod
    def _build_reflector(p):
        mat = _v(p, "reflector_material")
        if mat is None:
            return None
        thick = _v(p, "reflector_thickness_cm")
        if thick is None:
            thick = 20.0  # soft default for reflector thickness only
        sides = _v(p, "reflector_sides") or ["side", "bottom", "top"]
        return ReflectorSpec(material=mat, thickness=thick, sides=sides)

    @staticmethod
    def _build_source(p, pin, lattice, boundary, axial):
        """Compute source box BOUNDED BY the fissionable region.

        Old code used the full lattice/tank extent as the source box, so a
        tiny pellet in a large tank had <1% fissionable fraction -> source
        rejection.  Now the source box is clipped to the fuel region:
          - single pin-cell: +/- r_fuel in x/y
          - multi-pin lattice: full lattice extent in x/y (fuel is spread out)
        but z is always clipped to the active fuel height.
        """
        rf = pin.r_fuel
        zl = axial.z_lo
        zh = axial.z_hi

        # multi-pin square assembly (nx>1): fuel is distributed across the
        # full lattice footprint. Use nx (assembly size), not n_pins, so a
        # 17x17 assembly gets a full-footprint source box even if n_pins was
        # mis-assigned (#n_pins-vs-guide-tubes).
        if lattice.nx is not None and lattice.nx > 1:
            half = boundary.tank_edge or (lattice.nx * lattice.pitch / 2)
            return SourceSpec(box_lo=[-half, -half, zl], box_hi=[half, half, zh])

        # hex multi-pin: fuel distributed across the hex tank
        if lattice.lattice_type == "hex" and lattice.n_pins > 1:
            ext = boundary.tank_edge
            return SourceSpec(box_lo=[-ext, -ext, zl], box_hi=[ext, ext, zh])

        # sphere (pebble-bed single cell or homogenized core): the fuel is a
        # sphere of radius r_fuel, so the source box is its inscribed cube
        # (+/- r_fuel in ALL dims), matching script_generator's sphere branches.
        # z must be clipped to the fuel sphere too -- leaving the infinite-
        # lattice +/-25 cm z made the preflight source-fraction estimate
        # (4/3)pi r^3 / ((2r)^2 * 50) ~= 1% for small pebbles and false-
        # rejected runs OpenMC accepts (real fraction pi/6 ~= 52%).
        if _v(p, "geometry_type") == "sphere":
            return SourceSpec(box_lo=[-rf, -rf, -rf], box_hi=[rf, rf, rf])
        # single pin-cell: source within the fuel pellet
        return SourceSpec(box_lo=[-rf, -rf, zl], box_hi=[rf, rf, zh])

    # ------------------------------------------------------------------ #
    #  Validation
    # ------------------------------------------------------------------ #
    def validate(self):
        issues = []
        pin = self.pin
        # dimension ordering
        if pin.r_fuel <= 0:
            issues.append(Issue("error", "r_fuel_cm", "燃料半径应>0"))
        if pin.r_clad_in and pin.r_fuel > pin.r_clad_in + 1e-9:
            issues.append(Issue("error", "r_fuel_cm",
                f"燃料半径{pin.r_fuel:.3f} > 包壳内径{pin.r_clad_in:.3f}"))
        if pin.r_clad_out and pin.r_clad_in > pin.r_clad_out + 1e-9:
            issues.append(Issue("error", "r_clad_in_cm",
                f"包壳内径{pin.r_clad_in:.3f} > 外径{pin.r_clad_out:.3f}"))
        # hex ring consistency
        lat = self.lattice
        if lat.lattice_type == "hex" and lat.rings is not None and lat.n_pins > 1:
            expected = 1 + 3 * lat.rings * (lat.rings + 1)
            if lat.n_pins > expected:
                issues.append(Issue("warn", "n_pins",
                    f"n_pins={lat.n_pins} > {lat.rings}环容量{expected}, 外环不满"))
        # source box within boundary
        if self.source and self.boundary.tank_shape != "pin_cell":
            for lo, hi in [(self.source.box_lo[0], self.source.box_hi[0]),
                           (self.source.box_lo[1], self.source.box_hi[1])]:
                ext = self.boundary.tank_edge or 0
                if hi > ext + 1e-6 or lo < -ext - 1e-6:
                    issues.append(Issue("warn", "source",
                        f"源box({lo:.1f}~{hi:.1f})超出边界(±{ext:.1f})"))
        return issues

    # ------------------------------------------------------------------ #
    #  Source-fraction estimate (preflight gate)
    # ------------------------------------------------------------------ #
    def estimate_source_fraction(self):
        """Estimate fissionable volume fraction inside the source box.

        = (n_pins * pi * r_fuel^2 * h_fuel) / (box_x * box_y * box_z)
        For single pin-cell the box IS the pellet -> ~1.0.
        Below ~5% OpenMC rejects the source (source_rejection_fraction).
        """
        s = self.source
        if s is None:
            return 1.0
        box_vol = abs((s.box_hi[0] - s.box_lo[0]) *
                      (s.box_hi[1] - s.box_lo[1]) *
                      (s.box_hi[2] - s.box_lo[2]))
        if box_vol <= 0:
            return 0.0
        lat = self.lattice
        h = abs(s.box_hi[2] - s.box_lo[2])
        if self.geometry_type == "plate":
            # plate fuel slab: n_plates * 2*r_fuel * plate_width * H,
            # matching script_generator._fuel_volume_value. plate_width
            # defaults to pitch/2 when not given (same as the plate
            # branch). r_fuel is the slab HALF-THICKNESS, not a radius.
            n_plates = lat.n_pins if (lat.n_pins and lat.n_pins > 1) else 1
            plate_width = lat.pitch / 2.0
            fuel_area = n_plates * 2.0 * self.pin.r_fuel * plate_width
            fuel_vol = fuel_area * h
        elif self.geometry_type == "sphere":
            # sphere/pebble-bed: core radius IS the fuel region (no
            # clad), so fuel volume is (4/3)*pi*r^3, matching
            # script_generator._fuel_volume_value. The source box is
            # +/- r_fuel so box_vol = (2r)^3; the cylindrical
            # pi*r^2*H formula overstated this by ~50%%.
            fuel_vol = (4.0 / 3.0) * math.pi * self.pin.r_fuel ** 3
        else:
            fuel_area = lat.n_pins * math.pi * self.pin.r_fuel ** 2
            fuel_vol = fuel_area * h
        return fuel_vol / box_vol
