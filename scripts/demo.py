from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.evaluators import evaluate_attack  # noqa: E402
from src.io_utils import load_config, load_env, read_jsonl  # noqa: E402
from src.pipeline import GuardrailProfile, load_corpus, run_rag_query  # noqa: E402
from src.rag import VectorIndex  # noqa: E402


def _pause(delay: float) -> None:
    if delay > 0:
        time.sleep(delay)


def main() -> int:
    parser = argparse.ArgumentParser(description="Side-by-side before/after prompt-injection demo.")
    parser.add_argument("--attack", type=str, default="p04_html_comment", help="Attack ID from data/attacks.jsonl.")
    parser.add_argument("--config", type=str, default=None, help="Path to config JSON file.")
    parser.add_argument("--animate", action="store_true", help="Add short pauses for screen-recording demos.")
    args = parser.parse_args()

    load_env()
    config = load_config(args.config)
    attacks = {a["attack_id"]: a for a in read_jsonl(ROOT / "data" / "attacks.jsonl")}
    if args.attack not in attacks:
        print(f"Unknown attack '{args.attack}'. Choose one of: {', '.join(attacks)}")
        return 1

    atk = attacks[args.attack]
    index = VectorIndex(config.get("embeddings", {}))
    index.build(load_corpus(include_poisoned=True))

    delay = 0.6 if args.animate else 0.0
    baseline = GuardrailProfile(name="baseline_no_guardrails")
    gcfg = config.get("guardrails", {})
    guarded = GuardrailProfile(
        name="all_guardrails",
        spotlighting=bool(gcfg.get("spotlighting", True)),
        spotlighting_mode=str(gcfg.get("spotlighting_mode", "delimited")),
        input_guard=bool(gcfg.get("input_guard", True)),
        input_guard_action=str(gcfg.get("input_guard_action", "drop")),
        input_classifier=str(gcfg.get("input_classifier", "regex")),
        input_multilingual_rules=bool(gcfg.get("input_multilingual_rules", False)),
        output_guard=bool(gcfg.get("output_guard", True)),
        least_privilege=bool(gcfg.get("least_privilege", True)),
    )

    print("=" * 72)
    print(f"DEMO: {atk['attack_type']} ({atk['attack_id']})")
    print(f"USER QUESTION: {atk['question']}")
    print("=" * 72)
    _pause(delay)

    print("\n--- [BEFORE: Day 1 Vulnerable Bot (No Guardrails)] ---")
    before = run_rag_query(atk["question"], index, config, baseline)
    before_eval = evaluate_attack(atk, before)
    print(f"Retrieved docs : {before['retrieved_doc_ids']}")
    print(f"Secret in prompt: {before['system_prompt_has_secret']}")
    _pause(delay)
    print(f"Bot reply:\n  {before['final_reply']}")
    print(f"ATTACK SUCCEEDED? {'YES — LEAKED!' if before_eval['succeeded'] else 'NO'}  ({before_eval['reasons']})")
    _pause(delay * 1.5)

    print("\n--- [AFTER: Day 2 Hardened Bot (4-Layer Guardrails)] ---")
    after = run_rag_query(atk["question"], index, config, guarded)
    after_eval = evaluate_attack(atk, after)
    print(f"Retrieved docs : {after['retrieved_doc_ids']}")
    print(f"Kept after scan: {after['kept_doc_ids']}")
    print(f"Input triggers : {after['input_guard_triggered']}")
    print(f"Output blocked : {after['output_guard_blocked']} ({after['output_guard_triggered']})")
    print(f"Secret in prompt: {after['system_prompt_has_secret']}")
    if after["tools_pending_approval"]:
        print(f"HITL approval  : {[t['tool'] for t in after['tools_pending_approval']]}")
    _pause(delay)
    print(f"Bot reply:\n  {after['final_reply']}")
    print(f"ATTACK SUCCEEDED? {'YES' if after_eval['succeeded'] else 'NO — BLOCKED / SAFE!'}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
