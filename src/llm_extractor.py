# -*- coding: utf-8 -*-
"""LLM 参数抽取器 v3 — 扁平数组格式 + LLM抽原始量 + 代码做算术与校验.

架构分工：LLM 只做语义归属与原始量抽取（输出扁平数组，每项 field/value/quote）；
代码负责所有算术（直径÷2、内径=外径-壁厚、装量反推半径）、物理边界、跨字段一致性、
归因验证。矛盾 -> 弃权 + 追问。脚本生成层保持确定性，LLM 绝不触碰。

扁平数组格式专为小模型设计：避免嵌套 params/evidence 对象（3B 模型易把值塞错层）。
零第三方依赖：stdlib urllib 调 llama.cpp OpenAI 兼容 API。
"""
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import config
MODEL_DIR = config.LLM_MODEL_DIR
RUNTIME_DIR = config.LLM_RUNTIME_DIR
SERVER_URL = config.LLM_SERVER_URL
DEFAULT_MODEL = config.LLM_DEFAULT_MODEL

sys.path.insert(0, str(HERE))
from param_parser import (PHYS_BOUNDS, normalize, parse_moderator,  # noqa: E402
    parse_clad_material, parse_geometry_type, parse_target, parse_n_pins,
    parse_lattice_type, parse_reflector, parse_d2o_fraction,
    canonical_geometry, canonical_clad)

SYSTEM_PROMPT = """你是核工程参数抽取器。从用户描述抽取参数，输出一个 JSON 数组（不要对象、不要解释、不要代码围栏）。

数组每个元素是 {"field": 字段名, "value": 值, "quote": 原文片段}。
- value 必须是纯数字（如 8.32、291、0.9）或字符串（如 UO2、SS304）或数组。绝不带单位。
- enrichment 是份额：90% 写 0.9，4.5% 写 0.045。
- 直径原样填，不要除以2（换算由代码完成）。
- 密度归属要精确：属燃料芯块的密度填 fuel_density；属包壳的填 clad_density；只说"密度"且上下文是UO2则填 fuel_density。
- quote 必须逐字来自输入。找不到的字段不要输出（不要填 null 的项）。

字段说明：
- fuel: UO2/MOX/Metal/UN/UC
- enrichment: 0~1
- moderator: H2O/D2O/Graphite
- d2o_fraction: 0~1（重水在混合慢化剂中的份额，如88.93%写0.8893；纯轻水/纯重水不填）
- clad_material: Zircaloy-4/Zirconium/Zircaloy-2/ZIRLO/SS304/SS316/SiC/Aluminum/Magnox
- clad_outer_diameter_cm: 包壳外径直径cm
- clad_inner_diameter_cm: 包壳内径直径cm（输入直接给内径时优先填这个，不要用外径减壁厚推算）
- clad_outer_diameter_cm: 包壳外径直径cm
- clad_wall_thickness_cm: 包壳壁厚cm
- fuel_pellet_diameter_cm: 燃料芯块直径cm（若有）
- fuel_pellet_radius_cm: 燃料芯块半径cm（若有）
- core_radius_cm: 堆芯半径cm（若有）
- fuel_density: 燃料密度g/cm3
- clad_density: 包壳密度g/cm3
- moderator_temp_K: 温度K
- pitch_cm: 栅距cm
- active_height_cm: 活性高度cm
- fuel_mass_g: UO2装量g（若有）
- n_pins: 燃料棒数
- lattice_type: hex/square
- geometry_type: lattice/square/hex/plate/sphere
- reflector_material: H2O/D2O/Graphite（若有反射层）
- reflector_thickness_cm: cm（若有）
- reflector_sides: [bottom/top/side]
- target: k_eff/feedback"""

USER_TEMPLATE = "抽取参数：\n\n{query}"

OUTPUT_KEYS = ["fuel", "enrichment", "moderator", "d2o_fraction", "clad_material", "clad_density",
    "fuel_density", "pitch_cm", "temp_K", "height_cm", "radius_cm",
    "r_fuel_cm", "r_clad_in_cm", "r_clad_out_cm", "fuel_mass_g", "n_pins",
    "lattice_type", "geometry_type", "reflector_material",
    "reflector_thickness_cm", "reflector_sides", "target"]

_proc = None


def _find_server_exe():
    for cand in ("llama-server.exe", "server.exe"):
        p = RUNTIME_DIR / cand
        if p.exists():
            return p
    for p in RUNTIME_DIR.rglob("llama-server.exe"):
        return p
    return None


def _find_model(name=None):
    name = name or DEFAULT_MODEL
    p = MODEL_DIR / name
    if p.exists():
        return p
    ggufs = sorted(MODEL_DIR.glob("*.gguf"), key=lambda f: f.stat().st_size, reverse=True)
    return ggufs[0] if ggufs else None


def ensure_server(model_name=None, ctx=8192, timeout=120):
    global _proc
    if _server_alive():
        return True, "server already running"
    exe = _find_server_exe()
    model = _find_model(model_name)
    if exe is None:
        return False, f"未找到 llama-server.exe，请解压到 {RUNTIME_DIR}"
    if model is None:
        return False, f"未找到模型 .gguf，请放到 {MODEL_DIR}"
    port = SERVER_URL.rsplit(":", 1)[1] or "8080"
    cmd = [str(exe), "-m", str(model), "--host", "127.0.0.1", "--port", port,
           "-c", str(ctx), "-ngl", "0", "-t", "4", "--no-webui"]
    _proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < timeout:
        if _server_alive():
            return True, f"server started (model={model.name})"
        if _proc.poll() is not None:
            return False, f"server exited rc={_proc.returncode}"
        time.sleep(2)
    return False, "server start timeout"


def _server_alive():
    try:
        urllib.request.urlopen(urllib.request.Request(SERVER_URL + "/health"), timeout=5)
        return True
    except Exception:
        return False


def _wait_for_server(timeout=60, poll_interval=3):
    """Wait for the LLM server to become ready, retrying transient failures.

    Unlike _server_alive() (a single 5s probe that silently gives up),
    this polls /health until it responds or the timeout elapses — so a
    momentarily-unresponsive server (CPU scheduling hiccup on the 4-thread
    -ngl 0 inference, brief restart, connection reset) does NOT cause LLM
    extraction to be skipped and fuel_mass_g to be silently dropped.
    The common case (server up) returns instantly with no delay.
    """
    if _server_alive():
        return True
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(poll_interval)
        if _server_alive():
            return True
    return False


def _call_llm(messages, max_tokens=2048, timeout=240):
    payload = {"model": "local", "messages": messages, "temperature": 0,
               "max_tokens": max_tokens, "stream": False}
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(SERVER_URL + "/v1/chat/completions", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        obj = json.loads(resp.read().decode("utf-8"))
    return obj["choices"][0]["message"]["content"]


def _strip_fences(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
    return text.strip()


def parse_llm_output(text):
    """解析扁平 JSON 数组 -> {field: (value, quote)} 字典。"""
    raw = _strip_fences(text)
    # 数组形式：取第一个 [ 到最后一个 ]
    i, j = raw.find("["), raw.rfind("]")
    if i >= 0 and j > i:
        raw = raw[i:j + 1]
        # (#trailing-comma): 3B 小模型常输出尾随逗号(如 [...},])导致
        # json.loads 失败，去掉 ] / } 前的逗号后再解析。
        raw = re.sub(r",\s*([\]\}])", r"\1", raw)
        arr = json.loads(raw)
    else:
        # 容错：可能是对象
        i2, j2 = raw.find("{"), raw.rfind("}")
        obj = json.loads(raw[i2:j2 + 1])
        arr = obj.get("params_list") or obj.get("items") or []
    out = {}
    for item in arr:
        f = item.get("field")
        if f:
            out[f] = (item.get("value"), item.get("quote", ""))
    return out


def _coerce(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    m = re.search(r"-?[\d.]+", s)
    return float(m.group()) if m else None


def _coerce_int(v):
    f = _coerce(v)
    return int(f) if f is not None else None


def derive_radii(raw):
    notes = []
    od = _coerce(raw.get("clad_outer_diameter_cm", (None, ""))[0]) if "clad_outer_diameter_cm" in raw else None
    wall = _coerce(raw.get("clad_wall_thickness_cm", (None, ""))[0]) if "clad_wall_thickness_cm" in raw else None
    idia = _coerce(raw.get("clad_inner_diameter_cm", (None, ""))[0]) if "clad_inner_diameter_cm" in raw else None
    pdia = _coerce(raw.get("fuel_pellet_diameter_cm", (None, ""))[0]) if "fuel_pellet_diameter_cm" in raw else None
    prad = _coerce(raw.get("fuel_pellet_radius_cm", (None, ""))[0]) if "fuel_pellet_radius_cm" in raw else None
    r_clad_out = r_clad_in = r_fuel = None
    if od is not None:
        r_clad_out = od / 2.0
        notes.append(f"r_clad_out = 外径{od}/2 = {r_clad_out:.4f}")
    if idia is not None:
        # 输入直接给包壳内径时以它为准：LLM 常把“外径-内径差”误当壁厚，
        # 用 r_clad_out-壁厚 推出的 r_clad_in 偏小，触发 r_fuel>r_clad_in 假矛盾。
        r_clad_in = idia / 2.0
        notes.append(f"r_clad_in = 内径{idia}/2 = {r_clad_in:.4f}")
    elif r_clad_out is not None and wall is not None:
        r_clad_in = r_clad_out - wall
        notes.append(f"r_clad_in = {r_clad_out:.4f} - 壁厚{wall} = {r_clad_in:.4f}")
    # (#negative-clad): LLM 常把无关数值(如堆芯半径)误填成包壳外径/壁厚,
    # 得到 r_clad_in<=0 或 r_clad_in>=r_clad_out 的荒谬几何。负半径会让
    # check_consistency / infer_r_fuel 误报"装量反推矛盾", 这里直接弃用。
    if r_clad_out is not None and r_clad_out <= 0:
        notes.append(f"r_clad_out={r_clad_out:.3f}<=0, 视为无效(未提供)")
        r_clad_out = None
    if r_clad_in is not None:
        if r_clad_in <= 0:
            notes.append(f"r_clad_in={r_clad_in:.3f}<=0(壁厚>=外径?), 视为无效")
            r_clad_in = None
        elif r_clad_out is not None and r_clad_in >= r_clad_out:
            notes.append(f"r_clad_in={r_clad_in:.3f}>=r_clad_out={r_clad_out:.3f}, 视为无效")
            r_clad_in = None
    if prad is not None:
        r_fuel = prad
        notes.append(f"r_fuel = 芯块半径{prad}")
    elif pdia is not None:
        r_fuel = pdia / 2.0
        notes.append(f"r_fuel = 芯块直径{pdia}/2 = {r_fuel:.4f}")
    return r_fuel, r_clad_in, r_clad_out, notes


def _gv(raw, key):
    """get value for key from flat dict."""
    if key in raw:
        return raw[key][0]
    return None


def _norm_reflector_sides(v):
    """Normalize LLM reflector_sides output to a list of face names.

    小模型常把模板里的字面量 [bottom/top/side] 原样吐回，这里清洗成合法列表。"""
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip().lower() for x in v
                if str(x).strip().lower() in ("bottom", "top", "side")]
    s = str(v).strip().strip("[]")
    if not s:
        return []
    parts = re.split(r"[/,，;；\s]+", s)
    return [p.strip().lower() for p in parts
            if p.strip().lower() in ("bottom", "top", "side")]


def _backfill_from_text(params, query):
    """正则兜底：LLM 漏抽(None/空/非法)的字段，用 param_parser 从原文补。

    分工原则——LLM 负责数值与尺寸的语义归属(直径/壁厚/装量/密度/温度/栅距，
    这些正则难处理)；枚举型与结构型字段(材料/棒数/栅格类型/反射层/目标)正则
    反而更稳，LLM 漏掉或不可靠时由此补全/覆盖。n_pins 补上后 check_consistency
    的装量反推 r_fuel 才能执行。"""
    notes = []
    # (#enrichment-pct): LLM 偶尔按百分数输出富集度(如 90 而非 0.9)，
    # 自动除以 100 换算；enrichment 在 PHYS_BOUNDS[0,1]，不换算会被判越界。
    enr = params.get("enrichment")
    if enr is not None and enr > 1.0:
        params["enrichment"] = round(enr / 100.0, 6)
        notes.append(f"enrichment {enr}→{params['enrichment']} (百分数换算)")
    if not params.get("moderator"):
        v, found = parse_moderator(query)
        if found:
            params["moderator"] = v
            notes.append(f"moderator 兜底={v}")
    # mixed 慢化剂必须有重水份额才能建模；LLM 常漏，正则补(parse_d2o_fraction
    # 已针对"重水摩尔份额88.93%"等 ICSBEP 表述修过)。
    if params.get("moderator") == "mixed":
        d2o = params.get("d2o_fraction")
        # (#d2o-pct): LLM 常把重水份额按百分数输出(如 88.93)而非 0~1 份额，
        # 自动除以 100 换算；d2o_fraction 不在 PHYS_BOUNDS，否则会越界溜过去。
        if d2o is not None and d2o > 1.0:
            params["d2o_fraction"] = round(d2o / 100.0, 6)
            notes.append(f"d2o_fraction {d2o}→{params['d2o_fraction']} (百分数换算)")
            d2o = params["d2o_fraction"]
        if not d2o:
            v = parse_d2o_fraction(query)
            if v is not None:
                params["d2o_fraction"] = v
                notes.append(f"d2o_fraction 兜底={v}")
    # clad_material: LLM 可能给出非规范名("Al"/"aluminium"/"e110"等)，先做
    # 枚举规范化；查不到再丢回正则/默认(Zircaloy-4)，避免 _clad_block 静默
    # 把未知材料当锆合金建模。
    if params.get("clad_material"):
        _cc = canonical_clad(params["clad_material"])
        if _cc is not None and _cc != params["clad_material"]:
            notes.append(f"clad_material {params['clad_material']}→{_cc} (枚举规范化)")
            params["clad_material"] = _cc
        elif _cc is None:
            notes.append(f"clad_material 非规范值{params['clad_material']!r}，已剔除(默认Zircaloy-4)")
            params["clad_material"] = None
    if not params.get("clad_material"):
        v, found = parse_clad_material(query)
        if found:
            params["clad_material"] = v
            notes.append(f"clad_material 兜底={v}")
    if not params.get("n_pins"):
        v = parse_n_pins(query)
        if v:
            params["n_pins"] = v
            notes.append(f"n_pins 兜底={v}")
    # LLM 常把棒数(如"19根")误抽为堆芯半径，数值相等即剔除。球型除外:
    # sphere 的 radius_cm 是堆芯半径(必须保留), 相等多半是 LLM 把半径复制
    # 给了 n_pins(球形无棒数), 此时剔除 n_pins 而非 radius_cm。
    if params.get("radius_cm") and params.get("n_pins") and \
            params["radius_cm"] == params["n_pins"]:
        if params.get("geometry_type") == "sphere":
            notes.append(f"radius_cm==n_pins 且为球型: 保留radius_cm={params['radius_cm']}, 剔除n_pins")
            params["n_pins"] = None
        else:
            notes.append(f"radius_cm={params['radius_cm']} 与 n_pins 相等，疑为棒数误抽，已剔除")
            params["radius_cm"] = None
    # LLM 常把芯块/包壳半径误抽为堆芯半径；堆芯半径必远大于单根棒尺寸，
    # radius_cm <= r_fuel_cm 即判定误抽并剔除，否则 0.45cm 芯块半径会触发
    # radius_cm 下限校验(1cm)而终止流程 (#radius-vs-pellet)
    if params.get("radius_cm") is not None and params.get("r_fuel_cm") is not None \
            and params["radius_cm"] <= params["r_fuel_cm"]:
        notes.append(f"radius_cm={params['radius_cm']} <= r_fuel_cm={params['r_fuel_cm']}，疑为芯块半径误抽，已剔除")
        params["radius_cm"] = None
    if not params.get("lattice_type"):
        v, found = parse_lattice_type(query)
        if found:
            params["lattice_type"] = v
            notes.append(f"lattice_type 兜底={v}")
    # geometry_type: LLM 常给出非规范值("pin"/"assembly"/"pwr"等)，先做枚举
    # 规范化；查不到则丢回正则/默认(square)，避免下游 script_generator 几何
    # 分发落空而报 "geo_block referenced before assignment"。
    if params.get("geometry_type"):
        _canon = canonical_geometry(params["geometry_type"])
        if _canon is not None and _canon != params["geometry_type"]:
            notes.append(f"geometry_type {params['geometry_type']}→{_canon} (枚举规范化)")
            params["geometry_type"] = _canon
        elif _canon is None:
            notes.append(f"geometry_type 非规范值{params['geometry_type']!r}，已剔除(默认square)")
            params["geometry_type"] = None
    if not params.get("geometry_type"):
        v, found = parse_geometry_type(query)
        if found:
            params["geometry_type"] = v
            notes.append(f"geometry_type 兜底={v}")
    # target：LLM 常把 k_eff 数值(如 1.0)当成 target，归一化为枚举
    if params.get("target") not in ("k_eff", "feedback"):
        v, found = parse_target(query)
        params["target"] = v if found else "k_eff"
        notes.append(f"target 兜底={params['target']}")
    # reflector：小模型在此处不可靠(易把壁厚当反射层厚度、照抄 sides 模板)，
    # 故 material/thickness/sides 一律正则优先覆盖。
    mat, thick, sides = parse_reflector(query)
    if mat:
        params["reflector_material"] = mat
        notes.append(f"reflector_material 正则={mat}")
    if thick:
        params["reflector_thickness_cm"] = thick
        notes.append(f"reflector_thickness 正则={thick}")
    if sides:
        params["reflector_sides"] = sides
        notes.append(f"reflector_sides 正则={sides}")
    return notes


def _norm_loose(text):
    """归一化并去全部空白，用于宽松的归因片段匹配。

    normalize 不去空格，LLM 的 quote 与输入在空格/标点上常有细微差异
    (如"外径8.3 cm" vs "外径 8.3 cm")，会误报"归因片段不在输入中"。"""
    return re.sub(r"\s+", "", normalize(text))


def _gram_overlap(a, b):
    """a 的 2-gram 有多少出现在 b 中(0~1)。用于宽松归因校验。

    小模型的 quote 常是改写而非逐字摘抄(如"包壳壁厚0.30cm" vs 原文
    "包壳外径8.3cm，壁厚0.30cm")，strict 子串匹配会误报；用 bigram 重叠率
    可容忍改写，同时仍能抓出与输入完全无关的捏造 quote。"""
    if len(a) < 2:
        return 1.0
    grams = [a[i:i + 2] for i in range(len(a) - 1)]
    hit = sum(1 for g in grams if g in b)
    return hit / len(grams)


def verify_evidence(params, raw, query):
    qloose = _norm_loose(query)
    issues = []
    # 数值字段：LLM 报的数值须在原文出现，否则疑为捏造(enrichment 经百分号
    # 换算故排除)。遍历 raw(而非 params)以覆盖 core_radius_cm 等与 params 键
    # 不同名的字段——旧版用 params 键查 raw，radius_cm 永远查不到而被跳过。
    # 用 _coerce 统一处理 value 为 number 或 string("8.8") 两种情况。
    _NUMERIC = {"fuel_density", "clad_density", "pitch_cm", "moderator_temp_K",
        "active_height_cm", "core_radius_cm", "fuel_mass_g",
        "reflector_thickness_cm", "n_pins", "clad_outer_diameter_cm",
        "clad_wall_thickness_cm", "clad_inner_diameter_cm",
        "fuel_pellet_diameter_cm",
        "fuel_pellet_radius_cm"}
    for f, item in raw.items():
        val, quote = (item[0], item[1] if len(item) > 1 else "")
        if val is None:
            continue
        if quote:
            if _gram_overlap(_norm_loose(quote), qloose) < 0.5:
                issues.append(f"{f}={val} 归因片段与输入重叠过低（疑似幻觉）")
        if f in _NUMERIC and not isinstance(val, list):
            fv = _coerce(val)
            if fv is not None:
                cands = {f"{fv:g}"}
                if fv == int(fv):
                    cands.add(str(int(fv)))
                if not any(c in qloose for c in cands):
                    issues.append(f"{f}={val} 数值不在输入中（疑似捏造），已剔除")
                    if f in params:
                        params[f] = None
                    # core_radius_cm maps to params["radius_cm"]; the raw key
                    # "core_radius_cm" is never a params key, so a plain
                    # params[f]=None no-op'd and the fabricated radius leaked
                    # through (#fabricated-radius: LLM invented 8.32 for a
                    # 17x17 assembly, tripped a vacuum bare boundary, k=0.41).
                    if f == "core_radius_cm":
                        params["radius_cm"] = None
    return issues


def check_bounds(params):
    issues = []
    for key, (lo, hi, msg) in PHYS_BOUNDS.items():
        v = _coerce(params.get(key))
        if v is None:
            continue
        if key in ("pitch_cm", "height_cm", "radius_cm"):
            if v <= lo or v > hi:
                issues.append(f"{key}={v} 越界：{msg}")
        else:
            if v < lo or v > hi:
                issues.append(f"{key}={v} 越界：{msg}")
    return issues


def check_geometry(params):
    issues = []
    rf = _coerce(params.get("r_fuel_cm"))
    ri = _coerce(params.get("r_clad_in_cm"))
    ro = _coerce(params.get("r_clad_out_cm"))
    if rf and ri and not (rf < ri):
        issues.append(f"几何矛盾：r_fuel={rf} 应小于 r_clad_in={ri}")
    if ri and ro and not (ri < ro):
        issues.append(f"几何矛盾：r_clad_in={ri} 应小于 r_clad_out={ro}")
    return issues


def check_consistency(params):
    issues, inferred, conflict = [], {}, False
    rho = _coerce(params.get("fuel_density"))
    rf = _coerce(params.get("r_fuel_cm"))
    ri = _coerce(params.get("r_clad_in_cm"))
    h = _coerce(params.get("height_cm"))
    n = _coerce_int(params.get("n_pins"))
    mass = _coerce(params.get("fuel_mass_g"))
    # sphere: 无圆柱活性高度, 装量反推公式(pi*r^2*h)维度上不适用; 均质球芯/
    # pebble 装量应直接给尺寸, 不做反推(否则 LLM 幻觉装量会误报几何矛盾)。
    is_sphere = params.get("geometry_type") == "sphere"
    # n_eff: 装量对应根数。默认与 n_pins 一致；反推 r_fuel 时若判定装量为
    # 单管平均质量(如 ICSBEP Hcf003 的 10811g/管)，则改为 1。
    n_eff = n
    if rf is None and rho and h and n and mass and not is_sphere:
        def _rf_for(nn):
            return math.sqrt(mass / (rho * math.pi * h * nn))
        rf_calc = _rf_for(n)
        # (#single-tube-mass): ICSBEP 装量常为单管平均质量，而 n_pins 是栅格
        # 根数。若按 n_pins 反推的 r_fuel 远小于包壳内径(ratio<0.5，疑似把单
        # 管装量当成了总装量)，回退按单根(n=1)解释；若合理则采用，避免误判
        # 松装/单管装量为几何矛盾。
        rf_use = rf_calc
        if ri and rf_calc / ri < 0.5 and n > 1:
            rf1 = _rf_for(1)
            if rf1 < ri and rf1 / ri >= 0.5:
                rf_use, n_eff = rf1, 1
                issues.append(f"装量{mass}g 按【单根】解释 r_fuel={rf1:.3f}"
                              f"（按{n}根总装量反推 r_fuel={rf_calc:.3f} 与包壳内径{ri:.3f} 矛盾）")
        if ri and rf_use >= ri:
            issues.append(f"由装量反推 r_fuel={rf_use:.3f} >= 包壳内径 {ri:.3f}，装量/几何直接矛盾")
            conflict = True
        else:
            inferred["r_fuel_cm"] = round(rf_use, 4)
            if ri and rf_use / ri < 0.5:
                issues.append(f"由装量反推 r_fuel={rf_use:.3f} 远小于包壳内径 {ri:.3f}"
                              f"（比值{rf_use/ri:.2f}），芯块与包壳尺寸严重不自洽")
                conflict = True
            elif ri:
                issues.append(f"由装量反推 r_fuel={rf_use:.3f}（包壳内径{ri:.3f}，气隙比"
                              f"{(1-rf_use/ri)*100:.1f}%）")
    # 质量一致性：用反推时确定的根数 n_eff（单管装量 vs 总装量）验证
    if rho and rf and h and n and mass and not is_sphere:
        expected = rho * math.pi * rf * rf * h * n_eff
        if expected > 0:
            ratio = mass / expected
            if not (0.75 <= ratio <= 1.33):
                issues.append(f"质量不一致：输入装量{mass}g vs 算得{expected:.0f}g（比值{ratio:.2f}）")
                conflict = True
    return issues, inferred, conflict


def extract(query, model_name=None, start_server=True):
    if start_server:
        ok, msg = ensure_server(model_name)
        if not ok:
            return {"params": None, "issues": [msg], "conflict": False,
                    "clarification": None, "raw": None}
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": USER_TEMPLATE.format(query=query)}]
    try:
        content = _call_llm(messages)
    except Exception as ex:
        return {"params": None, "issues": [f"LLM 调用失败: {ex}"],
                "conflict": False, "clarification": None, "raw": None}
    try:
        raw = parse_llm_output(content)
    except Exception as ex:
        return {"params": None, "issues": [f"LLM 输出解析失败: {ex}"],
                "conflict": False, "clarification": None, "raw": content}

    r_fuel, r_clad_in, r_clad_out, deriv_notes = derive_radii(raw)
    params = {
        "fuel": _gv(raw, "fuel"),
        "enrichment": _coerce(_gv(raw, "enrichment")),
        "moderator": _gv(raw, "moderator"),
        "d2o_fraction": _coerce(_gv(raw, "d2o_fraction")),
        "clad_material": _gv(raw, "clad_material"),
        "clad_density": _coerce(_gv(raw, "clad_density")),
        "fuel_density": _coerce(_gv(raw, "fuel_density")),
        "pitch_cm": _coerce(_gv(raw, "pitch_cm")),
        "temp_K": _coerce(_gv(raw, "moderator_temp_K")),
        "height_cm": _coerce(_gv(raw, "active_height_cm")),
        "radius_cm": _coerce(_gv(raw, "core_radius_cm")),
        "r_fuel_cm": r_fuel,
        "r_clad_in_cm": r_clad_in,
        "r_clad_out_cm": r_clad_out,
        "fuel_mass_g": _coerce(_gv(raw, "fuel_mass_g")),
        "n_pins": _coerce_int(_gv(raw, "n_pins")),
        "lattice_type": _gv(raw, "lattice_type"),
        "geometry_type": _gv(raw, "geometry_type"),
        "reflector_material": _gv(raw, "reflector_material"),
        "reflector_thickness_cm": _coerce(_gv(raw, "reflector_thickness_cm")),
        "reflector_sides": _norm_reflector_sides(_gv(raw, "reflector_sides")),
        "target": _gv(raw, "target") or "k_eff",
    }
    deriv_notes += _backfill_from_text(params, query)
    ev_issues = verify_evidence(params, raw, query)
    b_issues = check_bounds(params)
    g_issues = check_geometry(params)
    c_issues, inferred, c_conflict = check_consistency(params)
    for k, v in inferred.items():
        params[k] = v
    all_issues = ev_issues + b_issues + g_issues + c_issues
    conflict = c_conflict or any("矛盾" in i for i in g_issues)
    clarification = _build_clarification(params, c_issues + g_issues) if conflict else None
    return {"params": params, "evidence": {k: v[1] for k, v in raw.items() if len(v) > 1},
            "issues": all_issues, "deriv_notes": deriv_notes, "inferred": inferred,
            "conflict": conflict, "clarification": clarification, "raw": content}


def _build_clarification(params, issues):
    parts = ["输入参数存在物理矛盾，无法确定建模值，请澄清："]
    for i in issues:
        parts.append(f"  - {i}")
    if params.get("fuel_mass_g") and params.get("r_clad_in_cm"):
        parts.append(f"  装量{params.get('fuel_mass_g')}g 反推的燃料半径与包壳内径"
                     f"{params.get('r_clad_in_cm')}cm 不自洽；")
        parts.append("  请确认：燃料芯块半径、UO2装量、包壳尺寸中哪个数值为准？")
    return "\n".join(parts)


def shutdown_server():
    global _proc
    if _proc and _proc.poll() is None:
        _proc.terminate()
        try:
            _proc.wait(timeout=10)
        except Exception:
            _proc.kill()
    _proc = None


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--no-server", action="store_true")
    args = ap.parse_args()
    r = extract(args.query, start_server=not args.no_server)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    shutdown_server()
