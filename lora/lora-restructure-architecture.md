# LoRA 层重构架构方案

> 目标：把 `lora/` 从一个"与确定性模板重叠、只覆盖 GP 构型"的失效层，
> 重构为**参数解析增强层**——接在现有 `llm_extractor` 兜底链上，
> 覆盖全构型，做到"模板管生成，LoRA 管解析"，各司其职。

---

## 一、诊断：为什么现在该改

### 现状问题

| 问题 | 现状 | 后果 |
|------|------|------|
| 任务重叠 | SFT 目标 = NL → 完整 OpenMC 脚本 | 与 `script_generator` 确定性模板正面竞争；LLM 重写脚本逆确定性、易引入语法错误 |
| 覆盖面 | 215 条全是 UO2+H2O+Zr-4+方形+单棒+无反射层 | 正是 GP 路径最密的 175 网格点同义改写；MOX/六角/组件/板/球/D2O/石墨/反射层/控制棒/毒物/燃耗 = 零覆盖 |
| 逻辑悖论 | 设计意图（docstring）= "处理 novel 措辞/构型" | 训练数据恰恰只覆盖模板最成熟区；LoRA 学到的模板已 100% 能生成，模板覆盖不了的 LoRA 从没见过 |
| 参数硬编码 | 脚本写死 batches=50/particles=10000 | 与管线默认（200 批/20000 粒子）不一致 |
| 系统提示 | 写死"Zr 包壳/轻水慢化" | 对其它构型误导 |

### 重定位的核心判断

`script_generator.py` 的确定性模板已经把"结构化 params → OpenMC 脚本"做得又准又可复现。
**这一步不该让 LLM 重做。** 真正吃 LLM 鲁棒性的是反向那一步——
**自由措辞 NL → 结构化 params**，这正是 `llm_extractor.py` + `merge.py` 兜底链的职责，
也是它当前的痛点（3B 模型语义归属易错、装量/半径难抽）。

所以 LoRA 的正确位置是 **参数解析增强**，不是脚本生成替代。

---

## 二、重构后的架构位置

### 现有解析链（不变）

```
用户 NL
  ↓
regex_extractor.py      确定性正则（REGEX_HIGH 字段，权威）
  ↓
needs_llm?  ── 否 → merge（正则即终值）
  ↓ 是
llm_extractor.py        LLM 兜底（LLM_LOW 字段：r_fuel/fuel_density/clad_density/fuel_mass_g）
  ↓
merge.py                正则优先、LLM 补缺、冲突正则赢
  ↓
inference.py            推导层（r_fuel=包壳内径、密度派生、六角环数…）
  ↓
validate()              物理边界校验
```

### 重构后：LoRA 替换/增强 llm_extractor 的 LLM 后端

```
用户 NL
  ↓
regex_extractor.py      确定性正则（REGEX_HIGH，权威，不变）
  ↓
needs_llm?  ── 否 → merge
  ↓ 是
┌─────────────────────────────────────────────┐
│  param_extractor.py（新统一接口）            │
│    后端选择（config 可配）：                  │
│    1. llama-server + Qwen2.5-3B（现有基线）   │
│    2. Qwen2.5-7B + LoRA adapter（增强）       │
│       ↑ 优先；adapter 不在则回退 1             │
│  输出统一：扁平 field/value/quote 数组         │
│  （与现 llm_extractor 输出格式一致）          │
└─────────────────────────────────────────────┘
  ↓
merge.py（不变）        正则优先、LLM 补缺
  ↓
inference.py → validate（不变）
```

**关键：LoRA 的输出格式与 `llm_extractor.extract()` 完全一致**——
扁平 `[{"field","value","quote"}]` 数组，再走现有的 `derive_radii / verify_evidence /
check_bounds / check_consistency` 全套代码侧校验。LoRA 只负责"把 NL 抽成字段"，
所有算术、边界、一致性校验仍在代码层（`llm_extractor` 已建立的纪律不动）。

这样 `merge.py` 零改动：它只认 `llm_params` dict，不关心后端是裸 llama-server 还是 LoRA。

---

## 三、文件改造清单

### `lora/` 目录（重构）

```
lora/
├── generate_sft_data.py   重写：NL → params JSON，覆盖全构型
├── train_lora.py          小改：数据格式 NL→params（非 NL→script）
├── inference.py           重写：NL → params 数组（喂给 merge）
├── sft_data.json          重生成（~1000-2000 条，全构型）
├── README.md              新增：定位、训练、接入说明
└── lora_adapter/          训练产物（.gitignore，不入库）
```

### `src/` 改动（最小）

| 文件 | 改动 | 说明 |
|------|------|------|
| `config.py` | +`LLM_USE_LORA`、`LORA_ADAPTER_DIR` | 布尔开关 + adapter 路径；env 覆盖 |
| `llm_extractor.py` | 新增 `_extract_via_lora()` 分支 | adapter 存在时走 LoRA，否则现状；输出格式不变 |
| `pipeline.py` | 无改动 | 它调 `_llm.extract()`，接口不变 |
| `merge.py` | 无改动 | 只认 `llm_params` dict |

### 新增 `lora/README.md`

记录：定位（参数解析增强，非脚本生成）、训练命令、adapter 接入开关、
与 `llm_extractor` 的分工、为什么不再生成脚本。

---

## 四、SFT 数据重构（最关键的一步）

### 任务格式变更

**旧**（Alpaca NL→script）：
```json
{"instruction": "你是OpenMC建模助手…生成脚本",
 "input": "富集度4.5%的UO2…",
 "output": "import openmc, json…（完整脚本）"}
```

**新**（NL→params 扁平数组，对齐 `llm_extractor` 的输出契约）：
```json
{"instruction": "你是核工程参数抽取器。抽取参数输出JSON数组…（同 llm_extractor.SYSTEM_PROMPT）",
 "input": "19根高富集度UO2燃料圆柱，富集度89.4%，三角形排列，栅距8.32cm，不锈钢包壳外径8.3cm壁厚0.30cm，活性高度37cm，轻水慢化，温度291K，底部及侧向轻水反射层30cm",
 "output": "[{\"field\":\"fuel\",\"value\":\"UO2\",\"quote\":\"UO2燃料\"},{\"field\":\"enrichment\",\"value\":0.894,\"quote\":\"富集度89.4%\"},{\"field\":\"n_pins\",\"value\":19,\"quote\":\"19根\"},{\"field\":\"lattice_type\",\"value\":\"hex\",\"quote\":\"三角形排列\"},{\"field\":\"pitch_cm\",\"value\":8.32,\"quote\":\"栅距8.32cm\"},{\"field\":\"clad_material\",\"value\":\"SS304\",\"quote\":\"不锈钢包壳\"},{\"field\":\"clad_outer_diameter_cm\",\"value\":8.3,\"quote\":\"外径8.3cm\"},{\"field\":\"clad_wall_thickness_cm\",\"value\":0.30,\"quote\":\"壁厚0.30cm\"},{\"field\":\"active_height_cm\",\"value\":37,\"quote\":\"活性高度37cm\"},{\"field\":\"moderator\",\"value\":\"H2O\",\"quote\":\"轻水慢化\"},{\"field\":\"moderator_temp_K\",\"value\":291,\"quote\":\"温度291K\"},{\"field\":\"reflector_material\",\"value\":\"H2O\",\"quote\":\"轻水反射层\"},{\"field\":\"reflector_thickness_cm\",\"value\":30,\"quote\":\"30cm\"},{\"field\":\"reflector_sides\",\"value\":[\"bottom\",\"side\"],\"quote\":\"底部及侧向\"}]"}
```

- `instruction` 直接复用 `llm_extractor.SYSTEM_PROMPT`（字段说明、enrichment 份额化、直径不除2 等纪律全继承）
- `output` 是 `llm_extractor.parse_llm_output` 能直接吃的扁平数组
- **下游所有代码侧校验（derive_radii / verify_evidence / check_bounds / check_consistency）原样复用**——LoRA 只产原始量，算术与校验仍在代码

### `generate_sft_data.py` 重写：全构型覆盖

用现有网格×措辞框架，但构型维度从"只有 UO2/H2O/方形"扩展到模板全分支：

| 构型维度 | 取值 | 估计条数 |
|----------|------|----------|
| UO2 方形栅元（GP 域） | 7 富集度 × 5 栅距 × 5 温度 × 5 措辞 | ~175 |
| MOX | 6 Pu 点 × 3 措辞 | ~18 |
| 六角栅格 | 19/37 棒 × 3 栅距 × 3 措辞 | ~18 |
| 方形组件 | 17×17，含/不含控制棒/毒物 × 3 措辞 | ~12 |
| D2O / 石墨 / 混合慢化剂 | 3 慢化剂 × 3 富集度 × 3 措辞 | ~27 |
| 反射层 | 4 材料 × 3 方位组合 × 3 措辞 | ~36 |
| 板 / 球 | 各 3 措辞 | ~6 |
| 装量反推密度 | Hcf003 类（fuel_mass_g，无芯块半径）× 5 | ~5 |
| 显式同位素 | 234U/235U/238U wt% × 3 | ~3 |
| 措辞扰动（同义/口语/缺单位/错别字） | 跨构型随机注入 | ~200 |
| **合计** | | **~500-600 基础 + 扰动 ≈ 1000-1200** |

每个构型的 target params 用**代码生成**（调 `param_parser` + `inference` 把 NL 解析成正确 params，
再序列化成扁平数组），保证标签 100% 正确——这正是 `generate_sft_data.py` 现在做的事
（用 `generate_script` 当标签源），只是把标签源从"脚本"换成"params 数组"，构型域从 GP 扩到全分支。

---

## 五、训练与接入

### `train_lora.py`（小改）

- 数据加载从 `sft_data.json` 读 NL→params（非脚本）
- `max_len` 可降到 1024（params 数组比脚本短得多，训练更快）
- 其余（4-bit / cosine / PEFT / target_modules）不动

### `inference.py`（重写）

```python
def extract_params(query, base, adapter):
    """NL → 扁平 params 数组（喂给 merge.llm_params）。
    adapter 不存在时 raise / 返回 None，由调用方回退裸 llama-server。"""
    # 加载 base + LoRA，apply_chat_template(SYSTEM_PROMPT + query)
    # 生成 JSON 数组文本，json.loads 解析
    # 失败（JSON 不合法）→ 返回 None，调用方回退
```

### `llm_extractor.py`（加分支）

在 `extract()` 里，调 LLM 前判断：
```python
if config.LLM_USE_LORA and Path(config.LORA_ADAPTER_DIR).exists():
    raw = _extract_via_lora(query)   # 走 LoRA
    if raw is None:                   # LoRA 失败（JSON 解析错/模型崩）
        raw = _call_llm(messages)     # 回退裸 llama-server
else:
    raw = _call_llm(messages)         # 现状
```
后续 `parse_llm_output / derive_radii / verify_evidence / check_*` 全不变。

### `config.py`（加两行）

```python
LLM_USE_LORA = os.environ.get("LLM_USE_LORA","").lower() in ("1","true","yes") \
               or _ov("llm_use_lora", False)
LORA_ADAPTER_DIR = _path("LORA_ADAPTER_DIR", "lora_adapter_dir", "lora/lora_adapter")
```
默认关，env / config.local.json 开。

---

## 六、为什么这样改是对的

1. **分工清晰，无重叠**：确定性模板管"params→脚本"（强项，可复现），LoRA 管"NL→params"（LLM 强项，鲁棒）。LoRA 不再和模板抢活。
2. **覆盖面对齐真实能力**：训练数据从 175 个 GP 点扩到全构型，LoRA 才真正见过"novel configs"。
3. **代码侧校验纪律不动**：LoRA 只产原始量，算术（直径÷2、内径=外径-壁厚、装量反推）、物理边界、跨字段一致性全在代码层——`llm_extractor` 已建立的"LLM 不碰算术"纪律完整继承。
4. **接入零侵入**：`merge.py` / `pipeline.py` 零改动；只 `llm_extractor` 加一个后端分支、`config.py` 加两个开关。
5. **可回退**：adapter 不在 / LoRA 输出非法 → 自动回退裸 llama-server → 再回退纯正则。三级降级链不破坏。
6. **训练成本下降**：params 数组比脚本短，`max_len` 减半，训练更快、显存更省。

---

## 七、落地顺序（建议）

| 步骤 | 动作 | 是否需 GPU | 产出 |
|------|------|-----------|------|
| 1 | 重写 `generate_sft_data.py`（NL→params，全构型） | 否 | 新数据生成器 |
| 2 | 重跑生成 `sft_data.json`（~1000-1200 条） | 否 | 新数据集 |
| 3 | 小改 `train_lora.py`（数据格式） | 否 | 可训练脚本 |
| 4 | 重写 `inference.py`（NL→params 数组） | 否 | 推理脚本 |
| 5 | `llm_extractor.py` 加 LoRA 后端分支 + `config.py` 开关 | 否 | 接入完成 |
| 6 | 新增 `lora/README.md` | 否 | 文档 |
| 7 | 云 GPU 训练 adapter | 是 | `lora_adapter/` |
| 8 | 端到端验证：LoRA 抽参 → merge → 模板生成 → VM 真跑 | 否 | 验证报告 |

步骤 1-6 全部不需要 GPU，可立即做；7 需要云 GPU（≥16GB）；8 需 VM。
建议先做 1-6，把"地基"铺好，adapter 训练是最后一公里。