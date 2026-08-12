# -*- coding: utf-8 -*-
"""Enrichment-axis M2 data sweep: supplement the 52-point M2 GP with the
missing enrichment levels so the finite-lattice route stops refusing service.

Why this sweep
--------------
The M2 GP (m2_surrogate.py) has only 2 enrichment levels (0.025, 0.045), so its
posterior sigma on the enrichment axis is large; propagated to k_eff the
combined sigma (~200 pcm) exceeds FINITE_GATE_PCM=150 and the finite route
refuses service -> VM fallback.  Fixing this is pure data: add enrichment
levels so the GP resolves that dimension.  Radial needs no new data -- M2
isotropy is already verified (M2_anisotropy_report.md, anisotropy ratio
0.98-0.995, <1 sigma), so the axial GP is reused for radial leakage.

Design
------
Each point runs TWO OpenMC cases at identical material (infinite for k_inf,
finite-height for k_eff), then back-computes:

    M2_eff = (k_inf/k_eff - 1) / B2,   B2 = (pi/H)^2   (axial buckling)
    M2_eff_std propagated from k_inf_std and k_eff_std (first order).

This mirrors how the existing 52 m2_results.jsonl points were made, so the new
points ingest cleanly alongside them.

Enrichment: 7 levels (0.02-0.05) at the canonical geometry (pitch 1.26, 600 K,
H in {100,200,300}).  The 0.025 and 0.045 levels at some H/T already exist and
are skipped by the resumable logic; the genuinely new points are the 5 missing
enrichment levels.

Output: <root>/work/remote/m2_enrich_results.jsonl  (one JSON line per point)
After running: append/merge into m2_results.jsonl and rebuild the M2 cache
(python -c "from m2_surrogate import GPM2Model; GPM2Model().train(force=True)").

Run on a host with paramiko + VM reachability:
  python m2_sweep.py --dry-run            # print the plan, no VM calls
  python m2_sweep.py                      # run all new points
  python m2_sweep.py --max-runs 10        # chunked run
  python m2_sweep.py --batches 200 --particles 100000

Resumable: points already present (status=ok, same key) in the output are
skipped, so the sweep can be interrupted and resumed.
"""
import sys, os, json, math, time, argparse, re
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

OUT = _resolve_work_dir() / "m2_enrich_results.jsonl"
LOCK = _resolve_work_dir() / "m2_sweep.lock"

PCM = 1e5
CYL = math.pi  # axial buckling uses pi/H; kept distinct from radial 2.4048


# ---- enrichment-axis expansion -----------------------------------------
# 7 enrichment levels at the canonical PWR geometry.  pitch=1.26, T=600, and
# three axial heights spanning the existing range (100/200/300 cm).  The 0.025
# and 0.045 levels partially exist in the 52-point set and are auto-skipped;
# the 5 missing levels (0.02/0.03/0.035/0.04/0.05) are the genuinely new data.
ENRICHMENTS = [0.020, 0.025, 0.030, 0.035, 0.040, 0.045, 0.050]
PITCH = 1.26
TEMP_K = 600
HEIGHTS = [100, 200, 300]   # axial; radial reuses this GP (isotropy verified)


# ---- single-process serialization (mirror fuel_T_sweep) ----------------
try:
    import msvcrt
    def _lock_fd(fd):
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
except (ImportError, AttributeError):
    import fcntl
    def _lock_fd(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _acquire_lock(lockpath):
    lockpath.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lockpath), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _lock_fd(fd)
    except OSError:
        os.close(fd)
        return None
    return fd


def sweep_points():
    """Yield (enrichment, pitch, temp_K, height_cm)."""
    for e in ENRICHMENTS:
        for h in HEIGHTS:
            yield e, PITCH, TEMP_K, h


def _done_set(path, fuel="UO2"):
    """Set of (fuel, e, p, t, h) already completed.

    Checks BOTH the sweep output AND the existing m2_results.jsonl so points
    already in the 52-point library are not re-run (avoids ~3h of duplicate
    VM time).  Returns (done_set, n_in_output).
    """
    done = set()
    candidates = [path]
    # also check the main M2 library so existing 0.025/0.045 points are skipped
    lib = path.parent / "m2_results.jsonl"
    if lib != path and lib.exists():
        candidates.append(lib)
    n = 0
    for cpath in candidates:
        if not cpath.exists():
            continue
        for line in cpath.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            if cpath == path:
                n += 1
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("status") == "ok" and d.get("M2_eff") is not None:
                f = d.get("fuel", "UO2")
                if fuel is not None and f != fuel:
                    continue
                if d.get("height_cm") is None:
                    continue
                done.add((f, round(d["enrichment"], 4), round(d["pitch_cm"], 3),
                          round(d["temp_K"], 0), round(d["height_cm"], 0)))
    return done, n


def _rewrite_without(outp, drop_keys):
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
        k = (f, round(d["enrichment"], 4), round(d["pitch_cm"], 3),
             round(d["temp_K"], 0), round(d["height_cm"], 0))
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
    out = res.get("stdout", "")
    m = re.search(r"RESULT_BEGIN\s*(\{.*?\})\s*RESULT_END", out, re.S)
    if m:
        d = json.loads(m.group(1))
        return d["k_eff"], d["k_std"], d.get("runtime_s")
    return None, None, None


def _run_one(params, batches, particles, inactive, timeout, label):
    """Generate, upload, run one OpenMC case; return (k, k_std, runtime_s) or None."""
    # height/radius are passed as explicit kwargs (generate_script signature),
    # not read from the params dict, so the finite-geometry branch is taken.
    kw = {}
    if params.get("height_cm") is not None:
        kw["height_cm"] = params["height_cm"]
    if params.get("radius_cm") is not None:
        kw["radius_cm"] = params["radius_cm"]
    script = generate_script(params, batches=batches, inactive=inactive,
                             particles=particles, **kw)
    tmp = _resolve_work_dir() / ("_m2_%s.py" % label)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(script, encoding="utf-8")
    from openmc_runner import RemoteOpenMC
    with RemoteOpenMC() as r:
        res = r.run_script(str(tmp), timeout=timeout)
    k, ks, rt = _parse_k(res)
    if k is None:
        return None, None, None, res
    return k, ks, rt, res


def run_point(e, p, t, h, batches, particles, inactive, timeout, fuel="UO2"):
    """Run infinite (k_inf) + finite (k_eff) pair, back-compute M2_eff.

    Returns (record_dict, params_inf, params_fin).
    """
    rho = water_density(t)
    base = {"fuel": fuel, "enrichment": e, "moderator": "H2O",
            "pitch_cm": p, "temp_K": t, "water_density": rho, "target": "k_eff"}
    # infinite lattice: no height/radius -> reflective all faces
    pinf = dict(base)
    # finite lattice: axial leakage, vacuum Z-planes
    pfin = dict(base); pfin["height_cm"] = float(h)

    k_inf, k_inf_std, rt_inf, res_inf = _run_one(
        pinf, batches, particles, inactive, timeout, label="inf")
    k_eff, k_eff_std, rt_fin, res_fin = _run_one(
        pfin, batches, particles, inactive, timeout, label="fin")
    if k_inf is None or k_eff is None:
        return None, pinf, pfin

    B2 = (math.pi / float(h)) ** 2
    M2 = (k_inf / k_eff - 1.0) / B2
    # first-order uncertainty propagation:
    #   dM2/dk_inf = 1/(k_eff*B2),  dM2/dk_eff = -k_inf/(k_eff^2*B2)
    sM2 = math.sqrt((k_inf_std / (k_eff * B2)) ** 2
                    + (k_inf * k_eff_std / (k_eff ** 2 * B2)) ** 2)
    P = k_eff / k_inf
    rec = {
        "label": "enrich_sweep_e%.3f_H%d" % (e, h),
        "fuel": fuel, "enrichment": e, "pitch_cm": p, "temp_K": t,
        "water_density": rho, "height_cm": h, "B2": B2,
        "k_inf": round(k_inf, 6), "k_inf_std": k_inf_std,
        "k_eff": round(k_eff, 6), "k_std": k_eff_std,
        "M2_eff": M2, "M2_eff_std": sM2, "P_nonleak": P,
        "runtime_inf_s": rt_inf, "runtime_fin_s": rt_fin,
        "batches": batches, "particles": particles, "status": "ok",
    }
    return rec, pinf, pfin


def _vm_precheck(timeout=30):
    from openmc_runner import RemoteOpenMC
    with RemoteOpenMC() as r:
        rc, out, err = r.run("openmc --version", timeout=timeout)
    return rc, out, err


def main():
    ap = argparse.ArgumentParser(
        description="M2 enrichment-axis sweep (infinite+finite pair per point)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan, no VM calls")
    ap.add_argument("--max-runs", type=int, default=0,
                    help="stop after N new points (0 = all)")
    ap.add_argument("--batches", type=int, default=200)
    ap.add_argument("--inactive", type=int, default=20)
    ap.add_argument("--particles", type=int, default=100000)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--out", type=str, default=str(OUT))
    ap.add_argument("--fuel", type=str, default="UO2", choices=["UO2", "MOX"])
    ap.add_argument("--redo", action="store_true",
                    help="re-run points even if already present")
    args = ap.parse_args()

    outp = Path(args.out)
    fuel_mode = args.fuel
    plan = list(sweep_points())
    n_plan = len(plan)

    fd = _acquire_lock(LOCK)
    if fd is None:
        print("另一个 m2_sweep 进程正在运行 (lock: %s)，退出。" % LOCK)
        sys.exit(1)

    print("M2 enrichment-axis sweep")
    print("fuel: %s | enrichments: %s | heights: %s | pitch: %.2f T: %.0f" %
          (fuel_mode, ENRICHMENTS, HEIGHTS, PITCH, TEMP_K))
    print("total points: %d (each = 2 OpenMC runs: infinite + finite)" % n_plan)
    print("output: %s" % outp)

    if args.dry_run:
        print("\n--dry-run: plan (enrichment, pitch, temp_K, height):")
        for e, p, t, h in plan:
            print("  e=%.3f p=%.2f T=%.0f H=%d" % (e, p, t, h))
        # show a sample finite script header
        e0, p0, t0, h0 = plan[0]
        sample = {"fuel": fuel_mode, "enrichment": e0, "moderator": "H2O",
                  "pitch_cm": p0, "temp_K": t0,
                  "water_density": water_density(t0), "height_cm": float(h0),
                  "target": "k_eff"}
        print("\n--- sample finite-height script (first 500 chars) ---")
        print(generate_script(sample, batches=args.batches,
              inactive=args.inactive, particles=args.particles)[:500], "...")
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
        for e, p, t, h in plan:
            drop.add((fuel_mode, round(e, 4), round(p, 3), round(t, 0), round(h, 0)))
        removed = _rewrite_without(outp, drop)
        if removed:
            print("--redo: dropped %d old records for re-run points." % removed)

    done, n_existing = _done_set(outp, fuel=fuel_mode)
    print("existing ok records: %d | already-done points: %d" % (n_existing, len(done)))

    n_new, n_fail = 0, 0
    for e, p, t, h in plan:
        key = (fuel_mode, round(e, 4), round(p, 3), round(t, 0), round(h, 0))
        if key in done:
            continue
        if args.max_runs and n_new >= args.max_runs:
            print("reached --max-runs %d, stopping (resumable)." % args.max_runs)
            break
        n_new += 1
        print("[%d] e=%.3f p=%.2f T=%.0f H=%d ... (2 runs)" %
              (n_new, e, p, t, h), flush=True)
        rec_pending = {"fuel": fuel_mode, "enrichment": e, "pitch_cm": p,
                       "temp_K": t, "height_cm": h, "status": "pending"}
        try:
            rec, pinf, pfin = run_point(e, p, t, h, args.batches, args.particles,
                                        args.inactive, args.timeout, fuel=fuel_mode)
            if rec is not None:
                done.add(key)
                print("    -> k_inf=%.6f k_eff=%.6f M2=%.3f+-%.3f P=%.5f" % (
                    rec["k_inf"], rec["k_eff"], rec["M2_eff"],
                    rec["M2_eff_std"], rec["P_nonleak"]))
            else:
                rec_pending["status"] = "error"
                rec_pending["error"] = "k_inf or k_eff not parsed"
                n_fail += 1
                print("    -> FAILED (no k parsed)")
                rec = rec_pending
        except Exception as ex:
            rec_pending["status"] = "error"
            rec_pending["error"] = str(ex)[:300]
            n_fail += 1
            print("    -> EXCEPTION: %s" % ex)
            rec = rec_pending
        with open(outp, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print("\ndone: %d new ok, %d failed, %d skipped." %
          (n_new - n_fail, n_fail, n_plan - n_new))
    print("\nnext steps:")
    print("  1. merge into m2_results.jsonl:")
    print("     cat %s >> ../work/remote/m2_results.jsonl" % outp.name)
    print("  2. rebuild M2 GP cache:")
    print('     python -c "from m2_surrogate import GPM2Model; GPM2Model().train(force=True)"')
    print("  3. verify finite route serves (sigma < 150 pcm):")
    print('     python feedback.py "<query with height>" --json')


if __name__ == "__main__":
    main()
