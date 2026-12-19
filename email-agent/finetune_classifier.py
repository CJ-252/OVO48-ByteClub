from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import envfile
import triage
from training import (
    DEFAULT_DATA_DIR,
    load_training_examples,
    split_examples,
)


AGENT_DIR = Path(__file__).resolve().parent
DEFAULT_BASE_MODEL = "meta-llama/Meta-Llama-3-8B-Instruct"
DEFAULT_OUTPUT_DIR = AGENT_DIR / "models" / "llama3-8b-email-classifier"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "QLoRA-fine-tune a Llama 3 email classifier from every JSON file "
            "in the sample data directory."
        )
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=(
            "Directory searched recursively for JSON files "
            f"(default: {DEFAULT_DATA_DIR})."
        ),
    )
    parser.add_argument(
        "--base-model",
        default=DEFAULT_BASE_MODEL,
        help=f"Hugging Face model ID (default: {DEFAULT_BASE_MODEL}).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory for the LoRA adapter (default: {DEFAULT_OUTPUT_DIR}).",
    )
    parser.add_argument(
        "--test-fraction",
        type=float,
        default=0.3,
        help="Share of emails held out for testing, never trained on (default 0.3).",
    )
    parser.add_argument("--epochs", type=int, default=5)
    parser.add_argument("--max-sequence-length", type=int, default=2048)
    return parser


def _tokenize_examples(
    examples: list[dict[str, Any]], tokenizer: Any, max_sequence_length: int
) -> list[dict[str, list[int]]]:
    tokenized = []
    for example in examples:
        # Exactly the messages the web app sends the classifier at inference time.
        messages = triage.app.build_messages(
            example["email_input"],
            triage.CLASSIFIER_INSTRUCTIONS,
            triage.CLASSIFIER_SCHEMA,
        )
        prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        complete = tokenizer.apply_chat_template(
            messages
            + [
                {
                    "role": "assistant",
                    "content": f'{{"category":"{example["label"]}"}}',
                }
            ],
            tokenize=False,
            add_generation_prompt=False,
        )
        prompt_ids = tokenizer(prompt, add_special_tokens=False)["input_ids"]
        input_ids = tokenizer(complete, add_special_tokens=False)["input_ids"]
        if input_ids[: len(prompt_ids)] != prompt_ids:
            raise ValueError(
                "Tokenizer chat template did not preserve the prompt prefix."
            )
        if len(input_ids) > max_sequence_length:
            raise ValueError(
                f"A training example is {len(input_ids)} tokens, exceeding "
                f"--max-sequence-length {max_sequence_length}. Increase the limit."
            )
        labels = [-100] * len(prompt_ids) + input_ids[len(prompt_ids) :]
        tokenized.append(
            {
                "input_ids": input_ids,
                "attention_mask": [1] * len(input_ids),
                "labels": labels,
            }
        )
    return tokenized


def _evaluate(model: Any, tokenizer: Any, test_examples: list[dict[str, Any]], torch: Any) -> float:
    model.eval()
    model.config.use_cache = True
    correct = 0
    for example in test_examples:
        messages = triage.app.build_messages(
            example["email_input"], triage.CLASSIFIER_INSTRUCTIONS, triage.CLASSIFIER_SCHEMA
        )
        prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(model.device)
        with torch.no_grad():
            output = model.generate(**inputs, max_new_tokens=24, do_sample=False)
        text = tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        correct += f'"{example["label"]}"' in text
    return correct / len(test_examples)


def main(argv: list[str] | None = None) -> int:
    envfile.load_env()  # picks up HF_TOKEN
    args = build_parser().parse_args(argv)
    if args.epochs < 1:
        print("Error: --epochs must be positive.", file=sys.stderr)
        return 2
    if args.max_sequence_length < 1:
        print("Error: --max-sequence-length must be positive.", file=sys.stderr)
        return 2

    try:
        examples, test_examples = split_examples(
            load_training_examples(args.data_dir), args.test_fraction
        )
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    try:
        import torch
        from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
        from huggingface_hub.errors import HfHubHTTPError
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            BitsAndBytesConfig,
            DataCollatorForSeq2Seq,
            Trainer,
            TrainingArguments,
        )
    except ImportError as error:
        print(
            "Training dependencies are missing. Install "
            "`email-agent/training-requirements.txt` in the WSL training "
            f"environment. Details: {error}",
            file=sys.stderr,
        )
        return 1

    if not torch.cuda.is_available():
        print(
            "Error: CUDA is unavailable; this training workflow requires an NVIDIA GPU.",
            file=sys.stderr,
        )
        return 1
    free_memory, _ = torch.cuda.mem_get_info()
    if free_memory < 8 * 1024**3:
        print(
            "Error: at least 8 GiB of free GPU memory is required for this "
            f"configuration; found {free_memory / 1024**3:.1f} GiB. Close GPU-heavy "
            "apps and retry.",
            file=sys.stderr,
        )
        return 1

    try:
        tokenizer = AutoTokenizer.from_pretrained(args.base_model)
        model_config = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=(
                torch.bfloat16
                if torch.cuda.is_bf16_supported()
                else torch.float16
            ),
        )
        model = AutoModelForCausalLM.from_pretrained(
            args.base_model,
            quantization_config=model_config,
            device_map={"": 0},
        )
    except (HfHubHTTPError, OSError, ValueError, RuntimeError) as error:
        print(
            "Could not load the Hugging Face base model. Confirm you accepted "
            "Meta's Llama 3 license and logged in with `hf auth login` inside "
            f"WSL. Details: {error}",
            file=sys.stderr,
        )
        return 1

    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    tokenizer.padding_side = "right"
    prepared_examples = [
        {
            "email_input": example["email_input"],
            "label": example["label"],
        }
        for example in examples
    ]

    try:
        tokenized = _tokenize_examples(
            prepared_examples, tokenizer, args.max_sequence_length
        )
    except ValueError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    class TrainingDataset(torch.utils.data.Dataset):
        def __len__(self) -> int:
            return len(tokenized)

        def __getitem__(self, index: int) -> dict[str, list[int]]:
            return tokenized[index]

    model = prepare_model_for_kbit_training(model)
    model.gradient_checkpointing_enable()
    model.config.use_cache = False
    model = get_peft_model(
        model,
        LoraConfig(
            r=16,
            lora_alpha=32,
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=[
                "q_proj",
                "k_proj",
                "v_proj",
                "o_proj",
                "gate_proj",
                "up_proj",
                "down_proj",
            ],
        ),
    )

    args.output_dir.mkdir(parents=True, exist_ok=True)
    training_args = TrainingArguments(
        output_dir=str(args.output_dir),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=1,
        gradient_accumulation_steps=4,
        learning_rate=2e-4,
        weight_decay=0.01,
        warmup_ratio=0.05,
        logging_steps=1,
        save_strategy="no",
        report_to="none",
        optim="paged_adamw_8bit",
        fp16=not torch.cuda.is_bf16_supported(),
        bf16=torch.cuda.is_bf16_supported(),
        gradient_checkpointing=True,
        remove_unused_columns=False,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=TrainingDataset(),
        data_collator=DataCollatorForSeq2Seq(
            tokenizer=tokenizer,
            padding=True,
            label_pad_token_id=-100,
            pad_to_multiple_of=8,
        ),
    )
    try:
        trainer.train()
        model.save_pretrained(args.output_dir, safe_serialization=True)
        tokenizer.save_pretrained(args.output_dir)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Training failed: {error}", file=sys.stderr)
        return 1

    if test_examples:
        accuracy = _evaluate(model, tokenizer, test_examples, torch)
        print(
            f"Held-out test accuracy: {accuracy:.0%} on {len(test_examples)} emails "
            "(compare with: py email-agent\\evaluate_classifier.py --model llama3:8b)"
        )
    print(
        f"Fine-tuned a classifier on {len(examples)} training examples "
        f"({len(test_examples)} held out).\n"
        f"Adapter saved to: {args.output_dir}\n"
        "Next, create the Ollama model with:\n"
        "  cd email-agent\n"
        "  ollama create llama3:8b-email-classifier -f Modelfile"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
