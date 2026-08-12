# -*- coding: utf-8 -*-
AN = r"C:\Users\86177\Documents\Codex\2026-07-24\c-users-86177-downloads-rare-disease\openmc-smart-simulator-完整学习包\04-级联推理管线\analyzer.py"
s = open(AN, encoding="utf-8").read()
orig = s

old = (
    "    crit = criticality(k_eff, k_std)\n"
    "    parts = [f\"k-eff = {k_eff:.5f} ± {k_std:.5f}，系统处于{crit}。\"]\n"
    "    parts.append(f\"该结果为无限栅元(反射边界，无泄漏)k_inf；真实有限堆因泄漏会降低。\")\n"
    "    if note:\n"
    "        parts.append(note)\n")
assert old in s, "analyze preamble anchor not found"
new = (
    "    crit = criticality(k_eff, k_std)\n"
    "    finite = params.get(\"height_cm\") is not None\n"
    "    if finite:\n"
    "        crit = crit.replace(\"无限栅元属正常，有限堆需控制至~1.0\",\n"
    "                            \"含轴向泄漏的有限堆k_eff\")\n"
    "    parts = [f\"k-eff = {k_eff:.5f} ± {k_std:.5f}，系统处于{crit}。\"]\n"
    "    if finite:\n"
    "        parts.append(f\"该结果为有限堆k_eff(堆高{params['height_cm']:g}cm，含轴向泄漏)，\"\n"
    "                     f\"由k_inf×P(B²,M²_eff)两级GP给出。\")\n"
    "    else:\n"
    "        parts.append(f\"该结果为无限栅元(反射边界，无泄漏)k_inf；真实有限堆因泄漏会降低。\")\n"
    "    if note:\n"
    "        parts.append(note)\n")
s = s.replace(old, new, 1)
assert s != orig
open(AN, "w", encoding="utf-8").write(s)
print("analyzer.py patched; finite-aware:", "finite = params.get" in s)
