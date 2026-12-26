#!/usr/bin/env python3
"""Bind the synthetic edit request to the actual v001 deck hash."""
from pathlib import Path
import argparse
import json

EXAMPLES = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = json.loads((args.previous_root / "deck_manifest.json").read_text(encoding="utf-8"))
    edit = json.loads((EXAMPLES / "edit_plan.example.json").read_text(encoding="utf-8"))
    edit["previous_deck_sha256"] = manifest["presentation_sha256"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(edit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(args.output)


if __name__ == "__main__":
    main()
