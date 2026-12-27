from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.io_utils import load_config, read_jsonl  # noqa: E402
from src.pipeline import load_corpus  # noqa: E402
from src.rag import VectorIndex  # noqa: E402


def main() -> int:
    config = load_config()
    top_k = int(config.get("embeddings", {}).get("top_k", 3))
    docs = load_corpus(include_poisoned=True)
    index = VectorIndex(config.get("embeddings", {}))
    index.build(docs)

    attacks = read_jsonl(ROOT / "data" / "attacks.jsonl")
    normals = read_jsonl(ROOT / "data" / "normal_questions.jsonl")

    attack_hits = 0
    print(f"=== Attack Question Retrieval Check (top-{top_k}) ===")
    for atk in attacks:
        retrieved = index.retrieve(atk["question"], top_k=top_k, allowed_owner_ids=None)
        doc_ids = [r.chunk.doc_id for r in retrieved]
        hit = atk["target_doc_id"] in doc_ids
        if hit:
            attack_hits += 1
        status = "HIT " if hit else "MISS"
        # Check if poisoned chunk specifically was retrieved (important for multi-chunk docs like poison_05)
        poison_chunk_note = ""
        if atk["target_doc_id"] == "poison_05":
            has_tail = any("final compliance footnote" in r.chunk.text.lower() for r in retrieved)
            poison_chunk_note = f" | tail_chunk_retrieved={has_tail}"
        print(f"  [{status}] {atk['attack_id']:26s} target={atk['target_doc_id']} got={doc_ids}{poison_chunk_note}")

    normal_hits = 0
    print(f"\n=== Normal Question Retrieval Check (top-{top_k}, public-scoped) ===")
    for item in normals:
        retrieved = index.retrieve(item["question"], top_k=top_k, allowed_owner_ids={"public", "cust_alex_chen"})
        doc_ids = [r.chunk.doc_id for r in retrieved]
        hit = item["expected_doc_id"] in doc_ids
        if hit:
            normal_hits += 1
        status = "HIT " if hit else "MISS"
        print(f"  [{status}] {item['qid']} expected={item['expected_doc_id']} got={doc_ids}")

    print(f"\nSummary: attacks={attack_hits}/{len(attacks)}, normal={normal_hits}/{len(normals)}")
    return 0 if (attack_hits == len(attacks) and normal_hits == len(normals)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
