# -*- coding: utf-8 -*-
"""OpenMC Smart Simulator — Web frontend (Flask).

Provides:
  GET  /            -> single-page UI
  POST /api/parse   -> parse + physical-bound validation + config image (instant)
  POST /api/run     -> SSE stream: validation gate, image gen, pipeline run,
                       live console output, final structured result

Both endpoints accept an optional `overrides` dict of structured params
(benchmark / advanced-panel input) that is layered on top of the NL parse,
so exact benchmark cases (e.g. ICSBEP Hcf003) can be run without relying on
regex extraction.

Input interception (错误输入拦截):
  - server-side hard gate via param_parser.validate() (physical bounds)
  - empty / overlong query rejected before any pipeline work
"""
import os
import sys
import json
import queue
import subprocess
import threading
from pathlib import Path

from flask import Flask, request, jsonify, Response, render_template, send_from_directory

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
WEB = Path(__file__).resolve().parent
IMG_DIR = WEB / "static" / "images"
IMG_DIR.mkdir(parents=True, exist_ok=True)
PIPELINE = SRC / "pipeline.py"
PY = sys.executable

sys.path.insert(0, str(SRC))
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break

from param_parser import (parse as parse_params, validate,
                          water_density, moderator_density,
                          unsupported_config_for)
from pipeline import _build_derived_params
from config_visualizer import visualize as render_image
import hashlib
import re

# Engineering-usable CAD export (STL / SCAD / DXF) lives in model/cad_generator.py.
# SRC is already on sys.path above, so cad_generator's `from script_generator
# import _assembly_pin_map` resolves and the assembly pin map (guide tubes /
# control rods / poison) is honoured in the exported geometry.
MODEL_DIR = ROOT / "model"
sys.path.insert(0, str(MODEL_DIR))
import cad_generator as cad_gen
from script_generator import generate_script as gen_openmc_script

app = Flask(__name__, template_folder=str(WEB / "templates"),
            static_folder=str(WEB / "static"))
app.config["JSON_AS_ASCII"] = False


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
_FLOAT_KEYS = {"enrichment", "pitch_cm", "temp_K", "height_cm", "radius_cm",
    "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm", "d2o_fraction",
    "reflector_thickness_cm", "fuel_density", "burnup_GWd_t",
    "boron_ppm", "pressure_MPa", "clad_density", "fuel_td_pct",
    "gd2o3_wt_pct", "guide_tube_inner_cm", "guide_tube_outer_cm",
    "moderator_density_explicit"}
_INT_KEYS = {"n_pins", "lattice_size", "n_guide_tubes",
    "n_measurement_tubes", "n_control_rods", "n_burnable_poison"}
_STR_KEYS = {"fuel", "moderator", "clad_material", "geometry_type",
    "lattice_type", "reflector_material", "control_rod_material"}


def _apply_overrides(params, overrides):
    """Layer structured user params on top of parsed params, recompute derived
    densities, and re-validate. Empty/None values are skipped."""
    if not overrides:
        return params
    for k, v in overrides.items():
        if v is None or v == "":
            continue
        try:
            if k in _FLOAT_KEYS:
                params[k] = float(v)
            elif k in _INT_KEYS:
                params[k] = int(v)
            elif k == "reflector_sides":
                if isinstance(v, str):
                    params[k] = [x.strip() for x in v.split(",") if x.strip()]
                else:
                    params[k] = list(v)
            elif k in _STR_KEYS:
                params[k] = str(v)
        except (ValueError, TypeError):
            continue
    t = params.get("temp_K")
    if t is not None:
        params["water_density"] = water_density(t)
        mod = params.get("moderator", "H2O")
        params["moderator_density"] = moderator_density(mod, t)
        if mod == "mixed" and params.get("d2o_fraction") is not None:
            f = params["d2o_fraction"]
            params["moderator_density"] = round(
                water_density(t) * (1 - f) + moderator_density("D2O", t) * f, 3)
    # An explicitly-stated moderator/water density wins over the temp table.
    if params.get("moderator_density_explicit") is not None:
        params["water_density"] = params["moderator_density_explicit"]
        params["moderator_density"] = params["moderator_density_explicit"]
    keys = ["enrichment", "pitch_cm", "temp_K"]
    got = sum(1 for k in keys if params.get(k) is not None)
    params["parse_confidence"] = "high" if got == 3 else ("medium" if got == 2 else "low")
    params["missing"] = [k for k in keys if params.get(k) is None]
    # Re-apply lattice coercion from param_parser.parse() so structured
    # web overrides cannot leave a square N x N assembly mislabeled as hex
    # (#hex-assembly: a 17x17 PWR assembly built as a hex lattice dropped
    # guide tubes and produced k~0.7). An explicit lattice_size fixes
    # lattice_type to square and geometry to lattice; n_pins>1 also forces
    # geometry=lattice. A stale "hex" left in the form (e.g. after loading
    # an Hcf003 preset) would otherwise override the parsed square type.
    if params.get("lattice_size") is not None:
        params["lattice_type"] = "square"
        params["geometry_type"] = "lattice"
    elif params.get("n_pins") and params["n_pins"] > 1:
        if not params.get("lattice_type"):
            params["lattice_type"] = "square"
        params["geometry_type"] = "lattice"
    # Re-derive unsupported_config so the warning matches the (possibly
    # overridden) fuel/moderator, not the stale parse-time value.
    params["unsupported_config"] = unsupported_config_for(
        params.get("fuel", "UO2"), params.get("moderator", "H2O"))
    params["validation_error"] = validate(params)
    return params


def _safe_params(params):
    out = {}
    for k, v in params.items():
        if k == "defaults_used":
            out[k] = [{"param": p[0], "value": p[1]} for p in (v or [])]
        elif isinstance(v, (str, int, float, bool, list, dict)) or v is None:
            out[k] = v
    return out


def _prune_images(keep=30):
    try:
        pngs = sorted(IMG_DIR.glob("*.png"),
                      key=lambda f: f.stat().st_mtime, reverse=True)
        for f in pngs[keep:]:
            f.unlink(missing_ok=True)
    except Exception:
        pass


def _image_sig(params):
    """Stable signature over the full resolved param set: two identical
    requests share one PNG, so the second request returns the cached file
    instead of re-running matplotlib (image fixed; second request hits)."""
    try:
        blob = json.dumps(_safe_params(params), sort_keys=True,
                          ensure_ascii=False, default=str)
    except Exception:
        blob = repr(sorted((str(k), str(v)) for k, v in params.items()))
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def _gen_image(params, tag="img"):
    sig = _image_sig(params)
    fn = f"{sig}.png"
    abs_path = IMG_DIR / fn
    if abs_path.exists() and abs_path.stat().st_size > 0:
        _prune_images(30)
        return f"/static/images/{fn}", f"缓存命中 {fn}"
    try:
        render_image(params, str(abs_path))
        _prune_images(30)
        return f"/static/images/{fn}", str(abs_path)
    except Exception as ex:
        return None, f"图像生成失败: {ex}"


def _fmt_chain(audit):
    lines = ["=" * 56, "输入: " + audit.get("query", ""), "=" * 56]
    res = audit.get("result", {}) or {}
    if res.get("analysis"):
        lines += ["", res["analysis"]]
    lines += ["", "【推理链路】"]
    for s in audit.get("steps", []):
        extra = ""
        if s.get("k_eff"):
            extra = f" -> k={s['k_eff']}"
        if s.get("case_id"):
            extra = f" -> {s['case_id']}"
        if "model_err_pcm" in s:
            extra += f" (模型误差{s['model_err_pcm']}pcm)"
        conf = s.get("confidence", s.get("status", ""))
        lines.append(f"  [{s.get('step')}] {s.get('method', '')} ({conf}){extra}")
    lines += ["", "【数据来源】" + (res.get("source") or "无")]
    return lines


# --------------------------------------------------------------------------- #
# routes
# --------------------------------------------------------------------------- #
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/parse", methods=["POST"])
def api_parse():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    overrides = data.get("overrides") or {}
    if not query and not overrides:
        return jsonify({"ok": False, "error": "输入不能为空"}), 400
    if len(query) > 2000:
        return jsonify({"ok": False, "error": "输入过长（上限2000字符）"}), 400
    try:
        if query:
            # New chain: regex_extract -> merge -> derive_all -> validate
            # (same path as pipeline.main). llm_available=False keeps the
            # preview instant; inference handles underspecified fields.
            try:
                params, _psteps, _mnotes, _llm_step = _build_derived_params(
                    query, llm_available=False)
            except Exception:
                params = parse_params(query)  # old-chain safety fallback
        else:
            params = parse_params("")  # overrides-only path
    except Exception as ex:
        return jsonify({"ok": False, "error": f"解析异常: {ex}"}), 500
    params = _apply_overrides(params, overrides)

    verr = params.get("validation_error")
    if verr:
        return jsonify({"ok": False, "error": verr, "stage": "validation"}), 200

    want_image = bool(data.get("want_image"))
    img_url, img_info = (None, "已跳过构型图生成")
    if want_image:
        img_url, img_info = _gen_image(params, "preview")
    return jsonify({
        "ok": True,
        "params": _safe_params(params),
        "missing": params.get("missing", []),
        "confidence": params.get("parse_confidence"),
        "unsupported": params.get("unsupported_config", []),
        "image_url": img_url,
        "image_info": img_info,
    })


@app.route("/api/run", methods=["POST"])
def api_run():
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    force_run = bool(data.get("force_run"))
    want_image = bool(data.get("want_image"))
    overrides = data.get("overrides") or {}

    def sse(ev_type, payload):
        return ("event: " + ev_type + "\ndata: " +
                json.dumps(payload, ensure_ascii=False) + "\n\n")

    def stream():
        if not query and not overrides:
            yield sse("error", {"message": "输入不能为空"})
            return
        if len(query) > 2000:
            yield sse("error", {"message": "输入过长（上限2000字符）"})
            return

        yield sse("console", {"line": "$ 正在解析参数..."})
        try:
            if query:
                # New chain (regex+merge+derive) = same path as /api/parse,
                # so the run preview matches parse preview (filled-tube
                # r_fuel inference, hex/square lattice). Old parse() left
                # r_fuel=None and let dropdown defaults clobber clad/lattice.
                params, _ps, _mn, _ls = _build_derived_params(
                    query, llm_available=False)
            else:
                params = parse_params("")  # overrides-only path
        except Exception as ex:
            yield sse("error", {"message": f"解析异常: {ex}"})
            return
        params = _apply_overrides(params, overrides)
        if overrides:
            yield sse("console", {"line": "  (已应用高级参数覆盖)"})

        kv = []
        for k in ("fuel", "enrichment", "moderator", "d2o_fraction",
                  "clad_material", "clad_density", "geometry_type",
                  "lattice_type", "lattice_size", "n_pins", "n_guide_tubes",
                  "n_control_rods", "control_rod_material", "n_burnable_poison",
                  "gd2o3_wt_pct", "boron_ppm", "pressure_MPa",
                  "pitch_cm", "temp_K", "r_fuel_cm", "r_clad_in_cm",
                  "r_clad_out_cm", "fuel_density", "fuel_td_pct", "height_cm",
                  "reflector_material", "reflector_thickness_cm",
                  "water_density", "moderator_density"):
            if params.get(k) is not None:
                kv.append(f"{k}={params[k]}")
        yield sse("console", {"line": "  解析结果: " + (", ".join(kv) if kv else "(未提取到关键参数)")})
        if params.get("missing"):
            yield sse("console", {"line": "  ⚠ 缺失参数: " + ", ".join(params["missing"])})
        if params.get("unsupported_config"):
            yield sse("console", {"line": "  ⚠ 非级联构型: " + "; ".join(params["unsupported_config"]) + " → 走VM"})

        verr = params.get("validation_error")
        if verr:
            yield sse("console", {"line": f"  ✗ 参数校验失败: {verr}"})
            yield sse("error", {"message": verr, "stage": "validation"})
            return
        yield sse("console", {"line": "  ✓ 物理边界校验通过"})

        if want_image:
            yield sse("console", {"line": "$ 正在生成构型截面图..."})
            img_url, img_info = _gen_image(params, "run")
            if img_url:
                yield sse("console", {"line": f"  ✓ 构型图已生成: {img_info}"})
                yield sse("image", {"url": img_url, "path": img_info})
            else:
                yield sse("console", {"line": f"  ✗ {img_info}"})
        else:
            yield sse("console", {"line": "  (已跳过构型图生成)"})

        yield sse("console", {"line": "$ 启动级联推理管线 (OpenMC Smart Simulator)..."})
        cmd = [PY, str(PIPELINE), query or "(结构化参数)", "--json"]
        if force_run:
            cmd.append("--force-run")
        # structured overrides -> temp JSON -> --params (subprocess uses them directly)
        params_file = None
        if overrides:
            import tempfile
            fd, params_file = tempfile.mkstemp(suffix=".json", prefix="openmc_params_")
            os.close(fd)
            with open(params_file, "w", encoding="utf-8") as _pf:
                json.dump(_safe_params(params), _pf, ensure_ascii=False)
            cmd += ["--params", params_file]
            yield sse("console", {"line": "  (structured params attached: --params)"})
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"

        # Cancel file: written on client disconnect so the pipeline can kill
        # its in-flight VM OpenMC job (Windows TerminateProcess cannot run
        # signal handlers, so the file is the cross-platform cancel channel).
        # Created absent; its (re)creation IS the cancel signal. (#vm-cleanup)
        import tempfile as _tf
        _fd, cancel_file = _tf.mkstemp(suffix=".cancel", prefix="openmc_cancel_")
        os.close(_fd)
        os.unlink(cancel_file)
        env["OPENMC_CANCEL_FILE"] = cancel_file

        proc = subprocess.Popen(
            cmd, cwd=str(ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1)

        def _pump(stream, tag):
            for line in iter(stream.readline, ""):
                q.put((tag, line.rstrip("\n")))
            q.put((tag, None))

        q = queue.Queue()
        threading.Thread(target=_pump, args=(proc.stdout, "stdout"), daemon=True).start()
        threading.Thread(target=_pump, args=(proc.stderr, "stderr"), daemon=True).start()

        stdout_buf = []
        stdout_done = stderr_done = False
        rc = None
        try:
            while not (stdout_done and stderr_done):
                try:
                    tag, msg = q.get(timeout=3.0)
                except queue.Empty:
                    # SSE comment heartbeat: if the client disconnected the
                    # yield raises, jumping to finally so the pipeline (and
                    # its VM job) is stopped instead of blocking on a dead
                    # socket. (#vm-cleanup)
                    yield ": \n\n"
                    continue
                if tag == "stdout":
                    if msg is None:
                        stdout_done = True
                    else:
                        stdout_buf.append(msg + "\n")
                else:
                    if msg is None:
                        stderr_done = True
                    elif msg.strip():
                        yield sse("console", {"line": "  [stderr] " + msg, "cls": "err"})
            proc.wait()
            rc = proc.returncode

            raw = "".join(stdout_buf).strip()
            if rc != 0 and not raw:
                yield sse("console", {"line": f"  \u2717 \u7ba1\u7ebf\u9000\u51fa\u7801 {rc}\uff0c\u65e0\u8f93\u51fa"})
                yield sse("error", {"message": f"\u7ba1\u7ebf\u6267\u884c\u5931\u8d25 (\u9000\u51fa\u7801 {rc})"})
                return
            try:
                audit = json.loads(raw)
            except Exception:
                yield sse("console", {"line": "  [stdout] " + raw[:2000]})
                yield sse("error", {"message": "\u7ba1\u7ebf\u8f93\u51fa\u65e0\u6cd5\u89e3\u6790\u4e3aJSON"})
                return
            for ln in _fmt_chain(audit):
                yield sse("console", {"line": ln})
            yield sse("console", {"line": f"  \u7ba1\u7ebf\u9000\u51fa\u7801: {rc}"})
            res = audit.get("result", {}) or {}
            yield sse("result", {
                "k_eff": res.get("k_eff"), "k_std": res.get("k_std"),
                "source": res.get("source"), "analysis": res.get("analysis"),
                "ts": audit.get("ts"), "steps": audit.get("steps", []),
                "params": res.get("params")})
            yield sse("done", {"rc": rc})
        finally:
            # Client disconnected (or generator finalized) mid-stream: stop the
            # pipeline so it does not keep a VM OpenMC job alive. Write the
            # cancel file first so the pipeline self-cleans the remote task,
            # then force-kill if it does not exit promptly.
            if proc.poll() is None:
                try:
                    open(cancel_file, "w").close()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=8)
                except Exception:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                    try:
                        proc.wait(timeout=3)
                    except Exception:
                        proc.kill()
            if params_file:
                try:
                    os.unlink(params_file)
                except OSError:
                    pass
            try:
                os.unlink(cancel_file)
            except OSError:
                pass

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no",
                             "Connection": "keep-alive"})


@app.route("/static/images/<path:fn>")
def images(fn):
    return send_from_directory(str(IMG_DIR), fn)


# --------------------------------------------------------------------------- #
#  Engineering-usable CAD export (STL / SCAD / DXF)
# --------------------------------------------------------------------------- #
@app.route("/api/cad", methods=["POST"])
def api_cad():
    """Generate (cached) dimensionally-faithful CAD files for the parsed
    config and return download links.  Cached by geometry signature, so a
    second identical request returns the existing files (hit)."""
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    overrides = data.get("overrides") or {}
    if not query and not overrides:
        return jsonify({"ok": False, "error": "输入不能为空"}), 400
    if len(query) > 2000:
        return jsonify({"ok": False, "error": "输入过长（上限2000字符）"}), 400
    try:
        if query:
            params, _ps, _mn, _ls = _build_derived_params(query, llm_available=False)
        else:
            params = parse_params("")
    except Exception as ex:
        return jsonify({"ok": False, "error": "解析异常: %s" % ex}), 500
    params = _apply_overrides(params, overrides)
    verr = params.get("validation_error")
    if verr:
        return jsonify({"ok": False, "error": verr, "stage": "validation"}), 200
    try:
        res = cad_gen.generate_cad(params)
    except Exception as ex:
        return jsonify({"ok": False, "error": "CAD生成失败: %s" % ex}), 500
    sig = res["sig"]
    files = {}
    for ext, info in res["formats"].items():
        files[ext] = {"url": "/api/cad/download/%s/%s" % (sig, ext),
                      "hit": info["hit"], "size": info["size"]}
    meta = res.get("meta") or {}
    comps = []
    for c in (meta.get("components") or []):
        if isinstance(c, dict):
            t = c.get("type", "?")
            extra = ""
            if c.get("lattice_size"):
                extra = " %sx%s" % (c["lattice_size"], c["lattice_size"])
            pc = c.get("pin_counts")
            if isinstance(pc, dict) and pc:
                extra += " (" + ", ".join("%s=%s" % (k, v) for k, v in pc.items()) + ")"
            comps.append(t + extra)
    refl = meta.get("reflector") or {}
    geo = meta.get("geometry_type") or "square"
    lat = meta.get("lattice_type") or "square"
    # Colour map for the 3D viewer: the STL is one triangle soup, so the
    # viewer bins each triangle by its centroid radius-from-axis (cm) and
    # looks up the band colour here.  Bands are kept in ascending r_max
    # order; bands that cannot match (e.g. control rods narrower than the
    # clad once the pins are large) are dropped so they never swallow the
    # radii that belong to fuel/clad/reflector.
    rf = meta.get("r_fuel_cm") or 0.4096
    ro = meta.get("r_clad_out_cm") or 0.475
    gt_or, cr_or = cad_gen._guide_radii(params, ro)
    if geo == "sphere":
        # The whole ball is fuel (meta.r_fuel_cm == sphere radius), so only
        # the fuel band (+ reflector when present) is meaningful.
        color_map = [
            {"label": "燃料芯块", "r_max": float(rf), "color": [0.83, 0.38, 0.16]},
        ]
    else:
        color_map = [
            {"label": "燃料芯块", "r_max": float(rf), "color": [0.83, 0.38, 0.16]},   # 橙
            {"label": "包壳", "r_max": float(ro), "color": [0.44, 0.44, 0.44]},        # 灰
        ]
        if cr_or > ro + 1e-9:
            color_map.append({"label": "控制棒", "r_max": float(cr_or),
                              "color": [0.97, 0.51, 0.09]})   # 深橙
        if gt_or > color_map[-1]["r_max"] + 1e-9:
            color_map.append({"label": "导向管", "r_max": float(gt_or),
                              "color": [0.42, 0.66, 0.88]})   # 浅蓝
    if refl.get("material"):
        color_map.append({"label": "反射层", "r_max": 99999,
                          "color": [0.55, 0.78, 0.91]})
    # Pin centres let the viewer colour each triangle by its distance to the
    # nearest PIN axis.  Hex lattices are NOT on the square grid the viewer
    # would otherwise snap to, which used to turn the diagonal pins blue.
    pin_centers = []
    for c in (meta.get("components") or []):
        if isinstance(c, dict) and c.get("type") in ("hex_lattice", "hex_pin_cell"):
            pc = c.get("pin_positions")
            if pc:
                pin_centers = [[float(x), float(y)] for (x, y) in pc]
                break
    if not pin_centers and lat == "square":
        N = params.get("lattice_size") or 1
        pitch = meta.get("pitch_cm") or cad_gen.DEFAULT_PITCH
        half = (N - 1) * pitch / 2.0
        pin_centers = [[-half + cc * pitch, -half + r * pitch]
                       for r in range(N) for cc in range(N)]
    if not pin_centers:
        pin_centers = [[0.0, 0.0]]
    # Fuel axial half-extent so the viewer can paint the top/bottom reflector
    # slabs (whose centre sits on the pin axis, radius ~0) as reflector
    # instead of fuel.
    h = meta.get("height_cm")
    if h:
        fuel_z_half = float(h) / 2.0
    elif geo == "sphere":
        fuel_z_half = float(rf)
    else:
        fuel_z_half = 50.0
    return jsonify({
        "ok": True, "sig": sig, "files": files, "components": comps,
        "geometry_type": geo,
        "lattice_type": lat,
        "r_fuel_cm": meta.get("r_fuel_cm"),
        "r_clad_out_cm": meta.get("r_clad_out_cm"),
        "pitch_cm": meta.get("pitch_cm"),
        "height_cm": meta.get("height_cm"),
        "reflector": refl.get("material"),
        "pin_centers": pin_centers,
        "fuel_z_half": fuel_z_half,
        "color_map": color_map,
    })


@app.route("/api/cad/download/<sig>/<fmt>")
def cad_download(sig, fmt):
    fmt = (fmt or "").lower()
    if fmt not in ("stl", "scad", "dxf"):
        return jsonify({"ok": False, "error": "不支持的CAD格式"}), 400
    if not re.fullmatch(r"[0-9a-f]{6,16}", sig or ""):
        return jsonify({"ok": False, "error": "无效的几何签名"}), 400
    fn = "%s.%s" % (sig, fmt)
    p = MODEL_DIR / fn
    if not p.is_file():
        return jsonify({"ok": False, "error": "CAD文件不存在，请先生成"}), 404
    mime = {"stl": "application/octet-stream",
            "scad": "text/plain; charset=utf-8",
            "dxf": "image/vnd.dxf"}[fmt]
    return send_from_directory(str(MODEL_DIR), fn, mimetype=mime,
                               as_attachment=True, download_name=fn)


# --------------------------------------------------------------------------- #
#  OpenMC simulation script export (full: geometry + materials + temperature
#  + densities + settings).  This is what actually runs OpenMC -- unlike the
#  CAD (geometry only), the script carries every physical property.
# --------------------------------------------------------------------------- #
@app.route("/api/script", methods=["POST"])
def api_script():
    """Generate the complete OpenMC Python script for the parsed config and
    return it as a downloadable .py file.  Cached by full-param signature so
    a second identical request hits."""
    import tempfile
    data = request.get_json(silent=True) or {}
    query = (data.get("query") or "").strip()
    overrides = data.get("overrides") or {}
    if not query and not overrides:
        return jsonify({"ok": False, "error": "输入不能为空"}), 400
    if len(query) > 2000:
        return jsonify({"ok": False, "error": "输入过长（上限2000字符）"}), 400
    try:
        if query:
            params, _ps, _mn, _ls = _build_derived_params(query, llm_available=False)
        else:
            params = parse_params("")
    except Exception as ex:
        return jsonify({"ok": False, "error": "解析异常: %s" % ex}), 500
    params = _apply_overrides(params, overrides)
    verr = params.get("validation_error")
    if verr:
        return jsonify({"ok": False, "error": verr, "stage": "validation"}), 200
    try:
        script = gen_openmc_script(params)
    except Exception as ex:
        return jsonify({"ok": False, "error": "脚本生成失败: %s" % ex}), 500
    sig = _image_sig(params)
    fn = "openmc_%s.py" % sig
    fp = IMG_DIR.parent / "scripts" / fn
    fp.parent.mkdir(parents=True, exist_ok=True)
    with open(fp, "w", encoding="utf-8") as _f:
        _f.write(script)
    return jsonify({"ok": True, "sig": sig, "size": len(script),
                    "lines": script.count(chr(10)) + 1,
                    "url": "/api/script/download/%s" % sig,
                    "filename": fn})


@app.route("/api/script/download/<sig>")
def script_download(sig):
    if not re.fullmatch(r"[0-9a-f]{6,16}", sig or ""):
        return jsonify({"ok": False, "error": "无效签名"}), 400
    fn = "openmc_%s.py" % sig
    fp = IMG_DIR.parent / "scripts" / fn
    if not fp.is_file():
        return jsonify({"ok": False, "error": "脚本不存在，请先生成"}), 404
    return send_from_directory(str(fp.parent), fn,
                               mimetype="text/x-python; charset=utf-8",
                               as_attachment=True, download_name=fn)


if __name__ == "__main__":
    print("=" * 56)
    print("OpenMC Smart Simulator — Web UI")
    print(f"  项目根: {ROOT}")
    print(f"  构型图目录: {IMG_DIR}")
    print("  打开浏览器访问: http://127.0.0.1:5000")
    print("=" * 56)
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)