# -*- coding: utf-8 -*-
"""Surgical patches: add height parsing to param_parser, wire M2 route into pipeline."""
import io, sys

PP = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\04-级联推理管线\param_parser.py"
s = open(PP, encoding="utf-8").read()

# 1) Insert parse_height before parse_fuel
anchor = "def parse_fuel(text):"
height_block = '''HEIGHT_PATTERNS = [
    (r"(?:堆高|活性段高度|活性区高度|燃料高度|高度|height|active\\s*height)\\s*([\\d.]+)\\s*cm", "cm"),
    (r"([\\d.]+)\\s*cm\\s*(?:堆高|高度|height)", "cm"),
    (r"(?:堆高|高度|height)\\s*([\\d.]+)\\s*m\\b", "m"),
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
            if v is None or v <= 0:
                continue
            return v * 100.0 if unit == "m" else v
    return None

'''
assert anchor in s, "anchor parse_fuel not found"
assert height_block.splitlines()[0] not in s, "parse_height already present"
s = s.replace(anchor, height_block + anchor, 1)

# 2) Add height_cm to the parse() dict (after temp_K line)
dict_anchor = '        "temp_K": parse_temp(t),'
assert dict_anchor in s, "dict anchor not found"
s = s.replace(dict_anchor, dict_anchor + '\n        "height_cm": parse_height(t),', 1)

# 3) Add height to PHYS_BOUNDS (after pitch_cm)
bounds_anchor = '    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n}'
assert bounds_anchor in s, "bounds anchor not found"
s = s.replace(bounds_anchor,
              '    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n'
              '    "height_cm": (1.0, 1000.0, "堆高应在1~1000cm之间"),\n}', 1)
# same for MOX bounds
bounds_mox = '    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n}'
# the MOX block is the second occurrence; patch the second one specifically
idx = s.find(bounds_mox)
if idx != -1:
    # find second occurrence
    idx2 = s.find(bounds_mox, idx+1)
    if idx2 != -1:
        repl = ('    "pitch_cm": (0.0, 20.0, "栅距应大于0(单位cm)"),\n'
                '    "height_cm": (1.0, 1000.0, "堆高应在1~1000cm之间"),\n}')
        s = s[:idx2] + repl + s[idx2+len(bounds_mox):]

# 4) validate() must handle height_cm (skip None; pitch uses strict >0). Add
#    height to the pitch-style strict branch by treating it like pitch.
val_anchor = '        if key == "pitch_cm":\n            if v <= lo or v > hi:'
assert val_anchor in s, "validate anchor not found"
s = s.replace(val_anchor,
              '        if key in ("pitch_cm", "height_cm"):\n            if v <= lo or v > hi:', 1)

open(PP, "w", encoding="utf-8").write(s)
print("param_parser.py patched OK")
print("  parse_height present:", "def parse_height" in s)
print("  height_cm in dict:", '"height_cm": parse_height(t)' in s)
print("  height in bounds:", s.count('"height_cm": (1.0, 1000.0') == 2)
print("  validate branch:", '("pitch_cm", "height_cm")' in s)
