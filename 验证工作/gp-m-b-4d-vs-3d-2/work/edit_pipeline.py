# -*- coding: utf-8 -*-
p = r'C:\Users\86177\Downloads\openmc-smart-simulator\src\pipeline.py'
s = open(p, encoding='utf-8').read()

# --- 1. Route radial queries to finite surrogate ---
anchor1 = (
    '    # Finite-height (axial-leakage) query -> M2-route finite-lattice surrogate:\n'
    '    #   k_eff = k_inf(material) * P(B2, M2_eff), B2 = (pi/H)^2.\n'
    '    # Validated on 32 finite-height points; ~45 pcm typical at H=360.\n'
    '    if _M2_OK and params.get("height_cm") and fuel == "UO2" and mod == "H2O":\n'
)
repl1 = (
    '    # Finite-lattice (axial and/or radial leakage) query -> M2-route surrogate:\n'
    '    #   k_eff = k_inf(material) * P(B2, M2_eff).\n'
    '    # Axial: B2 = (pi/H)^2.  Radial: B2 = (2.4048/R)^2.  Both: sum (2-D).\n'
    '    # M2 isotropy verified (M2_anisotropy_report.md) -> same GP for all modes.\n'
    '    # Validated on 32 finite-height points; ~45 pcm typical at H=360.\n'
    '    if _M2_OK and (params.get("height_cm") or params.get("radius_cm")) \\\n'
    '            and fuel == "UO2" and mod == "H2O":\n'
)
assert anchor1 in s, 'anchor1 not found'
s = s.replace(anchor1, repl1, 1)

# --- 2. Geometry-aware audit note ---
anchor2 = (
    '                note = (f"\u3010M\u00b2\u8def\u7ebf\u3011\u6709\u9650\u5806 k_eff = k_inf \u00d7 P(B\u00b2, M\u00b2_eff)\uff0c\u672a\u6267\u884cVM\u3002"\n'
    '                        f"\u4e24\u7ea7GP\uff1ak_inf(504\u70b9\u5e93\uff0c{(\u0027\u7cbe\u786e\u547d\u4e2d\u0027 if tol.get(\u0027sig_kinf_pcm\u0027,0) < 30 else \u0027\u4ee3\u7406\u63d2\u503c\u0027)})"\n'
    '                        f" \u00d7 M\u00b2_eff(32\u70b94D GP: log B\u00b2/pitch/T/\u5bcc\u96c6\u5ea6)\u3002"\n'
    '                        f" B\u00b2={tol[\u0027B2\u0027]:.2e}, P={tol[\u0027P_nonleak\u0027]:.5f}, M\u00b2={tol[\u0027M2_eff\u0027]:.1f}\u3002"\n'
    '                        f" \u540e\u9a8c\u03c3\u2248{model_err_pcm:.0f}pcm "\n'
    '                        f"(k_inf {tol[\u0027sig_kinf_pcm\u0027]:.0f}+M\u00b2 {tol[\u0027sig_m2_pcm\u0027]:.0f}pcm)"\n'
    '                        f"<{FINITE_GATE_PCM:.0f}pcm\u95e8\u9650\u3002B\u00b2\u538b\u5236: H\u5927\u2192B\u00b2\u5c0f\u2192M\u00b2\u8bef\u5dee\u88ab\u8870\u51cf\u3002")\n'
)
repl2 = (
    '                leak = tol.get(\u0027leakage\u0027, \u0027axial\u0027)\n'
    '                note = (f"\u3010M\u00b2\u8def\u7ebf\u3011\u6709\u9650\u5806 k_eff = k_inf \u00d7 P(B\u00b2, M\u00b2_eff)\uff0c\u672a\u6267\u884cVM\u3002"\n'
    '                        f"\u4e24\u7ea7GP\uff1ak_inf(504\u70b9\u5e93\uff0c{(\u0027\u7cbe\u786e\u547d\u4e2d\u0027 if tol.get(\u0027sig_kinf_pcm\u0027,0) < 30 else \u0027\u4ee3\u7406\u63d2\u503c\u0027)})"\n'
    '                        f" \u00d7 M\u00b2_eff(32\u70b94D GP: log B\u00b2/pitch/T/\u5bcc\u96c6\u5ea6)\u3002"\n'
    '                        f" \u6cc4\u6f0f={leak}, B\u00b2={tol[\u0027B2\u0027]:.2e}, P={tol[\u0027P_nonleak\u0027]:.5f}, M\u00b2={tol[\u0027M2_eff\u0027]:.1f}\u3002"\n'
    '                        f" \u540e\u9a8c\u03c3\u2248{model_err_pcm:.0f}pcm "\n'
    '                        f"(k_inf {tol[\u0027sig_kinf_pcm\u0027]:.0f}+M\u00b2 {tol[\u0027sig_m2_pcm\u0027]:.0f}pcm)"\n'
    '                        f"<{FINITE_GATE_PCM:.0f}pcm\u95e8\u9650\u3002B\u00b2\u538b\u5236: \u5c3a\u5ea6\u5927\u2192B\u00b2\u5c0f\u2192M\u00b2\u8bef\u5dee\u88ab\u8870\u51cf\u3002"\n'
    '                        f" \u5404\u5411\u540c\u6027\u5df2\u9a8c\u8bc1(M\u00b2_anisotropy_report)\u3002")\n'
)
assert anchor2 in s, 'anchor2 not found'
s = s.replace(anchor2, repl2, 1)

open(p, 'w', encoding='utf-8').write(s)
print('pipeline.py patches applied OK')