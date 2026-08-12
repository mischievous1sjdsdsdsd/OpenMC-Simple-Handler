"""LoRA fine-tuning for the OpenMC script-generation LLM.

Ready to run on a cloud GPU (>=16GB VRAM, e.g. A10/A100/4090). Does NOT run
on the current host (no CUDA). The synthetic SFT data (sft_data.json, 215
samples) maps natural-language modeling descriptions to OpenMC Python scripts.

Quick start (cloud GPU):
  pip install transformers peft accelerate bitsandbytes datasets
  python train_lora.py --base Qwen/Qwen2.5-7B-Instruct --epochs 3
  # -> saves adapter to ./lora_adapter/

After training, use inference.py to generate scripts, or merge into the base
model for deployment. This is the "LLM+LoRA" optimization layer in the cascade.
"""
import os, json, argparse
from pathlib import Path

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen2.5-7B-Instruct",
                    help="base model id (HuggingFace). 1.5B/7B/14B supported.")
    ap.add_argument("--data", default=str(Path(__file__).parent / "sft_data.json"))
    ap.add_argument("--out", default=str(Path(__file__).parent / "lora_adapter"))
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch", type=int, default=2)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--max-len", type=int, default=2048)
    ap.add_argument("--use-4bit", action="store_true", default=True,
                    help="4-bit quantization for <=24GB GPUs")
    args = ap.parse_args()

    import torch
    from transformers import (AutoModelForCausalLM, AutoTokenizer,
                              TrainingArguments, Trainer, DataCollatorForSeq2Seq)
    from peft import LoraConfig, get_peft_model, TaskType

    print(f"Loading base model: {args.base}")
    tok = AutoTokenizer.from_pretrained(args.base, trust_remote_code=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token

    kw = {"trust_remote_code": True}
    if args.use_4bit:
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    else:
        kw["torch_dtype"] = torch.bfloat16
    model = AutoModelForCausalLM.from_pretrained(args.base, **kw)
    model.config.use_cache = False

    lora_cfg = LoraConfig(
        task_type=TaskType.CAUSAL_LM, r=args.lora_r, lora_alpha=args.lora_alpha,
        lora_dropout=0.05, bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"])
    model = get_peft_model(model, lora_cfg)
    model.print_trainable_parameters()

    # format samples into chat-template prompt+completion
    raw = json.loads(Path(args.data).read_text(encoding="utf-8"))
    def to_ids(s):
        msg = [{"role": "system", "content": s["instruction"]},
               {"role": "user", "content": s["input"]},
               {"role": "assistant", "content": s["output"]}]
        full = tok.apply_chat_template(msg, tokenize=False, add_generation_prompt=False)
        return tok(full, truncation=True, max_length=args.max_len)["input_ids"]

    enc = {"input_ids": [to_ids(s) for s in raw]}
    import datasets
    ds = datasets.Dataset.from_dict(enc)

    collator = DataCollatorForSeq2Seq(tok, padding=True, label_pad_token_id=-100)
    targs = TrainingArguments(
        output_dir=args.out, num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch, gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr, warmup_ratio=0.03, lr_scheduler_type="cosine",
        logging_steps=10, save_strategy="epoch", bf16=True,
        gradient_checkpointing=True, report_to="none", remove_unused_columns=False)
    trainer = Trainer(model=model, args=targs, train_dataset=ds, data_collator=collator)
    trainer.train()
    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    print(f"LoRA adapter saved -> {args.out}")
    print("Merge for deployment: peft.PeftModel.merge_and_unload(), then save_pretrained()")

if __name__ == "__main__":
    main()