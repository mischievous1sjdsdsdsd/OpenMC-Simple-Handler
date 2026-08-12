"""Deterministic OpenMC script generator (Tier-1 fallback).

Params -> a complete, runnable OpenMC Python script string. This is the
high-precision template path; the LLM+LoRA layer later generates scripts for
novel configs that the template cannot cover. Mirrors the reference project's
exact_label_match / memory_map deterministic layer.
"""
import json
import math

# Reactor-grade Pu isotopics (atom fractions of the Pu vector). Must match
# param_parser.REACTOR_GRADE_PU; duplicated so the generated OpenMC script is
# self-contained at run time on the VM.
_REACTOR_PU = {"Pu238": 0.014, "Pu239": 0.603, "Pu240": 0.243,
               "Pu241": 0.094, "Pu242": 0.046}


def _fuel_block(fuel, e, temp, u_iso=None):
    """Return OpenMC fuel-material lines, branched by fuel type.

    UO2: enrichment = U235 weight fraction of uranium; the U vector is
    expanded with the ORNL formula (same as OpenMC add_element 'wo').
    MOX: enrichment = total Pu fraction of heavy metal; Pu split by
    reactor-grade isotopics, remainder depleted uranium. O16 = 2.0.
    UN/UC/Metal: same enrichment convention (U235 fraction of uranium),
    non-oxide stoichiometry, density from the script-level fuel_density var.
    All branches emit code referencing the VM-script variables enrichment,
    fuel_temp, fuel_density so the generated script is self-contained.
    """
    if fuel == "MOX":
        pu = "\n".join(
            'fuel_mat.add_nuclide("%s", enrichment * %r)' % (iso, frac)
            for iso, frac in _REACTOR_PU.items())
        return ("fuel_mat = openmc.Material(name=\"MOX Fuel\")\n" + pu +
            "\nfuel_mat.add_nuclide(\"U235\", (1.0 - enrichment) * 0.0025)"
            "\nfuel_mat.add_nuclide(\"U238\", (1.0 - enrichment) * 0.9975)"
            "\nfuel_mat.add_nuclide(\"O16\", 2.0)"
            "\nfuel_mat.set_density(\"g/cm3\", fuel_density)"
            "\nfuel_mat.temperature = fuel_temp"
            "\nfuel_mat.add_s_alpha_beta(\"c_U_in_UO2\")"
            "\nfuel_mat.add_s_alpha_beta(\"c_O_in_UO2\")")
    if fuel == "Metal":
        return ('fuel_mat = openmc.Material(name="Uranium Metal")\n'
            'fuel_mat.add_nuclide("U235", enrichment)\n'
            'fuel_mat.add_nuclide("U238", 1.0 - enrichment)\n'
            'fuel_mat.set_density("g/cm3", fuel_density)\n'
            'fuel_mat.temperature = fuel_temp')
    if fuel == "UN":
        return ('fuel_mat = openmc.Material(name="UN Fuel")\n'
            'fuel_mat.add_nuclide("U235", enrichment)\n'
            'fuel_mat.add_nuclide("U238", 1.0 - enrichment)\n'
            'fuel_mat.add_nuclide("N14", 1.0)\n'
            'fuel_mat.set_density("g/cm3", fuel_density)\n'
            'fuel_mat.temperature = fuel_temp')
    if fuel == "UC":
        return ('fuel_mat = openmc.Material(name="UC Fuel")\n'
            'fuel_mat.add_nuclide("U235", enrichment)\n'
            'fuel_mat.add_nuclide("U238", 1.0 - enrichment)\n'
            'fuel_mat.add_nuclide("C12", 0.9893)\n'
            'fuel_mat.add_nuclide("C13", 0.0107)\n'
            'fuel_mat.set_density("g/cm3", fuel_density)\n'
            'fuel_mat.temperature = fuel_temp')
    # Explicit uranium isotopics (e.g. 234U 0.04 / 235U 4.5 / 236U 0.02 /
    # 238U 95.44 wt%): convert wt% -> atom fraction (n_i = w_i / M_i) and
    # normalize to 1 atom of U; emit only isotopes with positive weight.
    # Otherwise use the ORNL UO2 expansion from the wt% enrichment E (the
    # same formula OpenMC's add_element('U', enrichment='wo') uses):
    #   U234=0.0089E, U235=E, U236=0.0046E, U238=100-1.0135E (wt%).
    # Official OpenMC reference models do NOT attach fuel S(alpha,beta).
    if u_iso and any(k in u_iso for k in ("u234", "u235", "u236", "u238")):
        u234 = u_iso.get("u234", 0.0); u235 = u_iso.get("u235", 0.0)
        u236 = u_iso.get("u236", 0.0); u238 = u_iso.get("u238", 0.0)
        n234 = u234 / 234.04; n235 = u235 / 235.04
        n236 = u236 / 236.05; n238 = u238 / 238.05
        tot = (n234 + n235 + n236 + n238) or 1.0
        lines = ['fuel_mat = openmc.Material(name="UO2 Fuel")']
        for iso, n in (("U234", n234), ("U235", n235),
                       ("U236", n236), ("U238", n238)):
            if n > 0:
                lines.append('fuel_mat.add_nuclide("%s", %r)' % (iso, n / tot))
        lines += ['fuel_mat.add_nuclide("O16", 2.0)',
                  'fuel_mat.set_density("g/cm3", fuel_density)',
                  'fuel_mat.temperature = fuel_temp']
        return "\n".join(lines)
    return ("fuel_mat = openmc.Material(name=\"UO2 Fuel\")\n"
        "# ORNL uranium vector from wt% enrichment E (add_element 'wo' formula)\n"
        "_e_wt = enrichment * 100.0\n"
        "_w234 = 0.0089 * _e_wt\n"
        "_w235 = _e_wt\n"
        "_w236 = 0.0046 * _e_wt\n"
        "_w238 = 100.0 - 1.0135 * _e_wt\n"
        "_n234 = _w234 / 234.04\n"
        "_n235 = _w235 / 235.04\n"
        "_n236 = _w236 / 236.05\n"
        "_n238 = _w238 / 238.05\n"
        "_u_tot = _n234 + _n235 + _n236 + _n238\n"
        "fuel_mat.add_nuclide(\"U234\", _n234 / _u_tot)\n"
        "fuel_mat.add_nuclide(\"U235\", _n235 / _u_tot)\n"
        "fuel_mat.add_nuclide(\"U236\", _n236 / _u_tot)\n"
        "fuel_mat.add_nuclide(\"U238\", _n238 / _u_tot)\n"
        "fuel_mat.add_nuclide(\"O16\", 2.0)\n"
        "fuel_mat.set_density(\"g/cm3\", fuel_density)\n"
        "fuel_mat.temperature = fuel_temp")


def _clad_block(clad_material, clad_density=None):
    """Return OpenMC cladding-material lines as the variable `clad`.

    The generated code references the VM-script variable fuel_temp so it stays
    in sync with the fuel/gap temperature. Variable name is always `clad` so
    every geometry branch (which fills `clad`) works unchanged.
    """
    if clad_material == "SS304":
        return ('clad = openmc.Material(name="SS-304")\n'
            'for n, a in [("Fe56",0.695*0.9175),("Fe57",0.695*0.0212),'
            '("Fe58",0.695*0.0028),("Cr52",0.19*0.8379),("Cr53",0.19*0.0950),'
            '("Ni58",0.095*0.6808),("Ni60",0.095*0.2622)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", 8.0)\n'
            'clad.temperature = fuel_temp')
    if clad_material == "SiC":
        return ('clad = openmc.Material(name="Silicon Carbide")\n'
            'clad.add_nuclide("Si28", 0.9223)\n'
            'clad.add_nuclide("Si29", 0.0467)\n'
            'clad.add_nuclide("Si30", 0.0310)\n'
            'clad.add_nuclide("C12", 0.9893)\n'
            'clad.add_nuclide("C13", 0.0107)\n'
            'clad.set_density("g/cm3", 3.21)\n'
            'clad.temperature = fuel_temp')
    _zr_rho = clad_density if clad_density else 6.5
    if clad_material == "Aluminum":
        # Research-reactor (MTR/TRIGA) aluminum cladding: natural Al (Al27).
        _al_rho = clad_density if clad_density else 2.7
        return ('clad = openmc.Material(name="Aluminum")\n'
            'clad.add_nuclide("Al27", 1.0)\n'
            'clad.set_density("g/cm3", %r)\n'
            'clad.temperature = fuel_temp') % _al_rho
    if clad_material == "Magnox":
        # Magnox reactor Mg-alloy cladding: natural Mg isotopes.
        _mg_rho = clad_density if clad_density else 1.74
        return ('clad = openmc.Material(name="Magnox (Mg)")\n'
            'for n, a in [("Mg24",0.7899),("Mg25",0.1000),("Mg26",0.1101)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", %r)\n'
            'clad.temperature = fuel_temp') % _mg_rho
    if clad_material == "SS316":
        # SS-316 wt%: Fe 68.5 / Cr 17 / Ni 12 / Mo 2.5. Element wt% ->
        # isotope split, same style as the SS304 block above.
        return ('clad = openmc.Material(name="SS-316")\n'
            'for n, a in [("Fe54",0.685*0.05845),("Fe56",0.685*0.91754),'
            '("Fe57",0.685*0.02119),("Fe58",0.685*0.00282),'
            '("Cr50",0.17*0.04345),("Cr52",0.17*0.83789),("Cr53",0.17*0.09501),("Cr54",0.17*0.02365),'
            '("Ni58",0.12*0.68077),("Ni60",0.12*0.26223),("Ni61",0.12*0.01140),'
            '("Ni62",0.12*0.03634),("Ni64",0.12*0.00926),'
            '("Mo92",0.025*0.1465),("Mo94",0.025*0.0919),("Mo95",0.025*0.1587),'
            '("Mo96",0.025*0.1667),("Mo97",0.025*0.0958),("Mo98",0.025*0.2429),("Mo100",0.025*0.0974)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", 8.0)\n'
            'clad.temperature = fuel_temp')
    if clad_material == "Zircaloy-2":
        # Zircaloy-2 wt%: Zr 98.2 / Sn 1.5 / Fe 0.15 / Cr 0.1 / Ni 0.05
        # (BWR cladding; Ni replaces Cr in Zr-4). Element wt% -> atom
        # fraction via n_i=(w_i/M_i)/sum, split into natural-abundance
        # isotopes (same convention as Zircaloy-4).
        _z2_rho = clad_density if clad_density else 6.56
        return ('clad = openmc.Material(name="Zircaloy-2")\n'
            'for n, a in [\n'
            '    ("Zr90",0.50599),("Zr91",0.11034),("Zr92",0.16866),'
            '("Zr94",0.17093),("Zr96",0.02754),\n'
            '    ("Sn112",0.00011),("Sn114",0.00008),("Sn115",0.00004),'
            '("Sn116",0.00168),("Sn117",0.00089),("Sn118",0.00280),'
            '("Sn119",0.00099),("Sn120",0.00376),("Sn122",0.00053),("Sn124",0.00067),\n'
            '    ("Fe54",0.00014),("Fe56",0.00225),("Fe57",0.00005),("Fe58",0.00001),\n'
            '    ("Cr50",0.00008),("Cr52",0.00147),("Cr53",0.00017),("Cr54",0.00004),\n'
            '    ("Ni58",0.00053),("Ni60",0.00020),("Ni61",0.00001),("Ni62",0.00003),("Ni64",0.00001)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", %r)\n'
            'clad.temperature = fuel_temp') % _z2_rho
    if clad_material == "ZIRLO":
        # Zr-Nb cladding (ZIRLO/E110/M5) wt%: Zr 98.8 / Nb 1.0 / Sn 0.1 / Fe 0.1.
        _zl_rho = clad_density if clad_density else 6.55
        return ('clad = openmc.Material(name="ZIRLO")\n'
            'for n, a in [\n'
            '    ("Zr90",0.50821),("Zr91",0.11083),("Zr92",0.16940),'
            '("Zr94",0.17168),("Zr96",0.02766),\n'
            '    ("Nb93",0.00982),\n'
            '    ("Sn116",0.00011),("Sn117",0.00006),("Sn118",0.00019),'
            '("Sn119",0.00007),("Sn120",0.00025),("Sn122",0.00004),("Sn124",0.00004),\n'
            '    ("Fe54",0.00010),("Fe56",0.00150),("Fe57",0.00003)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", %r)\n'
            'clad.temperature = fuel_temp') % _zl_rho
    if clad_material == "Zirconium":
        # Nuclear-grade pure Zr, no Sn/Fe/Cr (BEAVRS official cladding).
        # Atom fractions from the official pwr_pin_cell/assembly vectors.
        return ('clad = openmc.Material(name="Zircaloy (pure Zr)")\n'
            '# Nuclear-grade Zr, no Sn/Fe/Cr (BEAVRS official cladding).\n'
            'for n, a in [("Zr90",0.50733),("Zr91",0.11064),("Zr92",0.16911),'
            '("Zr94",0.17138),("Zr96",0.02761)]:\n'
            '    clad.add_nuclide(n, a)\n'
            'clad.set_density("g/cm3", %r)\n'
            'clad.temperature = fuel_temp') % _zr_rho
    # Zircaloy-4 wt%: Zr 98.335 / Sn 1.4 / Fe 0.165 / Cr 0.1. Element wt%
    # -> atom fraction via n_i=(w_i/M_i)/sum, split into natural-abundance
    # isotopes (matches add_element(..., "wo") in the official examples).
    return ('clad = openmc.Material(name="Zircaloy-4")\n'
        'for n, a in [\n'
        '    ("Zr90",0.98477*0.5145),("Zr91",0.98477*0.1122),'
        '("Zr92",0.98477*0.1715),("Zr94",0.98477*0.1738),("Zr96",0.98477*0.0280),\n'
        '    ("Sn112",0.010774*0.0097),("Sn114",0.010774*0.0066),'
        '("Sn115",0.010774*0.0034),("Sn116",0.010774*0.1454),'
        '("Sn117",0.010774*0.0768),("Sn118",0.010774*0.2422),\n'
        '    ("Sn119",0.010774*0.0859),("Sn120",0.010774*0.3258),'
        '("Sn122",0.010774*0.0463),("Sn124",0.010774*0.0579),\n'
        '    ("Fe54",0.002699*0.05845),("Fe56",0.002699*0.91754),'
        '("Fe57",0.002699*0.02119),("Fe58",0.002699*0.00282),\n'
        '    ("Cr50",0.001757*0.04345),("Cr52",0.001757*0.83789),'
        '("Cr53",0.001757*0.09501),("Cr54",0.001757*0.02365)]:\n'
        '    clad.add_nuclide(n, a)\n'
        'clad.set_density("g/cm3", %r)\n'
        'clad.temperature = fuel_temp') % _zr_rho


def _moderator_block(moderator, d2o_fraction=None, boron_ppm=None, water_ho_ratio=None, boron_ho_ratio=None):
    """Return OpenMC moderator-material lines as the variable `water`.

    Variable name stays `water` for backward compatibility with every geometry
    branch; only the nuclides / S(alpha,beta) table / material name change.
    Density is read from the VM-script variable rho_mod (set per moderator
    type in the generated script header). For mixed moderators the d2o_fraction
    (0~1) splits H1/H2; both S(a,b) tables are attached.
    """
    if moderator == "mixed":
        f = d2o_fraction if d2o_fraction is not None else 0.5
        return ('water = openmc.Material(name="Mixed Water")\n'
            f'water.add_nuclide("H1", {2.0*(1-f)!r})\n'
            f'water.add_nuclide("H2", {2.0*f!r})\n'
            'water.add_nuclide("O16", 1.0)\n'
            'water.set_density("g/cm3", rho_mod)\n'
            'water.temperature = temp\n'
            'water.add_s_alpha_beta("c_H_in_H2O")\n'
            'water.add_s_alpha_beta("c_D_in_D2O")')
    if moderator == "D2O":
        return ('water = openmc.Material(name="Heavy Water")\n'
            'water.add_nuclide("H2", 2.0)\n'
            'water.add_nuclide("O16", 1.0)\n'
            'water.set_density("g/cm3", rho_mod)\n'
            'water.temperature = temp\n'
            'water.add_s_alpha_beta("c_D_in_D2O")')
    if moderator == "Graphite":
        return ('water = openmc.Material(name="Graphite")\n'
            'water.add_nuclide("C12", 0.9893)\n'
            'water.add_nuclide("C13", 0.0107)\n'
            'water.set_density("g/cm3", rho_mod)\n'
            'water.temperature = temp\n'
            'water.add_s_alpha_beta("c_Graphite")')
    # Defaults reproduce the official openmc PWR examples (BEAVRS):
    # H:O = 2.0046, B/H2O = 1.6303e-3 at 1000 ppm (pwr_pin_cell /
    # pwr_assembly). Explicit '水H:O=...' / '硼:H2O=...' still override.
    _ho = water_ho_ratio if water_ho_ratio else 2.0046

    # Soluble boron: add B10/B11 (natural) to the light water at the
    # stated ppm. B atom ratio per H2O computed by _boron_atoms_per_h2o.
    b_atom = boron_ho_ratio if boron_ho_ratio else _boron_atoms_per_h2o(boron_ppm)
    if b_atom and b_atom > 0:
        return ('water = openmc.Material(name="Borated Light Water")\n'
            f'water.add_nuclide("H1", {_ho!r})\n'
            'water.add_nuclide("O16", 1.0)\n'
            'water.add_nuclide("B10", %r * %r)\n'
            'water.add_nuclide("B11", %r * %r)\n'
            'water.set_density("g/cm3", rho_mod)\n'
            'water.temperature = temp\n'
            'water.add_s_alpha_beta("c_H_in_H2O")') % (b_atom, _NAT_B10, b_atom, _NAT_B11)
    return ('water = openmc.Material(name="Light Water")\n'
            f'water.add_nuclide("H1", {_ho!r})\n'
        'water.add_nuclide("O16", 1.0)\n'
        'water.set_density("g/cm3", rho_mod)\n'
        'water.temperature = temp\n'
        'water.add_s_alpha_beta("c_H_in_H2O")')


def _reflector_block(material):
    """Return OpenMC reflector-material lines as the variable `refl_mat`."""
    if material == "D2O":
        return ('refl_mat = openmc.Material(name="Reflector D2O")\n'
            'refl_mat.add_nuclide("H2", 2.0)\n'
            'refl_mat.add_nuclide("O16", 1.0)\n'
            'refl_mat.set_density("g/cm3", rho_mod)\n'
            'refl_mat.temperature = temp\n'
            'refl_mat.add_s_alpha_beta("c_D_in_D2O")')
    if material == "Graphite":
        return ('refl_mat = openmc.Material(name="Reflector Graphite")\n'
            'refl_mat.add_nuclide("C12", 0.9893)\n'
            'refl_mat.add_nuclide("C13", 0.0107)\n'
            'refl_mat.set_density("g/cm3", 1.90)\n'
            'refl_mat.temperature = temp\n'
            'refl_mat.add_s_alpha_beta("c_Graphite")')
    if material == "Beryllium":
        return ('refl_mat = openmc.Material(name="Reflector Be")\n'
            'refl_mat.add_nuclide("Be9", 1.0)\n'
            'refl_mat.set_density("g/cm3", 1.85)\n'
            'refl_mat.temperature = temp\n'
            'refl_mat.add_s_alpha_beta("c_Be")')
    return ('refl_mat = openmc.Material(name="Reflector Water")\n'
        'refl_mat.add_nuclide("H1", 2.0)\n'
        'refl_mat.add_nuclide("O16", 1.0)\n'
        'refl_mat.set_density("g/cm3", rho_water)\n'
        'refl_mat.temperature = temp\n'
        'refl_mat.add_s_alpha_beta("c_H_in_H2O")')


# ============================================================================
# Assembly-level materials + pin map (17x17 PWR fuel assembly)
# ----------------------------------------------------------------------------
# These close the "text-analysis gap": param_parser extracts boron / Gd2O3
# burnable poison / Ag-In-Cd control rods / guide & instrument tubes, but the
# original template silently built a uniform lattice of identical fuel pins.
# The helpers below emit the extra materials and a representative symmetric
# pin map so the generated OpenMC script faithfully models the described
# assembly instead of silently degrading it to a pure-fuel lattice.
# ============================================================================

# Natural-boron atom fractions (ENDF/B): B10 ~19.9%, B11 ~80.1%.
_NAT_B10 = 0.199
_NAT_B11 = 0.801
# Natural-Gd atom fractions (used for Gd2O3 burnable poison).
_NAT_GD = {"Gd152": 0.0020, "Gd154": 0.0218, "Gd155": 0.1480, "Gd156": 0.2047,
           "Gd157": 0.1565, "Gd158": 0.2484, "Gd160": 0.2186}


def _boron_atoms_per_h2o(boron_ppm):
    """Atom ratio of total B to one H2O molecule for a soluble-boron ppm.

    Matches the official openmc BEAVRS water (pwr_pin_cell / pwr_assembly):
    B10+B11 per H2O = 1.6303e-3 at the 1000 ppm reference, scaled linearly
    with ppm.  Returns the B atom count to add alongside H1=2.0046, O16=1.
    """
    if not boron_ppm or boron_ppm <= 0:
        return 0.0
    return 1.6303e-3 * boron_ppm / 1000.0


def _gd_fuel_block(enrichment, gd_wt_pct, fuel_temp, fuel_density):
    """UO2 + Gd2O3 burnable-poison fuel material (variable `gd_fuel_mat`).

    Gd2O3 is mixed into UO2 at the given wt% with natural-Gd isotopics.  The
    U235/U238 split keeps the stated enrichment; O16 is adjusted so the
    material stays stoichiometric (UO2 + Gd2O3 -> 2 O per U + 1.5 O per Gd).
    """
    gd_frac = gd_wt_pct / 100.0
    # Gd2O3 molecular weight ~ 362.5; UO2 ~ 270.03.  Mole ratio of Gd2O3 to
    # UO2 from the weight fraction gd_frac (= m_Gd2O3 / m_total):
    #   n_gd2o3 / n_uo2 = (gd_frac/(1-gd_frac)) * (M_UO2 / M_Gd2O3)
    M_UO2, M_GD2O3 = 270.03, 362.50
    ratio = (gd_frac / max(1e-9, 1.0 - gd_frac)) * (M_UO2 / M_GD2O3)
    lines = ['gd_fuel_mat = openmc.Material(name="UO2-Gd2O3 Burnable Poison")']
    # uranium keeps the enrichment; normalize U to 1.0 atom unit
    lines.append('gd_fuel_mat.add_nuclide("U235", %r * enrichment)' % (1.0,))
    lines.append('gd_fuel_mat.add_nuclide("U238", %r * (1.0 - enrichment))' % (1.0,))
    # Gd isotopes: 2 Gd atoms per Gd2O3 molecule, scaled by the mole ratio
    for iso, frac in _NAT_GD.items():
        lines.append('gd_fuel_mat.add_nuclide("%s", %r)' % (iso, 2.0 * ratio * frac))
    # oxygen: 2 per UO2 + 3 per Gd2O3 (1.5 per Gd)
    lines.append('gd_fuel_mat.add_nuclide("O16", 2.0 + 3.0 * %r)' % ratio)
    lines.append('gd_fuel_mat.set_density("g/cm3", fuel_density)')
    lines.append('gd_fuel_mat.temperature = fuel_temp')
    lines.append('gd_fuel_mat.add_s_alpha_beta("c_U_in_UO2")')
    lines.append('gd_fuel_mat.add_s_alpha_beta("c_O_in_UO2")')
    return "\n".join(lines)


def _control_rod_block(fuel_temp):
    """Ag-In-Cd (80-15-5 wt%) absorber material (variable `cr_absorber`).

    Used to fill the guide-tube bore of rodded positions; the control-rod
    clad is stainless steel (see _ss_clad_block)."""
    return ('cr_absorber = openmc.Material(name="Ag-In-Cd Control Rod")\n'
        'cr_absorber.add_nuclide("Ag107", 0.80*0.51839)\n'
        'cr_absorber.add_nuclide("Ag109", 0.80*0.48161)\n'
        'cr_absorber.add_nuclide("In113", 0.15*0.0429)\n'
        'cr_absorber.add_nuclide("In115", 0.15*0.9571)\n'
        'cr_absorber.add_nuclide("Cd106", 0.05*0.0125)\n'
        'cr_absorber.add_nuclide("Cd108", 0.05*0.0089)\n'
        'cr_absorber.add_nuclide("Cd110", 0.05*0.1249)\n'
        'cr_absorber.add_nuclide("Cd111", 0.05*0.1280)\n'
        'cr_absorber.add_nuclide("Cd112", 0.05*0.2413)\n'
        'cr_absorber.add_nuclide("Cd113", 0.05*0.1222)\n'
        'cr_absorber.add_nuclide("Cd114", 0.05*0.2873)\n'
        'cr_absorber.add_nuclide("Cd116", 0.05*0.0749)\n'
        'cr_absorber.set_density("g/cm3", 10.17)\n'
        'cr_absorber.temperature = fuel_temp')


def _ss_clad_block(fuel_temp):
    """Stainless-steel clad for control rods (variable `cr_clad`)."""
    return ('cr_clad = openmc.Material(name="SS Control-Rod Clad")\n'
        'for n, a in [("Fe56",0.695*0.9175),("Fe57",0.695*0.0212),'
        '("Fe58",0.695*0.0028),("Cr52",0.19*0.8379),("Cr53",0.19*0.0950),'
        '("Ni58",0.095*0.6808),("Ni60",0.095*0.2622)]:\n'
        '    cr_clad.add_nuclide(n, a)\n'
        'cr_clad.set_density("g/cm3", 8.0)\n'
        'cr_clad.temperature = fuel_temp')


def _assembly_pin_map(lattice_size, n_guide, n_instr, n_cr, n_bp):
    """Return a representative symmetric N x N pin-type map for a PWR assembly.

    For the standard 17x17 layout the exact Westinghouse guide-tube and
    instrument positions are used (matching the official OpenMC assembly
    example); other sizes use a D4-symmetric layout with the *correct
    counts*:
      'F'  UO2 fuel
      'G'  Gd2O3 burnable-poison fuel  (n_bp)
      'T'  water-filled guide tube     (n_guide - n_cr)
      'C'  control rod in guide tube   (n_cr)
      'I'  instrument/measurement tube (n_instr)
    Center cell is the instrument tube.  Counts are honoured exactly when the
    requested numbers fit the standard 17x17 layout; otherwise the closest
    symmetric approximation is used.
    """
    N = lattice_size or 17
    if N < 3:
        N = 17
    c = (N - 1) // 2
    grid = [["F"] * N for _ in range(N)]

    def orbit4(r, cc):
        return {(r, cc), (r, N - 1 - cc), (N - 1 - r, cc),
                (N - 1 - r, N - 1 - cc), (cc, r), (cc, N - 1 - r),
                (N - 1 - cc, r), (N - 1 - cc, N - 1 - r)}

    def set_orbit(r, cc, sym):
        for (rr, ccc) in orbit4(r, cc):
            if 0 <= rr < N and 0 <= ccc < N:
                grid[rr][ccc] = sym

    # 17x17 standard-symmetric guide-tube positions (24) + center instrument.
    if N == 17:
        # Official Westinghouse 17x17 layout (official assembly.py / BEAVRS):
        # 24 guide-tube positions on the outer ring; the center (c,c) is the
        # instrument tube. Coordinates are 0-indexed row/col, 4-fold
        # symmetric, and match the official gt_pos table exactly.
        _wh_pos = [(2,5),(2,8),(2,11),(3,3),(3,13),(5,2),(5,5),(5,8),(5,11),
                   (5,14),(8,2),(8,5),(8,11),(8,14),(11,2),(11,5),(11,8),
                   (11,11),(11,14),(13,3),(13,13),(14,5),(14,8),(14,11)]
        guide_cells = set(_wh_pos)
        # control rods sit inside existing guide-tube bores; select up to n_cr
        # guide positions, preferring whole D4 orbits for symmetry.
        cr_cells = set()
        if n_cr and n_cr > 0:
            for base in _wh_pos:
                if len(cr_cells) >= n_cr:
                    break
                orb = orbit4(*base) & guide_cells
                if orb and len(cr_cells) + len(orb) <= n_cr:
                    cr_cells |= orb
            for cell in sorted(guide_cells):
                if len(cr_cells) >= n_cr:
                    break
                cr_cells.add(cell)
        guide_only = guide_cells - cr_cells
    else:
        # generic N: place guide tubes on a symmetric sub-grid
        guide_cells = set()
        step = max(2, N // 4)
        for r in range(step, N, step):
            for cc in range(step, N, step):
                if (r + cc) % 2 == 0:
                    guide_cells.add((r, cc))
                    guide_cells.add((N - 1 - r, cc))
        guide_cells.discard((c, c))
        cr_cells = set(list(guide_cells)[: max(0, n_cr or 0)])
        guide_only = guide_cells - cr_cells

    # honor requested counts as closely as symmetry allows
    if n_guide is not None and n_guide >= 0:
        # keep at most n_guide guide positions (control + water)
        all_guide = list(cr_cells) + list(guide_only)
        if len(all_guide) > n_guide:
            extra = all_guide[n_guide:]
            for cell in extra:
                cr_cells.discard(cell)
                guide_only.discard(cell)
    n_instr = n_instr or 1
    grid[c][c] = "I"
    for (r, cc) in cr_cells:
        grid[r][cc] = "C"
    for (r, cc) in guide_only:
        grid[r][cc] = "T"

    # burnable-poison fuel positions (symmetric), distinct from guide/instr
    if n_bp and n_bp > 0:
        bp_cells = set()
        # Scan D4 orbits; keep those entirely on fuel cells, nearest center
        # first, so Gd pins never collide with guide/control/instrument cells.
        # (The old fixed bases [(6,4),(5,7)] were D4-equivalent to the guide
        # bases [(4,6),(7,5)] and were filtered to zero Gd pins.)
        candidates = []
        for r in range(1, N):
            for cc in range(r + 1, N):
                if r == c or cc == c or r == cc or r + cc == N - 1:
                    continue
                orb = orbit4(r, cc)
                if not orb:
                    continue
                if all(grid[rr][ccc] == "F" for (rr, ccc) in orb):
                    d = min(abs(rr - c) + abs(ccc - c) for (rr, ccc) in orb)
                    candidates.append((d, frozenset(orb)))
        candidates.sort(key=lambda x: x[0])
        for d, orb in candidates:
            if len(bp_cells) >= n_bp:
                break
            if orb & bp_cells:
                continue
            bp_cells |= orb
        bp_list = list(bp_cells)[:n_bp]
        for (r, cc) in bp_list:
            grid[r][cc] = "G"
    return grid



def _count_fuel_and_gd_pins(params, geo_type, n_pins, lattice_size, lattice_type):
    """Count regular UO2 fuel pins and Gd poison pins for depletion volume.

    Mirrors the pin-counting logic inside generate_script's geometry branches
    so the fuel volume can be computed without duplicating the full geometry
    string.  Returns (n_fuel_pins, n_gd_pins).
    """
    if geo_type == "sphere":
        return 0, 0                       # sphere uses volume formula, not pins
    if geo_type == "plate":
        return (n_pins if (n_pins and n_pins > 1) else 1), 0
    if geo_type == "lattice":
        if lattice_type == "hex" and n_pins is not None and n_pins > 1:
            return n_pins, 0              # uniform fuel, no Gd in hex lattice
        # square lattice
        _n = max(1, int(n_pins) if n_pins else 1)
        nx = lattice_size if (lattice_size and lattice_size >= 2) else max(
            1, int(math.ceil(math.sqrt(_n))))
        n_bp = params.get("n_burnable_poison")
        n_cr = params.get("n_control_rods")
        cr_mat = params.get("control_rod_material")
        n_guide = params.get("n_guide_tubes")
        n_instr = params.get("n_measurement_tubes")
        has_asm = bool(n_bp or (n_cr and cr_mat) or n_guide or n_instr)
        if has_asm:
            pmap = _assembly_pin_map(nx, n_guide, n_instr, n_cr, n_bp)
            n_fuel = sum(row.count("F") for row in pmap)
            n_gd = sum(row.count("G") for row in pmap)
            return n_fuel, n_gd
        return nx * nx, 0                 # uniform all-fuel lattice
    # single pin-cell (square / hex)
    return 1, 0


def _fuel_volume_value(geo_type, r_fuel, height_cm, radius_cm, n_fuel_pins, pitch):
    """Compute total fuel-material volume (cm3) for depletion.

    For cylindrical-pin geometries (pin-cell, hex, lattice) the volume is
    n_pins * pi * r_fuel^2 * H, where H = height_cm or 1.0 cm representative
    for infinite-z models.  For sphere it is (4/3)*pi*r^3.  For plate the
    fuel slab volume is n_plates * 2*r_fuel * plate_width * H.
    """
    if geo_type == "sphere":
        # r_fuel is already set to radius_cm by generate_script for spheres
        return (4.0 / 3.0) * math.pi * r_fuel ** 3
    H = float(height_cm) if height_cm is not None else 1.0
    if geo_type == "plate":
        # r_fuel is the half-thickness of the fuel slab; plate_width defaults
        # to pitch/2.  The plate branch in generate_script uses the same logic.
        return n_fuel_pins * 2.0 * r_fuel * (pitch / 2.0) * H
    # cylindrical pin fuel (pin-cell, hex single pin, lattice)
    return n_fuel_pins * math.pi * r_fuel ** 2 * H

def generate_script(params, batches=50, inactive=20, particles=10000, height_cm=None, radius_cm=None,
                         depletion=False, specific_power=None, timesteps=None,
                         chain_file=None, burnup_steps=20):
    e = params["enrichment"]
    pitch = params.get("pitch_cm")
    # sphere (pebble bed) and some plate queries have no rod pitch; use a
    # neutral placeholder so the header's `core_half = pitch/2` and the
    # sphere/plate branches (which key off geometry_type, not pitch) work.
    if pitch is None:
        pitch = 1.0
    temp = params["temp_K"]
    rho = params["water_density"]
    fuel = params.get("fuel", "UO2")
    clad_material = params.get("clad_material", "Zircaloy-4")
    moderator = params.get("moderator", "H2O")
    d2o_fraction = params.get("d2o_fraction")
    refl_mat = params.get("reflector_material")
    refl_thick = params.get("reflector_thickness_cm")
    refl_sides = params.get("reflector_sides") or ["side", "bottom", "top"]
    geo_type = params.get("geometry_type", "square")
    if geo_type not in ("square", "sphere", "plate", "hex", "lattice"):
        # 防御: 任何非枚举 geometry_type(如 LLM 幻觉的 "pin"/"assembly")
        # 归一化为默认 square pin-cell, 否则几何分发落空 -> geo_block 未定义。
        geo_type = "square"
    n_pins = params.get("n_pins")
    lattice_type = params.get("lattice_type", "hex")
    mod_rho = params.get("moderator_density", rho)
    # radius_cm / height_cm may arrive as function kwargs (pipeline) or inside
    # params (sweep/CLI callers); merge so all paths build the same geometry.
    if radius_cm is None:
        radius_cm = params.get("radius_cm")
    if height_cm is None:
        height_cm = params.get("height_cm")
    # Assembly-level descriptors (17x17 PWR): boron, burnable poison,
    # control rods, guide/instrument tubes, explicit U isotopics, Zr-4
    # clad density. These were parsed but previously ignored by the
    # template, which silently built a uniform all-fuel lattice (#gap).
    boron_ppm = params.get("boron_ppm")
    n_bp = params.get("n_burnable_poison")
    gd_wt = params.get("gd2o3_wt_pct")
    n_cr = params.get("n_control_rods")
    cr_mat = params.get("control_rod_material")
    n_guide = params.get("n_guide_tubes")
    n_instr = params.get("n_measurement_tubes")
    lattice_size = params.get("lattice_size")
    u_iso = params.get("u_isotopics") or {}
    clad_density = params.get("clad_density")
    gt_in = params.get("guide_tube_inner_cm")
    gt_out = params.get("guide_tube_outer_cm")
    # Pin-cell dimensions: defaults keep the validated PWR geometry; explicit
    # non-default values push the query off the GP cascade (can_serve_cascade
    # returns False) and onto the VM path. fuel_density defaults are per-fuel.
    _FUEL_DEFAULT_RHO = {"UO2": 10.0, "MOX": 10.0, "Metal": 19.1,
                         "UN": 14.3, "UC": 13.6}
    fuel_rho = params.get("fuel_density") or _FUEL_DEFAULT_RHO.get(fuel, 10.0)
    r_fuel = params.get("r_fuel_cm") or 0.4096
    r_clad_in = params.get("r_clad_in_cm") or 0.4180
    r_clad_out = params.get("r_clad_out_cm") or 0.4750
    # sphere/pebble-bed core: the core radius IS the fuel region (no
    # separate pellet); use radius_cm as r_fuel. Without this the PWR
    # default 0.4096 cm pellet left a 25 cm core ~99%% void -> k~0.01
    # (leakage-dominated). (#sphere-rfuel)
    if geo_type == "sphere" and radius_cm is not None:
        r_fuel = float(radius_cm)
    # Optional fuel-only temperature: when fuel_T is provided the fuel
    # (and clad/gap, at the fuel surface) use it while water stays on the
    # moderator temp. This decouples the Doppler effect from the
    # moderator-density (MTC-like) effect, enabling separated feedback
    # coefficients. Default fuel_T=None keeps the legacy single-temp model.
    fuel_T = params.get("fuel_T")
    fuel_temp = float(fuel_T) if fuel_T is not None else float(temp)
    # Fuel material is branched by type; pin-cell geometry is shared.
    fuel_block = _fuel_block(fuel, e, fuel_temp, u_iso=u_iso)
    clad_block = _clad_block(clad_material, clad_density=clad_density)
    mod_block = _moderator_block(moderator, d2o_fraction, boron_ppm=boron_ppm,
                             water_ho_ratio=params.get("water_ho_ratio"),
                             boron_ho_ratio=params.get("boron_ho_ratio"))
    # Assembly-specific extra materials. Emitted only when the parsed
    # config actually requests them; they are appended to mat_list so the
    # generated OpenMC Materials() list stays complete.
    asm_blocks = []
    asm_mats = []
    if n_bp and gd_wt:
        asm_blocks.append(_gd_fuel_block(e, gd_wt, fuel_temp, fuel_rho))
        asm_mats.append("gd_fuel_mat")
    if n_cr and cr_mat:
        asm_blocks.append(_control_rod_block(fuel_temp))
        asm_mats.append("cr_absorber")
        asm_blocks.append(_ss_clad_block(fuel_temp))
        asm_mats.append("cr_clad")
    asm_block = "\n".join(asm_blocks)
    # ----- finite-geometry branch (axial / radial / 2-D leakage) -----
    # B2 = sum of active leakage terms; FiniteLatticeSurrogate back-computes
    # M2_eff = (k_inf/k_eff - 1)/B2 with one formula for all modes. Isotropy
    # verified (M2_anisotropy_report.md) -> same M2 for axial/radial/2-D.
    #
    # Geometries mirror run_anisotropy.py (build_infinite/axial/transverse),
    # the validated OpenMC models behind the M2 isotropy result:
    #   axial  : reflective x/y, vacuum Z-planes        -> single pin cell
    #   radial : vacuum X-planes, reflective y/z         -> 1-D slab of N_x pins
    #   2-D    : vacuum X + vacuum Z, reflective y        -> slab with finite H
    # A square lattice is transversely isotropic (x leak == y leak == radial
    # leak), so the 1-D slab gives the same M2_transverse as a 2-D bare
    # cylinder (B2=(2.405/R)^2) but needs N_x pins, not 50k-120k.  B2
    # conventions match m2_surrogate._leakage so ingest extracts a consistent
    # M2_eff: axial (pi/H)^2, radial (2.4048/R)^2, 2-D the sum.
    has_h = height_cm is not None
    has_r = radius_cm is not None
    CYL = 2.4048255577
    B2_axial = (math.pi / float(height_cm)) ** 2 if has_h else 0.0
    B2_radial = (CYL / float(radius_cm)) ** 2 if has_r else 0.0
    B2 = B2_axial + B2_radial
    # Canonical axial extent. Computed once here so the reflector block (which
    # runs before the geometry dispatch) can size axial reflector slabs; each
    # geometry branch recomputes zl/zh from the same height_cm so values match.
    zl = -float(height_cm) / 2 if has_h else -25.0
    zh = float(height_cm) / 2 if has_h else 25.0
    result_geom = ""          # JSON fragment appended to the result params
    has_refl = refl_mat is not None and refl_thick is not None and refl_thick > 0
    # sphere single-cell (pebble unit cell, reflective box) cannot host a
    # reflector shell: skip the reflector material + result metadata and only
    # emit a warning instead of crashing on a missing _outer surface.
    _sphere_no_refl = geo_type == "sphere" and not has_r
    _use_refl = has_refl and not _sphere_no_refl
    # Whether the core has explicit z boundaries (finite height, or a lattice
    # which always builds zmin/zmax). Axial (bottom/top) reflector cells need
    # these surfaces; lateral-only reflectors do not.
    has_axial_refl = has_refl and any(
        side in refl_sides for side in ("bottom", "top"))
    has_z = has_h or has_r or geo_type == "lattice"
    refl_block = _reflector_block(refl_mat) if _use_refl else ""
    refl_geo = ""
    mat_list = "fuel_mat, gap, clad, water"
    if asm_mats:
        mat_list = mat_list + ", " + ", ".join(asm_mats)
    if has_refl:
        if not _sphere_no_refl:
            mat_list = mat_list + ", refl_mat"
            result_geom += f',"reflector_material": "{refl_mat}","reflector_thickness_cm": {refl_thick!r}'
        if geo_type == "sphere" and has_r:
            refl_geo = (
                f'_refl_or = openmc.Sphere(r={float(radius_cm) + refl_thick!r}, boundary_type="vacuum")\n'
                f'cells.append(openmc.Cell(fill=refl_mat, region=+_outer & -_refl_or))')
        elif geo_type == "sphere":
            refl_geo = 'print("[warn] 球形单胞(reflective)模式无法加反射层，已忽略")'
        elif (geo_type == "lattice" and lattice_type == "hex") or geo_type == "hex":
            # Hex tank: a lateral reflector is a coaxial hex shell _rtank
            # (tank wall -> transmission); a bottom/top reflector is a slab
            # spanning the tank footprint (tank wall stays vacuum when no
            # lateral reflector, i.e. Hcf003 bare-wall cases).
            ext = refl_thick
            if geo_type == "hex":
                _foot = "_rhex" if "side" in refl_sides else "_hex"
            else:
                _foot = "_rtank" if "side" in refl_sides else "_tank"
            _rlines = []
            if "side" in refl_sides:
                # lattice-hex has _tank/_rtank; single hex pin-cell
                # has _hex/_rhex (built in the hex geometry branch).
                _inner, _outer = ("_hex", "_rhex") if geo_type == "hex" else ("_tank", "_rtank")
                _rlines.append(
                    f'cells.append(openmc.Cell(fill=refl_mat, '
                    f'region=+{_inner} & -{_outer} & +zmin & -zmax))')
            if has_axial_refl and has_z:
                if "bottom" in refl_sides:
                    _rlines.append(
                        f'_rzbot = openmc.ZPlane(z0={zl - ext!r}, boundary_type="vacuum")')
                    _rlines.append(
                        f'cells.append(openmc.Cell(fill=refl_mat, '
                        f'region=+_rzbot & -zmin & -{_foot}))')
                if "top" in refl_sides:
                    _rlines.append(
                        f'_rztop = openmc.ZPlane(z0={zh + ext!r}, boundary_type="vacuum")')
                    _rlines.append(
                        f'cells.append(openmc.Cell(fill=refl_mat, '
                        f'region=+zmax & -_rztop & -{_foot}))')
            refl_geo = "\n".join(_rlines)
        else:
            # Box geometries (pin-cell / plate / square-lattice): reflector is
            # a coaxial box + axial slabs, sized via core_half (half-width of
            # the active core footprint). core_half defaults to pitch/2 and is
            # overridden by finite-lattice/radial branches.
            ext = refl_thick
            # xy outer frame for axial reflector slabs. When a lateral
            # reflector exists the bottom/top slabs must span the FULL
            # outer box, not just the core footprint; otherwise the corner
            # annulus (side-reflector footprint, below zmin / above zmax) is
            # an unassigned void and particles scattering into it are lost
            # (#corner-gap: square-assembly runs aborted with "could not be
            # located in any cell" and crashed runs returned stale k via
            # result.json). With no side reflector the outer frame equals
            # the footprint (vacuum boundary outside), so xmin/xmax suffice.
            _xy_outer = ("+_rxmin & -_rxmax & +_rymin & -_rymax"
                         if "side" in refl_sides
                         else "+xmin & -xmax & +ymin & -ymax")
            # clip the side reflector to the active axial extent so it
            # does NOT overlap the bottom/top slabs (which now span the
            # full outer box). Without this clip the side cell covers all
            # z and overlaps the axial slabs in the corner annulus, which
            # surfaces as "could not be located in any cell" lost particles
            # (#side-overlap).
            _z_clip = " & +zmin & -zmax" if has_z else ""
            _rlines = []
            if "side" in refl_sides:
                _rlines.append(
                    f'_rxmin = openmc.XPlane(x0=-core_half-{ext!r}, boundary_type="vacuum")')
                _rlines.append(
                    f'_rxmax = openmc.XPlane(x0= core_half+{ext!r}, boundary_type="vacuum")')
                _rlines.append(
                    f'_rymin = openmc.YPlane(y0=-core_half-{ext!r}, boundary_type="vacuum")')
                _rlines.append(
                    f'_rymax = openmc.YPlane(y0= core_half+{ext!r}, boundary_type="vacuum")')
                _rlines.append(
                    f'cells.append(openmc.Cell(fill=refl_mat, '
                    f'region=+_rxmin & -_rxmax & +_rymin & -_rymax{_z_clip} & '
                    f'~(+xmin & -xmax & +ymin & -ymax)))')
            if has_axial_refl and has_z:
                if "bottom" in refl_sides:
                    _rlines.append(
                        f'_rzbot = openmc.ZPlane(z0={zl - ext!r}, boundary_type="vacuum")')
                    _rlines.append(
                        f'cells.append(openmc.Cell(fill=refl_mat, '
                        f'region=+_rzbot & -zmin & {_xy_outer}))')
                if "top" in refl_sides:
                    _rlines.append(
                        f'_rztop = openmc.ZPlane(z0={zh + ext!r}, boundary_type="vacuum")')
                    _rlines.append(
                        f'cells.append(openmc.Cell(fill=refl_mat, '
                        f'region=+zmax & -_rztop & {_xy_outer}))')
            refl_geo = "\n".join(_rlines)

    # Non-square geometries (plate / sphere / hex) build their own surface +
    # cell blocks. These are not on the validated GP/M2 path; they always
    # route to a real VM run via can_serve_cascade=False. Surf blocks define
    # fuel_or / clad_ir / clad_or as the geometry demands; cell blocks define
    # the `cells` list that the shared template assembles into a Geometry.
    if geo_type == "sphere":
        surf_block = (
            'fuel_or = openmc.Sphere(r=r_fuel)\n'
            'clad_ir = openmc.Sphere(r=r_clad_in)\n'
            'clad_or = openmc.Sphere(r=r_clad_out)')
        if has_r:
            # homogenized fuel core + optional reflector shell. _outer is
            # transmission when a reflector adjoins (neutrons enter the
            # reflector; _refl_or is the vacuum boundary), else vacuum.
            _outer_bc = "transmission" if has_refl else "vacuum"
            geo_block = (
                f'_outer = openmc.Sphere(r={float(radius_cm)!r}, boundary_type="{_outer_bc}")\n'
                'cells = [\n'
                '    openmc.Cell(fill=fuel_mat, region=-_outer),\n'
                ']')
            src_lo, src_hi = (f"[{-float(radius_cm)!r},{-float(radius_cm)!r},{-float(radius_cm)!r}]",
                               f"[{float(radius_cm)!r},{float(radius_cm)!r},{float(radius_cm)!r}]")
            result_geom += f',"radius_cm": {float(radius_cm)!r}'
        else:
            geo_block = (
                'xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")\n'
                'xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")\n'
                'ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
                'ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
                'zmin = openmc.ZPlane(z0=-pitch/2, boundary_type="reflective")\n'
                'zmax = openmc.ZPlane(z0= pitch/2, boundary_type="reflective")\n'
                'cells = [\n'
                '    openmc.Cell(fill=fuel_mat, region=-fuel_or),\n'
                '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),\n'
                '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),\n'
                '    openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
                ']')
            src_lo, src_hi = "[-r_fuel,-r_fuel,-r_fuel]", "[r_fuel,r_fuel,r_fuel]"
    elif geo_type == "plate":
        # (#plate-assembly): build a REAL multi-plate fuel assembly via
        # RectLattice, not a single infinite plate stripe. The old branch
        # modelled one 0.3 cm stripe (reflective y, ignored plate count +
        # width), so a 15-plate / 20 cm-wide MTR assembly collapsed to a
        # tiny stripe with catastrophic leakage (k~0.09).
        # Geometry: plates repeat in x at the plate pitch; each plate is a
        # fuel slab (half-thickness r_fuel) + clad, water channel fills the
        # rest of the pitch cell. Plate width (y) and active height (z) are
        # finite. The side reflector wraps the thin x direction (dominant
        # leakage); y stays reflective (a wide plate ~ infinite in y).
        n_plates = n_pins if (n_pins and n_pins > 1) else 1
        plate_width = params.get("plate_width_cm")
        _a = n_plates * pitch
        _y_half = (float(plate_width) / 2) if plate_width is not None else (pitch / 2)
        surf_block = (
            'fuel_or = openmc.XPlane(x0=-r_fuel)\n'
            'clad_ir = openmc.XPlane(x0=-r_clad_in)\n'
            'clad_or = openmc.XPlane(x0=-r_clad_out)\n'
            '_fuel_or2 = openmc.XPlane(x0=r_fuel)\n'
            '_clad_ir2 = openmc.XPlane(x0=r_clad_in)\n'
            '_clad_or2 = openmc.XPlane(x0=r_clad_out)')
        # single-plate unit universe: fuel slab + clad + water channel.
        # Water = complement of the clad slabs (unbounded in x); the lattice
        # / cell boundaries clip it to the pitch cell, matching the cylinder
        # pattern (+clad_or) used by the pin-lattice branch. The old branch
        # wrongly referenced the assembly-level xmin/xmax here, which are
        # undefined inside the lattice cell -> NameError / wrong water region.
        pin_universe = (
            '_plate_u = openmc.Universe(cells=[\n'
            '    openmc.Cell(fill=fuel_mat, region=+fuel_or & -_fuel_or2),\n'
            '    openmc.Cell(fill=gap, region=+clad_ir & -fuel_or),\n'
            '    openmc.Cell(fill=gap, region=+_fuel_or2 & -_clad_ir2),\n'
            '    openmc.Cell(fill=clad, region=+clad_or & -clad_ir),\n'
            '    openmc.Cell(fill=clad, region=+_clad_ir2 & -_clad_or2),\n'
            '    openmc.Cell(fill=water, region=-clad_or | +_clad_or2),\n'
            '])')
        _x_refl = has_refl and "side" in refl_sides
        _has_bottom_refl = has_refl and "bottom" in refl_sides
        _has_top_refl = has_refl and "top" in refl_sides
        zmin_bc = "transmission" if _has_bottom_refl else ("vacuum" if has_h else "reflective")
        zmax_bc = "transmission" if _has_top_refl else ("vacuum" if has_h else "reflective")
        zl = -float(height_cm) / 2 if has_h else -25.0
        zh = float(height_cm) / 2 if has_h else 25.0
        if has_h:
            result_geom += f',"height_cm": {float(height_cm)!r}'
        if plate_width is not None:
            result_geom += f',"plate_width_cm": {float(plate_width)!r}'
        if n_plates > 1:
            result_geom += f',"n_plates": {n_plates}'
        ext = float(refl_thick) if has_refl else 0.0
        # (#plate-reflector): plate-specific reflector. The shared box
        # refl_geo assumes a SQUARE footprint (one core_half for x and y),
        # but a plate assembly is thin in x (_a/2) and wide in y (_y_half),
        # so it would mis-size the reflector. Build x-side slabs (+ axial
        # slabs if requested) here and clear the shared refl_geo; y is
        # reflective so no y-reflector. Side slabs span the full reflector
        # z-extent so side+axial corners stay covered.
        _zlo_name, _zhi_name = "zmin", "zmax"
        _rlines = []
        if _has_bottom_refl:
            _rlines.append(f'_rzbot = openmc.ZPlane(z0={zl - ext!r}, boundary_type="vacuum")')
            _zlo_name = "_rzbot"
        if _has_top_refl:
            _rlines.append(f'_rztop = openmc.ZPlane(z0={zh + ext!r}, boundary_type="vacuum")')
            _zhi_name = "_rztop"
        if _x_refl:
            _rlines.append(f'_rxmin = openmc.XPlane(x0={-_a/2 - ext!r}, boundary_type="vacuum")')
            _rlines.append(f'_rxmax = openmc.XPlane(x0={_a/2 + ext!r}, boundary_type="vacuum")')
            _rlines.append(f'cells.append(openmc.Cell(fill=refl_mat, region=+_rxmin & -xmin & +ymin & -ymax & +{_zlo_name} & -{_zhi_name}))')
            _rlines.append(f'cells.append(openmc.Cell(fill=refl_mat, region=+xmax & -_rxmax & +ymin & -ymax & +{_zlo_name} & -{_zhi_name}))')
        if _has_bottom_refl:
            _rlines.append(f'cells.append(openmc.Cell(fill=refl_mat, region=+_rzbot & -zmin & +xmin & -xmax & +ymin & -ymax))')
        if _has_top_refl:
            _rlines.append(f'cells.append(openmc.Cell(fill=refl_mat, region=+zmax & -_rztop & +xmin & -xmax & +ymin & -ymax))')
        refl_geo = "\n".join(_rlines)
        if n_plates > 1:
            _x_inner_bc = "transmission" if _x_refl else "vacuum"
            geo_block = (
                f'_n_plates = {n_plates}\n'
                f'_a = {_a!r}\n'
                f'_y_half = {_y_half!r}\n'
                f'core_half = _a/2\n'
                + pin_universe + '\n'
                '_lat = openmc.RectLattice()\n'
                f'_lat.pitch = ({pitch!r}, {2*_y_half!r})\n'
                '_lat.lower_left = (-_a/2, -_y_half)\n'
                '_lat.universes = [[_plate_u]*_n_plates]\n'
                '_lat.outer = openmc.Universe(cells=[openmc.Cell(fill=water)])\n'
                f'xmin = openmc.XPlane(x0=-_a/2, boundary_type="{_x_inner_bc}")\n'
                f'xmax = openmc.XPlane(x0= _a/2, boundary_type="{_x_inner_bc}")\n'
                f'ymin = openmc.YPlane(y0=-_y_half, boundary_type="reflective")\n'
                f'ymax = openmc.YPlane(y0= _y_half, boundary_type="reflective")\n'
                f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
                'cells = [\n'
                '    openmc.Cell(fill=_lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
                ']\n')
            src_lo, src_hi = f"[-_a/2,-_y_half,{zl!r}]", f"[_a/2,_y_half,{zh!r}]"
        else:
            _x_bc = "transmission" if _x_refl else "reflective"
            geo_block = (
                f'_y_half = {_y_half!r}\n'
                f'core_half = pitch/2\n'
                + pin_universe + '\n'
                f'xmin = openmc.XPlane(x0=-pitch/2, boundary_type="{_x_bc}")\n'
                f'xmax = openmc.XPlane(x0= pitch/2, boundary_type="{_x_bc}")\n'
                f'ymin = openmc.YPlane(y0=-_y_half, boundary_type="reflective")\n'
                f'ymax = openmc.YPlane(y0= _y_half, boundary_type="reflective")\n'
                f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
                'cells = [\n'
                '    openmc.Cell(fill=_plate_u, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
                ']\n')
            src_lo, src_hi = f"[-pitch/2,-_y_half,{zl!r}]", f"[pitch/2,_y_half,{zh!r}]"
    elif geo_type == "hex":
        # (#hex-zbounds): a single hex pin-cell is k-inf (reflective _hex, no
        # z planes). But a query with finite height + a side reflector asks for
        # k-eff: the shared box-reflector code references zmin/zmax (via
        # has_z), and _hex must let neutrons into the reflector (transmission)
        # instead of reflecting them back. Without zmin/zmax the reflector
        # cell raised NameError (#hex-nameerror); without transmission the side
        # reflector was bypassed. Mirror the lattice branch's BC logic.
        _hex_bc = "transmission" if (has_refl and "side" in refl_sides) else "reflective"
        surf_block = (
            'fuel_or = openmc.ZCylinder(r=r_fuel)\n'
            'clad_ir = openmc.ZCylinder(r=r_clad_in)\n'
            'clad_or = openmc.ZCylinder(r=r_clad_out)\n'
            f'_hex = openmc.model.HexagonalPrism(edge_length=pitch*0.5773503, '
            f'orientation="x", boundary_type="{_hex_bc}")')
        zbc = "vacuum" if has_h else "reflective"
        zmin_bc = zmax_bc = zbc
        zl = -float(height_cm) / 2 if has_h else -25.0
        zh = float(height_cm) / 2 if has_h else 25.0
        if has_h:
            result_geom += f',"height_cm": {float(height_cm)!r}'
        # emit zmin/zmax when the model is finite in z (has_z) so the shared
        # reflector block's +zmin & -zmax clip resolves. For a pure k-inf
        # hex pin-cell (no height, no reflector) has_z is False and no z
        # planes are emitted, preserving the infinite-lattice model.
        if has_z:
            _zplanes = (
                f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n')
            _water_z = " & +zmin & -zmax"
        else:
            _zplanes = ""
            _water_z = ""
        # (#hex-reflector): build a coaxial outer hex prism _rhex so the
        # shared hex-reflector branch (region=+_hex & -_rhex) has an outer
        # boundary. Defined BEFORE the cells list (it is referenced by the
        # reflector cell appended later). edge_length grows by refl_thick,
        # matching the lattice-hex _rtank = tank_edge + refl_thick sizing.
        if has_refl and "side" in refl_sides:
            _zplanes += (
                f'_rhex = openmc.model.HexagonalPrism('
                f'edge_length={pitch*0.5773503 + refl_thick!r}, orientation="x", '
                f'boundary_type="vacuum")\n')
        # (#hex-cell-bounds): fuel/gap/clad are infinite ZCylinders; without
        # clipping to -_hex & +zmin & -zmax they extend past the hex cell and
        # the axial extent, leaving an unassigned region that OpenMC reports
        # as 'Maximum number of lost particles'. In k-inf mode (no has_z) the
        # reflective _hex contains them so no clip is needed.
        _clip = f" & -_hex{_water_z}"
        geo_block = (
            _zplanes +
            'cells = [\n'
            f'    openmc.Cell(fill=fuel_mat, region=-fuel_or{_clip}),\n'
            f'    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir{_clip}),\n'
            f'    openmc.Cell(fill=clad, region=+clad_ir & -clad_or{_clip}),\n'
            f'    openmc.Cell(fill=water, region=+clad_or & -_hex{_water_z}),\n'
            ']')
        src_lo, src_hi = f"[-r_fuel,-r_fuel,{zl!r}]", f"[r_fuel,r_fuel,{zh!r}]"
    elif geo_type == "lattice":
        # Multi-pin lattice (Gap2): N fuel pins in a real lattice, distinct
        # from the single pin-cell. HexLattice for triangular/hex arrangement
        # (Hcf003: 19 rods in a hex tank), RectLattice for square. The lattice
        # is wrapped in a tank (hex prism / box) that becomes a vacuum boundary
        # when bare, or transparent when a reflector surrounds it. Always on
        # the VM path (can_serve_cascade returns False for n_pins>1).
        surf_block = (
            'fuel_or = openmc.ZCylinder(r=r_fuel)\n'
            'clad_ir = openmc.ZCylinder(r=r_clad_in)\n'
            'clad_or = openmc.ZCylinder(r=r_clad_out)')
        _axial_refl = has_refl and any(
            side in refl_sides for side in ("bottom", "top"))
        # z-plane BC: transmission when an axial reflector adjoins so
        # neutrons enter the reflector slab (whose outer _rzbot/_rztop is
        # the vacuum boundary). vacuum when bare-finite (axial leakage),
        # reflective for an infinite lattice. The old "vacuum if has_h or
        # _axial_refl" set zmin/zmax to vacuum EVEN WITH an axial reflector,
        # so the bottom/top reflector was bypassed and leakage spiked
        # (~14% on the 17x17 assembly, k depressed to ~0.79) (#axial-leak).
        # (#zbc-split): zmin and zmax BCs are now computed INDEPENDENTLY.
        # The old single zbc was "transmission" whenever ANY axial reflector
        # existed, so a bottom-only reflector (Hcf003 Cases 5/6/8 — no top
        # reflector) left zmax as transmission with no cell above it:
        # neutrons escaped into unbounded space → "Maximum number of lost
        # particles". Now zmin is transmission only when "bottom" is present,
        # zmax only when "top" is present; the unreflected face stays vacuum.
        _has_bottom_refl = has_refl and "bottom" in refl_sides
        _has_top_refl = has_refl and "top" in refl_sides
        zmin_bc = "transmission" if _has_bottom_refl else ("vacuum" if has_h else "reflective")
        zmax_bc = "transmission" if _has_top_refl else ("vacuum" if has_h else "reflective")
        zl = -float(height_cm) / 2 if has_h else -25.0
        zh = float(height_cm) / 2 if has_h else 25.0
        if has_h:
            result_geom += f',"height_cm": {float(height_cm)!r}'
        result_geom += f',"n_pins": {n_pins!r},"lattice_type": "{lattice_type}"'
        # The tank wall BC mirrors the leakage mode (analyzer._leakage /
        # _FINITE_DESC): a lateral reflector -> transmission into the shell;
        # an explicit core radius (2-D / radial leakage) -> vacuum; otherwise
        # (axial-only or infinite lattice) -> reflective radial so the model
        # is "infinite lattice + axial leakage" and k stays near k_inf.
        # (#bare-lattice): a bare multi-pin assembly with vacuum radial leaks
        # catastrophically (D2O huge migration area drove a 19-rod hex
        # assembly to k=0.035); reflective radial matches the documented
        # "axial leakage = x/y reflective + z vacuum" design.
        if has_refl and "side" in refl_sides:
            _tank_bc = "transmission"
        elif has_r:
            _tank_bc = "vacuum"
        else:
            _tank_bc = "reflective"
        if lattice_type == "hex" and n_pins is not None and n_pins > 1:
            # rings around center: 1 + 3*r*(r+1) >= n_pins  (1,7,19,37,...)
            nr = 1
            while 1 + 3 * nr * (nr + 1) < n_pins:
                nr += 1
            # universes: outermost ring first, center last. Each ring is a flat
            # list of pin universes (2D HexLattice: list-of-rings, outer-first).
            ring_lists = [f"[_pin_u]*{6 * r}" for r in range(nr, 0, -1)]
            ring_lists.append("[_pin_u]")
            univ_str = ",\n    ".join(ring_lists)
            # hex tank edge length: must contain the outermost ring
            # (vertex radius = nr*pitch) plus pin radius + moderator margin.
            tank_edge = nr * pitch + r_clad_out + 0.5 * pitch
            geo_block = (
                '_pin_u = openmc.Universe(cells=[\n'
                '    openmc.Cell(fill=fuel_mat, region=-fuel_or),\n'
                '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),\n'
                '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),\n'
                '    openmc.Cell(fill=water, region=+clad_or),\n'
                '])\n'
                '_lat = openmc.HexLattice()\n'
                '_lat.center = (0.0, 0.0)\n'
                '_lat.pitch = [pitch]\n'
                '_lat.outer = openmc.Universe(cells=[openmc.Cell(fill=water)])\n'
                f'_lat.universes = [\n    {univ_str}\n]\n'
                f'_tank = openmc.model.HexagonalPrism(edge_length={tank_edge!r}, '
                f'orientation="x", boundary_type="{_tank_bc}")\n'
                f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
                'cells = [\n'
                '    openmc.Cell(fill=_lat, region=-_tank & +zmin & -zmax),\n'
                ']\n')
            if has_refl and "side" in refl_sides:
                geo_block += (
                    f'_rtank = openmc.model.HexagonalPrism('
                    f'edge_length={tank_edge + refl_thick!r}, orientation="x", '
                    f'boundary_type="vacuum")\n')
            src_lo, src_hi = f"[-r_fuel,-r_fuel,{zl!r}]", f"[r_fuel,r_fuel,{zh!r}]"
        else:
            # square multi-pin lattice (RectLattice). When the parsed config
            # describes a real assembly (guide tubes / control rods / burnable
            # poison / instrument tube) build a representative symmetric pin
            # map (_assembly_pin_map) and a distinct universe per pin type so
            # the generated OpenMC model is faithful instead of a uniform
            # all-fuel lattice (#gap).
            _n = max(1, int(n_pins) if n_pins else 1)
            import math as _m
            nx = max(1, int(_m.ceil(_m.sqrt(_n))))
            # An explicit lattice_size (e.g. 17x17) overrides the sqrt guess.
            if lattice_size and lattice_size >= 2:
                nx = lattice_size
            a = nx * pitch
            # Build the pin-type map only when assembly descriptors exist;
            # otherwise fall back to a uniform fuel lattice (legacy behavior).
            has_asm = bool(n_bp or (n_cr and cr_mat) or n_guide or n_instr)
            if has_asm:
                pmap = _assembly_pin_map(nx, n_guide, n_instr, n_cr, n_bp)
                # guide-tube geometry: use parsed dims when given, else a
                # thin-water annulus inside the fuel-clad pitch.
                gt_ir = float(gt_in) if gt_in else r_clad_out
                gt_or = float(gt_out) if gt_out else (gt_ir + 0.02)
                gt_or = max(gt_or, gt_ir + 0.01)
                cr_ir = gt_ir            # absorber fills the guide bore
                cr_or = gt_or * 0.98      # small He gap to the tube wall
                asm_lines = []
                asm_lines.append('_gt_ir = openmc.ZCylinder(r=%r)' % gt_ir)
                asm_lines.append('_gt_or = openmc.ZCylinder(r=%r)' % gt_or)
                asm_lines.append('_cr_ir = openmc.ZCylinder(r=%r)' % cr_ir)
                asm_lines.append('_cr_or = openmc.ZCylinder(r=%r)' % cr_or)
                # Fuel pin universe is always regular UO2 (fuel_mat). The Gd
                # burnable-poison fuel has its own _gd_u universe below; using
                # gd_fuel_mat here poisoned every fuel pin and crashed k_eff.
                asm_lines.append('_fuel_u = openmc.Universe(cells=[')
                asm_lines.append('    openmc.Cell(fill=fuel_mat, region=-fuel_or),')
                asm_lines.append('    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),')
                asm_lines.append('    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),')
                asm_lines.append('    openmc.Cell(fill=water, region=+clad_or),')
                asm_lines.append('])')
                # Gd poison pin (only when distinct from the main fuel).
                if n_bp and gd_wt:
                    asm_lines.append('_gd_u = openmc.Universe(cells=[')
                    asm_lines.append('    openmc.Cell(fill=gd_fuel_mat, region=-fuel_or),')
                    asm_lines.append('    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),')
                    asm_lines.append('    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),')
                    asm_lines.append('    openmc.Cell(fill=water, region=+clad_or),')
                    asm_lines.append('])')
                # Water-filled guide tube.
                asm_lines.append('_guide_u = openmc.Universe(cells=[')
                asm_lines.append('    openmc.Cell(fill=water, region=-_gt_ir),')
                asm_lines.append('    openmc.Cell(fill=clad, region=+_gt_ir & -_gt_or),')
                asm_lines.append('    openmc.Cell(fill=water, region=+_gt_or),')
                asm_lines.append('])')
                # Control rod (absorber + SS clad) inside a guide bore.
                if n_cr and cr_mat:
                    asm_lines.append('_cr_u = openmc.Universe(cells=[')
                    asm_lines.append('    openmc.Cell(fill=cr_absorber, region=-_cr_or),')
                    asm_lines.append('    openmc.Cell(fill=cr_clad, region=+_cr_or & -_gt_or),')
                    asm_lines.append('    openmc.Cell(fill=water, region=+_gt_or),')
                    asm_lines.append('])')
                # Instrument tube (thin water column, no fuel).
                asm_lines.append('_instr_u = openmc.Universe(cells=[')
                asm_lines.append('    openmc.Cell(fill=water, region=-_gt_ir),')
                asm_lines.append('    openmc.Cell(fill=clad, region=+_gt_ir & -_gt_or),')
                asm_lines.append('    openmc.Cell(fill=water, region=+_gt_or),')
                asm_lines.append('])')
                # Map symbol -> universe variable.
                sym_u = {'F': '_fuel_u', 'I': '_instr_u', 'T': '_guide_u'}
                if n_bp and gd_wt:
                    sym_u['G'] = '_gd_u'
                if n_cr and cr_mat:
                    sym_u['C'] = '_cr_u'
                # Emit the universes list-of-lists using the actual symbols.
                row_strs = []
                for row in pmap:
                    row_strs.append('[' + ', '.join(sym_u[c] for c in row) + ']')
                univ_literal = '[' + ', '.join(row_strs) + ']'
                geo_block = (
                    f'_nx = {nx}\n'
                    f'_a = {a!r}\n'
                    + '\n'.join(asm_lines) + '\n'
                    '_lat = openmc.RectLattice()\n'
                    f'_lat.pitch = ({pitch!r}, {pitch!r})\n'
                    f'_lat.lower_left = (-_a/2, -_a/2)\n'
                    f'_lat.universes = {univ_literal}\n'
                    '_lat.outer = openmc.Universe(cells=[openmc.Cell(fill=water)])\n'
                    f'xmin = openmc.XPlane(x0=-_a/2, boundary_type="{_tank_bc}")\n'
                    f'xmax = openmc.XPlane(x0= _a/2, boundary_type="{_tank_bc}")\n'
                    f'ymin = openmc.YPlane(y0=-_a/2, boundary_type="{_tank_bc}")\n'
                    f'ymax = openmc.YPlane(y0= _a/2, boundary_type="{_tank_bc}")\n'
                    f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                    f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
                    'core_half = _a/2\n'
                    'cells = [\n'
                    '    openmc.Cell(fill=_lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
                    ']\n')
                # record what was modeled (appended to the result params)
                n_fuel_pins = sum(row.count('F') for row in pmap)
                n_gd_pins = sum(row.count('G') for row in pmap)
                n_t_pins = sum(row.count('T') for row in pmap)
                n_c_pins = sum(row.count('C') for row in pmap)
                n_i_pins = sum(row.count('I') for row in pmap)
                result_geom += f',"lattice_size": {nx},"pin_map": {{"fuel":{n_fuel_pins},"gd":{n_gd_pins},"guide_water":{n_t_pins},"control":{n_c_pins},"instrument":{n_i_pins}}}'
            else:
                geo_block = (
                    f'_nx = {nx}\n'
                    f'_a = {a!r}\n'
                    '_pin_u = openmc.Universe(cells=[\n'
                    '    openmc.Cell(fill=fuel_mat, region=-fuel_or),\n'
                    '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),\n'
                    '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),\n'
                    '    openmc.Cell(fill=water, region=+clad_or),\n'
                    '])\n'
                    '_lat = openmc.RectLattice()\n'
                    f'_lat.pitch = ({pitch!r}, {pitch!r})\n'
                    f'_lat.lower_left = (-_a/2, -_a/2)\n'
                    f'_lat.universes = [[_pin_u]*_nx for _ in range(_nx)]\n'
                    '_lat.outer = openmc.Universe(cells=[openmc.Cell(fill=water)])\n'
                    f'xmin = openmc.XPlane(x0=-_a/2, boundary_type="{_tank_bc}")\n'
                    f'xmax = openmc.XPlane(x0= _a/2, boundary_type="{_tank_bc}")\n'
                    f'ymin = openmc.YPlane(y0=-_a/2, boundary_type="{_tank_bc}")\n'
                    f'ymax = openmc.YPlane(y0= _a/2, boundary_type="{_tank_bc}")\n'
                    f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
                    f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
                    'core_half = _a/2\n'
                    'cells = [\n'
                    '    openmc.Cell(fill=_lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
                    ']\n')
            src_lo, src_hi = f"[-_a/2,-_a/2,{zl!r}]", f"[_a/2,_a/2,{zh!r}]"
    else:
        # square pin-cell: validated geometry, shared surface set
        surf_block = (
            'fuel_or = openmc.ZCylinder(r=r_fuel)\n'
            'clad_ir = openmc.ZCylinder(r=r_clad_in)\n'
            'clad_or = openmc.ZCylinder(r=r_clad_out)')

    if geo_type == "square" and not has_h and not has_r:
        # infinite lattice: reflective x/y, z unbounded (baseline, unchanged)
        geo_block = (
            'xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")\n'
            'xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")\n'
            'ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
            'ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
            'cells = [\n'
            '    openmc.Cell(fill=fuel_mat, region=-fuel_or),\n'
            '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),\n'
            '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),\n'
            '    openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax),\n'
            ']\n')
        src_lo, src_hi = "[-r_fuel,-r_fuel,-1]", "[r_fuel,r_fuel,1]"
    elif geo_type == "square" and has_h and not has_r:
        # axial leakage: reflective x/y, vacuum Z-planes at +/-H/2
        H = float(height_cm)
        zl, zh = -H / 2, H / 2
        result_geom += f',"height_cm": {H!r}'
        geo_block = (
            'xmin = openmc.XPlane(x0=-pitch/2, boundary_type="reflective")\n'
            'xmax = openmc.XPlane(x0= pitch/2, boundary_type="reflective")\n'
            'ymin = openmc.YPlane(y0=-pitch/2, boundary_type="reflective")\n'
            'ymax = openmc.YPlane(y0= pitch/2, boundary_type="reflective")\n'
            f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="vacuum")\n'
            f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="vacuum")\n'
            'cells = [\n'
            '    openmc.Cell(fill=fuel_mat, region=-fuel_or & +zmin & -zmax),\n'
            '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir & +zmin & -zmax),\n'
            '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or & +zmin & -zmax),\n'
            '    openmc.Cell(fill=water, region=+clad_or & +xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
            ']\n')
        src_lo, src_hi = f"[-r_fuel,-r_fuel,{zl!r}]", f"[r_fuel,r_fuel,{zh!r}]"
    elif geo_type == "square":
        # radial (and 2-D): 1-D slab of N_x pins, vacuum X at +/-a/2.
        # 2-D adds vacuum Z at +/-H/2; radial-only keeps Z reflective (+/-25).
        R = float(radius_cm)
        result_geom += f',"radius_cm": {R!r}'
        # slab width realizes the radial buckling: (pi/a)^2 ~ (2.4048/R)^2
        N_x = max(1, int(round(math.pi / (pitch * math.sqrt(B2_radial)))))
        a = N_x * pitch
        if has_h:
            H = float(height_cm)
            zl, zh, zbc = -H / 2, H / 2, "vacuum"
            result_geom += f',"height_cm": {H!r}'
        else:
            zl, zh, zbc = -25.0, 25.0, "reflective"
        zmin_bc = zmax_bc = zbc
        geo_block = (
            f'_N_x = {N_x}\n'
            f'_a = {a!r}\n'
            '_pin_u = openmc.Universe(cells=[\n'
            '    openmc.Cell(fill=fuel_mat, region=-fuel_or),\n'
            '    openmc.Cell(fill=gap, region=+fuel_or & -clad_ir),\n'
            '    openmc.Cell(fill=clad, region=+clad_ir & -clad_or),\n'
            '    openmc.Cell(fill=water, region=+clad_or),\n'
            '])\n'
            '_lat = openmc.RectLattice()\n'
            f'_lat.pitch = ({pitch!r}, {pitch!r})\n'
            f'_lat.lower_left = (-_a/2, {-pitch/2!r})\n'
            '_lat.universes = [[_pin_u] * _N_x]\n'
            'core_half = _a/2\n'
            f'xmin = openmc.XPlane(x0=-_a/2, boundary_type="vacuum")\n'
            f'xmax = openmc.XPlane(x0= _a/2, boundary_type="vacuum")\n'
            f'ymin = openmc.YPlane(y0={-pitch/2!r}, boundary_type="reflective")\n'
            f'ymax = openmc.YPlane(y0= {pitch/2!r}, boundary_type="reflective")\n'
            f'zmin = openmc.ZPlane(z0={zl!r}, boundary_type="{zmin_bc}")\n'
            f'zmax = openmc.ZPlane(z0={zh!r}, boundary_type="{zmax_bc}")\n'
            'cells = [\n'
            '    openmc.Cell(fill=_lat, region=+xmin & -xmax & +ymin & -ymax & +zmin & -zmax),\n'
            ']\n')
        src_lo, src_hi = f"[-_a/2,{-pitch/2!r},{zl!r}]", f"[_a/2,{pitch/2!r},{zh!r}]"
    if has_h or has_r:
        result_geom += f',"buckling_B2": {B2!r}'
    # --- Depletion-specific setup (shared geometry, different execution) ---
    _extra_vars = ""
    _vol_section = ""
    _depl_exec = None
    if depletion:
        _n_fuel, _n_gd = _count_fuel_and_gd_pins(
            params, geo_type, n_pins, lattice_size, lattice_type)
        _fuel_vol = _fuel_volume_value(
            geo_type, r_fuel, height_cm, radius_cm, _n_fuel, pitch)
        _extra_vars = "\nfuel = %r" % fuel
        _vol_section = "\nV_fuel = %r\nfuel_mat.volume = V_fuel" % _fuel_vol
        # gd_fuel_mat is created whenever n_bp + gd_wt are set (material
        # block), even if the pin map could not place any Gd pins (e.g. a
        # too-small lattice). OpenMC depletion requires a volume for EVERY
        # depletable material, so always set it — use the actual pin count
        # when available, else 0 (no Gd pins in the geometry but the material
        # still exists and must have a volume to satisfy the operator).
        _has_gd_mat = bool(n_bp and gd_wt)
        if _has_gd_mat:
            _H = float(height_cm) if height_cm is not None else 1.0
            _gd_vol = _n_gd * math.pi * r_fuel ** 2 * _H
            _vol_section += "\nV_gd = %r\ngd_fuel_mat.volume = V_gd" % _gd_vol
        _sp = float(specific_power) if specific_power else float(
            params.get("specific_power_W_kgHM") or DEFAULT_SPECIFIC_POWER)
        if timesteps is not None:
            _timesteps_list = [float(t) for t in timesteps]
        else:
            _bu_target = float(params.get("burnup_GWd_t") or 20.0)
            _n_steps = int(burnup_steps)
            _total_days = _bu_target * 1e6 / _sp
            _step_days = _total_days / _n_steps
            _timesteps_list = [round(_step_days, 4)] * _n_steps
        _depl_exec = _DEPL_EXEC_TEMPLATE
        _depl_exec = _depl_exec.replace("__SP__", repr(_sp))
        _depl_exec = _depl_exec.replace("__TIMESTEPS__", repr(_timesteps_list))
        _depl_exec = _depl_exec.replace("__CHAIN_FILE__", repr(chain_file or CHAIN_FILE))

    _imports = ("import openmc, openmc.deplete, json, math, time"
                if depletion else "import openmc, json, os, time")

    body = f'''{_imports}

enrichment = {e}
pitch = {pitch}
# half-width of the active core footprint; overridden by finite-lattice /
# radial branches. Used by the reflector shell sizing (Gap3).
core_half = pitch/2
temp = {temp}
fuel_temp = {fuel_temp!r}
rho_water = {rho}
rho_mod = {mod_rho}
fuel_density = {fuel_rho}
batches, inactive, particles = {batches}, {inactive}, {particles}{_extra_vars}

{fuel_block}{_vol_section}

gap = openmc.Material(name="Helium Gap")
gap.add_nuclide("He4", 1.0)
gap.set_density("g/cm3", 0.001)
gap.temperature = fuel_temp

{clad_block}

{mod_block}
{asm_block}

{refl_block}

r_fuel, r_clad_in, r_clad_out = {r_fuel}, {r_clad_in}, {r_clad_out}
{surf_block}
{geo_block}
{refl_geo}
geometry = openmc.Geometry(openmc.Universe(cells=cells))
materials = openmc.Materials([{mat_list}])

settings = openmc.Settings()
settings.batches = batches
settings.inactive = inactive
settings.particles = particles
try: settings.temperature = {{"method": "interpolation"}}
except Exception: pass
settings.source = openmc.IndependentSource(
    space=openmc.stats.Box({src_lo},{src_hi},only_fissionable=True))

model = openmc.Model(geometry=geometry, materials=materials, settings=settings)
'''

    if depletion:
        script = body + _depl_exec
    else:
        exec_code = f'''t0 = time.time()
sp_path = model.run(output=True)
elapsed = time.time() - t0
sp = openmc.StatePoint(sp_path)
k = sp.k_combined
try: k_eff, k_std = float(k.nominal_value), float(k.std_dev)
except Exception: k_eff, k_std = float(k[0]), float(k[1])
result = {{"params": {{"enrichment":enrichment,"pitch_cm":pitch,"temp_K":temp,"water_density":rho_mod,"moderator":"{moderator}","fuel":"{fuel}","fuel_T":fuel_temp{result_geom}}},
          "k_eff": round(k_eff,6), "k_std": round(k_std,6),
          "runtime_s": round(elapsed,1), "openmc_version": openmc.__version__}}
with open("result.json","w") as f: json.dump(result,f,ensure_ascii=False,indent=2)
print("RESULT_BEGIN", json.dumps(result, ensure_ascii=False), "RESULT_END")
'''
        script = body + exec_code

    return script
# ============================================================================
# Depletion script generation (burnup axis — now supports all geometries)
# ============================================================================

# CASL PWR reduced chain -- 228 nuclides, loads in 0.07s on the VM.
# The full chain (3820 nuclides) causes OOM/swap-thrash on a 7.7 GB VM.
# Depletion chain path lives in config.py (VM-side path, machine-specific).
import os as _os, sys as _sys
_R = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
if _R not in _sys.path:
    _sys.path.insert(0, _R)
import config
CHAIN_FILE = str(config.VM_DEPLETION_CHAIN)

# Standard PWR specific power (W per kg heavy metal).  20 kW/kgHM is the
# textbook PWR value.  Used when the query does not specify an explicit power.
DEFAULT_SPECIFIC_POWER = 20000.0  # W/kgHM


# Execution portion of the depletion script.  The model body (materials +
# geometry + settings + model creation) is produced by generate_script with
# depletion=True; this template is appended to run the depletion integrator
# and read back the k(burnup) curve + isotope evolution.
_DEPL_EXEC_TEMPLATE = """
# ---- Depletion (burnup axis: k(burnup) curve + isotope evolution) ----
specific_power = __SP__
timesteps = __TIMESTEPS__
CHAIN_FILE = __CHAIN_FILE__

# Heavy metal mass (kg) for power computation.  fuel_density (g/cm3) is set
# in the material block above; for oxide fuels this slightly over-counts O2
# mass as HM, but burnup (GWd/tHM) = sp * t is independent of m_HM so the
# k(burnup) curve is unaffected.
m_HM = V_fuel * fuel_density / 1000.0
power = specific_power * m_HM   # Watts

print(f"V_fuel={V_fuel:.6f} cm3  m_HM={m_HM*1e3:.4f} g  power={power:.4f} W")
print(f"Timesteps: {len(timesteps)} x {timesteps[0]} days")
print("Creating CoupledOperator...", flush=True)
op = openmc.deplete.CoupledOperator(model, chain_file=CHAIN_FILE)
print("Operator created. Starting depletion...", flush=True)

integrator = openmc.deplete.CECMIntegrator(op, timesteps, power=power,
                                           timestep_units="d")
t0 = time.time()
integrator.integrate()
elapsed = time.time() - t0
print(f"Depletion completed in {elapsed:.1f}s", flush=True)

# ---- Read results ----
results = openmc.deplete.Results("depletion_results.h5")
_, keff = results.get_keff()
times_d = results.get_times()   # days (OpenMC convention for this version)

keff_curve = []
for i in range(len(keff)):
    t_d = float(times_d[i])
    bu = specific_power * t_d / 1e6
    k_val, k_std = float(keff[i, 0]), float(keff[i, 1])
    keff_curve.append({"step": i, "t_days": round(t_d, 2),
                        "burnup_GWd_t": round(bu, 4),
                        "k_eff": round(k_val, 6),
                        "k_std": round(k_std, 6)})
    print(f"  step {i}: t={t_d:.1f}d BU={bu:.4f} GWd/t k={k_val:.6f}+/-{k_std:.6f}",
          flush=True)

fuel_id = str(fuel_mat.id)
key_isos = ["U235","U238","Pu239","Pu240","Pu241","Xe135","Sm149","I135",
            "Cs137","Sr90","Np237","Np239"]
iso_evol = {}
for iso in key_isos:
    try:
        _, atoms = results.get_atoms(fuel_id, iso)
        iso_evol[iso] = [float(a) for a in atoms]
    except Exception:
        pass

result = {
    "status": "success",
    "mode": "depletion_curve",
    "chain_file": CHAIN_FILE,
    "openmc_version": openmc.__version__,
    "elapsed_s": round(elapsed, 1),
    "anchor": {"enrichment": enrichment, "pitch_cm": pitch,
                "temp_K": temp, "fuel": fuel,
                "water_density": rho_water},
    "water_density": rho_water,
    "specific_power_W_kgHM": specific_power,
    "power_W": round(power, 4),
    "fuel_volume_cm3": round(V_fuel, 6),
    "hm_mass_g": round(m_HM * 1e3, 6),
    "timesteps_days": timesteps,
    "transport": {"batches": batches, "inactive": inactive, "particles": particles},
    "keff_curve": keff_curve,
    "isotope_evolution": iso_evol,
}
with open("result.json", "w") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print("RESULT_BEGIN " + json.dumps(result, ensure_ascii=False) + " RESULT_END")
"""


def generate_depletion_script(params, batches=50, inactive=20, particles=10000,
                              burnup_steps=20, specific_power=None, timesteps=None):
    """Generate a full OpenMC depletion script string.

    Delegates to generate_script(depletion=True) so the depletion path shares
    the same geometry branches (pin-cell, hex, lattice/assembly, sphere,
    plate) as the fresh-fuel VM path -- no more hardcoded pin-cell template.

    The generated script builds the model (materials + geometry + settings)
    identically to a fresh-fuel run, then replaces model.run() with
    CoupledOperator + CECMIntegrator to produce a k(burnup) curve and
    isotope evolution in depletion_results.h5.

    Parameters
    ----------
    params : dict
        Parsed params (enrichment, pitch_cm, temp_K, water_density, fuel,
        and any geometry descriptors: geometry_type, n_pins, lattice_size,
        height_cm, radius_cm, etc.).
    batches, inactive, particles : int
        Transport settings per depletion step.
    burnup_steps : int
        Number of equal depletion steps (ignored if *timesteps* is given).
    timesteps : list of float or None
        Explicit step lengths in days (non-uniform steps).
    specific_power : float or None
        W/kgHM.  None -> DEFAULT_SPECIFIC_POWER (20 kW/kgHM).

    Returns
    -------
    str
        Complete Python script ready to upload and run on the VM.
    """
    height_cm = params.get("height_cm")
    radius_cm = params.get("radius_cm")
    return generate_script(
        params, batches=batches, inactive=inactive, particles=particles,
        height_cm=height_cm, radius_cm=radius_cm,
        depletion=True, specific_power=specific_power, timesteps=timesteps,
        chain_file=CHAIN_FILE, burnup_steps=burnup_steps)


if __name__ == "__main__":
    import sys, json
    from param_parser import parse
    q = sys.argv[1] if len(sys.argv) > 1 else "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"
    print(generate_script(parse(q)))
