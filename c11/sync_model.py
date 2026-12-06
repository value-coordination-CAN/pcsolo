"""Replay real template arrivals (device log of one unit) through fill (mode 2) and fill-sync (mode 3). Offline.
mode 2: holds of length H back to back; a template is picked up at the end of the hold running when it arrives
        (clean templates at once).
mode 3: every template starts a sweep at once; after a complete sweep a new one (fresh extranonce2) runs until the
        next template.
Reports the share of hashing time on superseded templates and the share of templates whose first sweep completes.
Mode 2 is checked against the measured 42-71% (c11/job-freshness-fill.json).
  python -I c11/sync_model.py <unit> <t0> <t1> <hold_s> [dispatch_s]"""
import glob, json, os, re, sys
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
unit, t0, t1, H = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
D = float(sys.argv[5]) if len(sys.argv) > 5 else 0.1
NX = re.compile(r'"mining\.notify", "params": \["(\w+)".*, (true|false)\]\}')
d = "" if unit == "bitaxe1" else unit
ev = []
for p in sorted(glob.glob(os.path.join(HERE, "c2", d, "ws-*.jsonl"))):
    for l in open(p, encoding="utf-8"):
        if '"notify"' not in l:
            continue
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if t0 <= r["t"] <= t1:
            m = NX.search(r["line"])
            if m:
                ev.append((r["t"], m.group(2) == "true"))
if not ev:
    sys.exit(f"{unit}: no templates in window [{t0:.0f},{t1:.0f}]")
ev.sort(key=lambda e: e[0])          # guard: files may concat out of chronological order (reconnects/dups)
end = ev[-1][0]

# mode 2: each hold hashes the newest template that had arrived when the hold started
stale = 0.0; t = ev[0][0] + D; i = 1          # ev[i] = first template not yet arrived at time t
STEP_MIN = min(D, H) if min(D, H) > 0 else 1e-3   # smallest legitimate forward step
guard = 0; GMAX = int((end - t) / STEP_MIN) + 100  # hard backstop: every iter must advance >= STEP_MIN
while t < end:
    guard += 1
    if guard > GMAX:
        sys.stderr.write(f"{unit}: loop guard tripped at t={t:.3f} end={end:.3f} "
                         f"(iters>{GMAX}); aborting mode 2 — check input ordering\n")
        break
    while i < len(ev) and ev[i][0] <= t:
        i += 1
    hold_end = t + H
    j = i
    while j < len(ev) and ev[j][0] < hold_end:   # a new block ends the hold at once
        if ev[j][1]:
            hold_end = ev[j][0] + D
            break
        j += 1
    if i < len(ev) and ev[i][0] < hold_end:      # superseded from the first newer arrival to the hold end
        stale += max(0.0, hold_end - ev[i][0])
    if hold_end <= t:                            # guard: never stall or move backward
        hold_end = t + STEP_MIN
    t = hold_end
total = end - ev[0][0]
# mode 3
full = sum(1 for a, b in zip(ev, ev[1:]) if b[0] - a[0] >= H + D)
stale3 = D * (len(ev) - 1)
print(f"{unit}: {len(ev)} templates over {total / 3600:.2f} h, hold {H} s")
print(f"  mode 2 (fill):      superseded share {stale / total:.3f}")
print(f"  mode 3 (fill-sync): superseded share {stale3 / total:.4f} (dispatch {D} s per template); "
      f"first sweep complete on {full / (len(ev) - 1):.3f} of templates")
