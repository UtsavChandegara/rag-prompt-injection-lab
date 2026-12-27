from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.io_utils import read_json  # noqa: E402
from src.report import build_results_markdown, update_readme_results  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Build report.md and optionally update README.md from results/summary.json.")
    parser.add_argument("--summary", type=str, default=str(ROOT / "results" / "summary.json"))
    parser.add_argument("--report", type=str, default=str(ROOT / "results" / "report.md"))
    parser.add_argument("--update-readme", type=str, default=None, help="Path to README.md to update.")
    args = parser.parse_args()

    summary = read_json(Path(args.summary))
    md_block = build_results_markdown(summary)

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("# RAG Prompt-Injection Evaluation Report\n\n" + md_block + "\n", encoding="utf-8")
    print(f"Wrote {report_path}")

    if args.update_readme:
        readme_path = Path(args.update_readme)
        update_readme_results(readme_path, md_block)
        print(f"Updated {readme_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
