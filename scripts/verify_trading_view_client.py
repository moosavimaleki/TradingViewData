"""Verify and unpack the checked-in executable without contacting a private repo."""
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector.pipeline.go_time_client import binary_path

if __name__ == '__main__':
    executable = binary_path()
    subprocess.run([str(executable), '-h'], check=True, capture_output=True, timeout=10)
    print(f'trading-view-client verified and ready: {executable.name}')
