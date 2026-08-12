# -*- coding: utf-8 -*-
import sys

p = r'C:\Users\86177\Downloads\openmc-smart-simulator\src\m2_surrogate.py'
s = open(p, encoding='utf-8').read()

# --- 1. Add radial buckling functions after height_from_buckling ---
anchor1 = (
    'def height_from_buckling(B2):\n'
    '    """Inverse of buckling_from_height: H = pi / sqrt(B2)."""\n'
    '    return math.pi / math.sqrt(float(B2))\n'
    '\n'
    '\n'
    '# ---------------------------------------------------------------------------\n'
    '# Stage 2: M2_eff GP'
)
repl1 = (
    'def height_from_buckling(B2):\n'
    '    """Inverse of buckling_from_height: H = pi / sqrt(B2)."""\n'
    '    return math.pi / math.sqrt(float(B2))\n'
    '\n'
    '\n'
    '# First zero of the J0 Bessel function: radial buckling coefficient for a bare\n'
    '# cylinder (vacuum radial surface, reflective axial).  B2_radial = (2.4048/R)^2.\n'
    'CYL_BUCKLING_COEFF = 2.4048255577\n'
    '\n'
    '\n'
    'def buckling_from_radius(radius_cm):\n'
    '    """Radial geometric buckling B2 = (2.4048/R)^2 for a bare cylinder\n'
    '    (vacuum radial surface, reflective axial boundary).\n'
    '\n'
    '    Isotropy-verified (see M2_anisotropy_report.md): the M2 extracted under\n'
    '    this radial-leakage geometry matches the axial-leakage M2 to <1 sigma, so\n'
    '    the axial-trained M2 GP is reused directly for radial queries.\n'
    '    """\n'
    '    return (CYL_BUCKLING_COEFF / float(radius_cm)) ** 2\n'
    '\n'
    '\n'
    'def radius_from_buckling(B2):\n'
    '    """Inverse of buckling_from_radius: R = 2.4048 / sqrt(B2)."""\n'
    '    return CYL_BUCKLING_COEFF / math.sqrt(float(B2))\n'
    '\n'
    '\n'
    '# ---------------------------------------------------------------------------\n'
    '# Stage 2: M2_eff GP'
)
assert anchor1 in s, 'anchor1 not found'
s = s.replace(anchor1, repl1, 1)

# --- 2. Replace _height with _leakage ---
anchor2 = (
    '    def _height(self, params):\n'
    '        h = params.get("height_cm")\n'
    '        if h is None:\n'
    '            return None\n'
    '        try:\n'
    '            return float(h)\n'
    '        except (TypeError, ValueError):\n'
    '            return None\n'
)
repl2 = (
    '    def _leakage(self, params):\n'
    '        """Return (B2, leakage_mode) for a finite query, or (None, None) for\n'
    '        an infinite lattice (no leakage dimension present).\n'
    '\n'
    '        Supports three leakage modes, all reusing the same isotropic M2 GP:\n'
    '          - axial  : height_cm present  -> B2 = (pi/H)^2\n'
    '          - radial : radius_cm present  -> B2 = (2.4048/R)^2\n'
    '          - both   : height+radius      -> B2 = (pi/H)^2 + (2.4048/R)^2  (2-D)\n'
    '        Isotropy verified -> M2_anisotropy_report.md (ratio 0.982-0.995, <1 sigma).\n'
    '        """\n'
    '        H = params.get("height_cm")\n'
    '        R = params.get("radius_cm")\n'
    '        has_h = H is not None\n'
    '        has_r = R is not None\n'
    '        if not has_h and not has_r:\n'
    '            return None, None\n'
    '        B2 = 0.0\n'
    '        parts = []\n'
    '        if has_h:\n'
    '            try:\n'
    '                B2 += buckling_from_height(float(H))\n'
    '                parts.append("axial")\n'
    '            except (TypeError, ValueError):\n'
    '                pass\n'
    '        if has_r:\n'
    '            try:\n'
    '                B2 += buckling_from_radius(float(R))\n'
    '                parts.append("radial")\n'
    '            except (TypeError, ValueError):\n'
    '                pass\n'
    '        if B2 <= 0.0 or not parts:\n'
    '            return None, None\n'
    '        return B2, "+".join(parts)\n'
)
assert anchor2 in s, 'anchor2 not found'
s = s.replace(anchor2, repl2, 1)

open(p, 'w', encoding='utf-8').write(s)
print('patches 1-2 applied OK (radial buckling + _leakage)')