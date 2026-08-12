"""schema.py — field registry & type contracts for the refactored pipeline.

Single source of truth for every parameter: type, unit, physical bounds,
extraction-confidence tier, and derivation dependencies.  This replaces the
scattered ``or 0.4096`` silent defaults that caused the Hcf003
source-rejection crash (a 0.41 cm pellet radius silently substituted for a
3.85 cm filled-tube radius).

MISSING sentinel != None: ``None`` may be a legitimate value; ``MISSING``
means "the field was never provided or derived" and consumers MUST NOT
substitute a default silently.  A field with ``default != MISSING`` is a
*soft* default (explicit, audited); everything else is *hard* MISSING.

Confidence tiers
  regex_high  — deterministic regex; regex result is authoritative.
  llm_low     — regex often misses (semantic attribution); LLM is the
                fallback when regex returns MISSING.
  derived     — produced by inference.py from other fields.
  meta        — bookkeeping (query string, audit flags).
"""
from dataclasses import dataclass
from typing import Any


class _Missing:
    """Sentinel: 'field not provided'.  Falsy so ``if not params[k]`` works."""
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self):
        return "MISSING"

    def __bool__(self):
        return False


MISSING = _Missing()

REGEX_HIGH = "regex_high"
LLM_LOW = "llm_low"
DERIVED = "derived"
META = "meta"


@dataclass(frozen=True)
class FieldDef:
    name: str
    dtype: type
    unit: str
    bounds: tuple           # (lo, hi); use None for an unbounded side
    confidence: str         # REGEX_HIGH | LLM_LOW | DERIVED | META
    depends_on: tuple = ()
    default: Any = MISSING  # MISSING = hard (no silent default)
    desc: str = ""


def _f(name, dtype, unit, bounds, confidence, **kw):
    return FieldDef(name, dtype, unit, bounds, confidence, **kw)


# --------------------------------------------------------------------------- #
#  Field registry — every parameter the pipeline knows about.
# --------------------------------------------------------------------------- #
REGISTRY = {
    # ---- meta ----
    "query": _f("query", str, "-", None, META, desc="原始自然语言输入"),

    # ---- regex_high: explicit numeric / keyword fields ----
    "fuel": _f("fuel", str, "-", None, REGEX_HIGH, default="UO2", desc="燃料类型"),
    "enrichment": _f("enrichment", float, "fraction", (0.0, 1.0), REGEX_HIGH,
                     desc="U235份额 (MOX时为Pu份额)"),
    "moderator": _f("moderator", str, "-", None, REGEX_HIGH, default="H2O",
                    desc="慢化剂类型"),
    "d2o_fraction": _f("d2o_fraction", float, "fraction", (0.0, 1.0), REGEX_HIGH,
                       desc="混合慢化剂中重水份额"),
    "clad_material": _f("clad_material", str, "-", None, REGEX_HIGH,
                        default="Zircaloy-4", desc="包壳材料"),
    "geometry_type": _f("geometry_type", str, "-", None, REGEX_HIGH,
                        default="square", desc="几何类型 square/hex/plate/sphere/lattice"),
    "lattice_type": _f("lattice_type", str, "-", None, REGEX_HIGH,
                       desc="栅格类型 hex/square (不被n_pins覆盖)"),
    "lattice_size": _f("lattice_size", int, "-", (2, 50), REGEX_HIGH,
                       desc="方阵N×N"),
    "pitch_cm": _f("pitch_cm", float, "cm", (0.0, 50.0), REGEX_HIGH, desc="栅距"),
    "temp_K": _f("temp_K", float, "K", (273.0, 2000.0), REGEX_HIGH, desc="温度"),
    "height_cm": _f("height_cm", float, "cm", (1.0, 1000.0), REGEX_HIGH,
                    desc="活性段高度"),
    "radius_cm": _f("radius_cm", float, "cm", (1.0, 2000.0), REGEX_HIGH,
                    desc="堆芯半径"),
    "r_clad_in_cm": _f("r_clad_in_cm", float, "cm", (0.0, None), REGEX_HIGH,
                       desc="包壳内半径"),
    "r_clad_out_cm": _f("r_clad_out_cm", float, "cm", (0.0, None), REGEX_HIGH,
                        desc="包壳外半径"),
    "fuel_td_pct": _f("fuel_td_pct", float, "%", (0.0, 100.0), REGEX_HIGH,
                      desc="燃料理论密度"),
    "n_pins": _f("n_pins", int, "-", (1, 1000), REGEX_HIGH, desc="燃料棒数"),
    "reflector_material": _f("reflector_material", str, "-", None, REGEX_HIGH,
                             desc="反射层材料"),
    "reflector_thickness_cm": _f("reflector_thickness_cm", float, "cm",
                                 (0.0, None), REGEX_HIGH, desc="反射层厚度"),
    "reflector_sides": _f("reflector_sides", list, "-", None, REGEX_HIGH,
                          desc="反射层方位 [bottom/top/side]"),
    "n_guide_tubes": _f("n_guide_tubes", int, "-", (0, 100), REGEX_HIGH,
                        desc="导向管数"),
    "guide_tube_inner_cm": _f("guide_tube_inner_cm", float, "cm", (0.0, None),
                              REGEX_HIGH, desc="导向管内半径"),
    "guide_tube_outer_cm": _f("guide_tube_outer_cm", float, "cm", (0.0, None),
                              REGEX_HIGH, desc="导向管外半径"),
    "n_measurement_tubes": _f("n_measurement_tubes", int, "-", (0, 100),
                              REGEX_HIGH, desc="测量管数"),
    "n_control_rods": _f("n_control_rods", int, "-", (0, 100), REGEX_HIGH,
                         desc="控制棒数"),
    "control_rod_material": _f("control_rod_material", str, "-", None,
                               REGEX_HIGH, desc="控制棒材料"),
    "n_burnable_poison": _f("n_burnable_poison", int, "-", (0, 100), REGEX_HIGH,
                            desc="可燃毒物棒数"),
    "gd2o3_wt_pct": _f("gd2o3_wt_pct", float, "wt%", (0.0, 100.0), REGEX_HIGH,
                       desc="Gd2O3含量"),
    "boron_ppm": _f("boron_ppm", float, "ppm", (0.0, 10000.0), REGEX_HIGH,
                    desc="硼浓度"),
    "pressure_MPa": _f("pressure_MPa", float, "MPa", (0.0, 25.0), REGEX_HIGH,
                       desc="系统压力"),
    "u_isotopics": _f("u_isotopics", dict, "wt%", None, REGEX_HIGH,
                      desc="U同位素组成 {u234/u235/u238}"),
    "target": _f("target", str, "-", None, REGEX_HIGH, default="k_eff",
                 desc="计算目标"),
    "feedback_mode": _f("feedback_mode", str, "-", None, REGEX_HIGH,
                        desc="反馈系数模式 separated/apparent"),
    "burnup_GWd_t": _f("burnup_GWd_t", float, "GWd/tHM", (0.0, 200.0), REGEX_HIGH,
                       desc="燃耗"),
    "specific_power_W_kgHM": _f("specific_power_W_kgHM", float, "W/kgHM",
                                (0.0, None), REGEX_HIGH, desc="比功率"),
    "pu_fraction": _f("pu_fraction", float, "fraction", (0.0, 1.0), REGEX_HIGH,
                      desc="MOX钚份额"),

    # ---- llm_low: semantic-attribution fields (regex often misses) ----
    "r_fuel_cm": _f("r_fuel_cm", float, "cm", (0.0, None), LLM_LOW,
                    desc="燃料芯块半径 (常隐含: 填充型=包壳内径)"),
    "fuel_density": _f("fuel_density", float, "g/cm3", (0.0, 25.0), LLM_LOW,
                       desc="燃料密度 (归属语义易误)"),
    "clad_density": _f("clad_density", float, "g/cm3", (0.0, 20.0), LLM_LOW,
                       desc="包壳密度 (归属语义易误)"),
    "fuel_mass_g": _f("fuel_mass_g", float, "g", (0.0, None), LLM_LOW,
                      desc="UO2装量 (正则难抽)"),

    # ---- derived: produced by inference.py ----
    "water_density": _f("water_density", float, "g/cm3", (0.0, 2.0), DERIVED,
                        depends_on=("temp_K",), desc="轻水密度(温度表)"),
    "moderator_density": _f("moderator_density", float, "g/cm3", (0.0, 2.0),
                            DERIVED, depends_on=("temp_K", "moderator",
                            "d2o_fraction", "moderator_density_explicit"),
                            desc="慢化剂密度"),
    "moderator_density_explicit": _f("moderator_density_explicit", float,
                                     "g/cm3", (0.0, 2.0), REGEX_HIGH,
                                     desc="显式慢化剂密度"),
    "water_ho_ratio": _f("water_ho_ratio", float, "-", (1.2, 2.8), REGEX_HIGH,
                        desc="轻水H:O原子比(默认BEAVRS官方2.0046)"),
    "boron_ho_ratio": _f("boron_ho_ratio", float, "-", (0.0, 0.01), REGEX_HIGH,
                         desc="\u787c:H2O\u539f\u5b50\u6bd4\u8986\u76d6(\u9ed8\u8ba4BEAVRS 1000ppm\u21921.6303e-3)"),
    "pu_grade": _f("pu_grade", str, "-", None, DERIVED, desc="MOX钚等级"),
}


def is_missing(v):
    return v is MISSING


def fields_by_confidence(tier):
    return [f for f in REGISTRY.values() if f.confidence == tier]


# llm_low fields that trigger LLM extraction when MISSING after regex pass
LLM_LOW_FIELDS = [f.name for f in fields_by_confidence(LLM_LOW)]

# Fields that *must* be present for a k-eff query (hard requirements)
REQUIRED_FIELDS = ["enrichment", "pitch_cm", "temp_K"]
