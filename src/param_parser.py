"""Parameter parser: natural-language modeling description -> structured params.

Mirrors the reference project's rule layer: deterministic, high-precision
extraction via normalized regex + keyword maps. No ML needed for extraction;
the LLM+LoRA layer later refines only novel/ambiguous inputs.

P0/P1 hardening:
  - parse_enrichment: fuzzy matching (4.5UO2 / 4.5个百分点 / 富集度4.5 / 4.5富集度).
  - validate(): physical-boundary check; out-of-bounds -> hard error, no silent
    fallback to a default value.
  - defaults_used: transparency record of params that fell back to defaults.
"""
import re, unicodedata

def normalize(text):
    text = unicodedata.normalize("NFKC", str(text))
    text = text.strip().lower()
    text = text.replace("，", ",").replace("：", ":").replace("（", "(").replace("）", ")")
    return text

FUEL_MAP = {
    "二氧化铀": "UO2", "uo2": "UO2", "铀氧化物": "UO2",
    "mox": "MOX", "混合氧化物": "MOX",
    "金属铀": "Metal", "金属燃料": "Metal", "金属": "Metal", "metallic": "Metal",
    "uranium metal": "Metal",
    "氮化铀": "UN", "un燃料": "UN", "nitride": "UN",
    "碳化铀": "UC", "uc燃料": "UC", "carbide": "UC",
    "铀": "UO2",
}
MOD_MAP = {"轻水慢化": "H2O", "轻水": "H2O", "水": "H2O", "h2o": "H2O",
           "重水": "D2O", "d2o": "D2O",
           "石墨": "Graphite", "graphite": "Graphite",
           "混合": "mixed", "轻水重水": "mixed", "重水轻水": "mixed",
           "mixed water": "mixed", "light and heavy": "mixed"}
# Cladding material (default Zircaloy-4). Non-PWR claddings parse here and
# route to VM instead of silently defaulting to Zr-4.
CLAD_MAP = {
    # parse_clad_material keeps the FIRST key at the earliest text position, so
    # longer/specific keys MUST precede their prefixes (锆合金 before 锆,
    # zircaloy-2 before zircaloy, zirconium-niobium before zirconium, ...)
    # or the bare key wins the same-position tie and the alloy is lost.
    "锆合金": "Zircaloy-4",
    # Zircaloy-2 (BWR): Ni replaces Cr vs Zr-4.
    "锆-2": "Zircaloy-2", "zircaloy-2": "Zircaloy-2", "zircaloy2": "Zircaloy-2",
    "zr-2": "Zircaloy-2", "zr2": "Zircaloy-2",
    "zircaloy": "Zircaloy-4", "zr4": "Zircaloy-4", "zr-4": "Zircaloy-4",
    # Zr-Nb claddings (ZIRLO/E110/M5).
    "锆铌合金": "ZIRLO", "zirconium-niobium": "ZIRLO", "zirlo": "ZIRLO",
    "e110": "ZIRLO", "m5": "ZIRLO",
    # Pure Zr (nuclear-grade, no Sn/Fe/Cr, e.g. BEAVRS reference models).
    "锆": "Zirconium", "纯锆": "Zirconium", "纯zr": "Zirconium",
    "zirconium": "Zirconium", "pure zirconium": "Zirconium", "pure zr": "Zirconium",
    # Aluminum (research reactors / MTR). "al" is a substring of "zircaloy",
    # so the specific keys must precede it AND the alloy keys already win by
    # position when both are present.
    "铝合金": "Aluminum", "aluminum": "Aluminum", "aluminium": "Aluminum",
    "铝": "Aluminum", "al": "Aluminum",
    # Stainless steel: SS304 default; SS316 explicit (316不锈钢 before 316).
    "316不锈钢": "SS316", "ss316": "SS316", "ss-316": "SS316", "316": "SS316",
    "不锈钢": "SS304", "stainless": "SS304", "ss304": "SS304", "ss-304": "SS304",
    # Magnox (Mg alloy): 镁合金 before 镁; magnox/magnesium before mg.
    "镁合金": "Magnox", "magnox": "Magnox", "magnesium": "Magnox",
    "镁": "Magnox", "mg": "Magnox",
    "碳化硅": "SiC", "sic": "SiC", "silicon carbide": "SiC",
}
# Lattice geometry. Only "square" is on the validated GP/M2 + template path;
# plate/sphere/hex parse here and route straight to VM.
GEOMETRY_MAP = {
    "板型": "plate", "板状": "plate", "平板": "plate", "plate": "plate", "slab": "plate",
    "球形": "sphere", "球型": "sphere", "球床": "sphere", "sphere": "sphere", "pebble": "sphere",
    "六角": "hex", "六边形": "hex", "hexagonal": "hex", "hex": "hex",
    "方形": "square", "正方形": "square", "square": "square", "pincell": "square", "pin-cell": "square",
}
TARGET_MAP = {"k-eff": "k_eff", "keff": "k_eff", "有效增殖因数": "k_eff",
              "k有效": "k_eff", "增殖因数": "k_eff", "临界": "k_eff"}


def canonical_geometry(value):
    """Normalize a raw geometry string (LLM output etc.) to the canonical enum
    square/hex/plate/sphere/lattice. Unknown values -> None so callers fall
    back to the default square pin-cell instead of crashing the geometry
    dispatch (geo_block referenced before assignment).
    """
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("pin", "cell", "rod", "single"):
        return "square"
    if v in ("square", "hex", "plate", "sphere", "lattice"):
        return v
    for kw, canon in GEOMETRY_MAP.items():
        if v == kw.lower():
            return canon
    return None


def canonical_clad(value):
    """Normalize a raw cladding string (LLM output etc.) to the canonical
    enum Zircaloy-4/Zirconium/Zircaloy-2/ZIRLO/SS304/SS316/SiC/Aluminum/
    Magnox. Unknown values -> None so callers fall back to the default.
    """
    if value is None:
        return None
    v = str(value).strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    _norm = {}
    for kw, canon in CLAD_MAP.items():
        _norm[kw.lower().replace("_", "").replace("-", "").replace(" ", "")] = canon
    _norm.update({
        "al": "Aluminum", "aluminum": "Aluminum", "aluminium": "Aluminum",
        "alalloy": "Aluminum",
        "zr2": "Zircaloy-2", "zircaloy2": "Zircaloy-2",
        "zirlo": "ZIRLO", "zrnb": "ZIRLO", "e110": "ZIRLO", "m5": "ZIRLO",
        "ss316": "SS316", "stainlesssteel316": "SS316",
        "mg": "Magnox", "magnox": "Magnox", "magnesium": "Magnox",
        "zircaloy": "Zircaloy-4", "zr": "Zirconium", "purezr": "Zirconium",
        "stainless": "SS304", "stainlesssteel": "SS304",
        "sic": "SiC", "siliconcarbide": "SiC",
    })
    return _norm.get(v)

# Reactivity-feedback intent (dynamic-analysis layer).  When the user asks
# for a temperature / reactivity coefficient the target becomes "feedback" and
# feedback_mode records whether they want the separated Doppler/MTC breakdown
# or the single apparent isothermal coefficient.  Matched on the normalized
# (lower-cased, NFKC) query; separated takes precedence so a query mentioning
# both "温度系数" and "Doppler" resolves to the separated route.
SEPARATED_KEYWORDS = ["doppler", "多普勒", "mtc", "慢化剂温度系数",
                      "燃料温度系数", "分离", "分别", "拆分", "分开"]
APPARENT_KEYWORDS = ["温度系数", "反应性系数", "反馈系数", "温度反馈",
                     "dk/dt", "dkdt", "reactivity"]

# Configurations the cascade can actually serve end-to-end. The case library,
# GP/M² surrogates and the script template are validated for UO2/MOX fuel +
# H2O moderation only. Other parsed configs (Metal fuel, D2O/Graphite
# moderation) used to silently degrade: the template has no branch for them,
# so e.g. "金属燃料" was modeled as UO2 and "重水慢化" as H2O. Flag them here
# so the pipeline can warn instead of returning a wrong-config result. (#7)
SUPPORTED_FUELS = {"UO2", "MOX"}
SUPPORTED_MODS = {"H2O"}

def unsupported_config_for(fuel, moderator):
    """Recompute the unsupported-config transparency list for the given
    fuel/moderator (mirrors parse() so web overrides stay consistent)."""
    unsupported = []
    if fuel not in SUPPORTED_FUELS:
        unsupported.append(f"燃料{fuel}(仅支持UO2/MOX)")
    if moderator not in SUPPORTED_MODS:
        unsupported.append(f"慢化剂{moderator}(仅支持H2O)")
    return unsupported

def _to_float(s):
    try:
        return float(s)
    except (ValueError, TypeError):
        return None

def _enrich_from_value(v, is_percent=False):
    """Disambiguate enrichment value.

    is_percent=True: value came with a % / 百分点 unit -> always divide by 100.
    is_percent=False: bare number -> v>1 treated as percent, v<=1 as fraction.
    (#neg-enr): negative values are returned (not None) so validate() flags
    them as out-of-bounds (越界) rather than silently becoming ‘missing’.
    Zero is still None (no enrichment stated).
    """
    if v is None or v == 0:
        return None
    if is_percent:
        return v / 100.0
    return v / 100.0 if v > 1 else v

# Ordered patterns: (regex, is_percent). Explicit-unit forms first, then
# bare-number forms. The is_percent flag prevents sub-1% misreads (e.g. "0.5%"
# must be 0.005, not 0.5).
ENRICH_PATTERNS = [
    # (#iso-enr): "铀-235富集度为90%" must yield 0.9, not 2.35. Two fixes:
    #  1) Allow an optional separator (为/是/=/:) between 富集度 and the number
    #     so "富集度为90%" matches instead of falling through to bare patterns.
    #  2) Bare-number patterns carry a (?<![-\d]) negative lookbehind so the
    #     isotope mass number in "铀-235"/"U-235" (preceded by '-') is never
    #     grabbed as an enrichment value (235/100 = 2.35 out-of-range error).
    (r"富集度\s*[为是=:]?\s*(-?[\d.]+)\s*%", True),            # 富集度为90% / 富集度-5%(#neg-enr)
    (r"(-?[\d.]+)\s*%\s*富集", True),              # 4.5%富集度 / -5%富集度
    (r"enrichment\s*(-?[\d.]+)\s*%", True),        # enrichment 4.5% / -5%
    (r"富集度\s*[为是=:]?\s*(-?[\d.]+)\s*个?百分点", True),    # 富集度为4.5个百分点 / -5个百分点
    (r"(-?[\d.]+)\s*个?百分点", True),             # 4.5个百分点 / -5个百分点
    (r"富集度\s*[为是=:]?\s*(-?[\d.]+)", False),                # 富集度为4.5 / 富集度-0.05 (bare, #neg-enr)
    (r"(?<![-\d])([\d.]+)\s*富集", False),                  # 4.5富集度 (reversed order, no %)
    (r"(?<![-\d])([\d.]+)\s*的?\s*uo2", False),             # 4.5UO2 / 4.5的UO2 (glued to fuel)
    (r"(?<![-\d])([\d.]+)\s*的?\s*二氧化铀", False),        # 4.5二氧化铀
]

def parse_enrichment(text):
    for pat, is_percent in ENRICH_PATTERNS:
        m = re.search(pat, text)
        if m:
            r = _enrich_from_value(_to_float(m.group(1)), is_percent=is_percent)
            if r is not None:
                return r
    return None

# MOX: reactor-grade plutonium isotopics (fraction of Pu in total heavy metal).
# First material extension: only reactor-grade is supported; weapons-grade is a
# future discrete slice. Values are atom fractions of the Pu vector.
PU_GRADE = "reactor_grade"
REACTOR_GRADE_PU = {
    "Pu238": 0.014, "Pu239": 0.603, "Pu240": 0.243,
    "Pu241": 0.094, "Pu242": 0.046,
}

# Ordered (regex, is_percent) for Pu content. Mirrors enrichment disambiguation.
PU_PATTERNS = [
    (r"钚\s*(-?[\d.]+)\s*%", True),              # 钚7% / 钚7.0%
    (r"(-?[\d.]+)\s*%\s*钚", True),              # 7%钚
    (r"pu\s*(?:含量|份额)?\s*(-?[\d.]+)\s*%", True),  # pu含量7% / pu 7%
    (r"(-?[\d.]+)\s*%\s*pu", True),              # 7%pu
    (r"(-?[\d.]+)\s*%\s*mox", True),            # 7%MOX (percent glued to mox)
    (r"钚\s*(-?[\d.]+)\s*个?百分点", True),      # 钚7个百分点
    (r"钚\s*(-?[\d.]+)", False),                  # 钚7 (bare)
    (r"(-?[\d.]+)\s*的?\s*mox", False),          # 7MOX / 7的MOX (glued)
]

def parse_pu_fraction(text):
    """Extract plutonium fraction (as 0~1) from a MOX description, or None."""
    for pat, is_percent in PU_PATTERNS:
        m = re.search(pat, text)
        if m:
            r = _enrich_from_value(_to_float(m.group(1)), is_percent=is_percent)
            if r is not None:
                return r
    return None


def parse_pitch(text):
    # (#unit-cm): accept 厘米 as an alias for cm so Chinese-only unit phrasing
    # ("栅距8.32厘米") is not silently dropped.
    m = re.search(r"栅距\s*(-?[\d.]+)\s*(?:cm|厘米)", text)
    if m: return float(m.group(1))
    m = re.search(r"pitch\s*(-?[\d.]+)\s*(?:cm|厘米)", text)
    if m: return float(m.group(1))
    return None

def parse_temp(text):
    m = re.search(r"温度\s*(?:均匀\s*为\s*|为\s*|等于\s*)?(-?[\d.]+)\s*k", text)
    if m: return float(m.group(1))
    m = re.search(r"(-?[\d.]+)\s*k\s*温度", text)
    if m: return float(m.group(1))
    # (#temp-bare): bare "291k" / "291 k" without the 温度 prefix, and
    # "291开尔文" / "291 k" Chinese-only phrasing.
    m = re.search(r"(?<![\d.])(-?[\d.]+)\s*k(?:\s|\b)", text)
    if m: return float(m.group(1))
    m = re.search(r"(-?[\d.]+)\s*开尔文", text)
    if m: return float(m.group(1))
    return None

HEIGHT_PATTERNS = [
    # (#height-bare): add bare 单字"高" LAST so "堆高"/"高度" win first; it only
    # fires for "高100cm" / "燃料高100cm" / "棒高100cm" phrasings that previously
    # fell through to None (silent infinite-lattice default). Safe because the
    # pattern requires 高 immediately followed by a number + length unit, so
    # "高温600K" / "高富集度4.5%" / "高密度" (高 + non-digit) never match.
    (r"(?:堆高|活性段高度|活性区高度|燃料高度|高度|高|height|active\s*height)\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    (r"(-?[\d.]+)\s*(?:cm|厘米)\s*(?:堆高|高度|height)", "cm"),
    (r"(?:堆高|高度|高|height)\s*(-?[\d.]+)\s*m\b", "m"),
]

def parse_height(text):
    """Extract active fuel height (cm) for finite-lattice (axial leakage) queries.

    A finite height selects the M2-route finite-lattice surrogate
    (k_eff = k_inf * P(B2, M2_eff)); its absence means an infinite lattice and
    the plain k_inf GP / tolerance path is used.  B2 = (pi/H)^2.
    """
    for pat, unit in HEIGHT_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is None:
                continue
            return v * 100.0 if unit == "m" else v
    return None

RADIUS_PATTERNS = [
    (r"(?:堆芯半径|芯体半径|活性区半径|core\s*radius)\s*(-?[\d.]+)\s*cm", "cm"),
    (r"(-?[\d.]+)\s*cm\s*(?:堆芯半径|芯体半径|活性区半径|core\s*radius)", "cm"),
    # generic 半径/radius, but NOT 燃料半径/芯块半径/包壳半径 (pin dims)
    (r"(?<!燃料)(?<!芯块)(?<!包壳)(?<!外)(?<!内)(?<!clad )(?<!fuel )(?<!pellet )(?<!outer )(?<!inner )(?:半径|radius)\s*(-?[\d.]+)\s*cm", "cm"),
    (r"(?<!燃料)(?<!芯块)(?<!包壳)(?<!外)(?<!内)(?<!clad )(?<!fuel )(?<!pellet )(?<!outer )(?<!inner )(?:半径|radius)\s*(-?[\d.]+)\s*m\b", "m"),
]

def parse_radius(text):
    """Extract core radius (cm) for radial-leakage (bare-cylinder) queries.

    A finite radius selects the M2-route finite-lattice surrogate in radial
    mode: B2 = (2.4048/R)^2.  M2 is isotropy-verified (see
    M2_anisotropy_report.md), so the same axial-trained M2 GP is reused.
    Height+radius together give 2-D leakage B2 = (pi/H)^2 + (2.4048/R)^2.
    """
    for pat, unit in RADIUS_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is None:
                continue
            return v * 100.0 if unit == "m" else v
    return None


# ---- Burnup / specific power (Phase 1: depletion axis) --------------------
# Burnup is the new axis that turns the cascade from point-query (fresh fuel)
# to time-integrated (depleted fuel).  parse_burnup extracts the target burnup
# in GWd/tHM; parse_power extracts the specific power in W/kgHM.  Both default
# to None (no burnup -> existing fresh-fuel cascade unchanged).

# Burnup unit conversion factors to GWd/tHM:
#   GWd/t  = GWd/tHM (identical, t = tonne of heavy metal)
#   MWd/kg = 1 GWd/t  (1 MWd/kg = 1000 MWd/t = 1 GWd/t)
#   MWd/t  = 0.001 GWd/t
BURNUP_PATTERNS = [
    (r"(?:burnup|\u71c3\u8017|bu)\s*[=:>]?\s*(-?[\d.]+)\s*(?:gwd[/\s]*(?:t|thm|hm)|gwd)", 1.0),
    (r"(-?[\d.]+)\s*(?:gwd[/\s]*(?:t|thm|hm)|gwd)\s*(?:burnup|\u71c3\u8017)", 1.0),
    (r"(-?[\d.]+)\s*gwd[/\s]*(?:t|thm|hm)\b", 1.0),
    (r"(?:burnup|\u71c3\u8017|bu)\s*[=:>]?\s*(-?[\d.]+)\s*(?:mwd[/\s]*(?:kg|kgu|kghm))", 1.0),
    (r"(-?[\d.]+)\s*mwd[/\s]*(?:kg|kgu|kghm)\b", 1.0),
    (r"(?:burnup|\u71c3\u8017|bu)\s*[=:>]?\s*(-?[\d.]+)\s*(?:mwd[/\s]*(?:t|thm|hm))", 0.001),
    (r"(-?[\d.]+)\s*mwd[/\s]*(?:t|thm|hm)\b", 0.001),
    (r"(?:burnup|\u71c3\u8017)\s*[=:>]?\s*(-?[\d.]+)(?!\s*(?:gwd|mwd|kwd))", 1.0),
]

def parse_burnup(text):
    """Extract target burnup in GWd/tHM, or None.

    Recognizes GWd/t, GWd/tHM, MWd/kg(U), MWd/tHM, and bare numbers after
    the burnup keyword (assumed GWd/t).  Returns None when no burnup is
    mentioned, keeping the query on the existing fresh-fuel cascade.
    """
    for pat, factor in BURNUP_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            # (#oob): keep any non-zero value so a negative burnup is flagged
            # by validate() instead of sign-flipped (reversed-order patterns)
            # or silently dropped. 0 -> None (fresh fuel, no depletion axis).
            if v is not None and v != 0:
                return round(v * factor, 6)
    return None

# Specific power unit conversion to W/kgHM:
#   kW/kg = kW/kgHM -> *1000
#   W/kg  = W/kgHM  -> *1
#   MW/t  = kW/kg   -> *1000
POWER_PATTERNS = [
    (r"(?:specific\s*power|\u6bd4\u529f\u7387|\u529f\u7387)\s*[=:>]?\s*(-?[\d.]+)\s*kw[/\s]*(?:kg|kghm|hm)", 1000.0),
    (r"(-?[\d.]+)\s*kw[/\s]*(?:kg|kghm|hm)\b", 1000.0),
    (r"(?:specific\s*power|\u6bd4\u529f\u7387|\u529f\u7387)\s*[=:>]?\s*(-?[\d.]+)\s*w[/\s]*(?:kg|kghm|hm)", 1.0),
    (r"(-?[\d.]+)\s*w[/\s]*(?:kg|kghm|hm)\b", 1.0),
    (r"(?:specific\s*power|\u6bd4\u529f\u7387|\u529f\u7387)\s*[=:>]?\s*(-?[\d.]+)\s*mw[/\s]*(?:t|thm|hm)", 1000.0),
    (r"(-?[\d.]+)\s*mw[/\s]*(?:t|thm|hm)\b", 1000.0),
]

def parse_power(text):
    """Extract specific power in W/kgHM, or None.

    Recognizes kW/kg(HM), W/kg(HM), MW/t(HM).  Returns None when not
    specified; the depletion script then uses DEFAULT_SPECIFIC_POWER.
    """
    for pat, factor in POWER_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            # (#oob): surface negatives to validate(); 0 -> None (no power).
            if v is not None and v != 0:
                return round(v * factor, 4)
    return None


FUEL_MASS_PATTERNS = [
    # (#fuel-mass): deterministic regex for UO2/uranium loading (装量)
    # so fuel_mass_g no longer depends solely on the LLM being alive.
    # kg/公斤/千克 must be matched before g/克. Anchored to the 装量
    # keyword so unrelated numbers (pitch, height, ...) are not grabbed.
    (r"装量\s*[=:]?\s*(-?[\d.]+)\s*kg\b", 1000.0),
    (r"装量\s*[=:]?\s*(-?[\d.]+)\s*(?:公斤|千克)", 1000.0),
    (r"装量\s*[=:]?\s*(-?[\d.]+)\s*g\b", 1.0),
    (r"装量\s*[=:]?\s*(-?[\d.]+)\s*克", 1.0),
]

def parse_fuel_mass(text):
    """Extract fuel loading / 装量 in grams, or None.

    Recognizes 装量 (fuel loading) followed by g/kg/克/公斤/千克.
    kg/公斤/千克 are converted to grams. Returns None when not specified;
    the value feeds infer_fuel_density (mass -> density back-calc).
    """
    for pat, factor in FUEL_MASS_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None and v > 0:
                return round(v * factor, 4)
    return None


def _match_map(text, mapping):
    """Longest-key-first match (CJK substring + ASCII word-boundary).

    CJK keys use plain substring match. ASCII formula keys (h2o, d2o, uo2,
    sic, ...) are matched with word boundaries so they are NOT found inside
    larger chemical formulas — e.g. "d2o" must not match inside "gd2o3",
    which would wrongly tag a Gd2O3-poisoned UO2 assembly as D2O-moderated.
    (#1 + Gd2O3/D2O false-positive fix)
    """
    for k, v in sorted(mapping.items(), key=lambda kv: len(kv[0]), reverse=True):
        if k.isascii():
            if re.search(r'(?<![a-z0-9])' + re.escape(k) + r'(?![a-z0-9])', text):
                return v, True
        elif k in text:
            return v, True
    return None, False

def parse_fuel(text):
    v, found = _match_map(text, FUEL_MAP)
    return (v if v is not None else "UO2"), found

MIXED_KEYWORDS = ["mixed water", "light and heavy", "轻水重水", "重水轻水",
    "轻重水混合", "重水轻水混合", "重水与轻水", "轻水与重水",
    "重水和轻水", "轻水和重水", "重水及轻水", "轻水及重水",
    "重水混合", "混合水", "轻水重水混合", "重水轻水混合物",
    "轻水重水混合物", "重水与轻水混合", "轻水与重水混合"]

def parse_moderator(text):
    # Mixed moderator: must be checked BEFORE the single-modifier _match_map,
    # because a mixed query contains both "轻水/水" and "重水/d2o" and the
    # longest-key match would otherwise resolve to D2O (3 chars > 水 1 char).
    low = text
    for kw in MIXED_KEYWORDS:
        if kw in low:
            return "mixed", True
    # (#mixed-mod): regex fallback — detect co-occurrence of heavy-water
    # (重水/d2o) and light-water (轻水/h2o/水) keywords separated by a short
    # connector (与/和/及/+/混合物), or either water type co-occurring with a
    # bare "混合" qualifier. Without this, "重水与轻水混合物" fell through to
    # _match_map which returned H2O (轻水 sorts before 重水 at equal length).
    import re as _re
    # word-boundary guard: "d2o" must NOT match inside "Gd2O3" (burnable
    # poison) — a borated-light-water assembly with Gd2O3 BP rods was
    # wrongly tagged "mixed" (heavy+light) because "d2o" is a substring
    # of "Gd2O3". The negative lookbehind excludes letter-prefixed hits.
    # (#moderator-vs-reflector): strip reflector-context material keywords so
    # "重水慢化，轻水反射层" is not misread as mixed (moderator=D2O, reflector=H2O).
    _mod = _re.sub(r'(?:轻水|重水|H2O|D2O|water)\s*(?:反射层|反射|reflector)', '', low, flags=_re.I)
    _mod = _re.sub(r'(?:反射层|反射|reflector)\s*(?:轻水|重水|H2O|D2O|water)', '', _mod, flags=_re.I)
    has_heavy = bool(_re.search(r"重水|(?<![a-zA-Z])d2o", _mod, _re.I))
    has_light = bool(_re.search(r"轻水|h2o", _mod, _re.I))
    if has_heavy and has_light:
        return "mixed", True
    if has_heavy and "混合" in _mod:
        return "mixed", True
    v, found = _match_map(_mod, MOD_MAP)
    return (v if v is not None else "H2O"), found

# D2O volume/mass fraction in a light+heavy water mixture (0~1). Only the
# heavy-water share is needed; light-water share = 1 - d2o_fraction.
D2O_FRAC_PATTERNS = [
    # (#d2o-order): try the reversed form "N%重水" (number BEFORE 重水) FIRST
    # so a two-share phrase like "30%重水70%轻水" binds 30 to the heavy-water
    # share (semantically "30% is heavy water"). The forward form "重水N%"
    # would otherwise grab "重水70%"=0.7 (wrong). Single-form "重水30%" still
    # resolves correctly: reversed form does not match (重水 is first), so it
    # falls through to the forward pattern below.
    (r"(-?[\d.]+)\s*%\s*(?:重水|d2o)", True),
    # (#d2o-molar): forward form 重水[N]% / 重水摩尔份额88.93% (Hcf003 Table 2).
    (r"(?:重水|d2o)\s*(?:摩尔份额|摩尔比例|摩尔含量|占比|份额|含量|比例|体积比|质量比)?\s*(-?[\d.]+)\s*%", True),
    (r"(?:d2o\s*fraction|d2o\s*份额|重水\s*份额|重水\s*比例|d2o\s*比例|重水\s*摩尔份额|重水\s*摩尔比例)\s*[=:]?\s*(-?[\d.]+)", False),
    (r"(?:重水|d2o)\s*(-?[\d.]+)\s*(?:轻水|h2o)", False),
]

def parse_d2o_fraction(text):
    """Extract D2O fraction (0~1) in a mixed moderator, or None."""
    for pat, is_percent in D2O_FRAC_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            # (#oob): 0 is valid (no D2O); negative -> validate() flags it.
            if v is not None:
                return v / 100.0 if is_percent else (v if v <= 1 else v / 100.0)
    return None

def parse_target(text):
    v, found = _match_map(text, TARGET_MAP)
    return (v if v is not None else "k_eff"), found

def parse_clad_material(text):
    """Extract cladding material (default Zircaloy-4).
    When multiple clad keywords appear (e.g. Zr-4 for fuel + SS for control
    rods), prefer the one appearing earliest in the text — the fuel cladding
    is always described first in benchmark specs."""
    best_pos = len(text) + 1
    best_val = None
    found = False
    for kw, val in CLAD_MAP.items():
        pos = text.find(kw)
        if 0 <= pos < best_pos:
            best_pos = pos
            best_val = val
            found = True
    return (best_val if best_val is not None else "Zircaloy-4"), found

def parse_geometry_type(text):
    """Extract lattice geometry (default square pin-cell).

    square is the validated cascade/template path; plate/sphere/hex parse here
    and route straight to VM (can_serve_cascade returns False for them).
    """
    v, found = _match_map(text, GEOMETRY_MAP)
    return (v if v is not None else "square"), found

# Fuel/clad dimensions (cm). Defaults match the validated PWR pin-cell so
# queries that omit them stay on the existing GP path; explicit non-default
# values push the query off the cascade to VM.
R_FUEL_PATTERNS = [
    (r"(?:燃料半径|芯块半径|fuel\s*radius|r_fuel)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "r"),
    (r"(?:燃料半径|芯块半径|fuel\s*radius|r_fuel)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "r"),
    (r"(?:芯块直径|燃料直径|pellet\s*diameter|pellet\s*dia)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "d"),
    (r"(?:芯块直径|燃料直径|pellet\s*diameter|pellet\s*dia)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "d"),
]

def parse_fuel_radius(text):
    for pat, unit, kind in R_FUEL_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                v = v / 10.0 if unit == "mm" else v
                return v / 2.0 if kind == "d" else v
    return None

CLAD_DIM_PATTERNS = [
    # (#clad-id-歧义): split 包壳内径 out of the radius(r) pattern. Chinese
    # 内径/外径 are DIAMETERS (径=diameter), so 内径 must use the diameter(d)
    # branch (÷2) to match 外径's handling — otherwise "外径9.5mm,内径8.36mm"
    # yields ro=0.475(÷2) but ri=0.836(not ÷2), a unit mismatch that trips
    # the ri>ro guard. clad inner radius / r_clad_in stay on the r branch
    # (English "radius" is unambiguous). d patterns are listed AFTER the r
    # patterns so they win on overlap (mirrors how 外径 already works).
    (r"(?:clad\s*inner\s*radius|r_clad_in)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "in", "r"),
    (r"(?:包壳外径|包壳外半径|包壳半径|clad\s*(?:outer\s*)?radius|r_clad_out)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "out", "r"),
    (r"(?:包壳外径|包壳外半径|包壳半径|clad\s*(?:outer\s*)?radius|r_clad_out)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "out", "r"),
    (r"(?:clad\s*inner\s*radius|r_clad_in)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "in", "r"),
    # (#clad-inner-radius): 包壳内半径 = inner RADIUS (no /2), distinct from
    # 包壳内径 = inner DIAMETER (/2 below). 半径=radius, 径=diameter.
    (r"包壳内半径\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "in", "r"),
    (r"包壳内半径\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "in", "r"),
    (r"(?:棒外径|包壳外径|rod\s*(?:outer\s*)?diameter|clad\s*(?:outer\s*)?diameter)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "out", "d"),
    (r"(?:棒外径|包壳外径|rod\s*(?:outer\s*)?diameter|clad\s*(?:outer\s*)?diameter)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "out", "d"),
    # 包壳内径/内直径 = inner DIAMETER (÷2), symmetric with 包壳外径 above.
    # (#inner-od): 内(?:径|直径) accepts 内直径 alongside 内径.
    (r"包壳内(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "in", "d"),
    (r"包壳内(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "in", "d"),
    (r"(?:包壳厚度|包壳壁厚|clad\s*thickness|wall\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "thick", "t"),
    (r"(?:包壳厚度|包壳壁厚|clad\s*thickness|wall\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "thick", "t"),
    # (#bare-wall): bare 壁厚 (no 包壳 prefix); (?<!管) skips adjacent 导向管壁厚
    # and the GT-context guard below skips a ，壁厚 that continues a guide-tube spec
    # (e.g. "导向管外径11.42mm，壁厚0.041cm").
    (r"(?<!管)壁厚\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "thick", "t"),
    (r"(?<!管)壁厚\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "thick", "t"),
    # bare 外径/外直径 fallback (e.g. "包壳管(外径0.95 cm") when no 棒外径/包壳外径
    # prefix is present; (?<!管) avoids matching guide-tube "导向管外径".
    # (#bare-od): bare 外径/外直径 fallback; (?<!管) skips 导向管外径.
    # (#od-zhijing): 外(?:径|直径) matches 外径 and 外直径.
    (r"(?<!管)外(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "out", "d"),
    (r"(?<!管)外(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "out", "d"),
    # (#bare-id): bare 内径/内直径 fallback (e.g. "内径0.8 cm");
    # (?<!管) skips 导向管内径 so it is not stolen as clad.
    (r"(?<!管)内(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm", "in", "d"),
    (r"(?<!管)内(?:径|直径)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm", "in", "d"),
]

def parse_clad_dims(text):
    """Return (r_clad_in, r_clad_out) in cm, or (None, None).
    Handles radius, diameter (->/2), and thickness (ro - thick -> ri)."""
    ri = ro = thick = None
    # (#gt-guard): when 导向管 appears ANYWHERE in the text, a bare
    # 外径/内径/壁厚 (no 包壳/棒 prefix, marked (?<!管)) is ambiguous -- it
    # most likely belongs to the guide tube. Suppress bare clad fallbacks
    # entirely rather than risk silently stealing a guide-tube dimension
    # (which would fabricate a wrong clad geometry with no validation
    # error). Explicit 包壳外径/棒外径 (prefixed patterns) are unaffected.
    # This is more robust than a distance-based position guard, which
    # failed past its 30-char window (a long run of commas still stole).
    has_gt = "导向管" in text
    for pat, unit, which, kind in CLAD_DIM_PATTERNS:
        bare = pat.startswith(r"(?<!管)")
        if bare and has_gt:
            continue
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                v = v / 10.0 if unit == "mm" else v
                if kind == "d":
                    v = v / 2.0
                if which == "in":
                    ri = v
                elif which == "out":
                    ro = v
                elif which == "thick":
                    thick = v
    # derive inner radius from outer radius minus wall thickness
    if ri is None and ro is not None and thick is not None:
        ri = ro - thick
    return ri, ro

FUEL_DENSITY_PATTERNS = [
    # (#unit-density): accept g/cm³ / 克每立方厘米 / 克/立方厘米 so Chinese-
    # only density phrasing is recognised; also accept uo2密度 prefix.
    (r"(?:芯块密度|燃料密度|uo2\s*密度|fuel\s*density|density)\s*[=:]?\s*(-?[\d.]+)\s*g/cm3", "g/cm3"),
    (r"(?:芯块密度|燃料密度|uo2\s*密度|fuel\s*density|density)\s*[=:]?\s*(-?[\d.]+)\s*g/cc", "g/cc"),
    (r"(?:芯块密度|燃料密度|uo2\s*密度|fuel\s*density|density)\s*[=:]?\s*(-?[\d.]+)\s*克(?:每|/)立方厘米", "g/cm3"),
    # (#density-bare): bare 密度10.0 (no unit) -> domain-conventional g/cm3.
    # Tried LAST so explicit g/cm3/g/cc/克每立方厘米 win first. Requires a
    # density keyword so an unrelated number is not grabbed.
    (r"(?:芯块密度|燃料密度|uo2\s*密度|fuel\s*density|density)\s*[=:]?\s*(-?[\d.]+)", "g/cm3"),
]

def parse_fuel_density(text):
    """Extract fuel density (g/cm3), or None."""
    for pat, _u in FUEL_DENSITY_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                return v
    return None

# Reflector layer around the core. Only the presence + thickness + material
# are parsed; the side (bottom/lateral/full) defaults to full wrap. The
# reflector is never on the GP path -> always routes to VM.
REFLECTOR_MAT_MAP = {
    "轻水反射": "H2O", "水反射": "H2O", "water reflector": "H2O",
    "重水反射": "D2O", "d2o reflector": "D2O",
    "石墨反射": "Graphite", "graphite reflector": "Graphite",
    "铍反射": "Beryllium", "铍反射层": "Beryllium",
    "be reflector": "Beryllium", "be反射": "Beryllium", "be反射层": "Beryllium",
    "反射层": "H2O", "reflector": "H2O",
}
REFLECTOR_THICKNESS_PATTERNS = [
    # 反射层厚度30 cm / 反射层 30 cm / reflector 30 cm (direct, optional 厚度).
    # (#refl-sep): accept 为/是/约/≥ between keyword and number so
    # "反射层厚度为20cm" / "反射层厚度约20cm" parse instead of silently
    # defaulting to 30 cm. (#refl-sign): -? captures the sign so "-20cm" is
    # returned for validate() to flag, not dropped (silent 30 cm) or read as 20.
    (r"(?:反射层|reflector)\s*(?:厚度?|thickness?)?\s*[≥>~=:为是约]*\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    # 反射层……厚度……30 cm — gap/punctuation between 反射层 and 厚度
    # (e.g. "反射层,厚度30 cm" / "反射层在…上下,厚度≥20 cm"); requires 厚度
    # so an unrelated number between them is not grabbed.
    (r"(?:反射层|reflector).{0,30}?(?:厚度|thickness)\s*[≥>~=:为是约]*\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    # 30 cm反射层 (reversed order)
    (r"(-?[\d.]+)\s*(?:cm|厘米)\s*(?:反射层|reflector)", "cm"),
    (r"(?:反射层|reflector)\s*(?:厚度?|thickness?)?\s*[≥>~=:为是约]*\s*(-?[\d.]+)\s*m\b", "m"),
    # (#refl-bare): abbreviated phrasing with NO unit — "反射层厚20" /
    # "反射层厚度20". Reflector thickness is domain-conventionally cm, so a
    # bare number after the 厚(度) keyword is read as cm instead of silently
    # falling back to the 30 cm default. Requires 厚 so an unrelated number
    # (e.g. a pitch value) is not grabbed. Bare forms are tried LAST so any
    # explicit cm/厘米/m unit match wins first.
    (r"(?:反射层|reflector)\s*厚度?\s*[≥>~=:为是约]*\s*(-?[\d.]+)", "cm"),
    (r"(?:反射层|reflector).{0,30}?厚度?\s*[≥>~=:为是约]*\s*(-?[\d.]+)", "cm"),
]

def parse_reflector(text):
    """Return (material, thickness_cm, sides) or (None, None, None).
    Explicitly detects 无反射层/no reflector before any keyword match."""
    if re.search(r"无反射层|无反射|no\s*reflector|不含反射", text):
        return None, None, None
    """Return (material, thickness_cm, sides) or (None, None, None).

    Material defaults to H2O when a reflector is mentioned without a type;
    thickness is None when a reflector is present but unqualified (parse()
    then applies + flags the 30 cm default). sides lists which faces the
    reflector wraps:
      ["bottom"] bottom-only (e.g. Hcf003 thick bottom water reflector),
      ["top"] top-only, ["side"] lateral-only, or
      ["side","bottom","top"] full wrap when unqualified.
    """
    mat, found = _match_map(text, REFLECTOR_MAT_MAP)
    if not found:
        return None, None, None
    if mat is None:
        mat = "H2O"
    thick = None
    for pat, unit in REFLECTOR_THICKNESS_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            # (#refl-sign): keep the parsed value (any sign) so an out-of-range
            # thickness is surfaced to validate() instead of silently dropped.
            if v is not None:
                thick = v * 100.0 if unit == "m" else v
                break
    # No explicit thickness matched -> leave None. parse() applies + flags the
    # 30 cm default; returning None here keeps this regex layer default-free
    # (mirrors parse_pitch/parse_temp which return None, not a hidden default).
    # (#refl-sides): additive detection — a query may mention MULTIPLE faces
    # (e.g. "底部及侧向均布置"), so each face is checked independently and
    # combined into a list. The old if/elif chain returned only the first
    # match, so "底部及侧向" yielded ["bottom"] and dropped the side reflector.
    # "侧向" is also added (previously only "侧面"/"侧反射" were recognised).
    low = text
    sides = []
    if "底部" in low or "底反射" in low or "bottom" in low:
        sides.append("bottom")
    if "顶部" in low or "顶反射" in low or "top" in low:
        sides.append("top")
    if ("侧面" in low or "侧向" in low or "侧反射" in low or
            "lateral" in low or "径向" in low or "side" in low):
        sides.append("side")
    if not sides:
        sides = ["side", "bottom", "top"]
    return mat, thick, sides


# Multi-pin lattice: number of fuel pins and the lattice arrangement.
# n_pins>1 means a real multi-pin lattice (e.g. 19 rods in a hex tank),
# distinct from the single pin-cell geometry_type. lattice_type selects
# HexLattice (triangular pitch) vs RectLattice (square pitch).
LATTICE_MAP = {
    "三角栅格": "hex", "三角排列": "hex", "triangular": "hex", "三角形": "hex",
    "六角栅格": "hex", "hex lattice": "hex",
    "六角": "hex", "六边形": "hex", "hexagonal": "hex",
    "方形栅格": "square", "方阵": "square", "正方形": "square", "正方形排列": "square",
    "正方形栅格": "square", "square lattice": "square",
}

def parse_n_pins(text):
    """Extract number of fuel pins, or None.

    Recognizes Chinese (19根燃料棒 / 19个棒) and English benchmark phrasing
    (19 cylinders, 19 rods, 19 fuel tubes, 19 fuel elements, 19 pins).
    """
    # (#npins-gap): allow descriptive words between the counter (根/条/个) and
    # the pin noun, e.g. "19根高富集度二氧化铀燃料圆柱" — the old pattern only
    # permitted whitespace, so n_pins came back None and the geometry silently
    # degraded to a single pin-cell (k~0.36, wrong config image). The gap is
    # restricted to CJK/latin alphanumerics + value punctuation (./%/) and
    # upper-case letters (UO2/MOX), bounded so it cannot grab an unrelated number.
    m = re.search(r"(-?\d+)\s*(?:根|条|个)[\u4e00-\u9fa5a-zA-Z0-9\s.%/]{0,30}?(?:燃料棒|燃料元件|燃料圆柱|燃料管|棒|圆柱|pin)", text)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    # English: "19 highly enriched uranium dioxide cylinders" — allow a gap of
    # words between the number and the pin noun.
    m = re.search(r"(-?\d+)\s*[a-z\s]{0,45}?(?:pins?|rods?|cylinders?|fuel\s+tubes?|fuel\s+elements?)\b", text)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    return None

def parse_lattice_type(text):
    """Return (lattice_type, found). Defaults to (None, False)."""
    for k, v in sorted(LATTICE_MAP.items(), key=lambda kv: len(kv[0]), reverse=True):
        if k in text:
            return v, True
    return None, False


# ---- Assembly-level descriptors (17×17 PWR fuel assembly) ----------------
# These extend the single-pin-cell parser to full fuel-assembly specs:
# lattice array size, guide/instrument tubes, control rods, burnable poison,
# soluble boron, system pressure, and explicit material densities / isotopics.
# They are parsed for completeness & transparency; the cascade still routes
# multi-pin assemblies to the VM/template lattice branch (can_serve_cascade).

# ---- plate-geometry dimensions (board/slab fuel) --------------------
# Plate fuel has no cylindrical pin: '板厚' is the fuel slab half-thickness
# (mapped to r_fuel), '板间距' is the water-channel gap (mapped to pitch),
# '宽度' the plate width, and 'N块板' the plate count (mapped to n_pins).
# These were previously un-parsed, so a plate query silently lost its fuel
# thickness and GeometrySpec hard-stopped on a missing r_fuel (#plate).
PLATE_THICKNESS_PATTERNS = [
    (r"(?:燃料板厚|板厚|fuel\s*thickness|plate\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    (r"(?:燃料板厚|板厚|fuel\s*thickness|plate\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm"),
]
PLATE_GAP_PATTERNS = [
    (r"(?:板间距|水道间距|板间水道|water\s*channel|channel\s*gap|plate\s*gap)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    (r"(?:板间距|水道间距|板间水道|water\s*channel|channel\s*gap|plate\s*gap)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm"),
]
PLATE_COUNT_PATTERNS = [
    (r"(-?\d+)\s*(?:块板|块燃料板|块板元件|plates?|fuel\s*plates?)", "count"),
]
PLATE_WIDTH_PATTERNS = [
    (r"(?:宽度|板宽|plate\s*width|width)\s*[=:]?\s*(-?[\d.]+)\s*(?:cm|厘米)", "cm"),
    (r"(?:宽度|板宽|plate\s*width|width)\s*[=:]?\s*(-?[\d.]+)\s*mm", "mm"),
]

def _match_first(text, patterns):
    for pat, unit in patterns:
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                return v / 10.0 if unit == "mm" else v
    return None

def parse_plate_dims(text):
    """Return (fuel_thickness, gap, width, n_plates) for plate geometry, or Nones.

    fuel_thickness is the full slab thickness; GeometrySpec maps its half to
    r_fuel (a plate is symmetric about x=0, so fuel spans +/- t/2).
    """
    _np = None
    for pat, _u in PLATE_COUNT_PATTERNS:
        m = re.search(pat, text)
        if m:
            v = int(m.group(1))
            if v > 0:
                _np = v
                break
    if _np is None:
        _np = parse_n_pins(text)
    return (_match_first(text, PLATE_THICKNESS_PATTERNS),
            _match_first(text, PLATE_GAP_PATTERNS),
            _match_first(text, PLATE_WIDTH_PATTERNS),
            _np)

def parse_lattice_size(text):
    """Extract square-lattice array size N from 'N×N' / 'NxN' (e.g. 17×17).

    Returns N (int) or None. Only matches when N×N is tied to a
    lattice/assembly keyword so unrelated '4×4' figures are not picked up.
    """
    m = re.search(r'(-?\d+)\s*[×x\*]\s*\d+\s*(?:正方形|方形|栅格|组件|燃料组件|lattice|assembly)', text)
    if m:
        v = int(m.group(1))
        if 2 <= v <= 50:
            return v
    return None

def parse_boron(text):
    """Extract soluble-boron concentration (ppm), e.g. '硼浓度1000 ppm'."""
    m = re.search(r'硼(?:浓度|含量|份额)?\s*[=:]?\s*(-?[\d.]+)\s*ppm', text)
    if m:
        return _to_float(m.group(1))
    m = re.search(r'boron\s*[=:]?\s*(-?[\d.]+)\s*ppm', text)
    if m:
        return _to_float(m.group(1))
    return None

def parse_pressure(text):
    """Extract system pressure (MPa), e.g. '压力15.5 MPa'."""
    m = re.search(r'压力\s*[=:]?\s*(-?[\d.]+)\s*mpa', text)
    if m:
        return _to_float(m.group(1))
    m = re.search(r'pressure\s*[=:]?\s*(-?[\d.]+)\s*mpa', text)
    if m:
        return _to_float(m.group(1))
    return None

def parse_guide_tube_count(text):
    """Extract number of guide tubes, e.g. '24根导向管'."""
    m = re.search(r'(-?\d+)\s*(?:根|条|个)\s*导向管', text)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    return None

def parse_guide_tube_dims(text):
    """Return (inner_r_cm, outer_r_cm) of guide tubes, or (None, None).

    '导向管内径1.072 cm,壁厚0.041 cm' -> id=1.072, wall=0.041 ->
    inner_r=0.536, outer_r=0.577.
    """
    id_cm = wall = od_cm = None
    # (#gt-mm): accept mm as well as cm (mm -> /10) so '导向管内径10.72mm'
    # is not silently dropped. 内径/外径 are diameters (/2 below).
    # (#gt-sep): ；; act as in-clause separators (like ，), not scope
    # boundaries, so "导向管内径10.72mm；外径11.42mm" parses. (?<!包壳)(?<!棒)
    # stops a 包壳内径/棒内径 in the same clause being stolen as a GT dim.
    m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)内径\s*[=:]?\s*(-?[\d.]+)\s*cm', text)
    if m:
        id_cm = _to_float(m.group(1))
    if id_cm is None:
        m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)内径\s*[=:]?\s*(-?[\d.]+)\s*mm', text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                id_cm = v / 10.0
    m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)外径\s*[=:]?\s*(-?[\d.]+)\s*cm', text)
    if m:
        od_cm = _to_float(m.group(1))
    if od_cm is None:
        m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)外径\s*[=:]?\s*(-?[\d.]+)\s*mm', text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                od_cm = v / 10.0
    m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)(?:壁厚|管壁厚|wall\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*cm', text)
    if m:
        wall = _to_float(m.group(1))
    if wall is None:
        m = re.search(r'导向管[^。]{0,30}?(?<!包壳)(?<!棒)(?:壁厚|管壁厚|wall\s*thickness)\s*[=:]?\s*(-?[\d.]+)\s*mm', text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                wall = v / 10.0
    if id_cm is None and od_cm is not None and wall is not None:
        id_cm = od_cm - 2 * wall
    if id_cm is None:
        return None, None
    inner_r = id_cm / 2.0
    outer_r = (od_cm / 2.0) if od_cm is not None else (inner_r + (wall or 0.0))
    # (#gt-sign): drop non-positive radii (e.g. a typo'd negative 内径) instead
    # of building a degenerate guide tube; safe miss beats a wrong geometry.
    if inner_r <= 0 or outer_r <= 0:
        return None, None
    return inner_r, outer_r

def parse_measurement_tube(text):
    """Extract number of central measurement/instrument tubes."""
    m = re.search(r'(-?\d+)\s*(?:根|条|个)\s*(?:中心)?(?:测量管|仪表管|instrument\s*tube)', text)
    if m:
        v = int(m.group(1))
        if v > 0:
            return v
    return None

def parse_control_rods(text):
    """Return (n_control_rods, material) or (None, None).

    '8根导向管内插入Ag-In-Cd控制棒' -> (8, 'Ag-In-Cd').
    """
    n = None
    # Gap must not cross item separators/counters, else
    # "264根燃料棒,...,8根控制棒" grabs 264.
    m = re.search(r'(-?\d+)\s*(?:根|条|个)[^。；;、，,根条个]{0,40}?控制棒', text)
    if m:
        n = int(m.group(1))
        if n <= 0:
            n = None
    mat = None
    if 'ag-in-cd' in text or '银铟镉' in text:
        mat = 'Ag-In-Cd'
    elif re.search(r'(?<![a-z0-9])b4c(?![a-z0-9])', text) or '碳化硼' in text:
        mat = 'B4C'
    elif 'hafnium' in text or '铪' in text:
        mat = 'Hf'
    if n is None and mat is None:
        return None, None
    return n, mat

def parse_burnable_poison(text):
    """Return (n_bp_rods, gd2o3_wt_pct) or (None, None).

    '16根为可燃毒物棒,Gd2O3含量8 wt%' -> (16, 8.0).
    """
    n = None
    m = re.search(r'(-?\d+)\s*(?:根|条|个)[^。；;、，,根条个]{0,20}?可燃毒物', text)
    if m:
        n = int(m.group(1))
        if n <= 0:
            n = None
    gd = None
    m = re.search(r'gd2o3[^。；;%]{0,15}?(-?[\d.]+)\s*(?:wt\s*)?%', text)
    if m:
        gd = _to_float(m.group(1))
    if n is None and gd is None:
        return None, None
    return n, gd

def parse_fuel_td(text):
    """Extract fuel theoretical density (%TD), e.g. '理论密度95%'."""
    m = re.search(r'理论密度\s*[=:]?\s*(-?[\d.]+)\s*%?', text)
    if m:
        return _to_float(m.group(1))
    return None

def parse_clad_density(text):
    """Extract cladding density (g/cm3), e.g. '包壳管(…,密度6.55 g/cm3)'. """
    for pat in (
        r'(?:包壳|clad)\s*密度\s*[=:]?\s*(-?[\d.]+)\s*g/cm3',
        r'(?:包壳|clad)\s*密度\s*[=:]?\s*(-?[\d.]+)',
        r'(?:包壳|clad)(?:(?!包壳|clad)[^。；;]){1,50}?密度\s*[=:]?\s*(-?[\d.]+)\s*g/cm3',
        # (#density-bare): bare 包壳密度6.55 (no unit) -> g/cm3.
        r'(?:包壳|clad)(?:(?!包壳|clad)[^。；;]){1,50}?密度\s*[=:]?\s*(-?[\d.]+)',
    ):
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                return v
    return None

def parse_moderator_density_explicit(text):
    """Extract explicitly-stated moderator/water density (g/cm3).

    Matches '慢化剂…密度0.66 g/cm3', '轻水密度0.66 g/cm3',
    'moderator density 0.66 g/cm3'. Returns None when not stated, so the
    temperature-based water_density() table is used instead.
    """
    for pat in (
        r'(?:慢化剂|冷却剂|moderator|coolant)[^。；;]{0,60}?密度\s*[=:]?\s*(-?[\d.]+)\s*g/cm3',
        r'(?:水密度|轻水密度|water\s*density|moderator\s*density)\s*[=:]?\s*(-?[\d.]+)\s*g/cm3',
    ):
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None:
                return v
    return None

def parse_water_ho_ratio(text):
    """Extract the light-water H:O atom ratio, e.g. '\u6c34H:O=2.0045'.

    Default (unstated) is the official BEAVRS H:O = 2.0046 (same as
    openmc.examples pwr_pin_cell / pwr_assembly); an explicit ratio still
    overrides it. Returns None when not stated.
    """
    for pat in (
        r'(?:水|轻水|h2o)?\s*h\s*1?\s*[:/]\s*o\s*(?:16)?\s*[=:]?\s*([\d.]+)',
        r'(?:水|轻水)?\s*氢氧(?:原子)?比\s*[=:]?\s*([\d.]+)',
    ):
        m = re.search(pat, text)
        if m:
            v = _to_float(m.group(1))
            if v is not None and 1.2 <= v <= 2.8:
                return v
    return None


def parse_boron_ho_ratio(text):
    """Extract an explicit B:H2O atom-ratio override, e.g. '\u787c:H2O=0.001630'.

    The default ppm model now maps 1000 ppm to the official BEAVRS
    B/H2O = 1.6303e-3 (openmc.examples pwr_pin_cell / pwr_assembly); an
    explicit ratio still overrides it.  Returns None when not stated.
    """
    for pat in (
        r'(?:\u787c|b)\s*[:/]\s*h2o\s*[=:]?\s*([\d.]+(?:e-?\d+)?)',
        r'(?:\u787c|b)\s*[:/]\s*o(?:16)?\s*[=:]?\s*([\d.]+(?:e-?\d+)?)',
        r'\u787c(?:\u539f\u5b50)?\u6bd4\s*[=:]?\s*([\d.]+(?:e-?\d+)?)',
    ):
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            v = _to_float(m.group(1))
            if v is not None and 0.0 < v < 0.01:
                return v
    return None


def parse_u_isotopics(text):
    """Return dict of U-isotope wt% (u234/u235/u238) or empty dict.

    '含234U 0.04 wt%、235U 4.5 wt%、238U 95.46 wt%' ->
    {'u234':0.04, 'u235':4.5, 'u238':95.46}.
    """
    out = {}
    for m in re.finditer(r'(\d{3})u\s*(-?[\d.]+)\s*(?:wt\s*)?%', text):
        iso = int(m.group(1))
        val = _to_float(m.group(2))
        if iso in (234, 235, 236, 238) and val is not None and val >= 0:
            out['u%d' % iso] = val
    return out


def parse_feedback_intent(text):
    """Return (mode, found): separated | apparent | None.

    separated asks for the Doppler/MTC breakdown (needs the fuel_T stencil);
    apparent asks for the single isothermal dk/dT.  Separated is checked first
    so a query mentioning both resolves to the separated route.
    """
    for kw in SEPARATED_KEYWORDS:
        if kw in text:
            return "separated", True
    for kw in APPARENT_KEYWORDS:
        if kw in text:
            return "apparent", True
    return None, False

# representative PWR-pressure (15.5 MPa) light water density by temperature.
# <=700K is the validated case-library / GP training range. >700K (supercritical
# / high-temp steam) values are approximate estimates so the density keeps
# decreasing instead of silently clamping to 0.400 -- the old clamp returned
# 0.400 for 800/1000/1200K, physically wrong and silently feeding bad VM
# inputs. The validated modeling range remains <=700K. (#6)
WATER_RHO = {293: 1.0, 293.6: 1.0, 300: 0.997, 400: 0.937, 500: 0.832,
             600: 0.661, 700: 0.400, 800: 0.180, 900: 0.120,
             1000: 0.090, 1200: 0.060}

def water_density(temp_k):
    # (#no-temp): missing temperature -> room-temperature water (1.0 g/cm3 at
    # 293K), NOT the 600K table value 0.661. The old silent 0.661 fallback was
    # a non-obvious default; 293K is the physically intuitive room-temp choice.
    if temp_k is None: return 1.0
    keys = sorted(WATER_RHO)
    if temp_k in WATER_RHO: return WATER_RHO[temp_k]
    if temp_k <= keys[0]: return WATER_RHO[keys[0]]
    if temp_k >= keys[-1]: return WATER_RHO[keys[-1]]
    for i in range(len(keys)-1):
        if keys[i] <= temp_k <= keys[i+1]:
            f = (temp_k - keys[i]) / (keys[i+1] - keys[i])
            return round(WATER_RHO[keys[i]]*(1-f) + WATER_RHO[keys[i+1]]*f, 3)
    return 0.661

# Moderator density by type at the given temperature. H2O reuses the validated
# WATER_RHO table; D2O/Graphite use representative defaults so the script
# generator has a physically reasonable density without a user input. These
# never feed the GP (non-H2O queries skip the cascade), so approximate values
# only affect the VM run.
D2O_RHO = {300: 1.104, 400: 1.034, 500: 0.944, 600: 0.778, 700: 0.540,
           800: 0.242, 900: 0.160}
GRAPHITE_RHO = 1.90

def moderator_density(moderator, temp_k):
    """Best-effort moderator density (g/cm3) by type and temperature."""
    if moderator == "D2O":
        if temp_k is None:
            return 0.778
        keys = sorted(D2O_RHO)
        if temp_k <= keys[0]:
            return D2O_RHO[keys[0]]
        if temp_k >= keys[-1]:
            return D2O_RHO[keys[-1]]
        for i in range(len(keys) - 1):
            if keys[i] <= temp_k <= keys[i + 1]:
                f = (temp_k - keys[i]) / (keys[i + 1] - keys[i])
                return round(D2O_RHO[keys[i]] * (1 - f) + D2O_RHO[keys[i + 1]] * f, 3)
        return 0.778
    if moderator == "Graphite":
        return GRAPHITE_RHO
    if moderator == "mixed":
        # mass-weighted blend of H2O and D2O densities; d2o_fraction carried
        # in a separate field by parse(). Fall back to pure H2O if unknown.
        return water_density(temp_k)
    return water_density(temp_k)

# ---- P0#1: physical boundary validation ---------------------------------
# Out-of-bounds extracted params are a hard error: terminate, never silently
# clamp or fall back to a default value. Missing params (None) are NOT errors
# here (handled separately by the missing list + P1 transparency).
# Fuel-aware: UO2 enrichment 0~100%, MOX Pu fraction 0~15% (typical LWR range).
PHYS_BOUNDS = {
    "enrichment": (0.0, 1.0, "富集度应在0~100%之间"),
    "temp_K": (273.0, 1200.0, "温度应在273~1200K之间"),
    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),
    "height_cm": (1.0, 1000.0, "堆高应在1~1000cm之间"),
    "radius_cm": (1.0, 2000.0, "堆芯半径应在1~2000cm之间"),
    "burnup_GWd_t": (0.0, 200.0, "burnup should be 0~200 GWd/tHM"),
    "boron_ppm": (0.0, 10000.0, "硼浓度应在0~10000 ppm之间"),
    "pressure_MPa": (0.0, 25.0, "压力应在0~25 MPa之间"),
    # (#oob-bounds): params whose negatives were previously sign-stripped by
    # `([\d.]+)` (read as +|v|) or silently dropped (`v > 0` filter) now carry
    # explicit bounds so validate() flags them instead. Strict-lower (>0) keys
    # are listed in the exclusive tuple below; the rest use inclusive bounds.
    "fuel_density": (0.0, 25.0, "燃料密度应大于0(单位g/cm3)"),
    "clad_density": (0.0, 25.0, "包壳密度应大于0(单位g/cm3)"),
    "moderator_density_explicit": (0.0, 25.0, "慢化剂密度应大于0(单位g/cm3)"),
    "reflector_thickness_cm": (0.0, 500.0, "反射层厚度应大于0(单位cm)"),
    "fuel_td_pct": (0.0, 100.0, "理论密度应在0~100%之间"),
    "gd2o3_wt_pct": (0.0, 100.0, "Gd2O3含量应在0~100%之间"),
    "d2o_fraction": (0.0, 1.0, "重水份额应在0~100%之间"),
    "specific_power_W_kgHM": (0.0, 200000.0, "比功率应在0~200000 W/kgHM之间"),
}
PHYS_BOUNDS_MOX = {
    "enrichment": (0.0, 0.15, "MOX钚份额应在0~15%之间"),
    "temp_K": (273.0, 1200.0, "温度应在273~1200K之间"),
    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),
    "height_cm": (1.0, 1000.0, "堆高应在1~1000cm之间"),
    "radius_cm": (1.0, 2000.0, "堆芯半径应在1~2000cm之间"),
    "burnup_GWd_t": (0.0, 200.0, "burnup should be 0~200 GWd/tHM"),
    "boron_ppm": (0.0, 10000.0, "硼浓度应在0~10000 ppm之间"),
    "pressure_MPa": (0.0, 25.0, "压力应在0~25 MPa之间"),
    "fuel_density": (0.0, 25.0, "燃料密度应大于0(单位g/cm3)"),
    "clad_density": (0.0, 25.0, "包壳密度应大于0(单位g/cm3)"),
    "moderator_density_explicit": (0.0, 25.0, "慢化剂密度应大于0(单位g/cm3)"),
    "reflector_thickness_cm": (0.0, 500.0, "反射层厚度应大于0(单位cm)"),
    "fuel_td_pct": (0.0, 100.0, "理论密度应在0~100%之间"),
    "gd2o3_wt_pct": (0.0, 100.0, "Gd2O3含量应在0~100%之间"),
    "d2o_fraction": (0.0, 1.0, "重水份额应在0~100%之间"),
    "specific_power_W_kgHM": (0.0, 200000.0, "比功率应在0~200000 W/kgHM之间"),
}

def validate(params):
    """Return error message if any extracted param violates physical bounds.

    pitch uses a strict >0 lower bound (0 is a degenerate/zero-division geometry);
    enrichment and temp use inclusive bounds per spec. The enrichment bound is
    fuel-aware: MOX interprets `enrichment` as the Pu fraction (0~15%).
    """
    bounds = PHYS_BOUNDS_MOX if params.get("fuel") == "MOX" else PHYS_BOUNDS
    # sphere (pebble bed) and plate geometries have no rod pitch; pitch_cm
    # is irrelevant and must not be bounds-checked (a stray LLM-filled value
    # e.g. reflector thickness caused a false out-of-bounds rejection).
    _geom = params.get("geometry_type")
    for key, (lo, hi, msg) in bounds.items():
        if key == "pitch_cm" and _geom in ("sphere", "plate"):
            continue
        v = params.get(key)
        if v is None:
            continue
        if key in ("pitch_cm", "height_cm", "radius_cm", "reflector_thickness_cm", "fuel_density", "clad_density", "moderator_density_explicit"):
            if v <= lo or v > hi:
                return f"参数越界: {key}={v}，{msg}"
        else:
            if v < lo or v > hi:
                return f"参数越界: {key}={v}，{msg}"
    # Dimension sanity for explicitly parsed radii.
    rf = params.get("r_fuel_cm"); ri = params.get("r_clad_in_cm"); ro = params.get("r_clad_out_cm")
    # (#oob-sign): check each radius sign individually so a lone negative
    # 外径/内径 (with the other absent) is flagged; the old truthy checks
    # only fired when BOTH radii were present, so "包壳外径-0.95cm" slipped
    # through as -0.475.
    if rf is not None and rf <= 0:
        return "参数越界: 燃料半径应大于0"
    if ri is not None and ri <= 0:
        return "参数越界: 包壳内径应大于0"
    if ro is not None and ro <= 0:
        return "参数越界: 包壳外径应大于0"
    # 填充型燃料(如Hcf003粉末填充管)无独立芯块, r_fuel == r_clad_in 合法;
    # 仅当燃料半径严格大于包壳内径(物理不可能)时才报错.
    if rf is not None and ri is not None and rf > ri:
        return "参数越界: 燃料半径大于包壳内径(填充型允许r_fuel=r_clad_in)"
    if ri is not None and ro is not None and not (ri < ro):
        return "参数越界: 包壳外径应大于内径"
    # sphere (homogeneous core / pebble cell) has no rod-bundle concept;
    # n_pins>1 is a rod-count and is mutually exclusive with a sphere.
    _np = params.get("n_pins")
    if _geom == "sphere" and _np is not None and _np > 1:
        return (f"几何矛盾: 球形几何与{_np}根燃料棒互斥——球型堆芯/pebble单胞"
                "无棒束概念。请去掉棒数(球形按单个燃料球/球床单胞建模)，"
                "或将几何改为棒束/栅格(lattice)。")
    return None

def parse(query):
    """Return dict of extracted params + confidence + validation + transparency."""
    t = normalize(query)
    fuel, fuel_found = parse_fuel(t)
    mod, mod_found = parse_moderator(t)
    d2o_frac = parse_d2o_fraction(t) if mod == "mixed" else None
    target, target_found = parse_target(t)
    fb_mode, fb_found = parse_feedback_intent(t)
    if fb_mode is not None:
        target, target_found = "feedback", True
    # #7: flag configs the cascade cannot serve faithfully (the script template
    # only covers UO2/MOX+H2O; anything else is silently re-modeled as UO2+H2O).
    unsupported = unsupported_config_for(fuel, mod)
    # MOX: the "enrichment" field carries the Pu fraction instead of U235; the
    # downstream DB match / interpolation / script generator branch on fuel, so
    # reusing one field keeps the cascade geometry-neutral.
    is_mox = (fuel == "MOX")
    enr = parse_pu_fraction(t) if is_mox else parse_enrichment(t)
    clad = parse_clad_material(t)[0]
    geom = parse_geometry_type(t)[0]
    r_fuel = parse_fuel_radius(t)
    r_clad_in, r_clad_out = parse_clad_dims(t)
    fuel_rho = parse_fuel_density(t)
    refl_mat, refl_thick, refl_sides = parse_reflector(t)
    # (#refl-default): reflector mentioned without an explicit thickness ->
    # default 30 cm, flagged in defaults_used (was a silent 30 cm default).
    _refl_defaulted = refl_mat is not None and refl_thick is None
    if _refl_defaulted:
        refl_thick = 30.0
    n_pins = parse_n_pins(t)
    lat_type, lat_found = parse_lattice_type(t)
    lattice_size = parse_lattice_size(t)
    # Assembly-level descriptors (17×17 PWR assembly etc.)
    n_guide = parse_guide_tube_count(t)
    gt_in, gt_out = parse_guide_tube_dims(t)
    n_instr = parse_measurement_tube(t)
    n_cr, cr_mat = parse_control_rods(t)
    n_bp, gd_wt = parse_burnable_poison(t)
    boron = parse_boron(t)
    pressure = parse_pressure(t)
    mod_rho_explicit = parse_moderator_density_explicit(t)
    clad_rho = parse_clad_density(t)
    fuel_td = parse_fuel_td(t)
    u_iso = parse_u_isotopics(t)
    # A multi-pin lattice is a distinct geometry from the single pin-cell.
    # Route it to a dedicated lattice branch (HexLattice/RectLattice) and keep
    # geometry_type separate from lattice_type so a single-rod hex infinite
    # cell (HexagonalPrism) is not confused with a multi-rod HexLattice.
    # An explicit N×N assembly size fixes the lattice type to square (N×N is
    # square by definition) and is checked FIRST so it takes precedence over
    # the n_pins default (#hex-assembly: a 17×17 PWR assembly was silently
    # built as a hex lattice, dropping guide tubes and producing k~0.7).
    if lattice_size is not None:
        lat_type = "square"
        geom = "lattice"
    if n_pins is not None and n_pins > 1:
        # A multi-pin lattice is distinct from a single sphere/pebble cell:
        # keep an explicitly-parsed sphere so validate() can flag the
        # contradiction instead of silently re-modeling a "spherical core
        # with N rods" as a lattice.
        if geom != "sphere":
            if lat_type is None:
                lat_type = "square"
            geom = "lattice"
    # Single pin-cell: lattice_type is not used by the geometry builder, but
    # the web detail table renders it unconditionally. Default it to match
    # geom so a square pin-cell never shows a stale "hex" (the select's first
    # option) label (#hex-label).
    if geom != "lattice" and lat_type is None:
        lat_type = "hex" if geom == "hex" else "square"
    # plate geometry: parse plate-specific dimensions and map them onto the
    # existing fields so GeometrySpec / script_generator (which key off
    # geometry_type) get a fuel half-thickness, a channel pitch and a plate
    # count. fuel_thickness/2 -> r_fuel (plate is symmetric about x=0, so
    # fuel spans +/- t/2); gap -> pitch_cm; n_plates -> n_pins. These only
    # apply when no explicit pin radius/pitch was already parsed.
    plate_width = None
    if geom == "plate":
        p_thick, p_gap, plate_width, p_nplates = parse_plate_dims(t)
        if r_fuel is None and p_thick:
            r_fuel = p_thick / 2.0
        # plate clad: a thin cladding on each side of the slab; if no clad
        # dims were parsed, model clad as a 0.01 cm layer around the slab.
        if r_clad_out is None and r_fuel is not None:
            r_clad_in = r_fuel
            r_clad_out = r_fuel + 0.01
        if parse_pitch(t) is None and p_gap is not None:
            pass  # pitch_cm set below from the dict; store gap in a temp
        _plate_gap = p_gap
        if n_pins is None and p_nplates:
            n_pins = p_nplates
    else:
        _plate_gap = None
    p = {
        "query": query,
        "fuel": fuel,
        "enrichment": enr,
        "pu_grade": PU_GRADE if is_mox else None,
        "moderator": mod,
        "d2o_fraction": d2o_frac,
        "clad_material": clad,
        "clad_density": clad_rho,
        "geometry_type": geom,
        "pitch_cm": (_plate_gap if (_plate_gap is not None) else parse_pitch(t)),
        "temp_K": parse_temp(t),
        "height_cm": parse_height(t),
        "radius_cm": parse_radius(t),
        "r_fuel_cm": r_fuel,
        "r_clad_in_cm": r_clad_in,
        "r_clad_out_cm": r_clad_out,
        "fuel_density": fuel_rho,
        "fuel_td_pct": fuel_td,
        "reflector_material": refl_mat,
        "reflector_thickness_cm": refl_thick,
        "reflector_sides": refl_sides,
        "n_pins": n_pins,
        "lattice_type": lat_type,
        "lattice_size": lattice_size,
        "n_guide_tubes": n_guide,
        "guide_tube_inner_cm": gt_in,
        "guide_tube_outer_cm": gt_out,
        "n_measurement_tubes": n_instr,
        "n_control_rods": n_cr,
        "control_rod_material": cr_mat,
        "n_burnable_poison": n_bp,
        "gd2o3_wt_pct": gd_wt,
        "boron_ppm": boron,
        "pressure_MPa": pressure,
        "u_isotopics": u_iso,
        "target": target,
        "feedback_mode": fb_mode,
        "burnup_GWd_t": parse_burnup(t),
        "specific_power_W_kgHM": parse_power(t),
        "water_ho_ratio": parse_water_ho_ratio(t),
        "boron_ho_ratio": parse_boron_ho_ratio(t),
    }
    p["water_density"] = water_density(p["temp_K"])
    p["moderator_density"] = moderator_density(mod, p["temp_K"])
    if mod == "mixed" and d2o_frac is not None:
        # volume-fraction weighted density blend
        rho_h2o = water_density(p["temp_K"])
        rho_d2o = moderator_density("D2O", p["temp_K"])
        p["moderator_density"] = round(rho_h2o * (1 - d2o_frac) + rho_d2o * d2o_frac, 3)
    # Honour an explicitly-stated moderator/water density over the temperature
    # table (e.g. "慢化剂…密度0.66 g/cm3"); kept transparent via the explicit field.
    if mod_rho_explicit is not None:
        p["moderator_density_explicit"] = mod_rho_explicit
        p["water_density"] = mod_rho_explicit
        p["moderator_density"] = mod_rho_explicit
    else:
        p["moderator_density_explicit"] = None
    # sphere (pebble bed) and plate geometries have no rod pitch; pitch_cm
    # is not a requirement for them, so exclude it from the missing list and
    # confidence count to avoid a spurious 'missing pitch' warning + a forced
    # LLM fill that mis-attributes an unrelated number (e.g. reflector
    # thickness) as pitch.
    _needs_pitch = geom not in ("sphere", "plate")
    keys = ["enrichment", "pitch_cm", "temp_K"] if _needs_pitch else ["enrichment", "temp_K"]
    got = sum(1 for k in keys if p[k] is not None)
    p["parse_confidence"] = "high" if got == len(keys) else ("medium" if got == len(keys) - 1 else "low")
    p["missing"] = [k for k in keys if p[k] is None]
    # P1#3 transparency: record params that fell back to a default value
    defaults_used = []
    if not fuel_found: defaults_used.append(("fuel", fuel))
    if not mod_found: defaults_used.append(("moderator", mod))
    if not target_found: defaults_used.append(("target", target))
    if _refl_defaulted:
        defaults_used.append(("reflector_thickness_cm", refl_thick))
    # (#no-temp): missing temperature -> water_density fell back to room-temp
    # 1.0 g/cm3; record as an explicit warning so consumers notice the default.
    if p["temp_K"] is None:
        defaults_used.append(("water_density", p["water_density"]))
        defaults_used.append(("_warn", "缺温度: water_density已回退室温1.0 g/cm3(293K)，非600K值0.661"))
    p["defaults_used"] = defaults_used
    p["unsupported_config"] = unsupported
    p["validation_error"] = validate(p)
    return p

if __name__ == "__main__":
    import sys, json
    q = sys.argv[1] if len(sys.argv) > 1 else "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"
    print(json.dumps(parse(q), ensure_ascii=False, indent=2))
