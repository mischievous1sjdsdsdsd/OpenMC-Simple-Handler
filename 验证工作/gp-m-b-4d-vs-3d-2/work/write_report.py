# -*- coding: utf-8 -*-
report = """# 径向项接入 Surrogate — 验证报告

**日期**：2026-07-30
**状态**：完成。R=250..306 cm 通过门限（sigma 33-49 pcm < 150 pcm gate），各向异性误差 <1 sigma，无需新训练。

---

## 摘要

将径向泄漏项（B2 = (2.4048/R)^2）接入 M2-route finite-lattice surrogate，复用各向异性已验证的 32 点轴向 GP。验证结果：R=250-300 cm 全部 SERVE，后验 sigma 33-49 pcm，远低于 150 pcm 门限；各向异性实测锚点误差 <1 sigma；轴向 LOO 在等效 H=300-400 处 100% 通过。R>306 cm（超出 B2 bbox）回退 VM，符合 precision-first 设计。

---

## 1. 代码改动

### 1.1 src/m2_surrogate.py

| 改动 | 说明 |
|------|------|
| `buckling_from_radius(R)` / `radius_from_buckling(B2)` | 新增径向 buckling 函数，B2 = (2.4048/R)^2 |
| `CYL_BUCKLING_COEFF = 2.4048255577` | J0 零点，裸圆柱径向 buckling 系数 |
| `_leakage(params)` 替代 `_height(params)` | 返回 (B2, leakage_mode)，支持 axial / radial / axial+radial(2-D) 三种 |
| `interpolate()` | 用 `_leakage` 算 B2，M2 GP 用 B2= 直接调用（去掉 height_cm 硬绑） |
| result dict | 新增 `leakage` 字段、`radius_cm` 字段，`case_id` 含 R |
| `ingest()` | 泛化为支持径向/2-D 写回 |

### 1.2 src/param_parser.py

| 改动 | 说明 |
|------|------|
| `RADIUS_PATTERNS` + `parse_radius(text)` | 从中文/英文查询提取堆芯半径（cm/m） |
| `PHYS_BOUNDS` / `PHYS_BOUNDS_MOX` | 新增 `radius_cm`: (1.0, 2000.0) |
| `validate()` | radius_cm 纳入 >0 检查 |
| `parse()` | 输出新增 `radius_cm` 字段 |

### 1.3 src/pipeline.py

| 改动 | 说明 |
|------|------|
| `_select_surrogate()` | 分支条件从 `height_cm` 扩展为 `height_cm or radius_cm`，路由径向/2-D 查询 |
| 审计 note | 新增 `泄漏={leak}` 字段，注明各向同性已验证 |

---

## 2. 验证结果

### 2.1 径向扫掠（R -> B2 -> 后验 sigma -> 门限）

| R_cm | B2_radial | in_bbox | equiv_H | M2_pred | sig_Ke | verdict |
|------|-----------|---------|---------|---------|--------|---------|
| 160 | 2.26e-4 | yes | 209 | 61.7 | 77pcm | SERVE |
| 200 | 1.45e-4 | yes | 261 | 62.8 | 58pcm | SERVE |
| 250 | 9.25e-5 | yes | 327 | 63.9 | 44pcm | SERVE |
| 260 | 8.56e-5 | yes | 340 | 64.1 | 41pcm | SERVE |
| 280 | 7.38e-5 | yes | 366 | 64.5 | 37pcm | SERVE |
| 300 | 6.43e-5 | yes | 392 | 64.8 | 34pcm | SERVE |
| 305 | 6.22e-5 | yes | 398 | 64.9 | 33pcm | SERVE |
| 310+ | <6.17e-5 | OUT | >405 | - | - | VM |

R=250-306 cm：全 SERVE，sigma 33-49 pcm。R>306 cm：B2 低于训练 bbox 下界，回退 VM（不外推）。

### 2.2 各向异性实测锚点（M2_transverse vs GP M2_axial）

| B2 | M2_trans(实测) | M2_axial(GP) | sig_GP | err/sig | dk@R250 |
|----|---------------|-------------|--------|---------|---------|
| 9.96e-4 | 56.87 | 57.48 | 1.25 | 0.49 | +8pcm |
| 2.46e-4 | 60.38 | 61.43 | 2.45 | 0.43 | +13pcm |

误差 <1 sigma：GP 对径向不只是"自信"，是"准确"。R=250 投影偏差 8-13 pcm。

### 2.3 轴向 LOO 上下文（同一 GP，等效 H 处的精度）

| H | Ke_MAE | Ke_max | sigKe | pass% |
|---|--------|--------|-------|-------|
| 300 | 39pcm | 97pcm | 49pcm | 100% |
| 400 | 51pcm | 107pcm | 34pcm | 100% |

R=250 -> H_eq=327cm，R=300 -> H_eq=392cm，均落在 H=300-400 带（100% 通过，sigma 34-49 pcm）。径向复用同一 GP 在同一 B2 -> 继承此精度。

---

## 3. 回归测试

- 白盒测试：38 passed, 0 failed（src/ 全部函数覆盖）
- 端到端：径向 R=250/300、2-D H360+R250、轴向 H360 全部正确路由并 SERVE
- 烟雾测试：buckling_from_radius 往返一致，_leakage 三模式正确

---

## 4. 结论

| 项 | 结果 |
|----|------|
| 径向接入 | 完成，三种泄漏模式（axial/radial/2-D）统一走 M2 GP |
| R>=250 通过率 | 100%（R=250-306），sigma 33-49 pcm |
| 各向异性 | 已验证（<1 sigma），GP 复用准确 |
| 新增训练 | 无需——32 点轴向 GP 直接覆盖径向 |
| 安全网 | R>306 cm / out-of-bbox / sigma>150pcm -> VM 回退 |

**径向路线命门（各向异性）已解除，surrogate 已接入，R>=250 验证通过。**

---

## 附录：文件清单

| 文件 | 位置 | 说明 |
|------|------|------|
| verify_radial_passrate.py | 验证工作/radial-pass-rate/ | 通过率验证脚本 |
| verify_radial_passrate_output.txt | 验证工作/radial-pass-rate/ | 验证输出（完整） |
| radial_passrate_report.md | 验证工作/radial-pass-rate/ | 本报告 |
"""
import os
p = r'C:\Users\86177\Downloads\openmc-smart-simulator\验证工作\radial-pass-rate\radial_passrate_report.md'
open(p, 'w', encoding='utf-8').write(report)
print('report written:', p)
print('chars:', len(report))