# -*- coding: utf-8 -*-
"""Doppler-probe data generation: sweep fuel-only temperature (fuel_T) while
holding the moderator temperature fixed, producing the data that lets the k_inf
GP gain a fuel_T dimension and feedback.py report *separated* Doppler / MTC
coefficients instead of a single apparent isothermal coefficient.

Why this sweep
--------------
The existing grid (grid_results.jsonl / case_library.db) always sets
fuel_T = moderator_T, so Doppler broadening and moderator-density feedback are
indistinguishable. To separate them we need points where fuel_T != moderator_T:

  * Doppler term   : vary fuel_T at FIXED moderator_T (this sweep).
  * Moderator term : already covered by the existing temp scan (water density
    changes with moderator_T while fuel_T tracks it); a dedicated moderator-only
    sweep (fuel_T fixed, water temp varied) can be added later if desired.

Design (economy over a full 5D surface)
---------------------------------------
A full (enrichment x pitch x moderator_T x fuel_T) surface is large. For the
Doppler *coefficient* we only need, at each operating point of interest, a small
fuel_T bracket around the operating moderator temperature. So this sweep probes
fuel_T in a compact band at a few canonical operating points, mirroring the
minimal-point philosophy of the MOX verification set rather than the dense grid.

Output: <root>/work/remote/fuel_T_results.jsonl  (one JSON line per point)
Rebuild afterwards: the loader in gp_proxy / build_case_library ingests these
alongside grid_results.jsonl once the 5D GP path is enabled (see that module).

Run on a host with paramiko + VM reachability:
  python fuel_T_sweep.py --dry-run            # print the plan + a sample script
  python fuel_T_sweep.py                      # run all probe points
  python fuel_T_sweep.py --max-runs 10        # chunked run
  python fuel_T_sweep.py --batches 200 --particles 100000

Resumable: points already present (status=ok, same key) in the output are
skipped, so the sweep can be interrupted and resumed.
"""
import sys, os, json, time, argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent   # src/
ROOT = HERE.parent                        # project root
sys.path.insert(0, str(HERE))             # sibling imports
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break

from script_generator import generate_script
from param_parser import water_density


def _resolve_work_dir():
    here = Path(__file__).resolve().parent
    wr = here.parent / "work" / "remote"
    wr.mkdir(parents=True, exist_ok=True)
    return wr

OUT = _resolve_work_dir() / "fuel_T_results.jsonl"
LOCK = _resolve_work_dir() / "fuel_T_sweep.lock"


# ---- Doppler probe: operating points + fuel_T stencil --------------------
# Canonical PWR-like pin-cell points inside the existing GP bbox.  At each
# operating point the moderator temperature (and hence water_density) is HELD
# FIXED while fuel_T is swept over a compact bracket -- this isolates the
# Doppler broadening effect from the moderator-density (MTC-like) effect.
# Points with fuel_T == moderator_T repeat the existing diagonal grid points
# (re-run here with identical MC settings so the whole fuel_T stencil is
# internally consistent for a clean dk/dfuel_T fit).
OPERATING_POINTS = [
    # (enrichment, pitch_cm, moderator_T_K)
    # Expansion of the 7-point probe to 15 operating points so a 5D GP can
    # resolve the fuel_T length scale.  Doppler is driven mainly by enrichment
    # (U238 resonance density) and fuel_T, and is weakly dependent on pitch /
    # moderator_T, so fuel_T anchors are spread along the enrichment axis (now
    # 7 levels instead of 3) plus a 3x3 (pitch x mod_T) fan at 4.5% to capture
    # the residual cross-coupling.  15 points x 5 fuel_T offsets = 75 points;
    # the 7 original probe points are kept so the resumable logic skips their
    # 35 already-completed records, leaving ~40 new points to run.
    # --- enrichment axis at canonical (1.26 cm, 600 K) ---
    (0.020, 1.26, 600),   # lowest enrichment (grid floor)
    (0.025, 1.26, 600),
    (0.030, 1.26, 600),   # [probe] low enrichment
    (0.035, 1.26, 600),
    (0.040, 1.26, 600),
    (0.045, 1.26, 600),   # [probe] canonical reference
    (0.050, 1.26, 600),   # [probe] high enrichment (grid ceiling)
    # --- 4.5% fan: pitch {1.20, 1.26, 1.40} x mod_T {500, 600, 700} ---
    (0.045, 1.20, 500),   # under-moderated, cold
    (0.045, 1.26, 500),   # [probe] lower moderator temperature
    (0.045, 1.40, 500),   # over-moderated, cold
    (0.045, 1.20, 600),   # [probe] under-moderated
    (0.045, 1.40, 600),   # [probe] over-moderated
    (0.045, 1.20, 700),   # under-moderated, hot
    (0.045, 1.26, 700),   # [probe] higher moderator temperature
    (0.045, 1.40, 700),   # over-moderated, hot
]

# fuel_T offsets around the operating moderator_T (K).  Symmetric so a central
# difference gives a clean Doppler coefficient; +/-100 K over UO2 produces a
# ~600-800 pcm Doppler shift, well above MC noise at 1e5 particles.
FUEL_T_OFFSETS = [-100, -50, 0, 50, 100]


# ---- single-process serialization (mirror grid_sweep) -------------------
try:
    import msvcrt
    def _lock_fd(fd):
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
except (ImportError, AttributeError):
    import fcntl
    def _lock_fd(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _acquire_lock(lockpath):
    """Exclusive lock so only one sweep process runs at a time. Returns fd or None."""
    lockpath.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lockpath), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _lock_fd(fd)
    except OSError:
        os.close(fd)
        return None
    return fd


def probe_points(offsets=None):
    """Yield (enrichment, pitch_cm, moderator_T, fuel_T) over the stencil.

    fuel_T is clamped to [300, 1200] K so OpenMC cross-section interpolation
    stays inside the ENDF/B-VIII.0 HDF5 temperature grid.
    """
    offs = offsets if offsets is not None else FUEL_T_OFFSETS
    for e, p, mod_T in OPERATING_POINTS:
        for off in offs:
            ft = mod_T + off
            if ft < 300:
                ft = 300
            if ft > 1200:
                ft = 1200
            yield e, p, mod_T, ft


def _done_set(path, fuel=None):
    """Set of (fuel, e, p, mod_T, fuel_T) already completed in the jsonl."""
    done = set()
    if not path.exists():
        return done, 0
    n = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        n += 1
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("status") == "ok" and d.get("k_eff") is not None:
            f = d.get("fuel", "UO2")
            if fuel is not None and f != fuel:
                continue
            mod_T = d.get("moderator_T", d.get("temp_K"))
            done.add((f, round(d["enrichment"], 4), round(d["pitch_cm"], 3),
                      round(mod_T, 0), round(d["fuel_T"], 0)))
    return done, n


def _rewrite_without(outp, drop_keys):
    """Remove lines whose key is in drop_keys; rewrite in place. Returns count."""
    if not outp.exists():
        return 0
    kept, removed = [], 0
    for line in outp.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception:
            kept.append(line); continue
        f = d.get("fuel", "UO2")
        mod_T = d.get("moderator_T", d.get("temp_K"))
        k = (f, round(d["enrichment"], 4), round(d["pitch_cm"], 3),
             round(mod_T, 0), round(d["fuel_T"], 0))
        if k in drop_keys:
            removed += 1
            continue
        kept.append(line)
    outp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return removed


def _parse_k(res):
    """Extract (k_eff, k_std, runtime_s) from a RemoteOpenMC.run_script result."""
    if "data" in res and "k_eff" in res.get("data", {}):
        d = res["data"]
        return d["k_eff"], d["k_std"], d.get("runtime_s")
    import re
    out = res.get("stdout", "")
    m = re.search(r"RESULT_BEGIN\s*(\{.*?\})\s*RESULT_END", out, re.S)
    if m:
        d = json.loads(m.group(1))
        return d["k_eff"], d["k_std"], d.get("runtime_s")
    return None, None, None


def run_point(e, p, mod_T, fuel_T, batches, particles, inactive, timeout, fuel="UO2"):
    """Generate (fuel_T != moderator_T), upload, run one point; return (res, params)."""
    params = {"fuel": fuel, "enrichment": e, "moderator": "H2O",
              "pitch_cm": p, "temp_K": mod_T,
              "water_density": water_density(mod_T),
              "fuel_T": fuel_T, "target": "k_eff"}
    script = generate_script(params, batches=batches, inactive=inactive, particles=particles)
    tmp = _resolve_work_dir() / "_sweep_fuelT.py"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(script, encoding="utf-8")
    from openmc_runner import RemoteOpenMC
    with RemoteOpenMC() as r:
        res = r.run_script(str(tmp), timeout=timeout)
    return res, params


def _vm_precheck(timeout=30):
    """Fail fast if the VM is unreachable instead of timing out mid-sweep."""
    from openmc_runner import RemoteOpenMC
    with RemoteOpenMC() as r:
        rc, out, err = r.run("openmc --version", timeout=timeout)
    return rc, out, err


def analyze_coefficients(path, fuel=None):
    """Compute the separated Doppler coefficient dk/dfuel_T per operating point
    from a completed stencil.  Prints a table; returns the list of dicts.

    Immediate payoff of the sweep: before a 5D GP is even built, a central
    difference over the fuel_T stencil at each (e, p, mod_T) gives the Doppler
    coefficient in isolation (moderator density fixed by construction).
    """
    if not path.exists():
        print("no results yet:", path)
        return []
    from collections import defaultdict
    groups = defaultdict(dict)   # (fuel,e,p,mod_T) -> {fuel_T: (k, k_std)}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if d.get("status") != "ok" or d.get("k_eff") is None:
            continue
        f = d.get("fuel", "UO2")
        if fuel is not None and f != fuel:
            continue
        mod_T = d.get("moderator_T", d.get("temp_K"))
        key = (f, round(d["enrichment"], 4), round(d["pitch_cm"], 3), round(mod_T, 0))
        groups[key][round(d["fuel_T"], 0)] = (d["k_eff"], d.get("k_std"))
    rows = []
    for (f, e, p, mod_T), pts in sorted(groups.items()):
        fts = sorted(pts)
        if len(fts) < 2:
            continue
        lo, hi = fts[0], fts[-1]
        k_lo, s_lo = pts[lo]
        k_hi, s_hi = pts[hi]
        dT = hi - lo
        if dT == 0:
            continue
        dkdT = (k_hi - k_lo) / dT * 1e5              # pcm/K
        sig = ((s_lo or 0) ** 2 + (s_hi or 0) ** 2) ** 0.5 / dT * 1e5
        rows.append({"fuel": f, "enrichment": e, "pitch_cm": p,
                     "moderator_T": mod_T, "dk_dfuel_T_pcmK": round(dkdT, 2),
                     "sigma_pcmK": round(sig, 2),
                     "n_points": len(fts), "fuel_T_range": [lo, hi]})
    print("\n=== Doppler coefficient dk/d(fuel_T)  [moderator fixed] ===")
    print("%-5s %-7s %-6s %-7s %-12s %-10s %-5s" %
          ("fuel", "enrich", "pitch", "mod_T", "dk/dfuelT", "sigma", "n"))
    for r in rows:
        print("%-5s %-7.4f %-6.2f %-7.0f %-12.2f %-10.2f %-5d" %
              (r["fuel"], r["enrichment"], r["pitch_cm"], r["moderator_T"],
               r["dk_dfuel_T_pcmK"], r["sigma_pcmK"], r["n_points"]))
    print("(negative = Doppler broadening lowers k as fuel heats; expected ~-2 to -5 pcm/K for UO2)\n")
    return rows


def main():
    ap = argparse.ArgumentParser(
        description="Doppler-probe fuel_T sweep (fuel_T != moderator_T)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan + a sample script, no VM calls")
    ap.add_argument("--max-runs", type=int, default=0,
                    help="stop after N new points (0 = all)")
    ap.add_argument("--batches", type=int, default=200)
    ap.add_argument("--inactive", type=int, default=30)
    ap.add_argument("--particles", type=int, default=100000)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--out", type=str, default=str(OUT))
    ap.add_argument("--fuel", type=str, default="UO2", choices=["UO2", "MOX"])
    ap.add_argument("--offsets", type=str, default=None,
                    help="comma-separated fuel_T offsets in K (default: -100,-50,0,50,100)")
    ap.add_argument("--redo", action="store_true",
                    help="re-run points even if already present (old records dropped first)")
    ap.add_argument("--analyze", action="store_true",
                    help="only analyze existing results (compute dk/d(fuel_T)), no VM calls")
    args = ap.parse_args()

    outp = Path(args.out)

    if args.analyze:
        analyze_coefficients(outp, fuel=args.fuel)
        return

    offsets = None
    if args.offsets:
        offsets = [float(x) for x in args.offsets.split(",")]

    fuel_mode = args.fuel
    plan = list(probe_points(offsets))
    n_plan = len(plan)

    fd = _acquire_lock(LOCK)
    if fd is None:
        print("另一个 fuel_T_sweep 进程正在运行 (lock: %s)，退出。" % LOCK)
        sys.exit(1)

    print("fuel_T Doppler-probe sweep")
    print("fuel: %s | offsets: %s | operating points: %d | total points: %d" %
          (fuel_mode, offsets or FUEL_T_OFFSETS, len(OPERATING_POINTS), n_plan))
    print("output: %s" % outp)

    if args.dry_run:
        print("\n--dry-run: plan (enrichment, pitch, mod_T, fuel_T):")
        for e, p, mod_T, ft in plan:
            mark = "  (diagonal)" if abs(ft - mod_T) < 1e-9 else ""
            print("  e=%.3f p=%.2f mod_T=%.0f fuel_T=%.0f%s" % (e, p, mod_T, ft, mark))
        e0, p0, mod_T0, ft0 = plan[0]
        sample = {"fuel": fuel_mode, "enrichment": e0, "moderator": "H2O",
                  "pitch_cm": p0, "temp_K": mod_T0,
                  "water_density": water_density(mod_T0), "fuel_T": ft0, "target": "k_eff"}
        print("\n--- sample script (first 600 chars) ---")
        print(generate_script(sample, batches=args.batches, inactive=args.inactive,
                              particles=args.particles)[:600], "...")
        return

    rc, out, err = _vm_precheck(timeout=30)
    if rc != 0:
        print("VM 连接失败 (rc=%d).\n%s\n%s" % (rc, out, err))
        print("请检查 openmc_runner.py 的 host/port/凭据 与网络/代理。")
        sys.exit(1)
    ver = out.strip().splitlines()[-1] if out.strip() else "connected"
    print("VM OK: %s" % ver)

    if args.redo:
        drop = set()
        for e, p, mod_T, ft in plan:
            drop.add((fuel_mode, round(e, 4), round(p, 3), round(mod_T, 0), round(ft, 0)))
        removed = _rewrite_without(outp, drop)
        if removed:
            print("--redo: dropped %d old records for re-run points." % removed)

    done, n_existing = _done_set(outp, fuel=fuel_mode)
    print("existing ok records: %d | already-done stencil points: %d" % (n_existing, len(done)))

    n_new, n_fail = 0, 0
    for e, p, mod_T, ft in plan:
        key = (fuel_mode, round(e, 4), round(p, 3), round(mod_T, 0), round(ft, 0))
        if key in done:
            continue
        if args.max_runs and n_new >= args.max_runs:
            print("reached --max-runs %d, stopping (resumable)." % args.max_runs)
            break
        n_new += 1
        diag = "diagonal" if abs(ft - mod_T) < 1e-9 else "Doppler"
        print("[%d] e=%.3f p=%.2f mod_T=%.0f fuel_T=%.0f (%s) ..." %
              (n_new, e, p, mod_T, ft, diag), flush=True)
        rec = {"fuel": fuel_mode, "enrichment": e, "pitch_cm": p,
               "moderator_T": mod_T, "temp_K": mod_T, "fuel_T": ft,
               "water_density": water_density(mod_T),
               "batches": args.batches, "particles": args.particles,
               "status": "pending"}
        try:
            res, params = run_point(e, p, mod_T, ft, args.batches, args.particles,
                                    args.inactive, args.timeout, fuel=fuel_mode)
            k, ks, rt = _parse_k(res)
            if k is not None:
                rec.update({"k_eff": k, "k_std": ks, "runtime_s": rt, "status": "ok"})
                done.add(key)
                print("    -> k=%.6f +/- %.6f (%.0fs)" % (k, ks, rt or 0))
            else:
                rec["status"] = "error"
                rec["error"] = (res.get("stderr", "") or res.get("stdout", ""))[-300:]
                n_fail += 1
                print("    -> FAILED (no k parsed)")
        except Exception as ex:
            rec["status"] = "error"
            rec["error"] = str(ex)[:300]
            n_fail += 1
            print("    -> EXCEPTION: %s" % ex)
        with open(outp, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print("\ndone: %d new ok, %d failed, %d skipped." %
          (n_new - n_fail, n_fail, n_plan - n_new))
    analyze_coefficients(outp, fuel=fuel_mode)
    print("ingest into the case library:  python build_case_library.py")
    print("(fuel_T column feeds the future 5D GP -> separated Doppler/MTC in feedback.py)")


if __name__ == "__main__":
    main()
