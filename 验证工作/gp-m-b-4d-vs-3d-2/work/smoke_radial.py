# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, r'C:\Users\86177\Downloads\openmc-smart-simulator\src')

from m2_surrogate import (buckling_from_radius, buckling_from_height,
                          radius_from_buckling, FiniteLatticeSurrogate,
                          GPM2Model, KinfProvider, PCM)

# 1. radial buckling functions
R = 250.0
B2r = buckling_from_radius(R)
print("R=250 -> B2_radial = %.4e  (expect ~9.25e-5)" % B2r)
print("back  -> R = %.1f" % radius_from_buckling(B2r))
H_eq = buckling_from_height(360)
print("H=360 -> B2_axial  = %.4e" % H_eq)
print("2-D  -> B2_total   = %.4e" % (B2r + H_eq))

# 2. param parser radius extraction
import param_parser
for q in ["4.5% UO2 堆芯半径250cm pitch1.26 600K",
          "radius 300cm 4.5% UO2 600K",
          "堆高360cm 半径250cm 4.5% 600K"]:
    pp = param_parser.parse(q)
    print("parse: H=%s R=%s enr=%s T=%s" % (pp["height_cm"], pp["radius_cm"], pp["enrichment"], pp["temp_K"]))
    err = param_parser.validate(pp)
    print("  validate: %s" % (err or "OK"))

# 3. surrogate interpolate (radial-only) using standalone providers
m2 = GPM2Model()
m2.train(force=True)
kinf = KinfProvider()
sur = FiniteLatticeSurrogate(kinf, m2)
for R_cm in [250, 300]:
    params = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600,
              "water_density": 0.661, "fuel": "UO2", "radius_cm": float(R_cm)}
    r = sur.interpolate(params)
    if r:
        print("R=%d radial: k_eff=%.4f sig=%.0fpcm leak=%s B2=%.3e M2=%.1f" % (
            R_cm, r["k_eff"], r["model_err_pcm"], r["leakage"], r["B2"], r["M2_eff"]))
    else:
        print("R=%d radial: FALLBACK -> VM (out of bounds or gate)" % R_cm)

# 4. 2-D (axial + radial)
params = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600,
          "water_density": 0.661, "fuel": "UO2", "height_cm": 360, "radius_cm": 250.0}
r = sur.interpolate(params)
if r:
    print("H=360+R=250 2-D: k_eff=%.4f sig=%.0fpcm leak=%s B2=%.3e" % (
        r["k_eff"], r["model_err_pcm"], r["leakage"], r["B2"]))
else:
    print("H=360+R=250 2-D: FALLBACK -> VM")

# 5. axial-only still works (regression)
params = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 300,
          "water_density": 0.997, "fuel": "UO2", "height_cm": 360}
r = sur.interpolate(params)
if r:
    print("H=360 axial (regression): k_eff=%.4f sig=%.0fpcm leak=%s" % (
        r["k_eff"], r["model_err_pcm"], r["leakage"]))
else:
    print("H=360 axial (regression): FALLBACK -> VM")