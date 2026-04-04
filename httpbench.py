#!/usr/bin/env python3
"""httpbench - HTTP benchmarking tool with concurrent requests and latency stats."""

import argparse, sys, time, statistics, concurrent.futures, urllib.request, urllib.error, ssl, json

def do_request(url, method, headers, body, timeout, verify):
    ctx = None
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, method=method, headers=headers or {})
    if body:
        req.data = body.encode()
    t0 = time.monotonic()
    try:
        r = urllib.request.urlopen(req, timeout=timeout, context=ctx)
        dt = (time.monotonic() - t0) * 1000
        size = len(r.read())
        return {"status": r.status, "time_ms": dt, "size": size, "error": None}
    except urllib.error.HTTPError as e:
        dt = (time.monotonic() - t0) * 1000
        return {"status": e.code, "time_ms": dt, "size": 0, "error": None}
    except Exception as e:
        dt = (time.monotonic() - t0) * 1000
        return {"status": 0, "time_ms": dt, "size": 0, "error": str(e)[:80]}

def percentile(data, p):
    k = (len(data) - 1) * (p / 100)
    f = int(k)
    c = f + 1
    if c >= len(data):
        return data[f]
    return data[f] + (k - f) * (data[c] - data[f])

def bar(val, mx, width=25):
    if mx == 0:
        return ""
    filled = int((val / mx) * width)
    return "█" * filled + "░" * (width - filled)

def cmd_run(args):
    url = args.url
    n = args.requests
    c = args.concurrency
    method = args.method.upper()
    timeout = args.timeout
    headers = {}
    if args.header:
        for h in args.header:
            k, v = h.split(":", 1)
            headers[k.strip()] = v.strip()

    print(f"\n  Benchmarking {url}")
    print(f"  {n} requests, {c} concurrent, {method}")
    print(f"  " + "─" * 50)

    results = []
    errors = 0
    t_start = time.monotonic()

    with concurrent.futures.ThreadPoolExecutor(max_workers=c) as ex:
        futs = [ex.submit(do_request, url, method, headers, args.body, timeout, not args.insecure)
                for _ in range(n)]
        for i, fut in enumerate(concurrent.futures.as_completed(futs)):
            r = fut.result()
            results.append(r)
            if r["error"]:
                errors += 1
            if not args.quiet and (i + 1) % max(1, n // 20) == 0:
                pct = (i + 1) * 100 // n
                print(f"\r  Progress: {bar(i+1, n, 30)} {pct}%  ", end="", flush=True)

    total_time = time.monotonic() - t_start
    if not args.quiet:
        print(f"\r  {'':60}")

    # Stats
    times = sorted([r["time_ms"] for r in results])
    statuses = {}
    for r in results:
        s = r["status"]
        statuses[s] = statuses.get(s, 0) + 1
    total_bytes = sum(r["size"] for r in results)

    print(f"  Completed:     {n} requests in {total_time:.2f}s")
    print(f"  RPS:           {n / total_time:.1f} req/s")
    print(f"  Transfer:      {total_bytes / 1024:.1f} KB ({total_bytes / 1024 / total_time:.1f} KB/s)")
    if errors:
        print(f"  Errors:        {errors} ({errors * 100 / n:.1f}%)")
    print()

    print(f"  Latency Distribution")
    print(f"  ─────────────────────────────")
    print(f"  Min:           {times[0]:.1f}ms")
    print(f"  Mean:          {statistics.mean(times):.1f}ms")
    print(f"  Median (p50):  {percentile(times, 50):.1f}ms")
    print(f"  p75:           {percentile(times, 75):.1f}ms")
    print(f"  p90:           {percentile(times, 90):.1f}ms")
    print(f"  p95:           {percentile(times, 95):.1f}ms")
    print(f"  p99:           {percentile(times, 99):.1f}ms")
    print(f"  Max:           {times[-1]:.1f}ms")
    print(f"  Stdev:         {statistics.stdev(times):.1f}ms" if len(times) > 1 else "")
    print()

    print(f"  Status Codes")
    print(f"  ─────────────────────────────")
    for code in sorted(statuses):
        cnt = statuses[code]
        label = f"HTTP {code}" if code else "Error"
        print(f"  {label:<12} {cnt:>6}  {bar(cnt, n, 20)} {cnt*100/n:.0f}%")
    print()

    # Histogram
    if len(times) >= 5:
        print(f"  Latency Histogram")
        print(f"  ─────────────────────────────")
        buckets = 10
        mn, mx = times[0], times[-1]
        rng = mx - mn
        if rng == 0:
            rng = 1
        step = rng / buckets
        counts = [0] * buckets
        for t in times:
            idx = min(int((t - mn) / step), buckets - 1)
            counts[idx] += 1
        mx_count = max(counts)
        for i, cnt in enumerate(counts):
            lo = mn + i * step
            hi = lo + step
            print(f"  {lo:>7.0f}-{hi:<7.0f}ms {bar(cnt, mx_count, 20)} {cnt}")
        print()

    if args.json:
        out = {
            "url": url, "method": method, "requests": n, "concurrency": c,
            "total_time_s": round(total_time, 3), "rps": round(n / total_time, 1),
            "latency": {
                "min": round(times[0], 1), "mean": round(statistics.mean(times), 1),
                "p50": round(percentile(times, 50), 1), "p90": round(percentile(times, 90), 1),
                "p99": round(percentile(times, 99), 1), "max": round(times[-1], 1),
            },
            "status_codes": statuses, "errors": errors,
        }
        print(json.dumps(out, indent=2))

def main():
    p = argparse.ArgumentParser(description="HTTP benchmarking tool")
    p.add_argument("url", help="Target URL")
    p.add_argument("-n", "--requests", type=int, default=100, help="Number of requests")
    p.add_argument("-c", "--concurrency", type=int, default=10, help="Concurrent workers")
    p.add_argument("-m", "--method", default="GET")
    p.add_argument("-H", "--header", action="append", help="Header (Key: Value)")
    p.add_argument("-d", "--body", help="Request body")
    p.add_argument("-t", "--timeout", type=float, default=10)
    p.add_argument("-k", "--insecure", action="store_true", help="Skip TLS verification")
    p.add_argument("-q", "--quiet", action="store_true")
    p.add_argument("--json", action="store_true", help="Output JSON summary")
    p.set_defaults(func=cmd_run)

    args = p.parse_args()
    args.func(args)

if __name__ == "__main__":
    main()
