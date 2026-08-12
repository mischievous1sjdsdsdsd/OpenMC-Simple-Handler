# -*- coding: utf-8 -*-
"""End-to-end verification for the P0/P1/P2 optimizations.

Run from the package root:
    python tests\run_tests.py

or from anywhere (resolves paths relative to this file).
"""
import sys, json, sqlite3, math, io, contextlib
from pathlib import Path

# resolve the scripts dir (04-级联推理管线 or 06-技能包/scripts)
HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG / "src"))

import pipeline as P
from param_parser import parse, parse_enrichment, normalize

passed = 0; failed = 0
def check(name, cond, detail=""):
    global passed, failed
    if cond: passed += 1; print(f"  [PASS] {name}")
    else: failed += 1; print(f"  [FAIL] {name}  {detail}")

def run_pipeline_json(q, force=False):
    argv = ["pipeline.py", q, "--json"]
    if force: argv.append("--force-run")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sys.argv = argv; P.main(); sys.argv = ["pipeline.py"]
    return json.loads(buf.getvalue())

print("=" * 60)
print("P0#2 enrichment fuzzy matching")
print("=" * 60)
cases = [
    ("富集度4.5%的UO2燃料棒", 0.045, "explicit %"),
    ("4.5%富集度UO2", 0.045, "reversed + %"),
    ("富集度0.045的UO2", 0.045, "bare fraction"),
    ("富集度4.5的UO2燃料棒", 0.045, "bare percent no %"),
    ("4.5个百分点UO2", 0.045, "百分点 no keyword"),
    ("富集度4.5个百分点", 0.045, "百分点 with keyword"),
    ("4.5UO2燃料棒轻水慢化", 0.045, "glued to fuel"),
    ("4.5的UO2燃料棒", 0.045, "de + fuel"),
    ("4.5富集度燃料棒", 0.045, "reversed no %"),
    ("enrichment 4.5% pincell", 0.045, "english"),
    ("富集度4.5%UO2", 0.045, "% then fuel"),
]
for q, expect, label in cases:
    got = parse_enrichment(normalize(q))
    check(f"{label}: '{q}'", got is not None and abs(got - expect) < 1e-9, f"got {got}")
neg = parse_enrichment(normalize("栅距1.26cm，温度600K，算k-eff"))
check("no false-positive (pitch/temp only)", neg is None, f"got {neg}")

print("\n" + "=" * 60)
print("P0#1 physical bounds hard gate")
print("=" * 60)
for q, label in [("富集度150%的UO2燃料棒，栅距1.26cm，温度600K", "enrich 150%"),
                 ("富集度4.5%的UO2燃料棒，栅距1.26cm，温度5000K", "temp 5000K"),
                 ("富集度4.5%的UO2燃料棒，栅距0cm，温度600K", "pitch 0"),
                 ("富集度4.5%的UO2燃料棒，栅距126cm，温度600K", "pitch 126cm")]:
    p = parse(q)
    check(f"{label}: validation_error set", p["validation_error"] is not None)
p = parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("valid params: no validation error", p["validation_error"] is None)
aj = run_pipeline_json("富集度150%的UO2燃料棒，栅距1.26cm，温度600K，算k-eff")
steps = [s["step"] for s in aj["steps"]]
check("pipeline terminates before case_match/execute", "case_match" not in steps and "execute" not in steps)
check("pipeline reports validate error", any(s.get("step") == "validate" and s.get("status") == "error" for s in aj["steps"]))

print("\n" + "=" * 60)
print("P1#3 missing + defaults transparency")
print("=" * 60)
p = parse("富集度4.5%的UO2燃料棒，算k-eff")
check("missing lists pitch + temp", set(["pitch_cm", "temp_K"]).issubset(set(p["missing"])))
check("defaults_used includes moderator", any(k == "moderator" for k, _ in p["defaults_used"]))
check("defaults_used includes water_density", any(k == "water_density" for k, _ in p["defaults_used"]))
aj = run_pipeline_json("富集度4.5%的UO2燃料棒，算k-eff")
warns = [s for s in aj["steps"] if s.get("method") == "missing_or_default_params"]
check("audit has warn step", len(warns) == 1)
if warns:
    check("warn lists missing", "pitch_cm" in warns[0].get("missing", []))
    check("warn lists defaults_used", len(warns[0].get("defaults_used", [])) > 0)

print("\n" + "=" * 60)
print("P1#4 bound comparison")
print("=" * 60)
aj = run_pipeline_json("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.30cm，温度600K，算k-eff")
analysis = aj["result"]["analysis"]
check("analysis shows param binding", "参数绑定" in analysis)
check("analysis shows param pairs (vs)", "vs" in analysis)
aj2 = run_pipeline_json("富集度4.5%的UO2燃料棒，算k-eff")
check("missing params -> no baseline comparison", "参数绑定" not in aj2["result"].get("analysis", ""))

print("\n" + "=" * 60)
print("P2#1 duplicate center-point (dedup no div-by-zero)")
print("=" * 60)
dup_pts = [(0.02, 1.219, 0.0014), (0.03, 1.312, 0.0015), (0.04, 1.364, 0.0017),
           (0.045, 1.381, 0.0016), (0.045, 1.386, 0.0018), (0.05, 1.398, 0.0018)]
deduped = P._dedup_axis(dup_pts)
check("dedup collapses duplicate 0.045", len(deduped) == 5)
check("dedup keeps lowest-std at 0.045", any(abs(x - 0.045) < 1e-9 and abs(k - 1.381) < 1e-3 for x, k, s in deduped))
r = P._interp1d(deduped, 0.0452)
check("interp on deduped line finite", r is not None and math.isfinite(r[0]))
r2 = P._interp1d(deduped, 0.045)
check("interp at exact dup point finite", r2 is not None and math.isfinite(r2[0]))
aj_a = run_pipeline_json("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
aj_b = run_pipeline_json("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("1st center query: exact hit", aj_a["result"]["source"] == "case_library_exact")
check("2nd center query: exact hit", aj_b["result"]["source"] == "case_library_exact")
check("both return same k", aj_a["result"]["k_eff"] == aj_b["result"]["k_eff"])

print("\n" + "=" * 60)
print("P2#2 extrapolation 900K -> reject interp -> VM")
print("=" * 60)
p = parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度900K，算k-eff")
check("900K passes physical bounds", p["validation_error"] is None)
tol = P.case_library_tolerance(p)
check("900K rejected by tolerance (no extrapolation)", tol is None)
aj = run_pipeline_json("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度900K，算k-eff")
check("900K -> no case_match step", "case_match" not in [s["step"] for s in aj["steps"]])
check("900K -> VM execute attempted", any(s["step"] == "execute" for s in aj["steps"]))

print("\n" + "=" * 60)
print("P2#3 feedback re-hit (4.0%/550K)")
print("=" * 60)
db = P.resolve_db()
q = "富集度4.0%的UO2燃料棒，轻水慢化，栅距1.26cm，温度550K，算k-eff"
p = parse(q)
check("4.0%/550K: no exact hit before", P.case_library_match(p) is None)
check("4.0%/550K: no tolerance interp", P.case_library_tolerance(p) is None)
cid = P.writeback_case(p, k_eff=1.332100, k_std=0.000512, runtime=38.7)
check("writeback succeeded", cid is not None)
m2 = P.case_library_match(p)
check("re-hit: exact match on dynamic case", m2 is not None and m2["source"] == "openmc_execute_dynamic")
check("re-hit: k_eff matches", m2 is not None and abs(m2["k_eff"] - 1.332100) < 1e-6)
aj = run_pipeline_json(q)
check("re-hit pipeline: source=case_library_exact", aj["result"]["source"] == "case_library_exact")
check("re-hit pipeline: no execute step", "execute" not in [s["step"] for s in aj["steps"]])
# cleanup test mutation
conn = sqlite3.connect(db); conn.execute("DELETE FROM cases WHERE case_id=?", (cid,)); conn.commit(); conn.close()
logp = db.with_name("dynamic_results.jsonl")
if logp.exists(): logp.unlink()
print("  (cleaned up test mutation)")

print("\n" + "=" * 60)
print("analyzer: sphere geometry text (regression)")
print("=" * 60)
from analyzer import analyze as _analyze, config_summary as _cfg, _leakage as _leak
_sph = {"fuel": "UO2", "enrichment": 0.10, "moderator": "H2O",
        "geometry_type": "sphere", "radius_cm": 30.0, "temp_K": 293.0,
        "clad_material": "Zircaloy-4", "moderator_density": 1.0}
_lk, _hh, _hr = _leak(_sph)
check("sphere+radius -> leakage=sphere", _lk == "sphere", _lk)
_txt, _st = _analyze(_sph, 0.62872, 0.00033, source="openmc_vm_noncascade")
check("sphere text: no radial-leakage wording", "径向泄漏模型" not in _txt)
check("sphere text: no clad/pin wording", "包壳" not in _txt and "单根燃料棒" not in _txt)
check("sphere text: 3-D leakage phrase", "三维" in _txt)
check("sphere text: real-k_eff phrase", "该值即为小球堆的真实k_eff" in _txt)
check("sphere text: no false finite-tail", "真实有限堆因完整泄漏+控制会降至~1.0" not in _txt)
check("sphere config head", _cfg(_sph).startswith("球形堆芯(半径30cm)"))

# plate: multi-plate assembly always has finite thickness-direction leakage
_pl = {"fuel": "UO2", "enrichment": 0.10, "moderator": "H2O",
       "geometry_type": "plate", "n_pins": 15, "height_cm": 60.0,
       "pitch_cm": 1.8, "temp_K": 293.0, "moderator_density": 1.0}
_plk, _, _ = _leak(_pl)
check("plate15+H -> leakage=2d (finite thickness)", _plk == "2d", _plk)
_pt, _ = _analyze(_pl, 0.9, 0.001, source="openmc_vm_noncascade")
check("plate text: 板型组件+二维泄漏模型", "板型组件+二维泄漏模型" in _pt)
check("plate text: 厚度方向, no 径向", "厚度方向" in _pt and "径向" not in _pt)
check("plate cfg head", _cfg(_pl).startswith("15块板燃料组件"))

# bare multi-pin lattice is an infinite lattice, not a leaky assembly
_lat = {"fuel": "UO2", "enrichment": 0.10, "moderator": "H2O",
        "geometry_type": "lattice", "lattice_type": "hex", "n_pins": 19,
        "pitch_cm": 1.8, "temp_K": 293.0, "moderator_density": 1.0}
_latk, _, _ = _leak(_lat)
check("lattice19 bare -> leakage=none", _latk == "none", _latk)
_lt, _ = _analyze(_lat, 1.3, 0.001, source="openmc_vm_noncascade")
check("lattice bare: 无限栅格 k_inf", "无限栅格(反射边界，无泄漏)k_inf" in _lt)
check("lattice bare cfg: no 裸堆", "无反射层(反射边界=无限栅格)" in _cfg(_lat))

# sphere x rod-bundle mutual exclusion (球形无棒束概念)
from param_parser import validate as _validate
_ve = _validate({"geometry_type": "sphere", "n_pins": 19})
check("sphere+19rods -> mutual-exclusion error", _ve is not None and "互斥" in _ve)
check("sphere alone -> valid", _validate({"geometry_type": "sphere", "n_pins": None}) is None)
check("sphere+radius -> valid", _validate({"geometry_type": "sphere", "radius_cm": 30.0,
                                           "enrichment": 0.10, "temp_K": 293.0}) is None)
check("lattice+19rods -> valid", _validate({"geometry_type": "lattice", "n_pins": 19,
                                            "enrichment": 0.10, "temp_K": 293.0, "pitch_cm": 1.8}) is None)
_dsp, _, _, _ = P._build_derived_params(
    "富集度10%的UO2燃料，水慢化，球形，19根燃料棒，栅距1.8cm，温度293K，算k-eff",
    llm_available=False)
check("pipeline rejects sphere+rods query", bool(_dsp.get("validation_error"))
      and "互斥" in _dsp.get("validation_error", ""))

print("\n" + "=" * 60)
print(f"RESULTS: {passed} passed, {failed} failed")
print("=" * 60)
sys.exit(1 if failed else 0)
