"""tests/offline の共通の部品 (手元テスト用。本番のコードは変えない)。テストの一番最初に読む:

    sys.path.insert(0, str(Path(__file__).resolve().parent))      # tests/offline 直下 (サブフォルダのテストは .parents[1])
    import _offline                                               # ← 本番のモジュールより先に

読むと:
  - REPO (リポジトリの根 = このファイルの ../..) を sys.path の先頭に入れる (ai_boss.py・web_panel.py 等をそのまま import できる)
  - ネットを止める: 127.0.0.1 / localhost 以外への接続・名前解決は失敗させる (OpenAI・LAN の PC には出ない)。
    127.0.0.1 でも、このプロセスが開いた番号 (テストの偽のサーバー。空いている番号) 以外 (この Mac の本物の LM Studio :1234・
    VOICEVOX :50021・耳 :8771・操作画面 :8765 等) には繋がない (「届かない」と同じ ConnectionRefusedError)。
    止めた時は標準エラーに「[offline-guard] …」を 1 回ずつ出す (run_all.sh が数えて表に出す)
  - 本物の部品・料金の鍵を指す環境変数 (AI_BOSS_*・OPENAI_API_KEY・OPENAI_ADMIN_KEY) を消す (テストは自分で決めた値だけを使う)
道具:
  tmpdir(tag)       一時の場所 (終わったら消す。KEEP_TMP=1 なら残して場所を出す)
  runs_dir()        本物の試合の記録 (REPO/runs)。無ければ None (読むだけ。決して書かない。書くテストは tmpdir に写してから)
  skip(why)         このテストを丸ごと飛ばす (「SKIP: …」を出して 77 で終わる。run_all.sh は SKIP と数える)
  load(name, path)  ファイルからモジュールを読む
  baseline(name)    baselines/ にある前の版のファイル (無ければ None。その確かめだけ飛ばす)
  tree_state(*dirs) フォルダの中身 {パス: (大きさ, 更新時刻)}。読む前と後で比べて「書いていない」を確かめる
  copy_run(src, dst) 試合のフォルダを一時の場所へ写す (.mp4 は写さない。.wav は APFS なら複製 (容量を使わない))

  python3 _offline.py --tree-state DIR...   (run_all.sh が runs/ logs/ improvements/ の前後を比べるのに使う)
"""
import atexit
import errno
import importlib.util
import ipaddress
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent          # tests/offline
REPO = TESTS.parents[1]                          # リポジトリの根 (ai_boss.py 等)
BASELINES = TESTS / "baselines"
SKIP_RC = 77

if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# 本物の部品の場所・料金の鍵は使わない (テストの中で決めた値だけ)
for _k in [k for k in os.environ if k.startswith("AI_BOSS_")] + ["OPENAI_API_KEY", "OPENAI_ADMIN_KEY"]:
    os.environ.pop(_k, None)
for _k in ("no_proxy", "NO_PROXY"):              # 環境の proxy があっても 127.0.0.1 は直接 (偽のサーバー)
    os.environ[_k] = ",".join(x for x in (os.environ.get(_k, ""), "127.0.0.1,localhost,::1") if x)

# ─────────────────────────────── ネットよけ ───────────────────────────────
BOUND = set()        # このプロセスで開いた (bind した) 番号 = テストの偽のサーバー
BLOCKED = []         # 止めた接続・名前解決
_seen = set()
_LOCAL_NAMES = {"", "localhost", "localhost.", "ip6-localhost", "0.0.0.0", "::"}
_real_bind = socket.socket.bind
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_getaddrinfo = socket.getaddrinfo


def _is_local(host):
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    h = str(host).strip("[]").split("%")[0].lower()
    if h in _LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def _note(what):
    if what in _seen:
        return
    _seen.add(what)
    BLOCKED.append(what)
    print(f"[offline-guard] 止めました: {what}", file=sys.stderr, flush=True)


def _bind(self, address):
    r = _real_bind(self, address)
    if self.family in (socket.AF_INET, socket.AF_INET6):
        try:
            BOUND.add(self.getsockname()[1])
        except OSError:
            pass
    return r


def _refused(self, address):
    if self.family not in (socket.AF_INET, socket.AF_INET6):     # AF_UNIX 等はネットではない
        return None
    host, port = address[0], address[1]
    if _is_local(host):
        if port in BOUND:
            return None
        _note(f"{host}:{port} への接続 (このテストの偽のサーバーではない。この PC の本物の部品には繋がない)")
    else:
        _note(f"{host}:{port} への接続 (ネット・LAN には出ない)")
    return ConnectionRefusedError(errno.ECONNREFUSED, f"[offline-guard] {host}:{port} への接続を止めました")


def _connect(self, address):
    e = _refused(self, address)
    if e is not None:
        raise e
    return _real_connect(self, address)


def _connect_ex(self, address):
    if _refused(self, address) is not None:
        return errno.ECONNREFUSED
    return _real_connect_ex(self, address)


def _is_ip(host):
    try:
        ipaddress.ip_address(str(host.decode() if isinstance(host, bytes) else host).strip("[]").split("%")[0])
        return True
    except ValueError:
        return False


def _getaddrinfo(host, *a, **k):
    if not _is_local(host) and not _is_ip(host):          # IP の数字は名前解決しない (止めるのは接続の時)
        _note(f"{host} の名前解決 (ネットには出ない)")
        raise socket.gaierror(socket.EAI_NONAME, f"[offline-guard] {host} の名前解決を止めました")
    return _real_getaddrinfo(host, *a, **k)


socket.socket.bind = _bind
socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.getaddrinfo = _getaddrinfo


# ─────────────────────────────── 道具 ───────────────────────────────
_TMP = []


def tmpdir(tag="t"):
    """一時の場所 (リポジトリの外)。プロセスの終わりに消す (KEEP_TMP=1 なら残す)。"""
    d = Path(tempfile.mkdtemp(prefix=f"ai_boss_offline_{tag}_"))
    _TMP.append(d)
    return d


@atexit.register
def _cleanup():
    keep = os.environ.get("KEEP_TMP") == "1"
    for d in _TMP:
        if keep:
            print(f"[offline] 一時の場所を残しました: {d}", file=sys.stderr)
        else:
            shutil.rmtree(d, ignore_errors=True)


def runs_dir():
    """本物の試合の記録 REPO/runs (無ければ None)。読むだけ。"""
    d = REPO / "runs"
    return d if d.is_dir() else None


def skip(why):
    print(f"SKIP: {why}", flush=True)
    raise SystemExit(SKIP_RC)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def baseline(name):
    p = BASELINES / name
    return p if p.exists() else None


def tree_state(*paths):
    """{パス: (大きさ, 更新時刻 ns)} (ファイル・リンクだけ。リンクはたどらない)。無いフォルダは空。"""
    out = {}
    for base in map(Path, paths):
        if not base.exists():
            continue
        for p in ([base] if not base.is_dir() else base.rglob("*")):
            try:
                st = p.lstat()
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                continue
            out[str(p)] = (st.st_size, st.st_mtime_ns)
    return out


def tree_diff(before, after):
    """tree_state の前後の違い (変わった・増えた・消えたファイルのパス)。"""
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def _clone(src, dst):
    """APFS の複製 (cp -c: 書いても元は変わらない・容量を使わない)。できなければふつうに写す。"""
    if sys.platform == "darwin":
        r = subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True)
        if r.returncode == 0:
            return
    shutil.copy2(src, dst)


def copy_run(src, dst):
    """試合のフォルダ src を dst へ写す (シンボリックリンクは作らない = 写しに書いても本物は変わらない)。.mp4 (動画) は写さない。"""
    src, dst = Path(src), Path(dst)
    dst.mkdir(parents=True)
    for f in src.iterdir():
        if f.is_symlink():
            continue
        if f.is_dir():
            shutil.copytree(f, dst / f.name, symlinks=False, ignore=shutil.ignore_patterns("*.mp4"))
        elif f.suffix == ".wav":
            _clone(f, dst / f.name)
        elif f.suffix != ".mp4":
            shutil.copy2(f, dst / f.name)
    return dst


if __name__ == "__main__" and sys.argv[1:2] == ["--tree-state"]:
    for k, (size, mt) in sorted(tree_state(*sys.argv[2:]).items()):
        print(f"{k}\t{size}\t{mt}")
