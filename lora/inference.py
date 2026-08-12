"""LoRA-enhanced inference: NL modeling description -> OpenMC Python script.

Loads base model + LoRA adapter and generates a script. This replaces the
deterministic template generator in the cascade for novel configs once the
adapter is trained. Falls back to the template generator if no adapter/GPU.

Usage:
  python inference.py "富集度4.5%的UO2燃料棒，轻水慢化，栅距1.26cm，温度600K" \
      --base Qwen/Qwen2.5-7B-Instruct --adapter ./lora_adapter
"""
import argparse, sys
from pathlib import Path

def generate_with_lora(query, base, adapter):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import PeftModel
    tok = AutoTokenizer.from_pretrained(base, trust_remote_code=True)
    if tok.pad_token is None: tok.pad_token = tok.eos_token
    model = AutoModelForCausalLM.from_pretrained(
        base, torch_dtype=torch.bfloat16, device_map="auto", trust_remote_code=True)
    model = PeftModel.from_pretrained(model, adapter)
    model.eval()
    msg = [{"role": "system", "content": "你是核工程OpenMC建模助手，根据描述生成OpenMC Python脚本，只输出代码。"},
           {"role": "user", "content": query}]
    prompt = tok.apply_chat_template(msg, tokenize=False, add_generation_prompt=True)
    inp = tok(prompt, return_tensors="pt").to(model.device)
    with torch.no_grad():
        out = model.generate(**inp, max_new_tokens=1024, do_sample=False,
                             temperature=0.1, top_p=0.9)
    gen = tok.decode(out[0][inp["input_ids"].shape[1]:], skip_special_tokens=True)
    return gen

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--base", default="Qwen/Qwen2.5-7B-Instruct")
    ap.add_argument("--adapter", default=str(Path(__file__).parent / "lora_adapter"))
    ap.add_argument("--fallback", action="store_true",
                    help="use deterministic template generator instead of LLM")
    args = ap.parse_args()

    if args.fallback or not Path(args.adapter).exists():
        print("[fallback] no adapter found -> using deterministic template generator",
              file=sys.stderr)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        from param_parser import parse
        from script_generator import generate_script
        print(generate_script(parse(args.query)))
        return
    print(generate_with_lora(args.query, args.base, args.adapter))

if __name__ == "__main__":
    main()