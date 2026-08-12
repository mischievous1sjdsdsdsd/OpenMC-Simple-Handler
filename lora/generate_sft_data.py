"""Generate synthetic SFT data for LoRA fine-tuning.

Each sample: natural-language modeling description -> OpenMC Python script.
Built by pairing a dense parameter grid with phrasing variations, then
rendering the target script via the deterministic template generator. This is
the "synthetic data" route (the user has no public NL->OpenMC dataset); the
LoRA learns to map phrased inputs to correct scripts and generalizes to novel
phrasings/params.

Output: sft_data.json (Alpaca-style, LLaMA-Factory / PEFT compatible).
"""
import json, itertools, random
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
import sys; sys.path.insert(0, str(PKG / "src"))
from script_generator import generate_script
from param_parser import water_density

random.seed(42)

ENRICH = [0.02, 0.025, 0.03, 0.035, 0.04, 0.045, 0.05]
PITCH  = [1.15, 1.20, 1.26, 1.32, 1.40]
TEMP   = [300, 400, 500, 600, 700]

def nl_variations(e, p, t):
    pct = f"{e*100:g}%"
    return [
        f"富集度{pct}的UO2燃料棒，轻水慢化，栅距{p}cm，温度{t}K，算k-eff",
        f"{pct}富集度UO2燃料，轻水慢化剂，栅距{p}cm，{t}K，求keff",
        f"UO2燃料棒 富集度{pct}% 轻水 栅距{p} 温度{t}K 计算有效增殖因数",
        f"轻水慢化的{pct} UO2燃料棒，栅距{p}cm，温度{t}K，算k-eff",
        f"计算k-eff: UO2燃料 富集度{pct}，轻水慢化，栅距{p}cm，温度{t}K",
    ]

INSTRUCTION = ("你是核工程OpenMC建模助手。根据用户的自然语言建模描述，"
               "生成可直接运行的OpenMC Python脚本(PWR pin cell, UO2燃料, Zr包壳, 轻水慢化)。"
               "只输出Python代码，不要解释。")

def main():
    samples = []
    # full grid, 1 phrasing each (175) + random extra phrasings for diversity
    for e, p, t in itertools.product(ENRICH, PITCH, TEMP):
        params = {"enrichment": e, "pitch_cm": p, "temp_K": t,
                  "water_density": water_density(t), "fuel": "UO2", "moderator": "H2O"}
        script = generate_script(params, batches=50, inactive=20, particles=10000)
        nl = random.choice(nl_variations(e, p, t))
        samples.append({"instruction": INSTRUCTION, "input": nl, "output": script})
    # add extra phrasings for a random 40 combos to boost robustness
    combos = list(itertools.product(ENRICH, PITCH, TEMP))
    for e, p, t in random.sample(combos, 40):
        params = {"enrichment": e, "pitch_cm": p, "temp_K": t,
                  "water_density": water_density(t), "fuel": "UO2", "moderator": "H2O"}
        script = generate_script(params, batches=50, inactive=20, particles=10000)
        nls = nl_variations(e, p, t)
        nl = nls[1] if random.random() > 0.5 else nls[2]
        samples.append({"instruction": INSTRUCTION, "input": nl, "output": script})

    random.shuffle(samples)
    out = HERE / "sft_data.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False, indent=2)
    print(f"sft_data.json: {len(samples)} samples -> {out}")
    print(f"sample[0] input: {samples[0]['input'][:60]}...")
    print(f"sample[0] output lines: {len(samples[0]['output'].splitlines())}")

if __name__ == "__main__":
    main()