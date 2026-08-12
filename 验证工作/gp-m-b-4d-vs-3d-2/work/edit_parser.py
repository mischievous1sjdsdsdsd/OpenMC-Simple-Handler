# -*- coding: utf-8 -*-
p = r'C:\Users\86177\Downloads\openmc-smart-simulator\src\param_parser.py'
s = open(p, encoding='utf-8').read()

# --- 1. Add RADIUS_PATTERNS + parse_radius after parse_height ---
anchor1 = (
    '            return v * 100.0 if unit == "m" else v\n'
    '    return None\n'
    '\n'
)
# Only replace the FIRST occurrence (end of parse_height)
repl1 = (
    '            return v * 100.0 if unit == "m" else v\n'
    '    return None\n'
    '\n'
    'RADIUS_PATTERNS = [\n'
    '    (r"(?:堆芯半径|芯体半径|活性区半径|半径|radius|core\\s*radius)\\s*([\\d.]+)\\s*cm", "cm"),\n'
    '    (r"([\\d.]+)\\s*cm\\s*(?:堆芯半径|半径|radius)", "cm"),\n'
    '    (r"(?:半径|radius)\\s*([\\d.]+)\\s*m\\b", "m"),\n'
    ']\n'
    '\n'
    'def parse_radius(text):\n'
    '    """Extract core radius (cm) for radial-leakage (bare-cylinder) queries.\n'
    '\n'
    '    A finite radius selects the M2-route finite-lattice surrogate in radial\n'
    '    mode: B2 = (2.4048/R)^2.  M2 is isotropy-verified (see\n'
    '    M2_anisotropy_report.md), so the same axial-trained M2 GP is reused.\n'
    '    Height+radius together give 2-D leakage B2 = (pi/H)^2 + (2.4048/R)^2.\n'
    '    """\n'
    '    for pat, unit in RADIUS_PATTERNS:\n'
    '        m = re.search(pat, text)\n'
    '        if m:\n'
    '            v = _to_float(m.group(1))\n'
    '            if v is None or v <= 0:\n'
    '                continue\n'
    '            return v * 100.0 if unit == "m" else v\n'
    '    return None\n'
    '\n'
)
idx = s.find(anchor1)
assert idx >= 0, 'anchor1 not found'
s = s[:idx] + repl1 + s[idx+len(anchor1):]

# --- 2. Add radius_cm to PHYS_BOUNDS ---
anchor2 = '    "height_cm": (1.0, 1000.0, "\u5806\u9ad8\u5e94\u57281~1000cm\u4e4b\u95f4"),\n}\nPHYS_BOUNDS_MOX'
repl2 = '    "height_cm": (1.0, 1000.0, "\u5806\u9ad8\u5e94\u57281~1000cm\u4e4b\u95f4"),\n    "radius_cm": (1.0, 2000.0, "\u5806\u82af\u534a\u5f84\u5e94\u57281~2000cm\u4e4b\u95f4"),\n}\nPHYS_BOUNDS_MOX'
assert anchor2 in s, 'anchor2 not found'
s = s.replace(anchor2, repl2, 1)

# --- 3. Add radius_cm to PHYS_BOUNDS_MOX ---
anchor3 = '    "height_cm": (1.0, 1000.0, "\u5806\u9ad8\u5e94\u57281~1000cm\u4e4b\u95f4"),\n}\n'
repl3 = '    "height_cm": (1.0, 1000.0, "\u5806\u9ad8\u5e94\u57281~1000cm\u4e4b\u95f4"),\n    "radius_cm": (1.0, 2000.0, "\u5806\u82af\u534a\u5f84\u5e94\u57281~2000cm\u4e4b\u95f4"),\n}\n'
assert anchor3 in s, 'anchor3 not found'
s = s.replace(anchor3, repl3, 1)

# --- 4. Add radius_cm to validate >0 check ---
anchor4 = '        if key in ("pitch_cm", "height_cm"):'
repl4 = '        if key in ("pitch_cm", "height_cm", "radius_cm"):'
assert anchor4 in s, 'anchor4 not found'
s = s.replace(anchor4, repl4, 1)

# --- 5. Add radius_cm to parse dict ---
anchor5 = '        "height_cm": parse_height(t),\n'
repl5 = '        "height_cm": parse_height(t),\n        "radius_cm": parse_radius(t),\n'
assert anchor5 in s, 'anchor5 not found'
s = s.replace(anchor5, repl5, 1)

open(p, 'w', encoding='utf-8').write(s)
print('param_parser.py patches applied OK')