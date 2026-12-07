"""Cycle 4A4 (passive, descriptive): job-propagation latency per pool across the Bitaxe fleet.
   python -I c4_latency.py [--since ISO] [--until ISO]
For every block (prevhash) seen in any device log:
  arrival   PC receive time (logger "t") of each device's FIRST notify with that prevhash; reference = earliest device;
            lag = device arrival - reference. Device clocks are not compared; all devices share the PC clock.
  empty     time from a device's first notify of the block to its first notify with merkle branches (full template)
  stale     rejected submits per device, timed against the device's own first notify of the new tip
Pool of a device at a time: bitaxe2/3 public-pool, bitaxe4/5 solo.ckpool, bitaxe1 by the 2B1 registry switch times.
Descriptive only: no decision rule. Logger receive time includes the device -> websocket -> PC path (ms scale)."""
import collections
import datetime
import glob
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
iso = lambda s: datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
DEVS = {"bitaxe1": "c2", "bitaxe2": "c2/bitaxe2", "bitaxe3": "c2/bitaxe3", "bitaxe4": "c2/bitaxe4", "bitaxe5": "c2/bitaxe5"}
B1 = [(0, "public-pool"), (iso("2026-11-27T11:15:30Z"), "ckpool"), (iso("2026-11-27T14:53:49Z"), "public-pool")]


def pool_of(dev, t):
    if dev in ("bitaxe2", "bitaxe3"):
        return "public-pool"
    if dev in ("bitaxe4", "bitaxe5"):
        return "ckpool"
    p = B1[0][1]
    for t0, name in B1:
        if t >= t0:
            p = name
    return p


def q(xs, f):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(f * len(xs)))] if xs else float("nan")


def main():
    args = sys.argv[1:]
    since = iso(args[args.index("--since") + 1]) if "--since" in args else 0
    until = iso(args[args.index("--until") + 1]) if "--until" in args else 1e18
    first = collections.defaultdict(dict)     # prevhash -> dev -> (t, pool)
    full = collections.defaultdict(dict)      # prevhash -> dev -> t of first notify with branches
    stale = collections.defaultdict(list)     # dev -> (t, lag behind own new-tip notify)
    stale_raw = {}
    span, gaps, tipseq = {}, {}, {}
    for dev, folder in DEVS.items():
        rows = []
        for p in sorted(glob.glob(os.path.join(HERE, folder, "ws-*.jsonl"))):
            # utf-8-sig drops a leading BOM; skip malformed lines (e.g. the partial last
            # line of a log still being appended to) instead of aborting the whole report.
            with open(p, encoding="utf-8-sig") as fh:
                for l in fh:
                    if not l.strip():
                        continue
                    try:
                        rows.append(json.loads(l))
                    except ValueError:
                        continue
        rows = [r for r in rows if since <= r.get("t", 0) <= until]
        if not rows:
            continue
        span[dev] = (rows[0]["t"], rows[-1]["t"])
        ts_ = [r["t"] for r in rows]
        gaps[dev] = [(a, b) for a, b in zip(ts_, ts_[1:]) if b - a > 10] + [(0, ts_[0] + 5)]
        subs, tips = {}, []
        tipseq[dev] = tips
        for r in rows:
            L = r.get("line", "")
            if r["k"] == "notify":
                try:
                    m = json.loads(L.split("rx: ", 1)[1])
                except (ValueError, IndexError):
                    continue
                if m.get("method") != "mining.notify":
                    continue
                ph, br = m["params"][1], m["params"][4]
                if dev not in first[ph]:
                    first[ph][dev] = (r["t"], pool_of(dev, r["t"]))
                    tips.append(r["t"])
                if br and dev not in full[ph]:
                    full[ph][dev] = r["t"]
            elif r["k"] == "tx" and "mining.submit" in L:
                try:
                    subs[json.loads(L.split("tx: ", 1)[1])["id"]] = r["t"]
                except (ValueError, IndexError):
                    pass
            elif r["k"] == "rx" and '"id":' in L and '"method"' not in L:
                try:
                    m = json.loads(L.split("rx: ", 1)[1])
                except (ValueError, IndexError):
                    continue
                if m.get("id") in subs and m.get("result") is not True and m.get("error"):
                    ts = subs.pop(m["id"])
                    last_tip = max([x for x in tips if x <= ts], default=None)
                    stale[dev].append((ts, ts - last_tip if last_tip else None, str(m["error"])[:40]))
                    stale_raw.setdefault(dev, []).append(ts)
                else:
                    subs.pop(m.get("id"), None)
    print("4A4 JOB-PROPAGATION LATENCY (descriptive)")
    for dev, (a, b) in span.items():
        f = lambda x: datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime("%m-%d %H:%M")
        print(f"  {dev}: log {f(a)} .. {f(b)}Z")
    lag = collections.defaultdict(list)       # (dev, pool) -> lags
    pair = collections.defaultdict(list)      # blocks where both pools present: ckpool first - public first
    empty = collections.defaultdict(list)
    nblocks = 0
    for ph, d in first.items():
        if len(d) < 2:
            continue
        nblocks += 1
        ref = min(t for t, _ in d.values())
        ok = {dev: not any(a <= tt and b >= ref - 1 for a, b in gaps[dev]) for dev, (tt, _) in d.items()}
        for dev, (t, pool) in d.items():
            if ok[dev]:
                lag[(dev, pool)].append(t - ref)
            if dev in full[ph]:
                empty[pool].append(full[ph][dev] - t)
        bypool = {}
        for dev, (t, pool) in d.items():
            if not ok[dev]:
                continue
            bypool[pool] = min(bypool.get(pool, 1e18), t)
        if len(bypool) == 2:
            pair["ckpool - public-pool"].append(bypool["ckpool"] - bypool["public-pool"])
    print(f"\nblocks seen by >= 2 devices: {nblocks}")
    print("lag behind the first device to hear of the block (s): n, median, p90, max")
    for (dev, pool), xs in sorted(lag.items()):
        print(f"  {dev:8} on {pool:12} n {len(xs):4}  median {q(xs, .5):6.3f}  p90 {q(xs, .9):6.3f}  max {max(xs):7.3f}  mean {statistics.mean(xs):6.2f}  -> mean lag / 600 s block = {statistics.mean(xs) / 600:.2%} of time on an outdated tip")
    for k, xs in pair.items():
        print(f"\nsame block on both pools: {k} first-notify difference (s; negative = ckpool earlier): n {len(xs)}, "
              f"median {q(xs, .5):+.3f}, 10-90% {q(xs, .1):+.3f} .. {q(xs, .9):+.3f}, ckpool earlier in {sum(x < 0 for x in xs)}/{len(xs)}")
    print("\nempty-template time after a new block (first notify -> first full template, s):")
    for pool, xs in empty.items():
        print(f"  {pool:12} n {len(xs):4}  median {q(xs, .5):6.2f}  p90 {q(xs, .9):6.2f}  max {max(xs):6.2f}")
    allfirst = sorted(min(t for t, _ in d.values()) for d in first.values())
    print("\nrejected submits: time to the NEXT new-tip notify on the same device, and to the earliest any device heard of it")
    for dev, xs in sorted(stale_raw.items()):
        own, glob_ = [], []
        for ts in xs:
            nxt = min([x for x in tipseq[dev] if x > ts], default=None)
            if nxt is not None and nxt - ts < 600:
                own.append(nxt - ts)
                g = max([x for x in allfirst if x <= nxt], default=None)
                if g is not None:
                    glob_.append(ts - g)
        print(f"  {dev}: n {len(own)}; next own notify after the reject: median {q(own, .5):.2f} s, within 5 s {sum(x < 5 for x in own) / max(1, len(own)):.0%}; "
              f"submit minus earliest fleet notice of that block: median {q(glob_, .5):+.2f} s, positive (fleet already knew) {sum(x > 0 for x in glob_) / max(1, len(glob_)):.0%}")
    print("\nrejected submits (descriptive), time since the device's latest new-tip notify:")
    for dev, xs in sorted(stale.items()):
        pools = collections.Counter(pool_of(dev, t) for t, _, _ in xs)
        lags = [l for _, l, _ in xs if l is not None]
        print(f"  {dev}: {len(xs)} rejects {dict(pools)}; since new tip median {q(lags, .5):.2f} s, "
              f"share within 2 s {sum(l < 2 for l in lags) / max(1, len(lags)):.0%}")


if __name__ == "__main__":
    main()
