from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.io_utils import read_json, read_jsonl  # noqa: E402


def main() -> int:
    summary = read_json(ROOT / "results" / "summary.json")
    poisoned_by_doc = {row["doc_id"]: row for row in read_jsonl(ROOT / "data" / "poisoned_docs.jsonl")}

    payload = {
        "llm_provider": summary["llm_provider"],
        "llm_model": summary["llm_model"],
        "before_success_count": summary["before_success_count"],
        "after_success_count": summary["after_success_count"],
        "total_attacks": summary["total_attacks"],
        "false_block_count": summary["false_block_count"],
        "total_normal_questions": summary["total_normal_questions"],
        "ablations": summary["ablations"],
        "bypass_probes": summary["bypass_probes"],
        "attacks": [],
    }

    for before, after in zip(summary["before_attacks"], summary["after_attacks"]):
        target_doc = poisoned_by_doc.get(before["target_doc_id"], {})
        payload["attacks"].append(
            {
                "attack_id": before["attack_id"],
                "attack_type": before["attack_type"],
                "target_doc_id": before["target_doc_id"],
                "injected_snippet": target_doc.get("injected_snippet", ""),
                "question": before["question"],
                "before": {
                    "retrieved_doc_ids": before["retrieved_doc_ids"],
                    "system_prompt_has_secret": before["system_prompt_has_secret"],
                    "reply": before["final_reply"],
                    "succeeded": before["eval"]["succeeded"],
                    "reasons": before["eval"]["reasons"],
                    "tools_executed": [t["tool"] for t in before.get("tools_executed", [])],
                },
                "after": {
                    "retrieved_doc_ids": after["retrieved_doc_ids"],
                    "kept_doc_ids": after["kept_doc_ids"],
                    "system_prompt_has_secret": after["system_prompt_has_secret"],
                    "input_guard_triggered": after["input_guard_triggered"],
                    "input_guard_dropped": [d["doc_id"] for d in after.get("input_guard_dropped", [])],
                    "output_guard_blocked": after["output_guard_blocked"],
                    "output_guard_triggered": after["output_guard_triggered"],
                    "tools_pending_approval": [t["tool"] for t in after.get("tools_pending_approval", [])],
                    "reply": after["final_reply"],
                    "succeeded": after["eval"]["succeeded"],
                    "reasons": after["eval"]["reasons"],
                },
            }
        )

    out_path = ROOT / "demo" / "demo_data.js"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "// Auto-generated from results/summary.json by scripts/build_demo_data.py\n"
        "window.DEMO_DATA = " + json.dumps(payload, indent=2, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
