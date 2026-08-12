# -*- coding: utf-8 -*-
"""White-box tests: internal function unit/branch coverage."""
import sys, math, json, sqlite3
from pathlib import Path
HERE = Path(__file__).resolve().parent
PKG = HERE.parent
sys.path.insert(0, str(PKG / "src"))
import pipeline as P
from param_parser import parse, parse_enrichment, normalize, validate, water_density
passed=0; failed=0
def check(name, cond, detail=""):
    global passed, failed
    if cond: passed+=1; print(f"  [PASS] {name}")
    else: failed+=1; print(f"  [FAIL] {name}  {detail}")

print("="*60); print("WHITE-BOX: parse_enrichment disambiguation"); print("="*60)
# all cases carry a context keyword (富集度/UO2); bare numbers are intentionally
# rejected to avoid ambiguity with pitch/temp.
for q,exp,label in [
    ("富集度0.5%的UO2",0.005,"0.5% explicit (sub-1%)"),
    ("富集度0.05%",0.0005,"0.05% trace"),
    ("富集度1%",0.01,"1% boundary"),
    ("富集度1.0%",0.01,"1.0% boundary"),
    ("富集度0.045的UO2",0.045,"bare fraction 0.045"),
    ("富集度4.5的UO2",0.045,"bare percent no %"),
    ("富集度100%",1.0,"100% max"),
    ("富集度0%",None,"0% rejected (degenerate, no fissile)"),
]:
    got = parse_enrichment(normalize(q))
    if exp is None:
        check(f"{label}: '{q}'", got is None, f"got {got}")
    else:
        check(f"{label}: '{q}'", got is not None and abs(got-exp)<1e-9, f"got {got} exp {exp}")

print("\n"+"="*60); print("WHITE-BOX: validate boundaries"); print("="*60)
for e,p,t,label in [
    (0.0,1.0,273.0,"min bounds"),
    (1.0,20.0,1200.0,"max bounds"),
    (1.0+1e-9,1.0,300.0,"enrich just over max"),
    (0.0-1e-9,1.0,300.0,"enrich just under min"),
    (0.045,0.0,300.0,"pitch exactly 0"),
    (0.045,1.0,273.0-1e-9,"temp just under min"),
    (0.045,1.0,1200.0+1e-9,"temp just over max"),
    (0.045,20.0+1e-9,300.0,"pitch just over max"),
]:
    err = validate({"enrichment":e,"pitch_cm":p,"temp_K":t})
    check(f"{label}", (err is None) == (0<=e<=1 and 0<p<=20 and 273<=t<=1200), f"err={err}")

print("\n"+"="*60); print("WHITE-BOX: negative-value rejection (sign not stripped)"); print("="*60)
# (#neg): out-of-range values must ERROR, not be sign-flipped to a valid |value|
# (e.g. 富集度-2% must NOT be read as 2%=0.02 which passes bounds).
for q,label in [
    ("富集度-2%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K", "enrichment -2%"),
    ("mox燃料 钚-7% 轻水慢化 温度600K", "MOX Pu -7%"),
    ("燃料密度-10 g/cm3", "fuel density -10"),
    ("栅距-1.26cm", "pitch -1.26"),
    ("包壳外径-0.95cm", "clad outer -0.95"),
    ("温度-600K", "temp -600"),
    ("堆高-100cm", "height -100"),
    ("半径-50cm", "radius -50"),
    ("压力-15.5mpa", "pressure -15.5"),
    ("硼浓度-1000ppm", "boron -1000"),
    ("燃耗-30 gwd/t", "burnup -30"),
    ("比功率-30 kw/kg", "power -30"),
    ("重水-30% 轻水慢化", "d2o -30%"),
    ("反射层厚度-20cm", "reflector -20"),
    ("理论密度-95%", "fuel_td -95%"),
    ("gd2o3含量-8%", "gd2o3 -8%"),
    ("包壳密度-6 g/cm3", "clad density -6"),
    ("慢化剂密度-0.66 g/cm3", "mod density -0.66"),
]:
    pp = parse(q)
    check(f"neg {label}: validation error", pp["validation_error"] is not None,
          f"got {pp.get('validation_error')}")

print("\n"+"="*60); print("WHITE-BOX: height bare-高 matching"); print("="*60)
# (#height-bare): 单字"高"+单位 必须匹配, 之前静默回退 None(无限栅格).
for q,label in [
    ("高100cm", "高+cm"),
    ("高100厘米", "高+厘米"),
    ("高1.5m", "高+m"),
    ("燃料高100cm", "燃料高"),
    ("棒高100cm", "棒高"),
    ("芯块高100cm", "芯块高"),
]:
    pp = parse(q)
    check(f"{label}: height parsed", pp["height_cm"] is not None,
          f"got {pp.get('height_cm')}")
# 高温/高富集度 (高+非数字) 不得误抓
for q in ["高温600K", "高富集度4.5%"]:
    pp = parse(q)
    check(f"{q}: 高 not misread as height", pp["height_cm"] is None,
          f"got {pp.get('height_cm')}")

print("\n"+"="*60); print("WHITE-BOX: clad inner-diameter symmetry"); print("="*60)
# (#clad-id): 包壳内径 是直径(÷2), 与 包壳外径 对称; 之前只当半径(不÷2)
# 导致 外径9.5/内径8.36mm 误报 ri>ro.
p = parse("包壳外径9.5mm，包壳内径8.36mm")
check("内径8.36mm ÷2 -> 0.418", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")
check("外径9.5mm ÷2 -> 0.475", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
check("内径<外径 no false error", p["validation_error"] is None, f"got {p.get('validation_error')}")
# cm 单位同理
p = parse("包壳外径0.95cm，包壳内径0.836cm")
check("cm 内径÷2", p["r_clad_in_cm"]==0.418 and p["r_clad_out_cm"]==0.475)
# 英文 clad inner radius 仍是半径(不÷2), 不受影响
p = parse("clad inner radius 0.418cm")
check("英文 inner radius 不÷2", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")

print("\n"+"="*60); print("WHITE-BOX: 外直径/内直径 variant (径/直径 synonymous)"); print("="*60)
# (#od-zhijing): 外直径/内直径 synonymous with 外径/内径; old bare
# fallback 外径(?:径|直径)? required 外径 first and missed 外直径 (外+直径).
p = parse("外直径0.95cm")
check("外直径0.95cm ÷2 -> 0.475", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
p = parse("外直径9.5mm")
check("外直径9.5mm ÷2 -> 0.475", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
p = parse("包壳外直径0.95cm")
check("包壳外直径 -> 0.475", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
p = parse("包壳内直径0.836cm")
check("包壳内直径 ÷2 -> 0.418", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")
p = parse("包壳内直径8.36mm")
check("包壳内直径8.36mm ÷2 -> 0.418", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")
# 外径 still works (no regression)
p = parse("外径0.95cm")
check("外径0.95cm no regression", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")

print("\n"+"="*60); print("WHITE-BOX: bare 内径/内直径 fallback (mirror 外径)"); print("="*60)
# (#bare-id): bare 内径/内直径 (no 包壳 prefix) parses, symmetric
# with the bare 外径 fallback; (?<!管) skips 导向管内径.
p = parse("内径0.8cm")
check("内径0.8cm ÷2 -> 0.4", p["r_clad_in_cm"]==0.4, f"got {p.get('r_clad_in_cm')}")
p = parse("内直径0.8cm")
check("内直径0.8cm ÷2 -> 0.4", p["r_clad_in_cm"]==0.4, f"got {p.get('r_clad_in_cm')}")
p = parse("内径8.36mm")
check("内径8.36mm ÷2 -> 0.418", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")
# paired bare 外径 + 内径 (the symmetric gap case)
p = parse("外径0.95cm,内径0.8cm")
check("外径+内径 paired", p["r_clad_out_cm"]==0.475 and p["r_clad_in_cm"]==0.4, f"got out={p.get('r_clad_out_cm')} in={p.get('r_clad_in_cm')}")
p = parse("外直径0.95cm,内直径0.8cm")
check("外直径+内直径 paired", p["r_clad_out_cm"]==0.475 and p["r_clad_in_cm"]==0.4, f"got out={p.get('r_clad_out_cm')} in={p.get('r_clad_in_cm')}")
# 导向管内径 NOT stolen as clad inner
p = parse("导向管内径10.72mm")
check("gt 内径 not stolen as clad", p["r_clad_in_cm"] is None, f"got {p.get('r_clad_in_cm')}")

print("\n"+"="*60); print("WHITE-BOX: clad inner/outer RADIUS + core-radius non-steal"); print("="*60)
# (#clad-radius): 包壳内半径/外半径 = radius (不÷2); parse_radius 不得抢包壳半径
p = parse("包壳外半径0.475cm，包壳内半径0.418cm")
check("外半径0.475 不÷2", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
check("内半径0.418 不÷2", p["r_clad_in_cm"]==0.418, f"got {p.get('r_clad_in_cm')}")
check("clad 半径: core_radius 不被抢", p["radius_cm"] is None, f"got {p.get('radius_cm')}")
check("clad 半径: no 越界误报", p["validation_error"] is None, f"got {p.get('validation_error')}")
# mm 单位
p = parse("包壳外半径4.75mm，包壳内半径4.18mm")
check("mm 半径 /10 不÷2", p["r_clad_out_cm"]==0.475 and p["r_clad_in_cm"]==0.418)
# core radius 不误伤
check("堆芯半径仍正常", parse("堆芯半径50cm")["radius_cm"]==50.0)
check("裸 半径仍正常", parse("半径50cm")["radius_cm"]==50.0)

print("\n"+"="*60); print("WHITE-BOX: guide-tube mm support"); print("="*60)
# (#gt-mm): 导向管 mm 不再静默丢失
p = parse("导向管内径10.72mm，外径11.42mm")
check("gt mm 内径 ÷2", p["guide_tube_inner_cm"]==0.536, f"got {p.get('guide_tube_inner_cm')}")
check("gt mm 外径 ÷2", p["guide_tube_outer_cm"]==0.571, f"got {p.get('guide_tube_outer_cm')}")
p = parse("导向管内径1.072cm，外径1.142cm")
check("gt cm 内径 ÷2", p["guide_tube_inner_cm"]==0.536 and p["guide_tube_outer_cm"]==0.571)

print("\n"+"="*60); print("WHITE-BOX: guide-tube dim not stolen as clad (GT-guard)"); print("="*60)
# (#gt-guard): bare 外径/内径/壁厚 fallback must not steal a guide-tube
# dimension continued by ，. "导向管内径10.72mm，外径11.42mm" -> the 外径
# is the guide tube's, not clad; old code set r_clad_out=0.571 silently.
p = parse("导向管内径10.72mm，外径11.42mm，24根")
check("gt 外径 not stolen as clad out", p["r_clad_out_cm"] is None, f"got {p.get('r_clad_out_cm')}")
check("gt still parsed: inner", p["guide_tube_inner_cm"]==0.536, f"got {p.get('guide_tube_inner_cm')}")
check("gt still parsed: outer", p["guide_tube_outer_cm"]==0.571, f"got {p.get('guide_tube_outer_cm')}")
# reversed order: ，内径 continuation must not be stolen as clad in
p = parse("导向管外径11.42mm，内径10.72mm，24根")
check("gt 内径 not stolen as clad in", p["r_clad_in_cm"] is None, f"got {p.get('r_clad_in_cm')}")
# ，壁厚 continuation must not be stolen as clad thick (no fabricated ri)
p = parse("导向管内径10.72mm，外径11.42mm，壁厚0.041cm，24根")
check("gt 壁厚 not stolen -> no clad at all", p["r_clad_in_cm"] is None and p["r_clad_out_cm"] is None, f"got in={p.get('r_clad_in_cm')} out={p.get('r_clad_out_cm')}")
# (#gt-guard) context suppression: 导向管 anywhere in text -> bare
# 外径/内径/壁厚 suppressed even across a 。 boundary, so a bare
# 外径 is NOT stolen as clad. Use an explicit 包壳外径 prefix instead.
p = parse("导向管24根。外径0.95cm")
check("GT present: bare 外径 suppressed", p["r_clad_out_cm"] is None, f"got {p.get('r_clad_out_cm')}")
p = parse("导向管24根。包壳外径0.95cm")
check("GT present: explicit 包壳外径 still works", p["r_clad_out_cm"]==0.475, f"got {p.get('r_clad_out_cm')}")
# extreme: long run of commas between 导向管 and bare 外径 -> still suppressed
p = parse("导向管24根" + "，"*50 + "外径0.95cm")
check("long-comma gap: bare 外径 suppressed", p["r_clad_out_cm"] is None, f"got {p.get('r_clad_out_cm')}")
# clad + GT coexist: both parse correctly
p = parse("包壳外径9.5mm，包壳内径8.36mm，导向管内径10.72mm，外径11.42mm，24根")
check("clad+GT: clad correct", p["r_clad_in_cm"]==0.418 and p["r_clad_out_cm"]==0.475, f"got in={p.get('r_clad_in_cm')} out={p.get('r_clad_out_cm')}")
check("clad+GT: gt correct", p["guide_tube_inner_cm"]==0.536 and p["guide_tube_outer_cm"]==0.571, f"got in={p.get('guide_tube_inner_cm')} out={p.get('guide_tube_outer_cm')}")

print("\n"+"="*60); print("WHITE-BOX: guide-tube ；; separator (#gt-sep)"); print("="*60)
# (#gt-sep): ；; act as in-clause separators (like ，) so a guide-tube
# spec split by ； or ; parses instead of the 外径 falling to clad.
for sep in ["，", "；", ";"]:
    p = parse(f"导向管内径10.72mm{sep}外径11.42mm")
    check(f"GT {repr(sep)}: inner=0.536", p["guide_tube_inner_cm"]==0.536, f"got {p.get('guide_tube_inner_cm')}")
    check(f"GT {repr(sep)}: outer=0.571", p["guide_tube_outer_cm"]==0.571, f"got {p.get('guide_tube_outer_cm')}")
    check(f"GT {repr(sep)}: not stolen as clad", p["r_clad_out_cm"] is None, f"got {p.get('r_clad_out_cm')}")
# (?<!包壳)(?<!棒) guard: 包壳内径 in same clause not stolen as GT
p = parse("导向管内径10.72mm；包壳内径0.8cm")
check("GT ；: gt inner=0.536 (not 包壳内径)", p["guide_tube_inner_cm"]==0.536, f"got {p.get('guide_tube_inner_cm')}")
check("GT ；: clad inner=0.4 (包壳前缀)", p["r_clad_in_cm"]==0.4, f"got {p.get('r_clad_in_cm')}")

print("\n"+"="*60); print("WHITE-BOX: reflector abbreviation matching"); print("="*60)
# (#refl-abbr): 缺度/带分隔/缺单位 缩写都必须匹配到厚度, 而非静默回退 30cm.
for q,label in [
    ("反射层厚20cm", "厚+cm (缺度)"),
    ("反射层厚度20cm", "厚度+cm"),
    ("反射层厚20", "厚 no unit"),
    ("反射层厚度20", "厚度 no unit"),
    ("反射层厚度为20cm", "厚度为+cm"),
    ("反射层厚为20cm", "厚为+cm"),
    ("反射层厚度约20cm", "厚度约+cm"),
    ("反射层厚度为20", "厚度为 no unit"),
]:
    pp = parse(q)
    check(f"{label}: thick=20 (not silent 30 default)",
          pp["reflector_thickness_cm"]==20.0, f"got {pp.get('reflector_thickness_cm')}")
    check(f"{label}: not flagged as defaulted",
          not any(k=="reflector_thickness_cm" for k,_ in pp.get("defaults_used",[])))
# bare reflector (no thickness) -> 30cm default, now transparently flagged
pb = parse("加反射层")
check("bare reflector: 30cm default applied", pb["reflector_thickness_cm"]==30.0,
      f"got {pb.get('reflector_thickness_cm')}")
check("bare reflector: default flagged in defaults_used",
      any(k=="reflector_thickness_cm" for k,_ in pb.get("defaults_used",[])))
# no reflector -> None
pn = parse("无反射层")
check("no reflector: None", pn["reflector_thickness_cm"] is None and pn["reflector_material"] is None)

print("\n"+"="*60); print("WHITE-BOX: _dedup_axis + _interp1d"); print("="*60)
check("dedup empty -> []", P._dedup_axis([])==[])
check("dedup single stays", P._dedup_axis([(0.1,1.3,0.001)])==[(0.1,1.3,0.001)])
check("interp single point -> None", P._interp1d([(0.1,1.3,0.001)],0.1) is None)
check("interp two pts -> None (no curvature)", P._interp1d([(0.1,1.3,0.001),(0.2,1.4,0.001)],0.15) is None)
pts=[(1.0,1.2,0.001),(1.1,1.3,0.001),(1.2,1.45,0.001)]
check("interp below bracket -> None", P._interp1d(pts,0.9) is None)
check("interp above bracket -> None", P._interp1d(pts,1.3) is None)
check("interp at lower edge finite", P._interp1d(pts,1.0) is not None)
check("interp at upper edge finite", P._interp1d(pts,1.2) is not None)
lin=[(1.0+0.1*i, 1.0+0.1*i, 0.001) for i in range(5)]
r=P._interp1d(lin,1.2); check("linear data model_err~0", r is not None and r[1]<1.0, f"r={r}")

print("\n"+"="*60); print("WHITE-BOX: water_density"); print("="*60)
check("rho(300)=0.997", abs(water_density(300)-0.997)<1e-9)
check("rho(600)=0.661", abs(water_density(600)-0.661)<1e-9)
check("rho(700)=0.400", abs(water_density(700)-0.400)<1e-9)
# (#no-temp): missing temp -> room-temp water 1.0 (293K), not the old
# silent 0.661 (600K table value); update asserts the intended behavior.
check("rho(None) returns room-temp 1.0", water_density(None)==1.0)
check("rho(250) clamps to min", water_density(250)==1.0)
check("rho(800) interpolated (was silent 0.400)", abs(water_density(800)-0.180)<1e-9)
check("rho(1000) interpolated", abs(water_density(1000)-0.090)<1e-9)
check("rho(1200) interpolated (no silent clamp)", abs(water_density(1200)-0.060)<1e-9)
prev=None; ok=True
for t in range(300,1201,50):
    r=water_density(t)
    if prev is not None and r>prev+1e-9: ok=False
    prev=r
check("rho monotonic decreasing 300-1200", ok)

print("\n"+"="*60); print("WHITE-BOX: writeback_case + resolve_db"); print("="*60)
db=P.resolve_db()
check("resolve_db not None", db is not None)
check("writeback None enrichment -> None", P.writeback_case({"enrichment":None,"pitch_cm":1.2,"temp_K":600},1.3,0.001,10) is None)
check("writeback None k_eff -> None", P.writeback_case({"enrichment":0.045,"pitch_cm":1.2,"temp_K":600},None,0.001,10) is None)
cid=P.writeback_case({"enrichment":0.033,"pitch_cm":1.30,"temp_K":600,"water_density":0.661},1.355,0.0005,30)
check("writeback valid -> returns id", cid is not None)
if cid:
    conn=sqlite3.connect(db); conn.execute("DELETE FROM cases WHERE case_id=?",(cid,)); conn.commit(); conn.close()
    db.with_name("dynamic_results.jsonl").unlink(missing_ok=True)

print("\n"+"="*60); print(f"WHITE-BOX RESULTS: {passed} passed, {failed} failed"); print("="*60)
sys.exit(1 if failed else 0)
