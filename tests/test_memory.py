"""Top-level test entrypoint for the memory regression suites."""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DIR = ROOT / 'memory' / 'tests'


def hook_temp_directory():
    # cmd.exe expands these characters even inside quoted command arguments.
    if os.name == 'nt' and any(c in tempfile.gettempdir() for c in '!%'):
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix='wd-test-')
        # Protect fixtures with custom ignore rules inside the checkout.
        (Path(tmp.name) / '.gitignore').write_text('*\n', encoding='utf-8')
        return tmp
    return tempfile.TemporaryDirectory()


def main() -> None:
    with hook_temp_directory() as tmp:
        # Windows can drop empty numbered Git values when tests restore os.environ.
        env = dict(os.environ, TMPDIR=tmp, TEMP=tmp, TMP=tmp, GIT_CONFIG_COUNT='0')
        for suite in sorted(TEST_DIR.glob('test_*.py')):
            print(suite.name, flush=True)
            subprocess.run([sys.executable, '-B', '-X', 'utf8', str(suite)],
                           cwd=str(ROOT), env=env, check=True)


if __name__ == '__main__':
    main()
