# -*- coding: utf-8 -*-
"""MOX material-modality tests: dispatch, partition, interp, regression.

Validates the first material extension (reactor-grade MOX) end-to-end:
  - parser extracts Pu fraction + pu_grade for MOX queries
  - physical bounds use the MOX range (0~15%) not UO2 (0~100%)
  - DB queries partition by fuel (no UO2<->MOX cross-contamination)
  - exact match / tolerance interpolation work within the MOX slice
  - script generator emits Pu/depleted-U for MOX, pure U235/U238 for UO2
  - UO2 behavior is unchanged (zero regression)
NOTE: MOX k-eff values are placeholders (tag=mox_placeholder); these tests
assert ROUTING and partitioning, not numerical accuracy.
"""
import sys, json, io, contextlib, sqlite3
from pathlib import Path
HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG / "src"))
import pipeline as P
from param_parser import parse, parse_pu_fraction, normalize, validate
from script_generator import generate_script, _fuel_block
passed=0; failed=0
def check(name, cond, detail=""):
    global passed, failed
    if cond: passed+=1; print(f"  [PASS] {name}")
    else: failed+=1; print(f"  [FAIL] {name}  {detail}")
def run(q):
    buf=io.StringIO()
    with contextlib.redirect_stdout(buf):
        sys.argv=["pipeline.py",q,"--json"]; P.main(); sys.argv=["pipeline.py"]
    return json.loads(buf.getvalue())
def src(aj): return aj["result"].get("source")

print("="*60); print("MOX A: parser extraction"); print("="*60)
for q,exp,label in [
    ("钚7%的MOX燃料棒，轻水慢化，栅距1.26cm，温度600K",0.07,"钚7%"),
    ("Pu含量7%的MOX",0.07,"Pu含量7%"),
    ("7%MOX燃料棒，栅距1.26cm，温度600K",0.07,"7%MOX glued"),
    ("MOX燃料棒，钚10%，栅距1.3cm，温度600K",0.10,"钚10%"),
    ("钚9%的MOX",0.09,"钚9%"),
]:
    p=parse(q)
    check(f"{label}: fuel=MOX", p["fuel"]=="MOX", f"got {p['fuel']}")
    check(f"{label}: Pu={exp}", p["enrichment"] is not None and abs(p["enrichment"]-exp)<1e-9, f"got {p['enrichment']}")
    check(f"{label}: pu_grade set", p.get("pu_grade")=="reactor_grade", f"got {p.get('pu_grade')}")

print("\n"+"="*60); print("MOX B: fuel-aware bounds (0~15%)"); print("="*60)
check("Pu20% rejected", validate({"fuel":"MOX","enrichment":0.20,"pitch_cm":1.26,"temp_K":600}) is not None)
check("Pu15% accepted", validate({"fuel":"MOX","enrichment":0.15,"pitch_cm":1.26,"temp_K":600}) is None)
check("Pu7% accepted", validate({"fuel":"MOX","enrichment":0.07,"pitch_cm":1.26,"temp_K":600}) is None)
# UO2 still uses 0~100%
check("UO2 80% accepted (UO2 bound)", validate({"fuel":"UO2","enrichment":0.80,"pitch_cm":1.26,"temp_K":600}) is None)
check("UO2 150% rejected (UO2 bound)", validate({"fuel":"UO2","enrichment":1.50,"pitch_cm":1.26,"temp_K":600}) is not None)

print("\n"+"="*60); print("MOX C: DB fuel partition (no cross-contamination)"); print("="*60)
db=P.resolve_db()
conn=sqlite3.connect(db)
mox_n=conn.execute("SELECT COUNT(*) FROM cases WHERE fuel='MOX'").fetchone()[0]
uo2_n=conn.execute("SELECT COUNT(*) FROM cases WHERE fuel='UO2'").fetchone()[0]
conn.close()
check("DB has MOX rows", mox_n>=6, f"got {mox_n}")
check("DB has UO2 rows", uo2_n>=30, f"got {uo2_n}")
# same numeric params, different fuel -> different results
pm=parse("钚4.5%的MOX燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
pu=parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("MOX Pu4.5% no match (no such MOX row)", P.case_library_match(pm) is None)
check("UO2 4.5% matches", P.case_library_match(pu) is not None)
check("MOX tolerance isolated from UO2", P.case_library_tolerance(pm) is None)

print("\n"+"="*60); print("MOX D: exact match + tolerance in MOX slice"); print("="*60)
aj=run("钚7%的MOX燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("Pu7% exact hit", src(aj)=="case_library_exact", f"src={src(aj)}")
check("Pu7% k in MOX range", 1.1<aj["result"]["k_eff"]<1.2, f"k={aj['result'].get('k_eff')}")
aj2=run("钚8%的MOX燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("Pu8% tolerance interp", src(aj2)=="case_library_tolerance", f"src={src(aj2)}")
check("Pu8% k between 7/9", 1.16<aj2["result"]["k_eff"]<1.22, f"k={aj2['result'].get('k_eff')}")

print("\n"+"="*60); print("MOX E: script generator fuel branch"); print("="*60)
mox_blk=_fuel_block("MOX",0.07,600)
uo2_blk=_fuel_block("UO2",0.045,600)
check("MOX block has Pu239", "Pu239" in mox_blk)
check("MOX block has Pu240", "Pu240" in mox_blk)
check("MOX block has depleted U (0.9975)", "0.9975" in mox_blk)
check("MOX block no U235-only enrichment", 'add_nuclide("U235", enrichment)' not in mox_blk)
check("UO2 block has U235 enrichment", 'add_nuclide("U235", enrichment)' in uo2_blk)
check("UO2 block no Pu", "Pu" not in uo2_blk)
# full MOX script
p=parse("钚7%的MOX燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
s=generate_script(p)
check("full MOX script has Pu239", "Pu239" in s)
check("full MOX script enrichment=0.07", "enrichment = 0.07" in s)

print("\n"+"="*60); print("MOX F: UO2 zero regression"); print("="*60)
aj3=run("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff")
check("UO2 still exact hit", src(aj3)=="case_library_exact", f"src={src(aj3)}")
# Compare against the DB's current exact-match value (self-validating: never
# goes stale as the library is re-gridded) instead of a hardcoded demo number.
_base_match = P.case_library_match(parse("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"))
_base_k = _base_match["k_eff"] if _base_match else None
check("UO2 k matches DB exact-match value (zero regression)",
      _base_k is not None and abs(aj3["result"]["k_eff"]-_base_k)<1e-5,
      f"k={aj3['result'].get('k_eff')} db={_base_k}")
aj4=run("富集度4.5%的UO2燃料棒，轻水慢化，栅距1.275cm，温度600K，算k-eff")
check("UO2 off-grid still rejected (no false MOX match)", "MOX" not in str(aj4))

print("\n"+"="*60); print(f"MOX RESULTS: {passed} passed, {failed} failed"); print("="*60)
sys.exit(1 if failed else 0)
