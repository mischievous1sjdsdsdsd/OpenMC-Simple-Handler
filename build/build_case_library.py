"""Build the case library SQLite DB from OpenMC grid results + open benchmarks.

Mirrors the reference project's 'production data' step: real labeled data is
the ground truth. Runs on the host (stdlib only: sqlite3, json).

Inputs:
  - <work>/remote/grid_results.jsonl    (dense OpenMC pin-cell runs, see grid_sweep.py)
  - <work>/remote/dynamic_results.jsonl (P0 反馈回流: VM runs written back by pipeline)
  - open_benchmarks.jsonl               (open-source benchmark knowledge)
Output:
  - case_library.db                     (the structured lookup used by RAG + pipeline)
"""
import json, sqlite3, os
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]   # project root
HERE = Path(__file__).resolve().parent        # build/
import sys
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))
import config


def _resolve_work_dir():
    """Find the VM working dir (holds openmc_runner.py + grid_results.jsonl).

    The real working dir lives at the workspace root (parent of this package),
    one level above the package. Walk up from this file and return the first
    <ancestor>/work/remote that contains openmc_runner.py; fall back to
    <package_parent>/work/remote (created on demand). This keeps grid_sweep
    (writer) and build_case_library (reader) on the SAME file regardless of
    whether this file sits in 01-数据库与数据清洗/ or 06-技能包/scripts/.
    """
    wr = config.REMOTE_DIR
    wr.mkdir(parents=True, exist_ok=True)
    return wr


WORK = _resolve_work_dir()
GRID = WORK / "grid_results.jsonl"
DYN_CANDS = [WORK / "dynamic_results.jsonl"]
BENCH = config.OPEN_BENCHMARKS
VERIFY = config.VERIFICATION_FILE
DB = config.CASE_LIBRARY_DB

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY,
  source TEXT,
  fuel TEXT, enrichment REAL, moderator TEXT, clad TEXT,
  pitch_cm REAL, temp_K REAL, water_density REAL,
  r_fuel_cm REAL, r_clad_in_cm REAL, r_clad_out_cm REAL,
  geometry TEXT,
  k_eff REAL, k_std REAL,
  query_nl TEXT,
  confidence TEXT,
  citation TEXT,
  run_date TEXT, openmc_version TEXT, library TEXT,
  runtime_s REAL,
  extra_json TEXT
);
CREATE TABLE IF NOT EXISTS cleaning_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  stage TEXT, message TEXT, count INTEGER, ts TEXT DEFAULT (datetime('now'))
);
"""

def pct(e):
    return f"{e*100:g}%"

def params_to_nl(fuel, enrich, mod, pitch, temp):
    """Param dict -> natural-language query (inverse of the parser)."""
    mod_cn = {"H2O": "轻水", "D2O": "重水"}.get(mod, mod)
    return (f"富集度{pct(enrich)}的{fuel}燃料棒，{mod_cn}慢化，"
            f"栅距{pitch:g}cm，温度{temp:g}K，算k-eff")

def load_grid():
    rows = []
    if not GRID.exists():
        print("WARN: grid_results.jsonl not found at", GRID)
        return rows
    for line in GRID.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("status") != "ok":
            continue
        fuel = d.get("fuel", "UO2")
        nl = params_to_nl(fuel, d["enrichment"], "H2O", d["pitch_cm"], d["temp_K"])
        rows.append({
            "case_id": f"grid_{d['idx']:03d}",
            "source": "openmc_grid",
            "fuel": fuel, "enrichment": d["enrichment"], "moderator": "H2O",
            "clad": "Zircaloy-4",
            "pitch_cm": d["pitch_cm"], "temp_K": d["temp_K"],
            "water_density": d["water_density_gcm3"],
            "r_fuel_cm": 0.4096, "r_clad_in_cm": 0.418, "r_clad_out_cm": 0.475,
            "geometry": "square_pin_cell_reflective",
            "k_eff": d["k_eff"], "k_std": d["k_std"],
            "query_nl": nl, "confidence": "high",
            "citation": "Real OpenMC run on VM 192.168.146.128, ENDF/B-VIII.0",
            "run_date": "2026-07-24", "openmc_version": "0.15.3",
            "library": "ENDF/B-VIII.0 HDF5", "runtime_s": d["runtime_s"],
            "extra_json": json.dumps({"tag": d.get("tag","grid3d"), "batches": d.get("batches"),
                                      "particles": d.get("particles")}, ensure_ascii=False),
        })
    return rows

def load_dynamic():
    """P0 反馈回流: ingest VM runs written back by pipeline.writeback_case."""
    rows = []
    path = next((c for c in DYN_CANDS if c.exists()), None)
    if not path:
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("status") != "ok" or d.get("k_eff") is None:
            continue
        e, p, t = d["enrichment"], d["pitch_cm"], d["temp_K"]
        rows.append({
            "case_id": d.get("case_id") or f"dyn_{d['enrichment']}_{d['pitch_cm']}_{d['temp_K']}",
            "source": "openmc_execute_dynamic",
            "fuel": "UO2", "enrichment": e, "moderator": "H2O",
            "clad": "Zircaloy-4",
            "pitch_cm": p, "temp_K": t,
            "water_density": d.get("water_density_gcm3"),
            "r_fuel_cm": 0.4096, "r_clad_in_cm": 0.418, "r_clad_out_cm": 0.475,
            "geometry": "square_pin_cell_reflective",
            "k_eff": d["k_eff"], "k_std": d["k_std"],
            "query_nl": params_to_nl("UO2", e, "H2O", p, t), "confidence": "high",
            "citation": "Real OpenMC run (dynamic feedback), ENDF/B-VIII.0",
            "run_date": "", "openmc_version": "0.15.3",
            "library": "ENDF/B-VIII.0 HDF5", "runtime_s": d.get("runtime_s"),
            "extra_json": json.dumps({"tag": "dynamic", "feedback": True,
                                      "batches": d.get("batches"), "particles": d.get("particles")},
                                     ensure_ascii=False),
        })
    return rows

def load_verify():
    rows = []
    if not VERIFY.exists():
        return rows
    d = json.loads(VERIFY.read_text(encoding="utf-8"))
    p = d["params"]; r = d["result"]
    rows.append({
        "case_id": "verify_001",
        "source": "openmc_verify",
        "fuel": "UO2", "enrichment": p["enrichment"], "moderator": "H2O",
        "clad": "Zircaloy-4",
        "pitch_cm": p["pitch_cm"], "temp_K": p["temp_K"],
        "water_density": p["water_density_gcm3"],
        "r_fuel_cm": p["r_fuel_cm"], "r_clad_in_cm": p["r_clad_in_cm"],
        "r_clad_out_cm": p["r_clad_out_cm"], "geometry": p["geometry"],
        "k_eff": r["k_eff"], "k_std": r["k_std"],
        "query_nl": d["query_natural_language"], "confidence": "high",
        "citation": "Real OpenMC verification run on VM",
        "run_date": d["run_date"], "openmc_version": d["openmc_version"],
        "library": d["library"], "runtime_s": r["runtime_s"], "extra_json": "{}",
    })
    return rows

def load_benchmarks():
    rows = []
    if not BENCH.exists():
        return rows
    for line in BENCH.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        if d.get("k_eff") is None:
            continue
        rows.append({
            "case_id": d["case_id"], "source": d.get("source", "benchmark"),
            "fuel": d.get("fuel","UO2"), "enrichment": d.get("enrichment"),
            "moderator": d.get("moderator","H2O"), "clad": d.get("clad","Zr"),
            "pitch_cm": d.get("pitch_cm"), "temp_K": d.get("temp_K"),
            "water_density": d.get("water_density"),
            "r_fuel_cm": d.get("r_fuel_cm"), "r_clad_in_cm": d.get("r_clad_in_cm"),
            "r_clad_out_cm": d.get("r_clad_out_cm"),
            "geometry": d.get("geometry","square_pin_cell_reflective"),
            "k_eff": d["k_eff"], "k_std": d.get("k_std"),
            "query_nl": d.get("query_nl",""),
            "confidence": d.get("confidence","needs_verification"),
            "citation": d.get("citation",""), "run_date": "",
            "openmc_version": "", "library": d.get("library",""),
            "runtime_s": None, "extra_json": json.dumps(d.get("extra",{}),ensure_ascii=False),
        })
    return rows

def main():
    if DB.exists():
        DB.unlink()
    conn = sqlite3.connect(DB)
    conn.executescript(SCHEMA)
    grid = load_grid()
    dynamic = load_dynamic()
    verify = load_verify()
    bench = load_benchmarks()
    all_rows = grid + dynamic + verify + bench
    cols = ["case_id","source","fuel","enrichment","moderator","clad","pitch_cm",
            "temp_K","water_density","r_fuel_cm","r_clad_in_cm","r_clad_out_cm",
            "geometry","k_eff","k_std","query_nl","confidence","citation",
            "run_date","openmc_version","library","runtime_s","extra_json"]
    for r in all_rows:
        placeholders = ",".join("?" * len(cols))
        collist = ",".join(cols)
        conn.execute(f"INSERT INTO cases ({collist}) VALUES ({placeholders})",
                     [r.get(c) for c in cols])
    for stage, msg, n in [("load","openmc_grid cases",len(grid)),
                          ("load","openmc_execute_dynamic cases (feedback)",len(dynamic)),
                          ("load","openmc_verify cases",len(verify)),
                          ("load","benchmark cases with k_eff",len(bench)),
                          ("total","rows in case_library",len(all_rows))]:
        conn.execute("INSERT INTO cleaning_log(stage,message,count) VALUES(?,?,?)",
                     (stage,msg,n))
    conn.commit()
    cur = conn.execute("SELECT source, COUNT(*), AVG(k_eff) FROM cases GROUP BY source")
    print("=== case_library.db built ===")
    print(f"  work dir: {WORK}")
    print(f"  grid source: {GRID}")
    for src, n, avgk in cur:
        print(f"  {src:28s} n={n:3d}  avg_k={avgk:.4f}")
    print(f"  total: {len(all_rows)} cases -> {DB}")
    conn.close()

if __name__ == "__main__":
    main()
