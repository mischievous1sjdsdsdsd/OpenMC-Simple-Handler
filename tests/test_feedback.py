# -*- coding: utf-8 -*-
"""Feedback-coefficient tests: apparent isothermal dk/dT from the GP surrogates.

Pure-logic checks always run; the GP-dependent sign/magnitude check runs only
when sklearn is available (matching the optional-GP design of the pipeline).
"""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG / "src"))

from feedback import temperature_coefficient, format_coeff
from param_parser import parse

passed = 0; failed = 0
def check(name, cond, detail=""):
    global passed, failed
    if cond: passed += 1; print(f"  [PASS] {name}")
    else: failed += 1; print(f"  [FAIL] {name}  {detail}")

print("=" * 60); print("FEEDBACK: pure logic"); print("=" * 60)
check("no temp_K -> None", temperature_coefficient({"enrichment": 0.045, "pitch_cm": 1.26}) is None)
check("format_coeff(None) -> N/A", "无法计算" in format_coeff(None))
fake = {"dk_dT": -3.2, "sigma_pcmK": 0.5, "sign": "负反馈(稳定，固有安全特性)",
        "T": 600.0, "k": 1.38, "delta_K": 25.0, "mode": "infinite", "significant": True}
out = format_coeff(fake)
check("format_coeff formats pcm/K", "pcm/K" in out and "-3.20" in out, out)

print("\n" + "=" * 60); print("FEEDBACK: GP sign/magnitude (sklearn-gated)"); print("=" * 60)
try:
    from gp_proxy import have_sklearn
    have = have_sklearn()
except Exception:
    have = False

if not have:
    print("  [SKIP] sklearn unavailable -- GP coefficient check skipped")
else:
    # Infinite lattice: 4.5%/1.26/600K. Validated local slope from the real
    # OpenMC temp scan is ~-49 (550->600) to -108 (600->650) pcm/K; the GP
    # central difference at 600+/-25 sits in this band.
    p = parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
    c = temperature_coefficient(p)
    check("infinite coeff not None", c is not None, str(c))
    if c:
        check("infinite negative feedback", c["dk_dT"] < 0, f"dk_dT={c['dk_dT']}")
        check("infinite significant", c["significant"], f"dk/dT={c['dk_dT']} sigma={c['sigma_pcmK']}")
        check("infinite magnitude in band [-150,-10]", -150 <= c["dk_dT"] <= -10,
              f"dk_dT={c['dk_dT']}")
        check("infinite k matches library (~1.383)", abs(c["k"] - 1.383) < 0.002,
              f"k={c['k']}")

    # Finite lattice: H=360 should also yield a negative coefficient.
    p2 = parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，堆高360cm，算k-eff")
    c2 = temperature_coefficient(p2)
    check("finite coeff not None", c2 is not None, str(c2))
    if c2:
        check("finite mode=finite", c2["mode"] == "finite", c2["mode"])
        check("finite negative feedback", c2["dk_dT"] < 0, f"dk_dT={c2['dk_dT']}")

print("\n" + "=" * 60); print(f"FEEDBACK RESULTS: {passed} passed, {failed} failed"); print("=" * 60)
sys.exit(1 if failed else 0)
