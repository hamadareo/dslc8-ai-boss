"""手元テストを、ネットよけ (_offline.py) を付けてそのまま動かす (中身は変えない)。
run_all.sh が、リポジトリの根にある test_local_realtime.py をこれで動かす:
    python tests/offline/_run_guarded.py test_local_realtime.py [引数…]"""
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _offline  # noqa: E402,F401  (ネットよけ・REPO を sys.path に)

script = Path(sys.argv[1]).resolve()
sys.argv = [str(script)] + sys.argv[2:]
sys.path.insert(0, str(script.parent))           # そのファイルを直接動かした時と同じ
runpy.run_path(str(script), run_name="__main__")
