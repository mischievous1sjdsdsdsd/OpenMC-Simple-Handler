# MOX 燃料扩展

> 在 UO2 基础上新增 MOX（混合氧化物）燃料支持。燃料类型作为正交维度贯穿级联全链路，UO2 与 MOX 按 `fuel` 字段分流、互不污染。

## 设计原则

**级联几何中性**：MOX 不新增独立级联步骤，而是在每步内按 `fuel` 维度分流。MOX 的 Pu 份额复用 `enrichment` 字段（语义为"燃料中易裂变核素份额"），下游 DB 匹配/插值/脚本生成只需按 `fuel` 分流，无需为 MOX 单独建一套逻辑。

**零回归**：UO2 分支字节不变。所有 MOX 逻辑通过 `if fuel == "MOX"` 分支隔离，UO2 路径完全不受影响。

## 各层实现

### 参数解析（param_parser.py）

- `FUEL_MAP` 新增 `"mox": "MOX"`；`parse()` 检测到 MOX 时走 `parse_pu_fraction` 而非 `parse_enrichment`。
- `REACTOR_GRADE_PU`：反应堆级 Pu 同位素配比（原子分数）：

  | 同位素 | 份额 |
  |--------|------|
  | Pu238 | 0.014 |
  | Pu239 | 0.603 |
  | Pu240 | 0.243 |
  | Pu241 | 0.094 |
  | Pu242 | 0.046 |

- `PU_PATTERNS`：8 条有序正则覆盖"钚7%/7%钚/pu含量7%/7%MOX/钚7"等表述，复用富集度的 >1 按百分数、≤1 按分数逻辑。
- `validate()` 燃料感知：MOX 的 `enrichment` 字段含义为 Pu 份额，边界 0~15%（`PHYS_BOUNDS_MOX`）；UO2 仍 0~100%。

### 脚本生成（script_generator.py）

`_fuel_block(fuel, e, temp)` 按燃料类型分支：

- **UO2**：分支字节不变（零回归），`enrichment` = U235 占铀份额。
- **MOX**：`enrichment` = Pu 占重金属份额；Pu 按 `REACTOR_GRADE_PU` 配比拆分，余量为贫铀（U235:0.0025 / U238:0.9975），O16=2.0，密度 10.0 g/cm³。

`_REACTOR_PU` 与 `param_parser.REACTOR_GRADE_PU` 一致，重复定义使生成的 OpenMC 脚本在 VM 上自包含。

### 网格扫描（grid_sweep.py）

- `--mox` 开关：跑 `MOX_VERIFY_POINTS`（6 个反应堆级 Pu 验证点）而非 UO2 稠密网格。

  | 点 | Pu份额 | 栅距 | 温度 | 用途 |
  |----|--------|------|------|------|
  | 1-3 | 5%/7%/9% | 1.26 | 600 | Pu 轴括住 |
  | 4 | 6% | 1.26 | 600 | 离线反馈点 |
  | 5 | 7% | 1.30 | 600 | 栅距探针 |
  | 6 | 7% | 1.26 | 500 | 温度探针 |

- `run_point(..., fuel="UO2")` 传递燃料类型；MOX 点 `tag="mox_verify"`，UO2 点 `tag="grid3d"`。
- `--force` 重跑时按 `(fuel,e,p,t)` 精确删除旧记录，不残留重复行。

### 调度/匹配/插值/回流（pipeline.py）

- `case_library_match`：精确匹配 key 加入 `fuel`（`fuel=? AND ...`），UO2 查询永不命中 MOX 行。
- `case_library_tolerance`：1-D 插值按 fuel 切片检索（`_openmc_cases(conn, fuel=...)`），MOX 与 UO2 插值各自独立。
- `writeback_case`：VM 成功后写入带 `fuel` 字段的动态案例。

### 入库（build_case_library.py）

DB schema 含 `fuel TEXT` 列；`load_grid` 从 jsonl 读 `d.get("fuel","UO2")`，防止 MOX 数据被当 UO2 摄入造成交叉污染。

### 离线占位值 seeder（seed_mox_placeholder.py）

无 VM 时可写入 6 个 MOX 占位点到 `grid_results.jsonl`（`tag=mox_placeholder`），验证调度/插值/入库链路。占位 k-eff 为物理合理估值（Pu 份额↑→k↑亚线性饱和），**非真实结果**；`--clean` 可移除占位行。真值回填后由 `grid_sweep.py --mox` 覆盖。

## 如何跑 MOX 验证

```powershell
python src\grid_sweep.py --mox --dry-run     # 看 MOX 计划，不连 VM
python src\grid_sweep.py --mox               # 跑 6 个 MOX 点（先预检 VM）
python build\build_case_library.py           # 重建库（MOX 行带 fuel=MOX）
```

无 VM 时：

```powershell
python src\seed_mox_placeholder.py           # 占位值入库验证链路
python build\build_case_library.py           # 重建库
```

## 真值回填状态

- **待做**：`grid_sweep.py --mox` 在 VM 上真跑 6 个 MOX 点，用真实 k-eff 覆盖占位值。
- 参照 UO2 经验（504 点约十几小时），6 个 MOX 点预计约 15~25 分钟。
- 跑前建议备份现有 `grid_results.jsonl`。
- **暂未做**：武器级 Pu、MOX 稠密网格（当前仅 6 个反应堆级验证点）。

## 风险

Pu 同位素配比敏感（反应堆级 vs 武器级 k 差异大），需严格按 `fuel` 隔离。当前仅支持反应堆级 Pu（`pu_grade=reactor_grade`），武器级为未来离散切片。
