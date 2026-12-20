import json, time, urllib.request

URL = "http://localhost:8000/api/v1/chat"
QUERIES = [
    "What are the features of AU Savings Account?",
    "What documents are required to open an AU Savings Account?",
]

ok = 0
for q in QUERIES:
    time.sleep(5)
    payload = json.dumps({"query": q, "requested_language": "auto"}).encode("utf-8")
    req = urllib.request.Request(URL, data=payload, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = time.perf_counter() - t0
    ans = data.get("verification", {}).get("answer", {})
    print(f"{dt:.1f}s | status={ans.get('status')} | citations={len(ans.get('citations', []))}")
    if ans.get("status") == "answered" and ans.get("citations"):
        ok += 1

print(f"Answer & Citation Correctness: {(ok/len(QUERIES))*100:.0f}% ({ok}/{len(QUERIES)})")
