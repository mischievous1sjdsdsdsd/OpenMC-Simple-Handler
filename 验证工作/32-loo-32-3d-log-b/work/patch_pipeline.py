# -*- coding: utf-8 -*-
"""Patch pipeline.py: wire the M2 finite-lattice route into the cascade."""
PL = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\04-级联推理管线\pipeline.py"
s = open(PL, encoding="utf-8").read()
orig = s

# ---- 1) import m2_surrogate after gp_proxy import block ----
imp_old = ("try:\n"
           "    from gp_proxy import GPKinfModel, GP_GATE_PCM, have_sklearn\n"
           "    _GP_OK = have_sklearn()\n"
           "except Exception:\n"
           "    _GP_OK = False\n")
assert imp_old in s, "import anchor not found"
imp_new = imp_old + (
    "# M2-route finite-lattice surrogate (k_eff = k_inf * P(B2, M2_eff)).\n"
    "# Optional: same sklearn dependency as gp_proxy; if the 32-point M2 data\n"
    "# is absent the dispatch silently falls back to the infinite-lattice path.\n"
    "try:\n"
    "    from m2_surrogate import FiniteLatticeSurrogate, GPM2Model, FINITE_GATE_PCM\n"
    "    _M2_OK = _GP_OK\n"
    "except Exception:\n"
    "    _M2_OK = False\n")
s = s.replace(imp_old, imp_new, 1)

# ---- 2) k_inf adapter + finite factory, inserted before _select_surrogate ----
disp_old = "def _select_surrogate(params):\n"
assert disp_old in s, "dispatch anchor not found"
adapter = (
    "class _FiniteKinfProvider:\n"
    "    \"\"\"k_inf source for the finite-lattice route.\n"
    "\n"
    "    Exact library hit first (sigma = real MC std, ~24 pcm); else the\n"
    "    anisotropic-Matern k_inf GP.  Adapts the (k, sigma, in_bounds)\n"
    "    contract that FiniteLatticeSurrogate expects.\n"
    "    \"\"\"\n"
    "    _cache = {}\n"
    "\n"
    "    def __init__(self, db_path, fuel=\"UO2\"):\n"
    "        self.db_path = db_path\n"
    "        self.fuel = fuel\n"
    "\n"
    "    def _model(self):\n"
    "        key = str(self.db_path)\n"
    "        m = self._cache.get(key)\n"
    "        if m is None:\n"
    "            m = GPKinfModel(self.db_path, fuel=self.fuel)\n"
    "            try:\n"
    "                m.train()\n"
    "            except Exception:\n"
    "                return None\n"
    "            self._cache[key] = m\n"
    "        return m\n"
    "\n"
    "    def predict(self, params):\n"
    "        row = case_library_match(params)\n"
    "        if row:\n"
    "            return row[\"k_eff\"], row[\"k_std\"], True\n"
    "        m = self._model()\n"
    "        if m is None:\n"
    "            return None, None, False\n"
    "        k, k_std, _sigma_pcm, in_bounds = m.predict(params)\n"
    "        return k, k_std, in_bounds\n"
    "\n"
    "\n"
    "def _get_finite_surrogate(params):\n"
    "    \"\"\"Build a FiniteLatticeSurrogate (k_inf lib/GP + M2 GP) or None.\"\"\"\n"
    "    if not _M2_OK:\n"
    "        return None\n"
    "    db = resolve_db()\n"
    "    try:\n"
    "        m2 = GPM2Model()\n"
    "        m2.train()\n"
    "    except Exception:\n"
    "        return None\n"
    "    if db is None:\n"
    "        return None\n"
    "    kinf = _FiniteKinfProvider(db, fuel=params.get(\"fuel\", \"UO2\"))\n"
    "    return FiniteLatticeSurrogate(kinf, m2)\n"
    "\n"
    "\n")
assert "_FiniteKinfProvider" not in s, "adapter already present"
s = s.replace(disp_old, adapter + disp_old, 1)

# ---- 3) _select_surrogate: dispatch to finite surrogate when height present ----
sel_body_old = (
    "    fuel = params.get(\"fuel\", \"UO2\")\n"
    "    mod = params.get(\"moderator\", \"H2O\")\n"
    "    geo = params.get(\"geometry\", \"square_pin_cell_reflective\")\n"
    "    if _GP_OK and fuel == \"UO2\" and mod == \"H2O\" and geo == \"square_pin_cell_reflective\":\n"
    "        return GPSurrogate()\n"
    "    return Linear1DSurrogate()\n")
assert sel_body_old in s, "select_surrogate body not found"
sel_body_new = (
    "    fuel = params.get(\"fuel\", \"UO2\")\n"
    "    mod = params.get(\"moderator\", \"H2O\")\n"
    "    geo = params.get(\"geometry\", \"square_pin_cell_reflective\")\n"
    "    # Finite-height (axial-leakage) query -> M2-route finite-lattice surrogate:\n"
    "    #   k_eff = k_inf(material) * P(B2, M2_eff), B2 = (pi/H)^2.\n"
    "    # Validated on 32 finite-height points; ~45 pcm typical at H=360.\n"
    "    if _M2_OK and params.get(\"height_cm\") and fuel == \"UO2\" and mod == \"H2O\":\n"
    "        fs = _get_finite_surrogate(params)\n"
    "        if fs is not None:\n"
    "            return fs\n"
    "    if _GP_OK and fuel == \"UO2\" and mod == \"H2O\" and geo == \"square_pin_cell_reflective\":\n"
    "        return GPSurrogate()\n"
    "    return Linear1DSurrogate()\n")
s = s.replace(sel_body_old, sel_body_new, 1)

# ---- 4) main flow: add GP_finite_M2 note branch ----
flow_old = (
    "            source = \"gp_surrogate\" if tol[\"axis\"] == \"GP_4d\" else \"case_library_tolerance\"\n"
    "            model_err_pcm = tol[\"model_err_pcm\"]\n"
    "            if tol[\"axis\"] == \"GP_4d\":\n"
    "                note = (f\"【GP代理】各向异性Matern核+异方差噪声(504点训练)，后验σ≈{model_err_pcm:.0f}pcm\"\n"
    "                        f\"<{GP_GATE_PCM:.0f}pcm门限，未执行VM；\"\n"
    "                        f\"无限栅元k_inf，有限堆需乘泄漏修正P。\")\n"
    "            else:\n"
    "                note = (f\"【容差插值】沿{tol['axis']}轴线性插值，模型误差≈{model_err_pcm:.0f}pcm<100pcm，\"\n"
    "                        f\"视为工程等价(未执行VM)；统计不确定度±{k_std:.5f}来自端点案例。\")\n")
assert flow_old in s, "main-flow note block not found"
flow_new = (
    "            model_err_pcm = tol[\"model_err_pcm\"]\n"
    "            if tol[\"axis\"] == \"GP_finite_M2\":\n"
    "                source = \"gp_finite_surrogate\"\n"
    "                note = (f\"【M²路线】有限堆 k_eff = k_inf × P(B², M²_eff)，未执行VM。\"\n"
    "                        f\"两级GP：k_inf(504点库，{('精确命中' if tol.get('sig_kinf_pcm',0) < 30 else '代理插值')})\"\n"
    "                        f\" × M²_eff(32点4D GP: log B²/pitch/T/富集度)。\"\n"
    "                        f\" B²={tol['B2']:.2e}, P={tol['P_nonleak']:.5f}, M²={tol['M2_eff']:.1f}。\"\n"
    "                        f\" 后验σ≈{model_err_pcm:.0f}pcm \"\n"
    "                        f\"(k_inf {tol['sig_kinf_pcm']:.0f}+M² {tol['sig_m2_pcm']:.0f}pcm)\"\n"
    "                        f\"<{FINITE_GATE_PCM:.0f}pcm门限。B²压制: H大→B²小→M²误差被衰减。\")\n"
    "            elif tol[\"axis\"] == \"GP_4d\":\n"
    "                source = \"gp_surrogate\"\n"
    "                note = (f\"【GP代理】各向异性Matern核+异方差噪声(504点训练)，后验σ≈{model_err_pcm:.0f}pcm\"\n"
    "                        f\"<{GP_GATE_PCM:.0f}pcm门限，未执行VM；\"\n"
    "                        f\"无限栅元k_inf，有限堆需乘泄漏修正P。\")\n"
    "            else:\n"
    "                source = \"case_library_tolerance\"\n"
    "                note = (f\"【容差插值】沿{tol['axis']}轴线性插值，模型误差≈{model_err_pcm:.0f}pcm<100pcm，\"\n"
    "                        f\"视为工程等价(未执行VM)；统计不确定度±{k_std:.5f}来自端点案例。\")\n")
s = s.replace(flow_old, flow_new, 1)

assert s != orig, "no changes made!"
open(PL, "w", encoding="utf-8").write(s)
print("pipeline.py patched OK")
print("  m2 import:", "from m2_surrogate import FiniteLatticeSurrogate" in s)
print("  adapter:", "class _FiniteKinfProvider" in s)
print("  factory:", "def _get_finite_surrogate" in s)
print("  dispatch:", "params.get(\"height_cm\")" in s)
print("  finite note:", "【M²路线】" in s)
print("  GP_4d note preserved:", "【GP代理】" in s)
