"""Top-level test entrypoint forwarding to memory/tests/test_all.py."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEMORY_TEST = ROOT / 'memory' / 'tests' / 'test_all.py'


def main() -> None:
    subprocess.run([sys.executable, '-B', str(MEMORY_TEST)], cwd=str(ROOT), check=True)


if __name__ == '__main__':
    main()
