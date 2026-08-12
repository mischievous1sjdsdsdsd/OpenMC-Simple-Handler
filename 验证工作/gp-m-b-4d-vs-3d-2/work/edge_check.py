# -*- coding: utf-8 -*-
import sys, math
sys.path.insert(0, r'C:\Users\86177\Downloads\openmc-smart-simulator\src')
from m2_surrogate import GPM2Model, KinfProvider, FiniteLatticeSurrogate, buckling_from_radius

m2 = GPM2Model(); m2.train(force=True)
kinf = KinfProvider()
sur = FiniteLatticeSurrogate(kinf, m2)

# bbox from GP
import numpy as np
print("GP bbox log_B2: [%.3f, %.3f]" % (m2._bbox[0,0], m2._bbox[0,1]))
lo_B2 = math.exp(m2._bbox[0,0]); hi_B2 = math.exp(m2._bbox[0,1])
print("GP bbox B2:     [%.4e, %.4e]" % (lo_B2, hi_B2))
print("equiv R range:  [%.0f, %.0f] cm" % (2.4048255577/math.sqrt(hi_B2), 2.4048255577/math.sqrt(lo_B2)))
print()
print("%6s %12s %8s %8s %10s %8s" % ("R_cm", "B2_radial", "in_bbox", "sig_pcm", "k_eff", "verdict"))
for R in [160, 200, 250, 260, 280, 300, 303, 305, 310, 320, 350, 400]:
    params = {"enrichment": 0.045, "pitch_cm": 1.26, "temp_K": 600,
              "water_density": 0.661, "fuel": "UO2", "radius_cm": float(R)}
    B2 = buckling_from_radius(R)
    inb = m2._bbox[0,0] - 1e-9 <= math.log(B2) <= m2._bbox[0,1] + 1e-9
    r = sur.interpolate(params)
    if r:
        print("%6d %12.4e %8s %8.0f %10.4f %8s" % (R, B2, inb, r["model_err_pcm"], r["k_eff"], "SERVE"))
    else:
        print("%6d %12.4e %8s %8s %10s %8s" % (R, B2, inb, "-", "-", "FALLBACK->VM"))