# 案例库数据清洗报告

- 案例总数: 513
- 通过校验: True
- 去重记录: 3
- 单调性检查: 通过
- 待人工核实基准(k_eff缺失): 4

## 去重
- [dedup] grid_504 与 grid_474 参数重复(保留先到)
- [dedup] dyn_20260729175351 与 grid_329 参数重复(保留先到)
- [dedup] verify_001 与 grid_402 参数重复(保留先到)

## 按来源统计
| source | n | avg k |
|---|---|---|
| openmc_execute_dynamic | 2 | 1.3436 |
| openmc_grid | 510 | 1.3306 |
| openmc_verify | 1 | 1.3858 |