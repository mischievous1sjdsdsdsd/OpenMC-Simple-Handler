# OpenMC 智能蒙卡模拟器

自然语言 → 参数解析 → 精度级联 / 脚本生成 → 真实蒙卡执行 → 分析审计的级联推理系统。

> 设计取向：精度优先于覆盖率，确定性优先于模型，真实计算优先于代理。

## 这是什么

输入一句反应堆物理建模需求（如"富集度 4.5% 的 UO2 燃料棒，轻水慢化，栅距 1.26cm，温度 600K，算 k-eff"），系统用正则表达式 + LLM 提取参数，命中案例库或 GP 代理时瞬时返回，否则生成 OpenMC Python 脚本、调用真实 OpenMC 计算 k-eff，解析输出并生成分析文本，最后回写数据库。

核心是**分层级联精度层**：常见 UO2+H2O 方形栅元参数组合走案例库/GP 代理瞬时返回；外推、新构型（六角栅格、组件、板/球、其他燃料/慢化剂、含反射层/控制棒/毒物等）回退到脚本生成 + VM 真跑，真跑结果反馈回流扩充学习库。

### 两条路径

系统对**所有可解析的输入**都能建模，但按构型分两条路径：

| 路径 | 覆盖范围 | 机制 | 耗时 |
|------|---------|------|------|
| **GP 加速路径**（窄） | UO2 + H2O + 方形栅元 + Zr-4 + 默认棒尺寸 + 单棒 + 无反射层 + 新鲜燃料 | 案例库精确命中 / GP 代理插值 / 容差插值 | <1ms |
| **VM 真跑路径**（宽） | 上述以外的一切：六角栅格、方形组件、板/球、Metal/UN/UC/MOX 燃料、D2O/石墨/混合慢化剂、SS/SiC 包壳、反射层、控制棒/毒物、显式同位素、填充型燃料、燃耗 | 确定性模板生成 OpenMC 脚本 → VM 真实蒙卡 → 解析回写 | 24–300s |

前门门控 `can_serve_cascade` 判定走哪条路：凡燃料非 UO2、慢化剂非 H2O、几何非方形、包壳非 Zr-4、有反射层、多棒栅格（n_pins>1）、或自定义棒尺寸/密度，一律跳过 GP 库直奔脚本生成 + VM。当前绝大多数真实工程/基准输入（临界基准实验、PWR 组件等）落在 VM 路径上。

> 说明：GP 加速路径是**窄而快**的缓存/代理层；VM 真跑路径才是系统的**主干建模能力**。文档早期版本将系统描述为"仅栅元级、不支持六角/板/球"，那是 GP 路径的范围，并非 VM 路径的能力。

## 支持的构型（VM 路径，由脚本模板真实建模）

- **燃料**：UO2 / MOX（反应堆级 Pu 同位素配比）/ 金属铀 / UN（氮化铀）/ UC（碳化铀）；支持显式铀同位素组成（234U/235U/238U wt%）；支持 Gd₂O₃ 可燃毒物与 UO2 混合燃料
- **慢化剂**：H2O（含可溶硼）/ D2O / 石墨 / 轻重水混合（按重水摩尔份额混合，自动附加 H/D 双 S(α,β)）
- **包壳**：Zircaloy-4 / 不锈钢 SS304 / 碳化硅 SiC；密度可由输入指定
- **几何**：
  - 单棒栅元（方形/六角棱柱，反射或真空边界）
  - 多棒六角栅格（HexLattice，三角形排列，如 ICSBEP Hcf003 的 19 棒）
  - 多棒方形组件（RectLattice，如 17×17 PWR，含导向管/控制棒/可燃毒物/测量管的对称 pin map）
  - 板型 / 球型
- **反射层**：材料（H2O/D2O/石墨/铍）+ 厚度 + 方位（底部/顶部/侧向可任意组合）
- **填充型燃料**：粉末/颗粒填充的燃料管（无独立芯块），自动推断 r_fuel = r_clad_in
- **燃耗**：燃耗轴（GWd/tHM）+ 比功率（W/kgHM），走耗损曲线代理

## 级联链路

```
用户: "富集度4.5%的UO2...栅距1.26cm...温度600K...算k-eff"
  ↓
[参数解析]    正则提取（regex_high）+ LLM 兜底（llm_low）+ 推导层（inference）+ 物理边界校验
  ↓
[级联门控]    can_serve_cascade：UO2+H2O+方形+Zr-4+单棒+默认尺寸+无反射层?
  ├─ 是 → [精度层派发]
  │        ├─ [案例库精确匹配]  命中? → method=case_library_exact（瞬时）
  │        ├─ [代理插值]  GP k_inf / 两级GP k_inf×P(B²,M²) / 容差插值（带σ门）
  │        └─ 任一门不过或外推 → None → 进入下方 VM 路径
  └─ 否 → [VM 路径]（当前多数真实输入走此路）
  ↓
[RAG检索]     TF-IDF 字符 n-gram 检索相似案例 + OpenMC 知识
  ↓
[脚本生成]    确定性模板生成 OpenMC 脚本（按 燃料×慢化剂×包壳×几何 分支）
  ↓
[VM执行]      VM 真实 OpenMC（0.15.3, ENDF/B-VIII.0）→ k_eff ± 统计不确定度
  ↓
[解析/分析]   解析输出 → 临界判定 + 基准对比（参数绑定）+ 审计文本
  ↓
[回写数据库]  GP 构型写回 case_library.db（INSERT OR REPLACE）+ dynamic_results.jsonl；
             非级联构型仅写 jsonl（不污染 GP 训练集）
```

每个 GP 代理都有「不外推 + 后验 σ 门」两道闸，过门才服务，否则回退 VM。VM 写回前有 M²>0 物理校验，挡住 M²≈0 的垃圾数据污染训练集。

## 泄漏模式（GP 路径，方形栅元）

GP 加速路径基于**方形栅元**，"几何"指**泄漏边界条件**：

| 泄漏模式 | 边界条件 | B² 公式 | 路由 |
|---------|---------|---------|------|
| 无限栅元 | x/y/z 全反射 | 0 | GPSurrogate（k_inf GP） |
| 轴向有限 | x/y 反射 + z 真空 | (π/H)² | FiniteLatticeSurrogate → M² GP |
| 径向有限 | x 真空 + y/z 反射 | (2.4048/R)² | 复用轴向 M² GP（各向同性已验证） |
| 2-D | z 真空 + x 真空 | (π/H)²+(2.4048/R)² | 两项相加，同一 M² GP |

M² 各向同性经实测验证（M²_trans/M²_ax = 0.995/0.982，均 <1σ），故轴向训练的 52 点 GP 直接复用于径向/2-D。

## 目录结构

```
openmc-smart-simulator/
├── config.py               集中配置（VM/LLM/数据/远程结果路径，单一事实源）
├── config.example.json     本地覆盖模板（复制为 config.local.json，按机器隔离）
├── src/                    级联推理核心代码
│   ├── pipeline.py         主管线 + 代理派发 + can_serve_cascade + run_on_vm
│   ├── param_parser.py     参数解析（正则，含装量parse_fuel_mass）+ 物理边界校验 + 密度表
│   ├── regex_extractor.py  确定性正则提取（无默认值，只存命中字段）
│   ├── llm_extractor.py    LLM 兜底提取 + 同位素/d2o份额归一化 + _wait_for_server等待重试
│   ├── merge.py            正则×LLM 合并层
│   ├── inference.py        推导层（r_fuel/fuel_density/六角环数/栅格类型/密度派生）
│   ├── schema.py           字段注册表 + 类型/边界/置信度契约（MISSING 哨兵）
│   ├── geometry_spec.py    几何中间表示（pin/lattice/boundary/reflector/source）
│   ├── preflight.py        源份额预估门控（防 source-rejection）
│   ├── script_generator.py OpenMC脚本生成（燃料×慢化剂×包壳×几何全分支）
│   ├── config_visualizer.py 构型截面图生成
│   ├── analyzer.py         结果分析 + 临界判定 + 基准对比
│   ├── feedback.py         反馈系数计算（Doppler/MTC 分离）
│   ├── depletion_curve.py  燃耗曲线代理
│   ├── gp_proxy.py         GP k_inf 代理（门 200pcm）
│   ├── m2_surrogate.py     有限堆两级GP代理（M²路线，门 150pcm）
│   ├── grid_sweep.py       稠密参数网格扫描
│   ├── rag_retriever.py    纯stdlib TF-IDF检索器
│   └── openmc_runner.py    SSH→远程VM OpenMC执行器
├── build/                  数据构建脚本
├── data/                   数据资产（case_library.db 等）
├── work/remote/            VM执行工作区（grid/m2/dynamic 结果）
├── model/                  CAD 导出（cad_generator.py → STL/SCAD/DXF，尺寸精确）
├── web/                    Web 前端（Flask + 离线 WebGL 3D 预览 + 脚本/CAD 导出）
├── lora/                   LoRA微调（可选）
├── tests/                  测试套件
├── 验证工作/                GP/M²/径向 验证报告
└── docs/                   交付文档
```

## 环境要求

- 主机 Python 3.9+（核心管线纯 stdlib，paramiko 已 vendored 在 work/pydeps/）
- 可选 sklearn：启用 GP 代理层，不可用时回退到容差插值/VM
- 可选本地 LLM（默认 llama-server + Qwen2.5-3B，端口 8080）：增强参数提取鲁棒性，不可用时回退纯正则
- 远程 OpenMC VM（VM 路径需要）：OpenMC 0.15.3，ENDF/B-VIII.0 HDF5。凭据/conda/截面库等经 `config.py` 集中管理，环境变量（OPENMC_VM_*）读取，未设置时回退本地开发默认值
- 配置覆盖：`config.py` 为 VM/LLM/数据/远程结果路径的单一事实源；优先级 环境变量 > `config.local.json` > 内置默认值。复制 `config.example.json` 为 `config.local.json` 改所需项即可迁移到其他机器（不入版本库）
- LoRA 训练：云 GPU（可选）

## 快速验证

```powershell
$PY = "D:\Games\Python3\python.exe"
# GP 路径：无限栅元（案例库命中，瞬时）
& $PY "src\pipeline.py" "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K，算k-eff"
# VM 路径：六角栅格临界基准（19棒，生成脚本→真跑）
& $PY "src\pipeline.py" "19根高富集度UO2燃料圆柱，富集度89.4%，三角形排列，栅距8.32cm，不锈钢包壳外径8.3cm壁厚0.30cm，活性高度37cm，轻水慢化，温度291K，底部及侧向轻水反射层30cm，算k-eff"
# VM 路径：方形组件（17×17，生成脚本→真跑）
& $PY "src\pipeline.py" "17×17方形燃料组件，264根UO2燃料棒，富集度4.5%，栅距1.26cm，24根导向管，算k-eff"
```

## 关键数字

- 案例库：514 条 = 504 网格 UO2 + 6 网格 MOX + 1 验证 + 3 动态回流（ENDF/B-VIII.0）
- UO2 网格富集度：2.0%–5.0%（7 档），栅距 1.10–1.40cm，温度 300–900K
- GP k_inf 代理：504 点 5-fold CV，MAE 32.6 pcm，≤100pcm 96.8%，≤200pcm 100%
- M² 有限堆代理：52 点 4D GP，反应堆尺度（H≥200 / R=250–306）100% 服务；H=360 后验 σ≈33–134 pcm
- VM 执行：单栅元 24–50s；多棒栅格/组件视粒子数而定
- 安全网门限：k_inf GP 200pcm / 有限堆 150pcm / 容差 100pcm / M² 物理校验 0<M²<500

## 当前局限

- **GP 加速路径**仅 UO2+H2O+方形栅元+Zr-4+默认尺寸+单棒+无反射层全链路验证；MOX 仅有 6 个占位点，GP 不可训
- VM 路径可建模上述以外构型，但需真实蒙卡计算（24s 起）
- 仅新鲜燃料的 GP 路径；燃耗走独立的耗损曲线代理
- 富集度 >5% / 温度 >700K（有限堆 M²）/ H<200 / R>306 在 GP 路径回退 VM
- 全堆空间效应（组件功率分布的精细堆芯物理）不建模；VM 路径的组件/栅格模型是几何级临界计算，非全堆堆芯模拟

## 变更日志

技术细节见 [系统创新点.md](系统创新点.md)。

**2026-08-07**
- **配置外化**：`config.py` 成为 VM/LLM/数据/远程结果路径的单一事实源；环境变量 > `config.local.json` > 内置默认值三级覆盖，`config.example.json` 提供模板。SSH 明文密码等硬编码全部移除，按机器隔离
- **3D WebGL 预览**：Web 前端内置离线 WebGL 3D 查看器（无外部库），加载尺寸精确的 STL 几何，按半径分带着色（燃料/包壳/控制棒/导向管/反射层），支持轨道旋转/平移
- **脚本/CAD 导出**：`/api/script` 生成完整 OpenMC 脚本（几何+材料+温度+密度+设置）按全参数签名缓存可下载；CAD 导出（STL/SCAD/DXF）按几何签名缓存

**2026-08-06**
- **临界搜索（criticality search）**：从正算 k 反转为反搜临界参数（高度/半径/硼），复用两级有限堆 GP，零新数据；`--find-critical {height,radius,boron}`
- **反射层节省（albedo）框架**：反射层折算为有效曲率降低，复用 M² GP，占位待 VM 数据校准；`--gp-reflector` opt-in

后续数据受限方向见 [后续方向.md](后续方向.md)。

## 测试

```powershell
& $PY "tests\test_blackbox.py"    # 黑盒：NL→pipeline JSON
& $PY "tests\test_whitebox.py"    # 白盒：内部函数单元覆盖
& $PY "tests\test_mox.py"         # MOX 燃料模态
& $PY "tests\run_tests.py"        # P0/P1/P2 端到端
```
