# -*- coding: utf-8 -*-
"""Patch all path references for the new flat structure."""
import os

DST = r"C:\Users\86177\Downloads\openmc-smart-simulator"

def rd(f):
    with open(os.path.join(DST, f), "r", encoding="utf-8") as fh:
        return fh.read()

def wr(f, s):
    with open(os.path.join(DST, f), "w", encoding="utf-8") as fh:
        fh.write(s)

# =====================================================================
# 1. pipeline.py — the big one: sys.path, resolve_db, import block
# =====================================================================
f = "src/pipeline.py"
s = rd(f)

# Replace the entire sys.path + import block at the top
old_paths = '''HERE = Path(__file__).resolve().parent
PKG = HERE.parent
ROOT = PKG.parent
sys.path.insert(0, str(HERE))                       # param_parser, script_generator, analyzer
sys.path.insert(0, str(PKG / "02-RAG检索代码"))      # rag_retriever (fallback)
sys.path.insert(0, str(ROOT / "work" / "remote"))   # openmc_runner (fallback)
# paramiko (vendored deps): work/ may sit inside the package or beside it.
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break'''
new_paths = '''HERE = Path(__file__).resolve().parent          # src/
ROOT = HERE.parent                                     # project root
sys.path.insert(0, str(HERE))                          # all src/ modules (flat)
sys.path.insert(0, str(ROOT / "lib" / "pydeps"))      # vendored paramiko'''
assert old_paths in s, "pipeline sys.path block not found"
s = s.replace(old_paths, new_paths, 1)

# resolve_db: point to data/case_library.db
old_db = '''    here = Path(__file__).resolve().parent
    cands = [
        here / "assets" / "case_library.db",
        here.parent / "assets" / "case_library.db",
        here.parent / "01-数据库与数据清洗" / "case_library.db",
        here.parent.parent / "01-数据库与数据清洗" / "case_library.db",
        here.parent.parent / "06-技能包" / "assets" / "case_library.db",
    ]'''
new_db = '''    root = Path(__file__).resolve().parent.parent  # project root
    cands = [
        root / "data" / "case_library.db",
    ]'''
assert old_db in s, "resolve_db block not found"
s = s.replace(old_db, new_db, 1)

# _get_finite_surrogate: GPM2Model() uses DEFAULT paths — update via data_path
old_m2 = '''    try:
        m2 = GPM2Model()
        m2.train()'''
new_m2 = '''    try:
        m2 = GPM2Model(data_path=str(Path(__file__).resolve().parent.parent / "data" / "m2_results.jsonl"))
        m2.train()'''
assert old_m2 in s, "GPM2Model() call not found"
s = s.replace(old_m2, new_m2, 1)

# writeback_case log path: dynamic_results.jsonl -> data/
old_logp = 'logp = db.with_name("dynamic_results.jsonl")'
new_logp = 'logp = db.parent / "dynamic_results.jsonl"'
assert old_logp in s, "logp line not found"
s = s.replace(old_logp, new_logp, 1)

wr(f, s)
print("pipeline.py patched OK")

# =====================================================================
# 2. gp_proxy.py — cache path -> data/
# =====================================================================
f = "src/gp_proxy.py"
s = rd(f)
old = '            self.cache_path = self.db_path.with_name("gp_%s_pincell.pkl" % fuel.lower())'
new = '            self.cache_path = self.db_path.parent / ("gp_%s_pincell.pkl" % fuel.lower())'
assert old in s, "gp_proxy cache path not found"
s = s.replace(old, new, 1)
# also the __main__ db resolution
old_main = '''    here = Path(__file__).resolve().parent
    cands = [here / "assets" / "case_library.db",
             here.parent / "01-数据库与数据清洗" / "case_library.db",
             here.parent.parent / "01-数据库与数据清洗" / "case_library.db"]'''
new_main = '''    here = Path(__file__).resolve().parent
    cands = [here.parent / "data" / "case_library.db"]'''
assert old_main in s, "gp_proxy __main__ not found"
s = s.replace(old_main, new_main, 1)
wr(f, s)
print("gp_proxy.py patched OK")

# =====================================================================
# 3. m2_surrogate.py — default data paths -> data/
# =====================================================================
f = "src/m2_surrogate.py"
s = rd(f)
old_paths_m2 = '''DEFAULT_M2_PATH = r"C:\\Users\\86177\\Documents\\Codex\\2026-07-24\\c-users-86177-downloads-rare-disease\\work\\remote\\m2_results.jsonl"
DEFAULT_KINF_PATH = r"C:\\Users\\86177\\Downloads\\grid_results.jsonl"'''
new_paths_m2 = '''DEFAULT_M2_PATH = str(Path(__file__).resolve().parent.parent / "data" / "m2_results.jsonl")
DEFAULT_KINF_PATH = str(Path(__file__).resolve().parent.parent / "data" / "grid_results.jsonl")'''
assert old_paths_m2 in s, "m2_surrogate default paths not found"
s = s.replace(old_paths_m2, new_paths_m2, 1)
wr(f, s)
print("m2_surrogate.py patched OK")

# =====================================================================
# 4. rag_retriever.py — CORPUS path -> data/
# =====================================================================
f = "src/rag_retriever.py"
s = rd(f)
old = 'CORPUS = HERE / "rag_documents.jsonl"'
new = 'CORPUS = HERE.parent / "data" / "rag_documents.jsonl"'
assert old in s, "rag CORPUS not found"
s = s.replace(old, new, 1)
wr(f, s)
print("rag_retriever.py patched OK")

# =====================================================================
# 5. openmc_runner.py — pydeps path -> lib/pydeps
# =====================================================================
f = "src/openmc_runner.py"
s = rd(f)
old = 'sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pydeps"))'
new = 'sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib", "pydeps"))'
assert old in s, "openmc_runner pydeps not found"
s = s.replace(old, new, 1)
wr(f, s)
print("openmc_runner.py patched OK")

# =====================================================================
# 6. grid_sweep.py — work dir resolution + sys.path
# =====================================================================
f = "src/grid_sweep.py"
s = rd(f)
old_gs = '''sys.path.insert(0, str(HERE))                       # script_generator, param_parser
sys.path.insert(0, str(ROOT / "work" / "remote"))   # openmc_runner (fallback)
# paramiko (vendored deps): work/ may sit inside the package or beside it.
for _wd in (ROOT / "work", ROOT.parent / "work"):
    if (_wd / "pydeps").is_dir():
        sys.path.insert(0, str(_wd / "pydeps"))
        break'''
new_gs = '''sys.path.insert(0, str(HERE))                       # all src/ modules (flat)
sys.path.insert(0, str(ROOT / "lib" / "pydeps"))    # vendored paramiko'''
assert old_gs in s, "grid_sweep sys.path not found"
s = s.replace(old_gs, new_gs, 1)
# _resolve_work_dir -> data/
old_wd = '''def _resolve_work_dir():
    """Find the VM working dir (holds openmc_runner.py + grid_results.jsonl).
    The real working dir lives at the workspace root (parent of this package).'''
new_wd = '''def _resolve_work_dir():
    """Find the data dir (holds grid_results.jsonl)."""
    root = HERE.parent  # project root'''
assert old_wd in s, "grid_sweep _resolve_work_dir not found"
s = s.replace(old_wd, new_wd, 1)
wr(f, s)
print("grid_sweep.py patched OK")

# =====================================================================
# 7. build_case_library.py — data paths
# =====================================================================
f = "src/build_case_library.py"
s = rd(f)
# Find and replace path references
for old, new in [
    ('grid_results.jsonl', 'grid_results.jsonl'),  # filename stays same
]:
    pass  # need to see actual paths
# Let's check what paths it uses
import re
lines = s.split('\n')
for i, line in enumerate(lines):
    if 'grid_results' in line or 'case_library' in line or 'dynamic_results' in line or 'jsonl' in line or 'Path' in line or 'ROOT' in line or 'HERE' in line or 'db_path' in line or '.db' in line:
        print("  L%d: %s" % (i+1, line.strip()))
wr(f, s)
print("build_case_library.py checked (see lines above)")
