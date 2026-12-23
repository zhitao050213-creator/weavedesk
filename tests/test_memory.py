"""Top-level test entrypoint for the memory regression suites."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DIR = ROOT / 'memory' / 'tests'


def main() -> None:
    for suite in sorted(TEST_DIR.glob('test_*.py')):
        print(suite.name, flush=True)
        subprocess.run([sys.executable, '-B', '-X', 'utf8', str(suite)], cwd=str(ROOT), check=True)


if __name__ == '__main__':
    main()
