"""★ 2026-10-10 offline (review #7): 本物の local/start_mac_brain.sh と terminal4_mac.sh の BRAIN の部分を、偽の LM Studio と
偽の curl / lms / lsof / route / ipconfig で動かす (ssh・本物の LM Studio・耳・声には触らない。HOME も一時の場所)。
  start_mac_brain.sh: 選んで読み込んだモデルを ~/ai_boss_local/llm_model に書く / 指定が一覧に無ければすぐ終わる (--strict)
  terminal4_mac.sh  : BRAIN=mac / mac_llm で AI_BOSS_LLM_MODEL・AI_BOSS_LLM_PREFER を相手に渡す (カンマは \\, にしない)
  (★ tests/offline へ移した時: 偽の curl は偽の LM Studio 以外の URL を止める。ssh / scp も止める。一時の場所は終わったら消す)"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from panel_harness import check, done, _offline  # noqa: E402  (REPO を sys.path に・ネットよけ)
import fake_lms as F  # noqa: E402

REPO = _offline.REPO
T = _offline.tmpdir("macsh")                     # HOME もここ (本物の ~/ai_boss_local・~/.lmstudio には触らない)
for sub in ("bin", "home/.lmstudio/bin", "home/ai_boss_local", "t4/local"):
    (T / sub).mkdir(parents=True)
s = F.FakeLMS(F.rows((F.G, "loaded"), (F.Q, "not-loaded"), (F.E, "not-loaded")))
LMS_LOG = T / "lms.log"
REAL_CURL = shutil.which("curl") or "/usr/bin/curl"


def script(path, text):
    path.write_text(text)
    os.chmod(path, 0o755)


script(T / "bin/curl", f"""#!/bin/bash
args=()
for a in "$@"; do
  case "$a" in
    *:8771/*|*:50021/*) echo '{{"ok":true}}'; exit 0;;
  esac
  a="${{a/127.0.0.1:1234/127.0.0.1:{s.port}}}"; a="${{a/192.168.77.5:1234/127.0.0.1:{s.port}}}"
  case "$a" in                                    # 偽の LM Studio 以外 (本物の LM Studio・ネット) には繋がない
    *://*) case "$a" in http://127.0.0.1:{s.port}/*) ;; *) echo "[offline-guard] curl を止めました: $a" >&2; exit 7;; esac;;
  esac
  args+=("$a")
done
exec {REAL_CURL} "${{args[@]}}"
""")
for tool in ("ssh", "scp"):
    script(T / "bin" / tool, f'#!/bin/bash\necho "[offline-guard] {tool} を止めました: $*" >&2\nexit 255\n')
script(T / "bin/lsof", "#!/bin/bash\necho 'LM 1 u IPv4 TCP *:1234 (LISTEN)'\n")
script(T / "bin/route", "#!/bin/bash\necho '  interface: en7'\n")
script(T / "bin/ipconfig", '#!/bin/bash\n[ "$2" = en7 ] && echo 192.168.77.5\n')
script(T / "home/.lmstudio/bin/lms", f"""#!/bin/bash
echo "lms $*" >> {LMS_LOG}
[ "$1" = load ] && /usr/bin/curl -s -X POST -H 'Content-Type: application/json' -d "{{\\"model\\":\\"$2\\"}}" \\
   http://127.0.0.1:{s.port}/v1/chat/completions >/dev/null
exit 0
""")
ENV0 = {k: v for k, v in os.environ.items() if not k.startswith("AI_BOSS_")}
ENV0.update(HOME=str(T / "home"), PATH=f"{T / 'bin'}:{os.environ['PATH']}")


def run(cmd, timeout=40, **env):
    LMS_LOG.write_text("")
    t0 = time.time()
    p = subprocess.run(cmd, env=dict(ENV0, **env), capture_output=True, text=True, errors="replace", timeout=timeout)
    return p.returncode, p.stdout + p.stderr, LMS_LOG.read_text().split("\n")[:-1], time.time() - t0


def llm_model():
    f = T / "home/ai_boss_local/llm_model"
    return f.read_text().strip() if f.exists() else None


print("== start_mac_brain.sh (本物)")
brain = ["bash", str(REPO / "local/start_mac_brain.sh")]
rc, out, lms, dt = run(brain)
check("auto: gemma loaded, qwen (tool) not loaded → loads qwen, records it", (rc, llm_model(), lms),
      (0, F.Q["id"], [f"lms load {F.Q['id']} -y"]))
print("   ", [l for l in out.splitlines() if "準備OK" in l])
rc, out, lms, dt = run(brain, AI_BOSS_LLM_MODEL="gemma")
check("explicit partial gemma (loaded) → google/gemma-2-9b, no load", (rc, llm_model(), lms), (0, F.G["id"], []))
rc, out, lms, dt = run(brain, AI_BOSS_LLM_MODEL="nope-model")
check("explicit missing → exits at once, no llm_model, no load", (rc, llm_model(), lms, dt < 15), (1, None, [], True))
print("   ", [l for l in out.splitlines() if "nope" in l][-1][:150])

print("== terminal4_mac.sh の BRAIN の部分 (本物の行を切り出して実行。ssh はしない)")
src = (REPO / "terminal4_mac.sh").read_text(encoding="utf-8")
block = src[src.index('BRAIN="${AI_BOSS_BRAIN:-auto}"'):src.index('PORT="${PANEL_PORT:-8765}"')]
shutil.copy2(REPO / "llm_pick.py", T / "t4/llm_pick.py")
script(T / "t4/local/start_mac_brain.sh", f'#!/bin/bash\necho "${{FAKE_BRAIN_MODEL:-}}" > "$HOME/ai_boss_local/llm_model"\nexit 0\n')
script(T / "t4/terminal4_mac.sh", "#!/bin/bash\nset -u\nREMOTE=user@192.168.77.1\n" + block + 'echo "BRAIN_ENV=[$BRAIN_ENV]"\n')
t4 = ["bash", str(T / "t4/terminal4_mac.sh")]


def brain_env(out):
    return next((l[len("BRAIN_ENV=["):-1] for l in out.splitlines() if l.startswith("BRAIN_ENV=[")), None)


rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="mac", FAKE_BRAIN_MODEL="qwen2.5-7b-instruct-1m")
check("mac: passes the model the Mac brain loaded", brain_env(out), "AI_BOSS_BRAIN_HOST=192.168.77.5 AI_BOSS_LLM_MODEL=qwen2.5-7b-instruct-1m")
rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="mac", FAKE_BRAIN_MODEL="qwen2.5-7b-instruct-1m",
                       AI_BOSS_LLM_PREFER="qwen3.5,qwen2.5-7b-instruct")
check("mac: + AI_BOSS_LLM_PREFER (comma not escaped)", brain_env(out),
      "AI_BOSS_BRAIN_HOST=192.168.77.5 AI_BOSS_LLM_MODEL=qwen2.5-7b-instruct-1m AI_BOSS_LLM_PREFER=qwen3.5,qwen2.5-7b-instruct")
s.rows = F.rows((F.G, "loaded"), (F.Q, "not-loaded"), (F.E, "not-loaded"))
rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="mac_llm")
check("mac_llm: picks by the rule (qwen), loads it here, passes it", (brain_env(out), lms),
      (f"AI_BOSS_ENGINE=local AI_BOSS_LLM_URL_FORCE=http://192.168.77.5:1234/v1 AI_BOSS_LLM_MODEL={F.Q['id']}",
       [f"lms load {F.Q['id']} -y"]))
rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="mac_llm", AI_BOSS_LLM_MODEL="gemma", AI_BOSS_LLM_PREFER="gemma")
check("mac_llm: local AI_BOSS_LLM_MODEL (partial) → full name + PREFER passed, already loaded → no load", (brain_env(out), lms),
      ("AI_BOSS_ENGINE=local AI_BOSS_LLM_URL_FORCE=http://192.168.77.5:1234/v1 AI_BOSS_LLM_MODEL=google/gemma-2-9b "
       "AI_BOSS_LLM_PREFER=gemma", []))
rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="mac_llm", AI_BOSS_LLM_MODEL="nope model")
check("mac_llm: unknown local model is passed as-is (quoted) so the remote refuses the match",
      brain_env(out), "AI_BOSS_ENGINE=local AI_BOSS_LLM_URL_FORCE=http://192.168.77.5:1234/v1 AI_BOSS_LLM_MODEL=nope\\ model")
rc, out, lms, dt = run(t4, AI_BOSS_BRAIN="remote")
check("remote: nothing passed", brain_env(out), "")
s.close()
done()
