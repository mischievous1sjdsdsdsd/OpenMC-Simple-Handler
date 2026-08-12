# -*- coding: utf-8 -*-
"""Offline MOX seeder: write 6 reactor-grade verification points to
grid_results.jsonl with PLACEHOLDER k-eff, so the dispatch/interp/ingest
mechanism can be validated WITHOUT the VM. Run `build_case_library.py`
afterward to land them in the DB. Replace placeholders with real VM k-eff
later by re-running grid_sweep --mox (which overwrites these lines).

Placeholder k-eff values are physically plausible MOX pin-cell estimates
(Pu-fraction sweep: k rises with Pu content then saturates). They are NOT
real results — marked tag="mox_placeholder" so they can be found/replaced.

Usage:
    python seed_mox_placeholder.py            # append MOX placeholder points
    python seed_mox_placeholder.py --clean    # remove MOX placeholder lines
"""
import json, argparse
from pathlib import Path

PKG = Path(__file__).resolve().parents[1]
import sys as _sys
if str(PKG) not in _sys.path:
    _sys.path.insert(0, str(PKG))
import config

def _resolve_work_dir():
    wr = config.REMOTE_DIR
    wr.mkdir(parents=True, exist_ok=True)
    return wr

GRID = _resolve_work_dir() / "grid_results.jsonl"

# (pu_frac, pitch, temp, placeholder_k, placeholder_std) — reactor-grade MOX.
# k estimates: 5%->1.108, 7%->1.165, 9%->1.210 (sub-linear Pu payoff);
# pitch/temp probes mirror the 7% baseline with expected small shifts.
MOX_POINTS = [
    (0.05, 1.26, 600, 1.108, 0.0016),
    (0.07, 1.26, 600, 1.160, 0.0016),
    (0.09, 1.26, 600, 1.212, 0.0017),
    (0.06, 1.26, 600, 1.134, 0.0016),  # off-grid (between 5/7) for feedback
    (0.07, 1.30, 600, 1.173, 0.0016),  # pitch probe (looser lattice -> higher k)
    (0.07, 1.26, 500, 1.193, 0.0016),  # temp probe (cooler -> higher k)
]

def existing_count():
    if not GRID.exists():
        return 0
    return sum(1 for ln in GRID.read_text(encoding="utf-8").splitlines() if ln.strip())

def seed():
    base = existing_count()
    added = 0
    with open(GRID, "a", encoding="utf-8") as f:
        for i, (pu, p, t, k, ks) in enumerate(MOX_POINTS):
            rec = {
                "idx": base + i, "tag": "mox_placeholder",
                "fuel": "MOX", "enrichment": pu, "pitch_cm": p, "temp_K": t,
                "water_density_gcm3": 0.661 if t >= 550 else 0.832,
                "batches": None, "particles": None,
                "k_eff": k, "k_std": ks, "runtime_s": None, "status": "ok",
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            added += 1
    print(f"appended {added} MOX placeholder points to {GRID}")
    print(f"total lines now: {existing_count()}")
    print("NEXT: rebuild the library -> python 01-数据库与数据清洗/build_case_library.py")
    print("NOTE: these are PLACEHOLDERS (tag=mox_placeholder). Replace with real")
    print("      VM k-eff later via: python grid_sweep.py --mox")

def clean():
    if not GRID.exists():
        print("no grid_results.jsonl"); return
    lines = GRID.read_text(encoding="utf-8").splitlines()
    kept = []
    removed = 0
    for ln in lines:
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
            if d.get("tag") == "mox_placeholder":
                removed += 1
                continue
        except Exception:
            pass
        kept.append(ln)
    GRID.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    print(f"removed {removed} MOX placeholder lines; {len(kept)} remain")

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", action="store_true", help="remove MOX placeholder lines")
    args = ap.parse_args()
    clean() if args.clean else seed()
