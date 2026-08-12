# -*- coding: utf-8 -*-
p = r'C:\Users\86177\Downloads\openmc-smart-simulator\src\m2_surrogate.py'
s = open(p, encoding='utf-8').read()

# --- 3. Update interpolate: B2 computation + M2 predict call ---
anchor3 = (
    '    def interpolate(self, params):\n'
    '        H = self._height(params)\n'
    '        if H is None:\n'
    '            return None  # infinite-lattice query -> not our lane\n'
    '        e = params.get("enrichment"); p = params.get("pitch_cm")\n'
    '        t = params.get("temp_K")\n'
    '        if e is None or p is None or t is None:\n'
    '            return None\n'
    '\n'
    '        # Stage 1: k_inf\n'
    '        k_inf, sig_kinf, ib_kinf = self.kinf.predict(params)\n'
    '        if k_inf is None or not ib_kinf:\n'
    '            return None  # material out of bounds -> VM\n'
    '\n'
    '        # Stage 2: M2_eff\n'
    '        B2 = buckling_from_height(H)\n'
    '        M2, sig_M2, ib_m2 = self.m2.predict(height_cm=H, pitch_cm=p,\n'
    '                                            temp_K=t, enrichment=e)\n'
    '        if M2 is None or not ib_m2:\n'
    '            return None  # (B2,pitch,temp) out of M2 bounds -> VM\n'
)
repl3 = (
    '    def interpolate(self, params):\n'
    '        B2, leakage = self._leakage(params)\n'
    '        if B2 is None:\n'
    '            return None  # infinite-lattice query -> not our lane\n'
    '        e = params.get("enrichment"); p = params.get("pitch_cm")\n'
    '        t = params.get("temp_K")\n'
    '        if e is None or p is None or t is None:\n'
    '            return None\n'
    '\n'
    '        # Stage 1: k_inf\n'
    '        k_inf, sig_kinf, ib_kinf = self.kinf.predict(params)\n'
    '        if k_inf is None or not ib_kinf:\n'
    '            return None  # material out of bounds -> VM\n'
    '\n'
    '        # Stage 2: M2_eff (same isotropic GP for axial / radial / 2-D leakage)\n'
    '        M2, sig_M2, ib_m2 = self.m2.predict(B2=B2, pitch_cm=p,\n'
    '                                            temp_K=t, enrichment=e)\n'
    '        if M2 is None or not ib_m2:\n'
    '            return None  # (B2,pitch,temp) out of M2 bounds -> VM\n'
)
assert anchor3 in s, 'anchor3 not found'
s = s.replace(anchor3, repl3, 1)

# --- 4. Update result dict (case_id + add leakage/radius_cm) ---
anchor4 = (
    '        return {\n'
    '            "k_eff": round(k_eff, 6),\n'
    '            "k_std": sig_keff,\n'
    '            "model_err_pcm": sig_keff_pcm,\n'
    '            "axis": "GP_finite_M2",\n'
    '            "bracket": "k_inf_GP x P(B2, M2_GP)",\n'
    '            "case_id": "gp_finite_%s_H%d" % (params.get("fuel", "UO2").lower(),\n'
    '                                             int(round(H))),\n'
    '            "confidence": "high" if sig_keff_pcm < 100.0 else "medium",\n'
    '            "k_inf": round(k_inf, 6),\n'
    '            "P_nonleak": round(P, 6),\n'
    '            "M2_eff": round(M2, 4),\n'
    '            "B2": B2,\n'
    '            "height_cm": H,\n'
    '            "sig_kinf_pcm": sig_kinf_pcm,\n'
    '            "sig_m2_pcm": sig_m2_pcm,\n'
    '        }\n'
)
repl4 = (
    '        H = params.get("height_cm")\n'
    '        R = params.get("radius_cm")\n'
    '        if H is not None and R is not None:\n'
    '            tag = "H%dR%d" % (int(round(float(H))), int(round(float(R))))\n'
    '        elif R is not None:\n'
    '            tag = "R%d" % int(round(float(R)))\n'
    '        else:\n'
    '            tag = "H%d" % int(round(float(H)))\n'
    '        return {\n'
    '            "k_eff": round(k_eff, 6),\n'
    '            "k_std": sig_keff,\n'
    '            "model_err_pcm": sig_keff_pcm,\n'
    '            "axis": "GP_finite_M2",\n'
    '            "bracket": "k_inf_GP x P(B2, M2_GP)",\n'
    '            "leakage": leakage,\n'
    '            "case_id": "gp_finite_%s_%s" % (params.get("fuel", "UO2").lower(), tag),\n'
    '            "confidence": "high" if sig_keff_pcm < 100.0 else "medium",\n'
    '            "k_inf": round(k_inf, 6),\n'
    '            "P_nonleak": round(P, 6),\n'
    '            "M2_eff": round(M2, 4),\n'
    '            "B2": B2,\n'
    '            "height_cm": float(H) if H is not None else None,\n'
    '            "radius_cm": float(R) if R is not None else None,\n'
    '            "sig_kinf_pcm": sig_kinf_pcm,\n'
    '            "sig_m2_pcm": sig_m2_pcm,\n'
    '        }\n'
)
assert anchor4 in s, 'anchor4 not found'
s = s.replace(anchor4, repl4, 1)

# --- 5. Update ingest: use _leakage, generalize record ---
anchor5 = (
    '        H = self._height(params)\n'
    '        if H is None:\n'
    '            return None\n'
    '        rec = {\n'
    '            "label": "dyn_H%d" % int(round(H)),\n'
    '            "height_cm": H, "B2": buckling_from_height(H),\n'
    '            "enrichment": params["enrichment"], "pitch_cm": params["pitch_cm"],\n'
    '            "temp_K": params["temp_K"], "fuel": params.get("fuel", "UO2"),\n'
)
repl5 = (
    '        B2, leakage = self._leakage(params)\n'
    '        if B2 is None:\n'
    '            return None\n'
    '        H = params.get("height_cm")\n'
    '        R = params.get("radius_cm")\n'
    '        rec = {\n'
    '            "label": "dyn_%s" % leakage,\n'
    '            "height_cm": float(H) if H is not None else None,\n'
    '            "radius_cm": float(R) if R is not None else None,\n'
    '            "B2": B2, "leakage": leakage,\n'
    '            "enrichment": params["enrichment"], "pitch_cm": params["pitch_cm"],\n'
    '            "temp_K": params["temp_K"], "fuel": params.get("fuel", "UO2"),\n'
)
assert anchor5 in s, 'anchor5 not found'
s = s.replace(anchor5, repl5, 1)

open(p, 'w', encoding='utf-8').write(s)
print('patches 3-5 applied OK (interpolate + result dict + ingest)')