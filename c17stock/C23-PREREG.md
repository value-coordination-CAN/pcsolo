# C23 — Does finding/reporting a share change subsequent search-space traversal? (DRAFT pre-registration)

**Status: DRAFT (design only; no device contact). To be FROZEN before its run, on a clean stable baseline after C22.**
Classification: **exploratory, category-3 (execution/behaviour)**. No yield/odds implication; a null is a power-bounded
*absence of feedback*, not proof of its impossibility (same discipline as C21-A). This is a distinct question from
C21/C22: those asked **where** in the search space shares land; C23 asks whether a share is **purely a readout of the
traversal or also an input to it** — i.e. is there feedback from the detect-and-report event onto the subsequent sweep.

## 0. Question, hypothesis, NULL
- **Question:** conditional on a share being found and reported at (work-item, version-index, nonce, time), does the
  *subsequent* traversal deviate from what a share-independent model of the sweep predicts?
- **NULL (H₀):** share events do **not** alter subsequent traversal. Traversal is fully determined by {template/job,
  version offset+span, nonce counter, job-interval timer}; share occurrence is a Poisson thinning of the hash stream
  carrying no state back into the sweep. (A share is a readout, not an input.)
- **Alternative (what would falsify H₀):** a share event systematically changes the next traversal — a sweep reset, a
  refractory stall, or altered version/nonce progression correlated with the share.

H₀ is the a priori expectation: mechanistically the report path (ASIC → ESP32 → pool) is downstream of the counters
that drive the sweep. C23 is a falsification attempt / upper bound on feedback, not a hunt for a positive.

## 1. Mechanisms that could violate H₀ (and the confound to control)
The test is only interesting because a few real mechanisms *could* create feedback; each must be separated from the
share itself:
- **Pool-side:** a `clean_jobs` / new-work push or a vardiff retarget triggered by submission. Our ckpool solo runs
  **fixed diff 1024 (no vardiff)**; whether a submission prompts fresh work is a fact to establish (§2) — that would be
  *job*-driven traversal change, not share feedback.
- **Firmware-side:** does the c6-fill sweep **truncate / reset** when a share is found mid-work-item? Unknown; the §2
  prerequisite settles it from the c6 diff.
- **Comms:** a brief ASIC↔ESP32 stall while the share is shipped.

**Critical confound — job/template boundaries.** Traversal genuinely resets on new work, so every estimator below
**conditions on work-item boundaries** (segment shares by job_id / prevhash / merkle-root from the proxy) so that
job-feedback is never credited as share-feedback.

## 2. Prerequisite (ground-truth, before any statistic): firmware share-handling
Read the c6-fill / c6-fill3 diff share-handling and `create_jobs_task.c` paths (read-only) and confirm from code
whether a submitted/found share resets, truncates, or leaves untouched the current version sweep. Record the finding:
- If the code path shows **no sweep change on share**, E1's null is structurally guaranteed and the live interest is
  E2/E3 (host/pool-level feedback).
- If it **does** reset/truncate on share, that is itself the finding (strong feedback); the statistical read then
  *quantifies* it rather than detecting it.
Also confirm from a short proxy-log inspection whether share submission co-occurs with a new job (pool re-issue).

### §2 FINDING — firmware share-handling (recorded 2026-12-06, read-only code read)
Source: `c6/fw/esp-miner-v2.15.4-c6-fill.diff` and `-c6-fill3.diff` (the full `create_jobs_task.c`/`bm1370.c`
live only as these deltas over stock esp-miner v2.15.4; no standalone modified source in-tree).

**Result (share) path — `bm1370.c : BM1370_process_work` (fill.diff L21–45).** On every chip result the code
rebuilds `rolled_version` (ADD-in-mask for the 1fffe000 mask, else stock OR), unlocks `valid_jobs_lock`, and updates a
`c6_peak_counter` (highest 16-bit version counter seen since last take). It does **NOT** reset the version counter,
truncate the current work item, trigger a re-dispatch, or set the hold-end cause. `c6_peak_counter` is read-and-cleared
(`BM1370_c6_take_peak_counter`) **only** by the job-interval timer to *learn the version rate* (shorten over-long
holds) — it never steers the sweep. The report path (ASIC → ESP32 → pool) is strictly downstream of the counters.

**Sweep/work-item boundary — `create_jobs_task.c`.** A hold ends only via `c6_hold_end ∈ {timeout | template | block}`:
- **fill (mode 2):** boundary is a pure timer (`c6_job_interval_ms`), divided by `next_pow2(asic_count)`; `clean_jobs`
  (new block) dispatched immediately, non-clean refresh skipped (`continue`).
- **fill-sync (mode 3, the fleet's regime):** EVERY new template ends the hold now and restarts the sweep from the
  unit's offset — `clean`→`c6_hold_end="block"`, non-clean→`"template"` (fill3.diff L94–105). A sweep finishing before
  the next template continues on a fresh extranonce2, cut when the template arrives.

**Conclusion.** A found/reported share **does not reset or truncate the sweep**. Traversal resets are driven solely by
{job-interval timer (fill), pool template arrival, clean_jobs/new block}. Therefore **E1's firmware-side null is
structurally guaranteed** (no code path carries the share event back into the counter or the dispatch). The live,
non-trivial interest is **E2/E3 (host/pool-level feedback)**: whether a submission to the single reporting authority
(ckpool) co-triggers a template re-issue that *then* resets traversal — which is exactly the §1 critical confound and
why every estimator conditions on {job id, prevhash, merkle root} boundaries. Because the fleet runs fill-sync (mode 3),
template arrival is the dominant reset driver, so the proxy-log check below is the decisive remaining ground-truth. At
fixed diff 1024 (no vardiff) a submission is not expected to prompt fresh work, but that is a fact to confirm from the
proxy/ckpool log, not assume.

### §2 FINDING — proxy/ckpool log (recorded 2026-12-06, read-only)
Source: `c11/live/proxy-live.jsonl` (mode R0, single streaming pass): 463,407 forwarded submits (`k:"res"`) over 83.0 h
(1.55 submits/s fleet-wide), across 7,468 distinct job ids.
- **Submits per job id: median 63, mean 62, max 121** (min 1 at template boundaries / reconnects). Work is **not**
  re-issued per submit — if a submission triggered a fresh template, this ratio would be ≈1. It is ~63, so **submission
  does not co-trigger new work.**
- **New-job arrival cadence: ~30 s median** (mean 40 s incl. proxy-downtime gaps), independent of the 1.55/s submit
  rate — matching ckpool's periodic template-refresh interval, plus block-driven pushes. New work is clock/block-driven.
- **Method caveat (honest):** this proxy build logs no standalone `mining.notify` record, so job-arrival time was
  inferred from the *first submit carrying each job id*. That makes a naive "notify within 50 ms of a submit" test
  circular (dt≡0 by construction) — it is **void and discarded**. The two statistics above (submits-per-job, inter-job
  cadence) carry no such circularity and are the basis of the finding. A future clean-baseline read could add a
  proxy build that logs the downstream notify directly to timestamp template pushes independently.

**Combined §2 ground-truth.** Firmware: a share never resets/truncates the sweep (resets fire on timer/template/block
only). Pool: submission does not re-issue work; templates arrive on ckpool's ~30 s cadence + blocks. So on **both**
sides traversal resets are template/block/timer-driven and **share-independent** — E1 is a structural null, and E2/E3
test only residual host-level effects (comms stalls, scheduler jitter) against matched controls, with {job id,
prevhash, merkle root} segmentation absorbing the template-driven resets.

### §2 ADDENDUM — real-template replay of fill vs fill-sync (recorded 2026-12-06)
Quantifies the firmware conclusion by replaying units' **real** `mining.notify` arrivals (device WS log) offline
through both schedulers: `c11/sync_model.py <unit> <t0> <t1> <hold_s> [dispatch_s]`. "Superseded share" = fraction of
hashing time spent on a work item whose template has already been superseded; "first sweep complete" = fraction of
templates whose offset-anchored sweep finishes before the next template (mode 3). Measured live stale-share for
reference (`c11/job-freshness-fill.json`, fill regime): **0.419–0.705** across the five units (bitaxe3 0.689).

| unit | window | hold | mode 2 (fill) superseded | mode 3 (fill-sync) superseded | mode 3 first-sweep-complete |
|------|--------|-----:|------:|------:|------:|
| bitaxe3 | 507 templates / 4.22 h | 29.58 s | **0.377** | **0.0033** (dispatch 0.1 s) | **0.872** |
| bitaxe5 | 403 templates / 3.50 h | 27.31 s | **0.381** | **0.0032** (dispatch 0.1 s) | **0.888** |
| bitaxe3 | 507 templates / 4.22 h | 18.13 s | **0.273** | **0.0033** (dispatch 0.1 s) | **0.931** |

**Reading.** On plain **fill**, the sweep chases a fixed hold timer comparable to / longer than the ~30 s template
cadence, so a large fraction of work is still running on a superseded template when the next one arrives (0.38 at the
~27–30 s holds, falling to 0.27 at the 18 s hold — a shorter hold is cut by the next template less often). This is
consistent with the lower part of the measured 0.42–0.71 live stale-share band — the two are related but distinct
quantities: hashing-time-on-superseded-template (model) vs share-of-submitted-shares-behind-tip (live). On **fill-sync**,
because every template restarts the sweep from the unit's offset, superseded time collapses to **~0.3 %** across all
three holds and the first sweep completes within the template on **0.87–0.93** of templates (higher as the hold
shortens). This is the quantitative companion to the firmware finding: fill-sync's resets are template-driven and leave
almost no sweep stranded. Descriptive engineering model (offline, no device/pool contact); carries **no** yield/odds
implication and does not change E1's structural null. (Replay runner hardened 2026-12-06: `ev` is time-sorted and the
mode-2 loop has a forward-progress clamp + iteration backstop, after an out-of-chronological-order multi-file log on
bitaxe5 had caused a non-terminating spin.)

**No statistical claim is made until §2 is on the record.** ✔ Both halves of §2 are now recorded (firmware + proxy
log). The single-reporting-authority topology this question sits
in is documented (verified) in **ARCH-distributed-machine.md**: ckpool is the one authority, ordinary shares are
telemetry that never leave the owner's infrastructure, and only a network-target block reaches Core — so C23 asks
whether *that* authority's detect-and-report step feeds back onto the units' traversal.

## 3. Observable & data source
We log **shares** (~2/s/unit at diff 1024), not every hash, so traversal is observed sparsely via share *positions*.
Source: the C11 proxy share log (per unit): version (→ relative version-index within offset+span), ntime, nonce,
merkle root / job id, share difficulty, submit timestamp, k:res. De-dup identical to the frozen C21 scripts
(drop dup/resub, unique hash). Segment into work-items by {job id, prevhash, merkle root}.

## 4. Estimators (to be FROZEN before the run)
All conditioned on work-item segments (§1).
- **E1 — within-sweep continuity (sweep-reset signature).** In fill mode each work-item sweeps versions
  [offset, offset+span) upward. For consecutive share pairs inside one segment, compute Δv = v_{i+1} − v_i (mod wrap).
  Statistic: **rate of backward jumps** (Δv < 0 beyond a wrap tolerance) and the distribution of post-share Δv.
  Null: a continuous upward counter yields ≈0 backward jumps except at genuine segment wraps; excess backward jumps /
  clustering of v near the offset right after a share = sweep reset on share.
- **E2 — post-share vs matched control (stall/refractory signature).** For each share at time t, form the post-share
  window (next τ s or next k shares); measure inter-share gap and version-advance rate. Compare to **matched control
  windows** (same unit, same elapsed-since-work-start / job phase, NOT immediately preceded by a share). Statistic:
  standardized difference in mean inter-share gap and in version-advance rate (post-share − control). Null: zero.
- **E3 — inter-share gap renewal/independence.** Lag-1 autocorrelation of within-segment inter-share gaps. Null:
  gaps are ~independent (Poisson-thinned deterministic sweep) → autocorr ≈ 0; a refractory period after each share →
  negative lag-1 autocorr.

## 5. Thresholds / multiple-testing (to be FROZEN)
Šidák two-sided z across the E1/E2/E3 family at 95% (exact count set at freeze once the per-unit vs pooled design is
fixed; ≈ the C21-A construction). Per-unit tests plus a fleet-pooled test; the **conservative threshold governs**.
Single pre-committed look (§6).

## 6. Decision rule (one look)
PASS = H₀ not rejected on fresh data: every family's max statistic below its §5 threshold, reproduced across units.
Any exceedance is **bug-first** (re-verify segmentation / pipeline / the §2 firmware fact before any behavioural claim).
One pre-committed look at the registered window; a later/higher-power confirmation is a new registration with a new
disjoint window (C21-A single-look discipline).

## 7. Power disclosure (stated at freeze)
Floors scale as 1/√(usable pairs). E1 power ∝ √(within-segment consecutive share pairs); E2 ∝ √(share events with a
matched control); E3 ∝ √(segments with ≥3 shares). State the achieved floors at freeze for the chosen window
(e.g. 24 h ≈ 177k shares fleet-wide, but usable pairs are fewer after segmentation). H₀ at achieved power ≠ proof.

## 8. Setup / baseline requirement
Run on a **clean, stable baseline** — NOT during C22's perturbations. Define the baseline at freeze: all five units on
one fixed regime (e.g. fill-sync job 3, span default, the five region-start offsets, fixed diff 1024), held constant
for the whole window so work-item boundaries are the only traversal resets. C22's share log may serve as an **informal
pilot** to prototype segmentation and the estimators, but the registered read is on the clean baseline. Disjoint from
any C21-A/A.x confirmation window.

## 9. Category & anchors
Category-3 (execution/behaviour); descriptive. **Any inferential test on C23 data is this registration** (frozen
estimators + MTC + single look); C23 claims no enrichment, no "best share" effect, no yield/odds change. iid/PRF is the
null throughout.

## 10. Not covered
- Full per-hash traversal (unobservable at diff 1024 — shares only).
- Any change to mining, payout, pool, or firmware (read-only on logs + a code read in §2).
- A positive feedback claim without the §2 ground-truth and a passed bug-first check.

**To register:** freeze this doc (set the window, the exact Šidák count, the per-unit/pooled design, and the baseline
config) after §2 is recorded, then run the frozen estimators once and log the verdict to reports/pcsolo-reports.oaf.
