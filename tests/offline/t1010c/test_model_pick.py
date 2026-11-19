"""★ 2026-10-10 offline: llm_pick + LocalRealtime.resolve_model with a fake LM Studio (fake urlopen; no network)."""
import io, json, sys, urllib.error
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import _offline  # noqa: E402,F401  (REPO を sys.path に・ネットよけ)
import llm_pick as LP
import local_realtime as LR

Q = {"id": "qwen2.5-7b-instruct-1m", "type": "llm", "capabilities": ["tool_use"]}
G = {"id": "google/gemma-2-9b", "type": "llm"}
E = {"id": "text-embedding-nomic-embed-text-v1.5", "type": "embeddings"}
L8 = {"id": "meta-llama-3.1-8b-instruct", "type": "llm", "capabilities": ["tool_use"]}
Q35 = {"id": "qwen3.5-35b-a3b", "type": "llm", "capabilities": ["tool_use"]}
def st(r, s): return dict(r, state=s)

fails = []
def check(name, got, want):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + name + f": {got!r}" + ("" if ok else f" (want {want!r})"))
    if not ok: fails.append(name)

# --- llm_pick.pick (pure) ---
check("WSL today: gemma loaded, qwen not loaded -> qwen", LP.pick([st(G, "loaded"), st(Q, "not-loaded"), st(E, "not-loaded")])[0]["id"], Q["id"])
check("Mac today: qwen loaded -> qwen", LP.pick([st(Q, "loaded"), st(G, "not-loaded"), st(E, "not-loaded")])[0]["id"], Q["id"])
check("loaded tool model llama vs unloaded qwen -> qwen (pref beats loaded)", LP.pick([st(L8, "loaded"), st(Q, "not-loaded")])[0]["id"], Q["id"])
check("server-like: qwen3.5 + llama -> qwen3.5 (pref list)", LP.pick([st(L8, "loaded"), st(Q35, "not-loaded")])[0]["id"], Q35["id"])
b, why = LP.pick([st(G, "loaded")])
check("only non-tool -> gemma", b["id"], G["id"]); check("only non-tool reason warns", "⚠" in why, True)
check("never non-tool when tool exists (gemma loaded, llama not)", LP.pick([st(G, "loaded"), st(L8, "not-loaded")])[0]["id"], L8["id"])
check("explicit exact", LP.pick([st(Q, "loaded"), st(G, "loaded")], "google/gemma-2-9b")[0]["id"], G["id"])
check("explicit partial unique", LP.pick([st(Q, "loaded"), st(G, "loaded")], "qwen2.5-7b")[0]["id"], Q["id"])
b, why = LP.pick([st(Q, "loaded")], "nonexistent-x")
check("explicit missing -> as-is", b["id"], "nonexistent-x"); check("explicit missing warns", "⚠" in why, True)
check("deterministic regardless of row order", LP.pick([st(Q, "not-loaded"), st(L8, "loaded"), st(G, "loaded")])[0]["id"],
      LP.pick([st(G, "loaded"), st(L8, "loaded"), st(Q, "not-loaded")])[0]["id"])
# lms ls --json format + VRAM fit
LS = [{"modelKey": "qwen2.5-7b-instruct-1m", "type": "llm", "sizeBytes": 4683073888, "trainedForToolUse": True},
      {"modelKey": "google/gemma-2-9b", "type": "llm", "sizeBytes": 9827221102, "trainedForToolUse": False},
      {"modelKey": "qwen2.5-14b-instruct", "type": "llm", "sizeBytes": 9.0e9, "trainedForToolUse": True},
      {"modelKey": "text-embedding-nomic-embed-text-v1.5", "type": "embedding", "sizeBytes": 84106624}]
check("lms ls: 12GB free -> qwen 7b (pref 1)", LP.pick(LS, free_bytes=11.5e9 - 1.5e9)[0]["id"], "qwen2.5-7b-instruct-1m")
check("lms ls: 4GB free -> smallest tool model", LP.pick(LS, free_bytes=4e9)[0]["id"], "qwen2.5-7b-instruct-1m")
check("prefer env override", LP.pick(LS, prefer=["14b"])[0]["id"], "qwen2.5-14b-instruct")
check("v1/models rows (no type): embed dropped, pref order", [n["id"] for n in LP.rank([{"id": "text-embedding-x"}, {"id": "zzz"}, {"id": "qwen2.5-7b-instruct"}])[0]], ["qwen2.5-7b-instruct", "zzz"])

# --- resolve_model with a fake urlopen ---
class R(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False
def fake(rows_v0=None, rows_v1=None, chat_ok=True, calls=None):
    def op(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        calls.append(url)
        if url.endswith("/api/v0/models"):
            if rows_v0 is None: raise urllib.error.URLError("no v0")
            return R(json.dumps({"data": rows_v0}).encode())
        if url.endswith("/v1/models"):
            return R(json.dumps({"data": rows_v1 or []}).encode())
        if url.endswith("/chat/completions"):
            if not chat_ok: raise urllib.error.HTTPError(url, 400, "Failed to load model", None, io.BytesIO(b"x"))
            return R(b'{"choices":[]}')
        raise AssertionError(url)
    return op
def resolve(rows_v0=None, rows_v1=None, want="auto", chat_ok=True):
    calls, logs = [], []
    LR.urllib.request.urlopen = fake(rows_v0, rows_v1, chat_ok, calls)
    try:
        m = LR.LocalRealtime.resolve_model("http://x:1234/v1", want, logs.append)
    except RuntimeError as e:          # ★ 2026-10-10 (review #2/#6) 始めない時は RuntimeError
        m = "RuntimeError: " + str(e)[:60]
    return m, logs, calls
m, logs, calls = resolve([st(G, "loaded"), st(Q, "not-loaded"), st(E, "not-loaded")])
check("resolve WSL today -> qwen", m, Q["id"]); check("warm-up called", any(c.endswith("/chat/completions") for c in calls), True)
check("canonical line", logs[-1], "[local] 部長の頭のモデル: qwen2.5-7b-instruct-1m")
print("   log:", logs[0])
m, logs, calls = resolve([st(Q, "loaded"), st(G, "not-loaded")])
check("resolve Mac -> qwen, no warm-up", (m, any(c.endswith("/chat/completions") for c in calls)), (Q["id"], False))
m, logs, calls = resolve([st(G, "loaded"), st(L8, "loaded"), st(Q, "not-loaded")], chat_ok=False)
check("warm-up fails -> loaded tool alt", m, L8["id"]); print("   log:", " / ".join(logs[1:]))
m, logs, calls = resolve([st(G, "loaded"), st(Q, "not-loaded")], chat_ok=False)
# ★ 2026-10-10 (review #6) 道具を使えるモデル (Q) がある時は、道具を使えない gemma に替えない → 始めない
check("warm-up fails, only non-tool loaded -> no gemma, fail fast", (m.startswith("RuntimeError"), any("⚠ 代わりに" in l for l in logs)), (True, False))
m, logs, calls = resolve([st(Q, "not-loaded")], want="qwen2.5-7b-instruct-1m", chat_ok=False)
# ★ 2026-10-10 (review #2) 指定のモデルを読み込めない → 替えずに、始めない
check("explicit not loaded + warm-up fails -> fail fast (never switched)", m.startswith("RuntimeError"), True)
m, logs, calls = resolve(None, [{"id": "my-model", "owned_by": "me"}])
check("llama-server fallback", (m, logs[-1]), ("my-model", "[local] 部長の頭のモデル: my-model"))
m, logs, calls = resolve(None, None, want="foo")
# ★ 2026-10-10 (review #2) 一覧に無い指定のモデル → 確かめずに名前を返さない (始めない)
check("explicit not in the list -> fail fast", (m.startswith("RuntimeError"), any("部長の頭のモデル: foo" in l for l in logs)), (True, False))
print("ALL PASS" if not fails else f"FAILED: {fails}")
sys.exit(1 if fails else 0)
