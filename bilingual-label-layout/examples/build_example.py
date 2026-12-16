#!/usr/bin/env python3
"""Initialize a synthetic bilingual-label output directory without claiming model use."""
from pathlib import Path
import argparse
import shutil

EXAMPLES = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("output_dir", type=Path)
args = parser.parse_args()
output = args.output_dir.resolve()
output.mkdir(parents=True, exist_ok=True)
if any(output.iterdir()):
    raise SystemExit("ERROR: output_dir must be empty")
(output / "sources").mkdir()
shutil.copyfile(EXAMPLES / "original.svg", output / "sources/original.svg")
for source, target in [("layout.example.json", "layout.json"), ("generation.example.json", "generation_manifest.json"), ("case.json", "case.json"), ("result.example.json", "result.json")]:
    shutil.copyfile(EXAMPLES / source, output / target)
print(output)
