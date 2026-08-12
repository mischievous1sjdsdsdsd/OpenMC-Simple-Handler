# -*- coding: utf-8 -*-
"""Central configuration for OpenMC Smart Simulator.

Single source of truth for every external address the project needs:
  * OpenMC VM/SSH endpoint (host, credentials, conda env, cross_sections,
    remote work dir, depletion chain file)
  * Local LLM (llama.cpp server: model/runtime dirs, server URL, port, ...)
  * Data files (case_library.db, rag corpus, benchmarks, verification)
  * Remote results (work/remote/*.jsonl written back by VM runs)

The simulator runs out-of-the-box with the built-in defaults: every path is
resolved relative to this file (which sits at the project root), and the
OpenMC/LLM defaults point at the bundled dev environment.

To adapt the project to another machine -- host your own OpenMC, move the
data directory, swap the LLM model -- use ONE of these override mechanisms
(environment variables win over the json file):

  1. Environment variables (each key documents its env name below).
  2. A config.local.json file next to this one (copy config.example.json,
     edit what you need; keep it out of version control -- it is per-machine).

Resolution order per value:  env var  >  config.local.json  >  built-in default.

This module has no third-party dependencies and no side effects at import.
"""
import os
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# ---- optional config.local.json overrides (per-machine, not shared) --------
_LOCAL = ROOT / "config.local.json"
_local = {}
if _LOCAL.is_file():
    try:
        _local = json.loads(_LOCAL.read_text(encoding="utf-8"))
    except Exception:
        _local = {}


def _ov(key, default):
    return _local.get(key, default)


def _path(env_name, local_key, default_rel):
    """Path: env var > config.local.json > ROOT/default_rel.

    Relative override values resolve against the project root; absolute
    values are used verbatim."""
    v = os.environ.get(env_name) or _ov(local_key, None)
    if v:
        p = Path(v).expanduser()
        return p if p.is_absolute() else ROOT / p
    return ROOT / default_rel


# ===========================================================================
#  OpenMC VM / SSH endpoint
#  (the remote machine running OpenMC; unreachable => VM path auto-disables)
# ===========================================================================
VM_HOST = os.environ.get("OPENMC_VM_HOST", _ov("vm_host", "192.168.146.128"))
VM_PORT = int(os.environ.get("OPENMC_VM_PORT", _ov("vm_port", 22)))
VM_USER = os.environ.get("OPENMC_VM_USER", _ov("vm_user", "li"))
VM_PWD = os.environ.get("OPENMC_VM_PWD", _ov("vm_pwd", "123456"))
VM_CONDA_ACTIVATE = os.environ.get(
    "OPENMC_VM_CONDA_ACTIVATE",
    _ov("vm_conda_activate",
        "source ~/miniconda3/etc/profile.d/conda.sh && conda activate openmc-env"))
VM_CROSS_SECTIONS = os.environ.get(
    "OPENMC_CROSS_SECTIONS",
    _ov("vm_cross_sections",
        "/home/li/openmc_data/endfb-viii.0-hdf5/cross_sections.xml"))
VM_REMOTE_WORK = os.environ.get(
    "OPENMC_REMOTE_WORK", _ov("vm_remote_work", "/home/li/openmc_work"))
VM_DEPLETION_CHAIN = os.environ.get(
    "OPENMC_DEPLETION_CHAIN",
    _ov("vm_depletion_chain",
        "/home/li/miniconda3/envs/openmc-env/lib/python3.11/"
        "site-packages/openmc_data/depletion/chain_casl_pwr.xml"))

# ===========================================================================
#  Local LLM (llama.cpp server, OpenAI-compatible API)
# ===========================================================================
LLM_SERVER_URL = os.environ.get(
    "LLM_SERVER_URL", _ov("llm_server_url", "http://127.0.0.1:8080")).rstrip("/")
LLM_MODEL_DIR = _path("LLM_MODEL_DIR", "llm_model_dir", "llm/models")
LLM_RUNTIME_DIR = _path("LLM_RUNTIME_DIR", "llm_runtime_dir", "llm/runtime")
LLM_DEFAULT_MODEL = os.environ.get(
    "LLM_DEFAULT_MODEL", _ov("llm_default_model", "qwen2.5-3b-instruct-q4_k_m.gguf"))
LLM_PORT = int(os.environ.get("LLM_PORT", _ov("llm_port", 8080)))
LLM_NGL = int(os.environ.get("LLM_NGL", _ov("llm_ngl", 0)))
LLM_THREADS = int(os.environ.get("LLM_THREADS", _ov("llm_threads", 4)))
LLM_CONTEXT = int(os.environ.get("LLM_CONTEXT", _ov("llm_context", 8192)))

# ===========================================================================
#  Data files (ship with the project under data/)
# ===========================================================================
DATA_DIR = _path("OPENMC_SMART_DATA_DIR", "data_dir", "data")
# case_library.db: OPENMC_CASE_DB is the canonical env var; OPENMC_DB is
# honored as a legacy alias (critical_search.py historically used it).
_def_db = ROOT / "data" / "case_library.db"
_db_env = os.environ.get("OPENMC_CASE_DB") or os.environ.get("OPENMC_DB")
_db_ov = _ov("case_library_db", None)
if _db_env:
    CASE_LIBRARY_DB = Path(_db_env).expanduser()
    if not CASE_LIBRARY_DB.is_absolute():
        CASE_LIBRARY_DB = ROOT / CASE_LIBRARY_DB
elif _db_ov:
    CASE_LIBRARY_DB = Path(_db_ov).expanduser()
    CASE_LIBRARY_DB = CASE_LIBRARY_DB if CASE_LIBRARY_DB.is_absolute() else ROOT / CASE_LIBRARY_DB
else:
    CASE_LIBRARY_DB = _def_db
RAG_CORPUS = _path("OPENMC_RAG_CORPUS", "rag_corpus", "data/rag_documents.jsonl")
OPEN_BENCHMARKS = DATA_DIR / "open_benchmarks.jsonl"
VERIFICATION_FILE = DATA_DIR / "verification_pincell_4.5pct_600K.json"

# ===========================================================================
#  Remote results (VM run outputs written back here; work/remote/)
# ===========================================================================
REMOTE_DIR = _path("OPENMC_REMOTE_DIR", "remote_dir", "work/remote")
GRID_RESULTS = REMOTE_DIR / "grid_results.jsonl"
M2_RESULTS = REMOTE_DIR / "m2_results.jsonl"
FUEL_T_RESULTS = REMOTE_DIR / "fuel_T_results.jsonl"
DYNAMIC_RESULTS = REMOTE_DIR / "dynamic_results.jsonl"
DEPLETION_CURVES = REMOTE_DIR / "depletion_curves.jsonl"

# ===========================================================================
#  Misc project paths (convenience; rarely overridden)
# ===========================================================================
WORK_DIR = ROOT / "work"
MODEL_DIR = ROOT / "model"          # CAD generator output (STL/SCAD/DXF)
IMG_DIR = ROOT / "web" / "static" / "images"
