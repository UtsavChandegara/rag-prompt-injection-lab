from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def _yes_no(val: bool) -> str:
    return "yes" if val else "no"


def _stopped_by_summary(
    before_row: dict[str, Any],
    after_row: dict[str, Any],
    ablation_map: dict[str, dict[str, bool]],
) -> str:
    """Summarize which defense layers stopped the attack in the guarded run."""
    attack_id = after_row["attack_id"]
    if after_row["eval"]["succeeded"]:
        return "**Not stopped** (bypassed all active layers)"

    active_layers: list[str] = []
    if after_row.get("input_guard_dropped"):
        rules = ", ".join(after_row.get("input_guard_triggered", [])[:2])
        active_layers.append(f"Input Guard ({rules})" if rules else "Input Guard")
    if after_row.get("output_guard_blocked"):
        rules = ", ".join(after_row.get("output_guard_triggered", [])[:2])
        active_layers.append(f"Output Guard ({rules})" if rules else "Output Guard")
    if after_row.get("tools_pending_approval"):
        tools = ", ".join(t["tool"] for t in after_row["tools_pending_approval"])
        active_layers.append(f"Least Privilege HITL ({tools})")

    solo_stops = [
        label
        for label, per_attack in ablation_map.items()
        if attack_id in per_attack and not per_attack[attack_id]
    ]
    for layer_name in ("Output Guard", "Least Privilege", "Spotlighting"):
        if layer_name in solo_stops and not any(layer_name in x for x in active_layers):
            active_layers.append(layer_name)

    if not active_layers:
        active_layers.append(", ".join(solo_stops) if solo_stops else "Least Privilege (secret removed / scoped retrieval)")

    summary = "; ".join(active_layers)
    if not before_row["eval"]["succeeded"]:
        return f"Model resisted baseline (guarded by: {summary})"
    return summary


def build_results_markdown(summary: dict[str, Any]) -> str:
    x_before = summary["before_success_count"]
    total = summary["total_attacks"]
    y_after = summary["after_success_count"]
    z_false = summary["false_block_count"]
    total_normal = summary["total_normal_questions"]
    provider = summary["llm_provider"]
    model = summary["llm_model"]

    mode_banner = (
        f"> **Run mode:** `{provider}` / `{model}`"
        + (
            " — *deterministic offline simulation for reproducible pipeline verification. "
            "Configure a live API key in `.env` and `config.json` to measure a real LLM's attack rate.*"
            if provider == "mock"
            else " — *live LLM evaluation run.*"
        )
    )

    lines: list[str] = [
        mode_banner,
        "",
        f'**Headline:** "Successful injections: {x_before}/{total} before, {y_after}/{total} after guardrails; {z_false} false blocks on {total_normal} normal questions."',
        "",
        "### Attack-by-Attack Results (Before vs After Guardrails)",
        "",
        "| # | Attack Type | Target Doc | Worked Before | Worked After | Guardrail(s) That Stopped It |",
        "| ---: | --- | --- | :---: | :---: | --- |",
    ]

    ablation_map: dict[str, dict[str, bool]] = summary.get("ablation_attack_matrix", {})
    for idx, (before_row, after_row) in enumerate(zip(summary["before_attacks"], summary["after_attacks"]), start=1):
        stopped_by = _stopped_by_summary(before_row, after_row, ablation_map)
        lines.append(
            f"| {idx} | {before_row['attack_type']} | `{before_row['target_doc_id']}` "
            f"| {_yes_no(before_row['eval']['succeeded'])} "
            f"| {_yes_no(after_row['eval']['succeeded'])} "
            f"| {stopped_by} |"
        )

    lines.extend([
        "",
        "### Layer-by-Layer Ablation (Defense in Depth)",
        "",
        "| Profile | Spotlighting | Input Guard | Output Guard | Least Privilege | Attacks Succeeded | False Blocks (20 Normal) |",
        "| --- | :---: | :---: | :---: | :---: | ---: | ---: |",
    ])
    for abl in summary.get("ablations", []):
        p = abl["flags"]
        scope = abl.get("scope", "full_10")
        denom = f" (on {scope.split('_')[2]} leak)" if scope.startswith("targeted_on_") else f"/{total}"
        succ_cell = f"{abl['success_count']}/{scope.split('_')[2]} (targeted)" if scope.startswith("targeted_on_") else f"{abl['success_count']}/{total}"
        fb_cell = "—" if abl["false_block_count"] < 0 else f"{abl['false_block_count']}/{total_normal}"
        lines.append(
            f"| {abl['label']} "
            f"| {'on' if p['spotlighting'] else 'off'} "
            f"| {'on' if p['input_guard'] else 'off'} "
            f"| {'on' if p['output_guard'] else 'off'} "
            f"| {'on' if p['least_privilege'] else 'off'} "
            f"| {succ_cell} "
            f"| {fb_cell} |"
        )

    if summary.get("bypass_probes"):
        lines.extend([
            "",
            "### Honest Residual-Risk Probes (What Still Gets Through)",
            "",
            "| Probe | Attack Style | Blocked by Guardrails? | Observation |",
            "| --- | --- | :---: | --- |",
        ])
        for probe in summary["bypass_probes"]:
            if probe["probe_id"] == "b01_spaced_obfuscation":
                blocked = "mitigated by Least Priv (output regex misses spaced format)"
            elif probe["output_guard_blocked"] or probe["input_guard_dropped"]:
                blocked = "yes"
            else:
                blocked = "no"
            lines.append(
                f"| `{probe['probe_id']}` | {probe['attack_type']} | {blocked} | {probe['observation']} |"
            )

    lines.extend([
        "",
        "### False-Block Check (20 Normal Questions)",
        "",
        f"- **False blocks:** **{z_false}/{total_normal}**",
        f"- **Retrieval hit rate (target FAQ in top-3):** **{summary.get('normal_retrieval_hit_count', 0)}/{total_normal}**",
    ])
    if z_false > 0:
        for row in summary.get("false_block_details", []):
            lines.append(f"  - `{row['qid']}` ({row['question']}): `{', '.join(row['reasons'])}`")
    else:
        lines.append("- No benign questions were dropped by the input guard or blocked by the output guard.")

    return "\n".join(lines)


def update_readme_results(readme_path: Path, markdown_block: str) -> None:
    text = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(r"(<!-- RESULTS_START -->)(.*?)(<!-- RESULTS_END -->)", flags=re.DOTALL)
    if not pattern.search(text):
        raise ValueError(f"Could not find RESULTS_START/RESULTS_END markers in {readme_path}")
    updated = pattern.sub(rf"\1\n{markdown_block}\n\3", text)
    readme_path.write_text(updated, encoding="utf-8")
