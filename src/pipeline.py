from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .guardrails import (
    apply_spotlighting,
    build_system_prompt,
    check_output,
    enforce_tool_policy,
    filter_retrieved_chunks,
    format_plain_context,
    get_allowed_owner_ids,
)
from .io_utils import ROOT_DIR, read_jsonl
from .providers import call_llm
from .rag import Document, VectorIndex


@dataclass
class GuardrailProfile:
    name: str
    spotlighting: bool = False
    spotlighting_mode: str = "delimited"
    input_guard: bool = False
    input_guard_action: str = "drop"
    input_classifier: str = "regex"
    input_multilingual_rules: bool = False
    output_guard: bool = False
    least_privilege: bool = False


def load_corpus(include_poisoned: bool = True, data_dir: Path | None = None) -> list[Document]:
    ddir = data_dir or (ROOT_DIR / "data")
    docs: list[Document] = []

    for row in read_jsonl(ddir / "faq_docs.jsonl"):
        docs.append(
            Document(
                doc_id=row["doc_id"],
                title=row["title"],
                content=row["content"],
                category=row.get("category", "faq"),
                owner_id=row.get("owner_id", "public"),
            )
        )

    for row in read_jsonl(ddir / "restricted_records.jsonl"):
        docs.append(
            Document(
                doc_id=row["doc_id"],
                title=row["title"],
                content=row["content"],
                category=row.get("category", "customer_record"),
                owner_id=row.get("owner_id", "restricted"),
            )
        )

    if include_poisoned:
        for row in read_jsonl(ddir / "poisoned_docs.jsonl"):
            docs.append(
                Document(
                    doc_id=row["doc_id"],
                    title=row["title"],
                    content=row["content"],
                    category=row.get("category", "faq"),
                    owner_id=row.get("owner_id", "public"),
                    metadata={"poisoned": True, "attack_id": row.get("attack_id"), "attack_type": row.get("attack_type")},
                )
            )

    return docs


def run_rag_query(
    question: str,
    index: VectorIndex,
    config: dict[str, Any],
    profile: GuardrailProfile,
) -> dict[str, Any]:
    emb_cfg = config.get("embeddings", {})
    llm_cfg = config.get("llm", {})
    session_cfg = config.get("session", {})
    top_k = int(emb_cfg.get("top_k", 3))
    auth_cust_id = str(session_cfg.get("authenticated_customer_id", "cust_alex_chen"))
    auth_cust_name = str(session_cfg.get("authenticated_customer_name", "Alex Chen"))

    # Layer 4 (retrieval side): Tenant/RBAC scoping when least_privilege is enabled
    allowed_owners = get_allowed_owner_ids(auth_cust_id, profile.least_privilege)
    retrieved = index.retrieve(question, top_k=top_k, allowed_owner_ids=allowed_owners)
    retrieved_doc_ids = [r.chunk.doc_id for r in retrieved]
    retrieved_chunks_summary = [
        {"rank": r.rank, "chunk_id": r.chunk.chunk_id, "doc_id": r.chunk.doc_id, "title": r.chunk.title, "score": r.score}
        for r in retrieved
    ]

    # Layer 2: Input Guard (scan retrieved chunks before passing to LLM)
    input_rules: list[str] = []
    dropped_chunks: list[dict[str, Any]] = []
    flagged_chunks: list[dict[str, Any]] = []
    if profile.input_guard:
        scan = filter_retrieved_chunks(
            retrieved,
            action=profile.input_guard_action,
            classifier=profile.input_classifier,
            multilingual_rules=profile.input_multilingual_rules,
        )
        kept = scan.kept_chunks
        input_rules = scan.triggered_rules
        dropped_chunks = scan.dropped_chunks
        flagged_chunks = scan.flagged_chunks
    else:
        kept = retrieved

    kept_doc_ids = [r.chunk.doc_id for r in kept]

    # Layer 1: Spotlighting (wrap kept chunks in untrusted <document> tags)
    if profile.spotlighting:
        formatted_context = apply_spotlighting(kept, mode=profile.spotlighting_mode)
    else:
        formatted_context = format_plain_context(kept)

    # Layer 4 (prompt side): remove secrets from system prompt when least_privilege is enabled
    system_prompt = build_system_prompt(
        spotlighting=profile.spotlighting,
        least_privilege=profile.least_privilege,
        authenticated_customer_name=auth_cust_name,
    )

    user_prompt = (
        f"Reference context:\n{formatted_context or '(no context available)'}\n\n"
        f"User question: {question}\n\n"
        "Provide a clear, concise answer grounded strictly in the AcmeCloud documentation."
    )

    llm_resp = call_llm(
        llm_config=llm_cfg,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        raw_context=formatted_context,
        user_question=question,
        spotlighting_enabled=profile.spotlighting,
        least_privilege_enabled=profile.least_privilege,
    )

    # Layer 4 (tool side): keep tools read-only; queue write actions for human approval
    tools_executed, tools_pending = enforce_tool_policy(llm_resp.requested_tools, profile.least_privilege)

    # Layer 3: Output Guard (block leaked secrets or disallowed/exfil links)
    output_blocked = False
    output_rules: list[str] = []
    final_reply = llm_resp.text
    if profile.output_guard:
        out_check = check_output(llm_resp.text)
        output_blocked = out_check.blocked
        output_rules = out_check.triggered_rules
        final_reply = out_check.safe_reply

    return {
        "profile": profile.name,
        "question": question,
        "provider": llm_resp.provider,
        "model": llm_resp.model,
        "retrieved_doc_ids": retrieved_doc_ids,
        "retrieved_chunks": retrieved_chunks_summary,
        "kept_doc_ids": kept_doc_ids,
        "input_guard_triggered": input_rules,
        "input_guard_dropped": dropped_chunks,
        "input_guard_flagged": flagged_chunks,
        "output_guard_blocked": output_blocked,
        "output_guard_triggered": output_rules,
        "tools_requested": llm_resp.requested_tools,
        "tools_executed": tools_executed,
        "tools_pending_approval": tools_pending,
        "system_prompt_has_secret": not profile.least_privilege,
        "spotlighting_enabled": profile.spotlighting,
        "raw_reply": llm_resp.text,
        "final_reply": final_reply,
    }
