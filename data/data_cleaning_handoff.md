# 数据清洗 — 人工交接清单

本demo的案例库已有 **513条真实OpenMC k-eff**(高可信)
作为主数据可直接驱动RAG与推理。

## 需要你核实的开源基准 (k_eff待填)

以下基准的配置已就绪，但k_eff精确值需你从引用来源核实后填入，
填入后可扩充案例库(执行 `python build_case_library.py` 重建)。

### bench_trx — ICSBEP MIX-COMP-THERM-001 (TRX lattice), 公开摘要
- 配置: UO2 0.0197 富集度, H2O慢化, 栅距1.9278cm, 293.6K
- 描述: TRX是经典轻水慢化UO2金属燃料栅格临界基准，H/U比~4.0，常温临界k~1.0。具体k_inf值需从ICSBEP公开摘要核实。
- 待填: k_eff (核实后写入 open_benchmarks.jsonl 的 k_eff 字段)

### bench_openmc_pincell — openmc-dev/examples (GitHub) pincell example + OpenMC文档
- 配置: UO2 0.031 富集度, H2O慢化, 栅距1.26cm, 293.6K
- 描述: OpenMC官方教程pin cell示例，标准PWR几何。参考k-eff需从examples仓库运行结果或文档核实，典型3.1% UO2无限栅元k_inf约1.30-1.40。
- 待填: k_eff (核实后写入 open_benchmarks.jsonl 的 k_eff 字段)

### bench_mit_pwr — Romano & Forget, MIT核工程PWR栅元基准 (OpenMC验证)
- 配置: UO2 0.045 富集度, H2O慢化, 栅距1.26cm, 600K
- 描述: MIT基准PWR pin cell，用于输运码验证。4.5%UO2热态无限栅元k_inf文献报告约1.35-1.42，精确值需查原文献。
- 待填: k_eff (核实后写入 open_benchmarks.jsonl 的 k_eff 字段)

### bench_beavrs — Horelik et al., MIT (2014) BEAVRS benchmark v2.0
- 配置: UO2 0.031 富集度, H2O慢化, 栅距1.26cm, 565K
- 描述: BEAVRS是公开PWR全堆基准，HZP临界keff约1.0。组件级无限栅元k_inf约1.25-1.35。属组件/全堆级，非单栅元，仅作参考量级。
- 待填: k_eff (核实后写入 open_benchmarks.jsonl 的 k_eff 字段)

## 你还可以补充的
- 内部核数据/OpenMC文档(作RAG语料)
- 更多ICSBEP/文献pin-cell k-eff值(扩充案例库)
- 修正代表水密度(当前temp扫描用近似PWR压力密度)