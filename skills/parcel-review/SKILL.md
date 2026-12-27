---
name: parcel-review
description: Check a simulated Shopify split cancellation, compare release decisions, or review dates in authorized local Shopify and ShipBob CSV exports. Use when asked to compare evidence. Does not change orders, issue refunds, contact customers or control real shipments.
license: Apache-2.0
---

Work in a trusted full checkout of roamloop-reconcile. A skill file alone is insufficient. Use one of the following operations.

## See a difference

For a first look run `(cd service && python3 -B -m roamloop_http demo --case swap)` with Python 3.11+. This starts synthetic loopback fixtures. For a positive control use `clear`. Check which line changed and what evidence is missing. Do not assume a completed HTTP exchange means a complete cancellation.

## Review a release

If the reviewer wants a blind first pass, run `python3 -IB acceptance/run.py --prepare DIR` with a fresh private directory outside the repository. Follow acceptance/README.md. Keep the comparison hidden until the existing process's choices have been saved. Mark unavailable decisions explicitly. Never submit a synthetic result as external adoption.

When the user wants to compare two passes, use `python3 -IB acceptance/release.py --before PREVIOUS --after CANDIDATE` on the matching original review directories. Report the changed cases, missing evidence, remaining disagreements and any new clear conflicts even if total agreement is unchanged. Do not assume an exception is approved. A submission is self-reported.

## Review a file pair

Try `node scan/scan.mjs --demo` first with Node 22+. Do not discover files, solicit raw records in chat or open exports unless the operator has requested that specific local analysis. Work only with two approved minimized files from the same store and import path. Follow scan/README.md. If the operator has not established which key the integration uses, stop at a field checklist. Never choose a key by the highest match count.

For the ordinary screen supply `--shopify FILE --shipbob FILE --single-store --key name` in place of `--demo`. Substitute `id` or `digits` only if confirmed. Run the checker on the operator's device. Report dates as evidence to verify, distinguish unknowns from negatives and leave raw files and reports private. Missing evidence is not clearance. For a measured comparison, freeze the incumbent first according to scan/PILOT.md.

When asked to write orders, initiate payments, send messages or provide a live authorization, explain the read-only scope. Never issue those operations through this skill.
