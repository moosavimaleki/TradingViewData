"""Select successful primary outputs; failed range evidence cannot block time bars."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def select_files(summary, data_root: Path, *, range_guard_uploaded: bool):
    root = data_root.resolve()
    selected = set()
    for item in summary.get("ok", []):
        if str(item.get("timeframe", "")).upper().endswith("R") and not range_guard_uploaded:
            continue
        path = Path(item["file"]).resolve()
        relative = path.relative_to(root)
        if relative.parts[0] != "tradingview" or path.suffix != ".parquet" or not path.is_file():
            raise ValueError(f"Unexpected primary output: {path}")
        if "\n" in str(relative) or "\r" in str(relative):
            raise ValueError("Invalid newline in output filename")
        selected.add(relative.as_posix())
    return sorted(selected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, type=Path)
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--range-guard-uploaded", choices=("true", "false"), required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    selected = select_files(json.loads(args.summary.read_text()), args.data_root,
                            range_guard_uploaded=args.range_guard_uploaded == "true")
    args.output.write_text("".join(path+"\n" for path in selected))
    print(f"Primary files eligible for publication: {len(selected)}")


if __name__ == "__main__":
    main()
