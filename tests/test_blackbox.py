# -*- coding: utf-8 -*-
"""Black-box tests: NL query -> pipeline JSON, no internal assumptions.

Covers source-correctness, physical-plausibility invariants, input robustness,
error rejection, extrapolation/nonlinear rejection, the low-enrichment
regression (sub-1%% misread bug), and analysis-text invariants.
"""
import sys, json, io, contextlib
from pathlib import Path
HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG / "src"))
import pipeline as P
from param_parser import parse
passed=0; failed=0
def check(name, cond, detail=""):
    global passed, failed
    if cond: passed+=1; print(f"  [PASS] {name}")
    else: failed+=1; print(f"  [FAIL] {name}  {detail}")
def run(q, force=False):
    argv = ["pipeline.py", q, "--json"]
    if force: argv.append("--force-run")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sys.argv = argv; P.main(); sys.argv = ["pipeline.py"]
    return json.loads(buf.getvalue())
def steps_of(aj): return [s["step"] for s in aj["steps"]]
def src(aj): return aj["result"].get("source")

BASE = "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"

print("="*60); print("BLACK-BOX A: source correctness + physical range"); print("="*60)
aj = run(BASE)
check("baseline: exact hit", src(aj) == "case_library_exact", f"src={src(aj)}")
check("baseline: k in [1.2,1.5]", 1.2 < aj["result"]["k_eff"] < 1.5, f"k={aj['result'].get('k_eff')}")
aj2 = run(BASE)
check("determinism: same k on repeat", aj["result"]["k_eff"] == aj2["result"]["k_eff"])

print("\n"+"="*60); print("BLACK-BOX B: input robustness (fullwidth/space/order)"); print("="*60)
for q, label in [
    ("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", "canonical"),
    ("  富集度4.5% 的UO2燃料棒 ，轻水慢化， 栅距1.26cm ，温度600K，算k-eff  ", "extra spaces"),
    ("栅距1.26cm，温度600K，富集度4.5%的UO2燃料棒，轻水慢化，算k-eff", "reversed order"),
    ("富集度4.5％的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", "fullwidth percent"),
]:
    ajx = run(q)
    check(f"{label}: exact hit + same k as baseline",
          src(ajx) == "case_library_exact" and ajx["result"]["k_eff"] == aj["result"]["k_eff"],
          f"src={src(ajx)} k={ajx['result'].get('k_eff')}")

print("\n"+"="*60); print("BLACK-BOX C: no false exact match (3.3% absent from library)"); print("="*60)
aj3 = run("富集度3.3%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("3.3%: not a false exact hit", src(aj3) != "case_library_exact", f"src={src(aj3)}")

print("\n"+"="*60); print("BLACK-BOX D: error rejection (out-of-bounds terminates)"); print("="*60)
for q, label in [
    ("富集度150%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", "enrich 150%"),
    ("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度5000K，算k-eff", "temp 5000K"),
    ("富集度4.5%的UO2燃料棒，轻水慢化，栅距0cm，温度600K，算k-eff", "pitch 0"),
]:
    aje = run(q)
    check(f"{label}: no execute step", "execute" not in steps_of(aje))
    check(f"{label}: no case_match step", "case_match" not in steps_of(aje))
    check(f"{label}: validate error flagged",
          any(s.get("step")=="validate" and s.get("status")=="error" for s in aje["steps"]))

print("\n"+"="*60); print("BLACK-BOX E: extrapolation -> VM; nonlinear interior GP-aware"); print("="*60)
# 900K is genuine extrapolation (temp > 700K training max): GP out-of-bounds,
# linear out-of-bracket -> both refuse -> VM fallback. Environment-independent.
aj900 = run("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度900K，算k-eff")
check("900K extrapolation: no case_match (rejected interp)", "case_match" not in steps_of(aj900))
check("900K extrapolation: execute attempted (VM fallback)", "execute" in steps_of(aj900))
# 575K is a NONLINEAR INTERIOR point between grid temps. With the GP stack
# available it is legitimately served by the GP_4d axis (GP models the
# nonlinearity that 1-D linear interpolation cannot); without sklearn it is
# rejected by the linear path and falls to VM. Both are correct -- what must
# NOT happen is a *linear* axis serving it with a false <100pcm precision claim.
aj575 = run("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度575K，算k-eff")
cm575 = next((s for s in aj575["steps"] if s.get("step")=="case_match"), None)
if cm575 is not None:
    check("575K nonlinear: served by GP, not linear (no false precision)",
          cm575.get("axis")=="GP_4d", f"axis={cm575.get('axis')}")
    check("575K nonlinear: no VM when GP serves it", "execute" not in steps_of(aj575))
else:
    check("575K nonlinear: linear rejected -> VM fallback", "execute" in steps_of(aj575))

print("\n"+"="*60); print("BLACK-BOX F: low-enrichment regression (sub-1% misread bug)"); print("="*60)
# Before fix: "1%" -> 1.0 (=100% enrichment, passes bounds, totally wrong k-eff).
# After fix: "1%" -> 0.01. Verified at the parse entry (JSON does not expose it).
for q, exp, label in [
    ("富集度0.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", 0.005, "0.5%"),
    ("富集度1%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", 0.01, "1%"),
    ("富集度0.05%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", 0.0005, "0.05%"),
    ("富集度0.045的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff", 0.045, "0.045 bare"),
]:
    p = parse(q)
    check(f"low-enrich {label}: value {exp}",
          p["enrichment"] is not None and abs(p["enrichment"]-exp)<1e-9, f"got {p['enrichment']}")
    check(f"low-enrich {label}: passes validation", p["validation_error"] is None, f"err={p.get('validation_error')}")

print("\n"+"="*60); print("BLACK-BOX G: analysis-text invariants"); print("="*60)
check("baseline analysis mentions k-eff", "k-eff" in aj["result"]["analysis"])
check("baseline analysis mentions 无限栅元", "无限栅元" in aj["result"]["analysis"])
aj_err = run("富集度150%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("error analysis mentions 终止", "终止" in aj_err["result"]["analysis"])

print("\n"+"="*60); print(f"BLACK-BOX RESULTS: {passed} passed, {failed} failed"); print("="*60)
sys.exit(1 if failed else 0)
