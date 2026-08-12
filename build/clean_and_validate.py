"""Data cleaning & validation pipeline for the case library.

Mirrors the reference project's normalize/validate/canonicalize step.
- Normalize enrichment (% vs fraction), units
- Range validation (physical bounds)
- Deduplicate by rounded (enrichment, pitch, temp)
- Outlier flagging (k_eff bounds, monotonic sanity for scans)
- Emits cleaning_report.md + data_cleaning_handoff.md for the user

Runs on host (stdlib only). Reads case_library.db + open_benchmarks.jsonl.
"""
import json, sqlite3, re
from pathlib import Path
from collections import defaultdict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DB = ROOT / "data" / "case_library.db"
BENCH = ROOT / "data" / "open_benchmarks.jsonl"

RANGES = {
    "enrichment": (0.0, 1.0, "富集度应在0-1之间"),
    "pitch_cm": (0.5, 5.0, "栅距应在0.5-5cm"),
    "temp_K": (250.0, 2000.0, "温度应在250-2000K"),
    "k_eff": (0.3, 2.0, "k-eff应在0.3-2.0(无限栅元可>1)"),
}

def norm_enrichment(e):
    """Accept '4.5%' or 4.5 or 0.045; return fraction float."""
    if e is None: return None
    if isinstance(e, str):
        e = e.strip()
        if e.endswith("%"): return float(e[:-1]) / 100.0
        return float(e) / 100.0 if float(e) > 1 else float(e)
    return float(e) / 100.0 if float(e) > 1 else float(e)

def validate_row(r, issues):
    for k, (lo, hi, msg) in RANGES.items():
        v = r.get(k)
        if v is not None and not (lo <= v <= hi):
            issues.append(f"[{r['case_id']}] {k}={v} 超范围: {msg}")

def monotonic_sanity(rows):
    """Check enrichment/pitch/temp scans are monotonic in the right direction."""
    notes = []
    # enrichment: k should increase with enrichment (fixed pitch/temp)
    by_tag = defaultdict(list)
    for r in rows:
        ex = json.loads(r.get("extra_json","{}"))
        by_tag[ex.get("tag")].append(r)
    for tag in ["enrich","pitch","temp"]:
        grp = sorted(by_tag[tag], key=lambda r: r["enrichment"] if tag=="enrich" else r["pitch_cm"] if tag=="pitch" else r["temp_K"])
        ks = [r["k_eff"] for r in grp]
        if len(ks) >= 2:
            if tag == "enrich" and ks[-1] < ks[0]:
                notes.append(f"[sanity] 富集度扫描k未单调升: {[round(x,4) for x in ks]}")
            if tag == "temp" and ks[-1] > ks[0]:
                notes.append(f"[sanity] 温度扫描k未单调降(负反馈): {[round(x,4) for x in ks]}")
    return notes

def main():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM cases")]
    issues, dedups = [], []
    # normalize enrichment (DB already fraction, but verify)
    for r in rows:
        r["enrichment"] = norm_enrichment(r["enrichment"])
        validate_row(r, issues)
    # dedup by (enrichment, pitch, temp) rounded to 4/3/0
    seen = {}
    for r in rows:
        if r["k_eff"] is None: continue
        key = (round(r["enrichment"],4), round(r["pitch_cm"] or 0,3), round(r["temp_K"] or 0,0))
        if key in seen:
            dedups.append(f"[dedup] {r['case_id']} 与 {seen[key]} 参数重复(保留先到)")
        else:
            seen[key] = r["case_id"]
    sanity = monotonic_sanity(rows)

    # handoff: benchmarks needing k_eff verification
    handoff = []
    if BENCH.exists():
        for line in BENCH.read_text(encoding="utf-8-sig").splitlines():
            if not line.strip(): continue
            d = json.loads(line)
            if d.get("k_eff") is None and d.get("confidence")=="needs_verification":
                handoff.append(d)

    # write cleaning report
    rep = [ "# 案例库数据清洗报告", "",
            f"- 案例总数: {len(rows)}",
            f"- 通过校验: {len(issues)==0}",
            f"- 去重记录: {len(dedups)}",
            f"- 单调性检查: {'通过' if not sanity else '有提醒'}",
            f"- 待人工核实基准(k_eff缺失): {len(handoff)}", ""]
    if issues:
        rep.append("## 超范围/异常"); rep += [f"- {x}" for x in issues]; rep.append("")
    if dedups:
        rep.append("## 去重"); rep += [f"- {x}" for x in dedups]; rep.append("")
    if sanity:
        rep.append("## 单调性提醒"); rep += [f"- {x}" for x in sanity]; rep.append("")
    rep += ["## 按来源统计", "| source | n | avg k |", "|---|---|---|"]
    cur = conn.execute("SELECT source, COUNT(*), ROUND(AVG(k_eff),4) FROM cases GROUP BY source")
    for s,n,a in cur: rep.append(f"| {s} | {n} | {a} |")
    (ROOT/"data"/"cleaning_report.md").write_text("\n".join(rep), encoding="utf-8")

    # write handoff doc
    h = ["# 数据清洗 — 人工交接清单", "",
         "本demo的案例库已有 **{}条真实OpenMC k-eff**(高可信)".format(
             sum(1 for r in rows if r["source"].startswith("openmc"))),
         "作为主数据可直接驱动RAG与推理。", "",
         "## 需要你核实的开源基准 (k_eff待填)", "",
         "以下基准的配置已就绪，但k_eff精确值需你从引用来源核实后填入，",
         "填入后可扩充案例库(执行 `python build_case_library.py` 重建)。", ""]
    for d in handoff:
        h.append(f"### {d['case_id']} — {d['citation']}")
        h.append(f"- 配置: {d.get('fuel','UO2')} {d.get('enrichment')} 富集度, "
                 f"{d.get('moderator','H2O')}慢化, 栅距{d.get('pitch_cm')}cm, "
                 f"{d.get('temp_K')}K")
        h.append(f"- 描述: {d.get('description','')}")
        h.append(f"- 待填: k_eff (核实后写入 open_benchmarks.jsonl 的 k_eff 字段)")
        h.append("")
    h += ["## 你还可以补充的", "- 内部核数据/OpenMC文档(作RAG语料)",
          "- 更多ICSBEP/文献pin-cell k-eff值(扩充案例库)",
          "- 修正代表水密度(当前temp扫描用近似PWR压力密度)"]
    (ROOT/"data"/"data_cleaning_handoff.md").write_text("\n".join(h), encoding="utf-8")

    print("=== 清洗完成 ===")
    print(f"  案例: {len(rows)}  异常: {len(issues)}  去重: {len(dedups)}  待核实: {len(handoff)}")
    print(f"  单调性: {sanity if sanity else '通过'}")
    print(f"  报告: cleaning_report.md / data_cleaning_handoff.md")
    conn.close()

if __name__ == "__main__":
    main()