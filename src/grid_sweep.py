""""
Generates a dense parameter grid (富集度步长0.5%, 栅距步长0.05cm, 温度步长50K)
and runs each point at production statistics (batches=200, particles=100000),
appending real k-eff results to grid_results.jsonl. The denser grid both lowers
statistical uncertainty (<50pcm vs the demo 128-179pcm) and supplies the=
bracketing points that make case_library_tolerance interpolation pass the
<100pcm gate in regions the sparse 3-scan grid cannot (notably the nonlinear
temperature axis and the under-moderated pitch region).

Resumable: points already present in grid_results.jsonl are skipped, so the
sweep can be run in chunks / interrupted and resumed. Rebuild the library
afterwards with `python build_case_library.py`.

Usage (on a host with paramiko + VM reachability):
  python grid_sweep.py --dry-run            # print the plan, no VM calls
  python grid_sweep.py                      # run the full dense grid
  python grid_sweep.py --max-runs 50        # chunked overnight run
  python grid_sweep.py --batches 200 --particles 100000
Output: <root>/work/remote/grid_results.jsonl  (one JSON line per point)
"""
import sys, os, json, time, argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent   # src/
ROOT = HERE.parent                        # project root
sys.path.insert(0, str(HERE))             # sibling imports
# paramiko (vendored deps): work/pydeps may sit at root or one level up.
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break


def _resolve_work_dir():
    """Find the VM working dir (holds openmc_runner.py + grid_results.jsonl).

    The real working dir lives at the workspace root (parent of this package).
    Walk up from this file and return the first <ancestor>/work/remote that
    contains openmc_runner.py; fall back to <package_parent>/work/remote.
    Keeps grid_sweep (writer) and build_case_library (reader) on the SAME file.
    """
    here = Path(__file__).resolve().parent
    wr = here.parent / "work" / "remote"
    wr.mkdir(parents=True, exist_ok=True)
    return wr


from script_generator import generate_script
from param_parser import water_density

# ---- dense grid (P0 spec: 富集度步长0.5%, 温度步长50K) ------------------
ENRICHMENTS = [0.02, 0.025, 0.03, 0.035, 0.04, 0.045, 0.05]          # 7 pts, 0.5% step
PITCHES = [1.10, 1.15, 1.20, 1.25, 1.26, 1.30, 1.35, 1.40]           # 8 pts, 0.05 step + canonical 1.26
TEMPS = [300, 350, 400, 450, 500, 550, 600, 650, 700]                 # 9 pts, 50K step

# ---- MOX verification points (first material extension) -----------------
# Only enough to validate dispatch/interpolation/ingest routing for MOX; a full
# MOX surface (weapons-grade, dense grid) is deferred. All reactor-grade Pu,
# H2O-moderated, square pin-cell. Pu fraction here is the MOX "enrichment".
# (pu_frac, pitch, temp): 5/7/9% bracket the Pu axis at fixed P/T; 6% is the
# off-grid feedback point; 10% probes the upper range.
MOX_VERIFY_POINTS = [
    (0.05, 1.26, 600), (0.07, 1.26, 600), (0.09, 1.26, 600),  # Pu-axis bracket
    (0.06, 1.26, 600),                                         # off-grid (feedback)
    (0.07, 1.30, 600), (0.07, 1.26, 500),                      # pitch/temp probes
]

OUT = _resolve_work_dir() / "grid_results.jsonl"
LOCK = _resolve_work_dir() / "grid_results.lock"



# ---- single-process serialization (隐患2: 防并发重复跑) -----------------
try:
    import msvcrt
    def _lock_fd(fd):
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
except (ImportError, AttributeError):
    import fcntl
    def _lock_fd(fd):
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _acquire_lock(lockpath):
    """Exclusive lock so only one sweep process runs at a time. Returns fd or None.

    The fd is held until process exit (lock auto-released then, even on crash).
    """
    lockpath.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lockpath), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        _lock_fd(fd)
    except OSError:
        os.close(fd)
        return None
    return fd


def grid_points():
    """Yield (enrichment, pitch_cm, temp_K) over the dense grid."""
    for e in ENRICHMENTS:
        for p in PITCHES:
            for t in TEMPS:
                yield e, p, t


def _done_set(path, fuel=None):
    """Set of (fuel, round(e,4), round(p,3), round(t,0)) already in the jsonl.

    fuel=None returns entries for all fuels; pass a fuel to filter. Old records
    without a fuel field are treated as UO2 (backward compat), so UO2 and MOX
    points with identical (e, p, t) never collide (隐患1).
    """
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
            done.add((f, round(d["enrichment"], 4), round(d["pitch_cm"], 3), round(d["temp_K"], 0)))
    return done, n


def _parse_k(res):
    if "data" in res and "k_eff" in res["data"]:
        d = res["data"]
        return d["k_eff"], d["k_std"], d.get("runtime_s")
    out = res.get("stdout", "")
    import re
    m = re.search(r"RESULT_BEGIN\s*(\{.*?\})\s*RESULT_END", out, re.S)
    if m:
        d = json.loads(m.group(1))
        return d["k_eff"], d["k_std"], d.get("runtime_s")
    return None, None, None


def run_point(e, p, t, batches, particles, inactive, timeout, fuel="UO2"):
    """Generate, upload, run one point on the VM; return result dict."""
    params = {"fuel": fuel, "enrichment": e, "moderator": "H2O",
              "pitch_cm": p, "temp_K": t, "water_density": water_density(t),
              "target": "k_eff"}
    script = generate_script(params, batches=batches, inactive=inactive, particles=particles)
    tmp = _resolve_work_dir() / "_sweep_pin.py"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(script, encoding="utf-8")
    from openmc_runner import RemoteOpenMC   # lazy: only needed when actually running
    with RemoteOpenMC() as r:
        res = r.run_script(str(tmp), timeout=timeout)
    return res, params



def _vm_precheck(timeout=30):
    """Fail fast if the VM is unreachable (隐患3) instead of timing out mid-sweep."""
    from openmc_runner import RemoteOpenMC
    with RemoteOpenMC() as r:
        rc, out, err = r.run("openmc --version", timeout=timeout)
    return rc, out, err


def _rewrite_without(outp, drop_keys):
    """Remove lines whose (fuel, e, p, t) is in drop_keys; rewrite in place.

    Used by --force so re-runs replace (not duplicate) old records.
    """
    if not outp.exists():
        return 0
    kept = []
    removed = 0
    for line in outp.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            k = (d.get("fuel", "UO2"), round(d.get("enrichment", 0), 4),
                 round(d.get("pitch_cm", 0), 3), round(d.get("temp_K", 0), 0))
        except Exception:
            kept.append(line); continue
        if k in drop_keys:
            removed += 1
        else:
            kept.append(line)
    outp.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return removed

def main():
    ap = argparse.ArgumentParser(description="P0 扩网格: dense production grid sweep on the OpenMC VM")
    ap.add_argument("--dry-run", action="store_true", help="print the grid plan and a sample script, no VM calls")
    ap.add_argument("--batches", type=int, default=200)
    ap.add_argument("--particles", type=int, default=100000)
    ap.add_argument("--inactive", type=int, default=50)
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("--max-runs", type=int, default=0, help="stop after N new runs (0 = no limit)")
    ap.add_argument("--out", type=str, default=str(OUT))
    ap.add_argument("--mox", action="store_true",
                    help="sweep MOX verification points instead of the UO2 grid")
    ap.add_argument("--force", action="store_true",
                    help="re-run all selected points (ignore already-done); "
                         "old records for those exact points are dropped from the output")
    args = ap.parse_args()

    outp = Path(args.out)
    fuel_mode = "MOX" if args.mox else "UO2"
    if args.mox:
        pts = MOX_VERIFY_POINTS
        print(f"=== MOX verification points: {len(pts)} reactor-grade Pu pts ===")
    else:
        pts = list(grid_points())
        print(f"=== 扩网格 dense grid: {len(ENRICHMENTS)} enrich x {len(PITCHES)} pitch "
              f"x {len(TEMPS)} temp = {len(pts)} points ===")
    print(f"production stats: batches={args.batches} inactive={args.inactive} "
          f"particles={args.particles} (target std < 50pcm)")
    print(f"output: {outp}")

    if args.dry_run:
        done, n = _done_set(outp, fuel=fuel_mode)
        if args.force:
            todo = list(pts)
            print(f"--force: will re-run all {len(todo)} {fuel_mode} points "
                  f"(ignoring {len(done)} already-done)")
        else:
            todo = [pt for pt in pts
                    if (fuel_mode, round(pt[0], 4), round(pt[1], 3), round(pt[2], 0)) not in done]
            print(f"already done ({fuel_mode}): {len(done)}  remaining: {len(todo)}")
        # show a sample generated script for the first remaining point
        e, p, t = todo[0] if todo else pts[0]
        params = {"fuel": fuel_mode, "enrichment": e, "moderator": "H2O",
                  "pitch_cm": p, "temp_K": t, "water_density": water_density(t), "target": "k_eff"}
        print(f"\n--- sample script for e={e} pitch={p} temp={t} ---")
        print(generate_script(params, batches=args.batches, inactive=args.inactive, particles=args.particles)[:600], "...")
        return

    # 隐患2: 单进程串行化 — 同一时刻只允许一个 sweep 写同一个文件
    lockfd = _acquire_lock(LOCK)
    if lockfd is None:
        print(f"另一个 grid_sweep 进程正在运行 (lock={LOCK})。请等它结束; 若是残留, 删除该 lock 文件。")
        return

    # 隐患3: VM 连通性预检 — 提前失败而非 sweep 中途超时
    try:
        rc, out, err = _vm_precheck(timeout=30)
        if rc != 0:
            print(f"VM 可达但 openmc --version 失败 (rc={rc}): {err.strip()[:200]}")
            return
        ver = out.strip().splitlines()[-1] if out.strip() else "connected"
        print(f"VM OK: {ver}")
    except Exception as ex:
        print(f"VM 连接失败: {ex}\n请检查 openmc_runner.py 的 host/port/凭据 与网络/代理。")
        return

    if args.force:
        drop = {(fuel_mode, round(e, 4), round(p, 3), round(t, 0)) for e, p, t in pts}
        removed = _rewrite_without(outp, drop)
        print(f"--force: removed {removed} old {fuel_mode} record(s); re-running {len(pts)} point(s)")
    done, n_existing = _done_set(outp, fuel=fuel_mode)
    idx = n_existing
    new_runs = 0
    t0 = time.time()
    for e, p, t in pts:
        key = (fuel_mode, round(e, 4), round(p, 3), round(t, 0))
        if key in done:
            continue
        if args.max_runs and new_runs >= args.max_runs:
            print(f"reached --max-runs {args.max_runs}, stopping (resumable).")
            break
        tag = "mox_verify" if args.mox else "grid3d"
        rec = {"idx": idx, "tag": tag, "fuel": fuel_mode, "enrichment": e, "pitch_cm": p, "temp_K": t,
               "water_density_gcm3": water_density(t), "batches": args.batches,
               "particles": args.particles, "status": "pending"}
        try:
            res, params = run_point(e, p, t, args.batches, args.particles, args.inactive, args.timeout, fuel=fuel_mode)
            k, ks, rt = _parse_k(res)
            if k is None:
                rec["status"] = "error"
                rec["stderr"] = "\n".join(res.get("stderr", "").splitlines()[-3:])
                print(f"[{idx}] e={e} p={p} t={t} ERROR")
            else:
                rec.update({"k_eff": k, "k_std": ks, "runtime_s": rt, "status": "ok"})
                done.add(key)
                print(f"[{idx}] e={e} p={p} t={t} -> k={k:.5f} ±{ks:.5f} ({rt:.0f}s) "
                      f"elapsed={time.time()-t0:.0f}s")
        except Exception as ex:
            rec["status"] = "error"
            rec["stderr"] = str(ex)
            print(f"[{idx}] e={e} p={p} t={t} EXCEPTION: {ex}")
        with open(outp, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        idx += 1
        new_runs += 1
    print(f"=== done: {new_runs} new runs, total lines now {idx} ===")
    print("rebuild the library:  python build_case_library.py")


if __name__ == "__main__":
    main()
