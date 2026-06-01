# Refactoring proposal plan

## Problem

Identify a small set of refactorings that **actually reduce code size and duplication** in this Swift watch app, then present them in a compact summary table with:

- refactoring summary
- rough code-size savings
- how natural the naming / abstraction feels

Scope confirmed: include a few **medium-risk bigger cuts** when they remove noticeably more code, but still rank natural low-risk refactors first.

## Current state

- Codebase is small, but logic is concentrated in a few files:
  - `Foil/WorkoutRecorder.swift` — 758 LOC
  - `Foil/UploadBrowserView.swift` — 586 LOC
  - `Foil/GPXExporter.swift` — 327 LOC
  - `Foil/FlightDetector.swift` — 229 LOC
- `WorkoutRecorder` is main hotspot: recording lifecycle, HealthKit, CoreLocation, motion capture, water-lock retry logic, UI publishing, export handoff, and error reporting all live together.
- `UploadBrowserView.swift` also bundles UI, model, file inventory, metadata persistence, upload transport, file classification, and error report writing helpers.
- Real duplication already visible:
  - repeated Documents-directory access in `GPXExporter`, `LocalDocumentFileInventory`, `FoilErrorReportWriter`
  - file-kind behavior split across multiple switches / helpers (`label`, delete policy, upload endpoint, MIME type)
  - stored track concepts are implicit in filenames and generic file entries instead of a first-class model
  - recorder error-reporting and teardown logic repeated across stop / fail / upload flows
- Recent `FlightDetector` state grouping refactors already improved one area, so next wins are more likely in recorder / upload infrastructure than in detector logic.

## Candidate refactor summary

| Refactoring | Main files | Rough save | Naming feel | Why this looks real |
| --- | --- | ---: | --- | --- |
| Extract shared local-documents helper (`FoilDocumentsDirectory` or `FoilLocalDocumentStore`) | `GPXExporter.swift`, `UploadBrowserView.swift` | 15-30 LOC | High | Same document-directory lookup and local file concerns appear in several places. |
| Introduce real stored-track model (`StoredTrack` / `StoredRecording`) | `UploadBrowserView.swift` | 5-15 LOC now, bigger follow-on | High | Track semantics are currently inferred from generic file entries and filenames; real domain model would remove branchy file-level glue. |
| Move upload/file behavior onto `LocalDocumentFileKind` (`label`, `mimeType`, upload path, delete policy) | `UploadBrowserView.swift` | 10-20 LOC | High | Replaces scattered kind-based switches with one obvious home for per-kind behavior. |
| Extract recorder teardown/reset helper (`resetRecordingTransientState`, `finishRecordingUIState`, similar) | `WorkoutRecorder.swift` | 12-25 LOC | Medium-High | Stop/fail/export-success all repeat overlapping cleanup steps. |
| Consolidate recorder error-reporting flow (`recordFatal`, `recordNonFatal`, or small reporter helper) | `WorkoutRecorder.swift`, `UploadBrowserView.swift` | 10-20 LOC | Medium | Same capture/write/message plumbing repeated with minor variations. |
| Optional: extract display-format/publish helper for recorder metrics | `WorkoutRecorder.swift` | 8-15 LOC | Medium | Some duplication in duration/distance formatting and display publishing, but win is smaller. |

## Proposed approach

1. Re-check candidate refactors against real call sites so only net-negative code-size changes survive.
2. Rank candidates by:
   - LOC removed
   - duplication removed
   - naming naturalness
   - risk of making code harder to follow
3. Produce final summary table with strongest 3-5 refactors only.
4. If implementation is approved later, start with high-naturalness / high-payoff refactors:
   - shared local-documents helper
   - real stored-track model
   - `LocalDocumentFileKind` behavior consolidation
   - recorder teardown helper
5. Keep medium-risk candidates in final table, but mark them clearly so low-risk wins are still easy to pick first.

## Todos

- Confirm final proposal scope and aggressiveness.
- Validate candidate refactors with exact call sites and rough LOC deltas.
- Produce final ranked summary table for review.
- If approved later, implement top-ranked low-risk refactors first.

## Notes

- Avoid refactors that only move code around or create abstractions without net deletion.
- Prefer abstractions with obvious names tied to current domain language.
- `WorkoutRecorder` and `UploadBrowserView.swift` should be treated as highest-yield targets.
- Medium-risk candidates are allowed, but only if they remove real duplication rather than adding architectural ceremony.
- `StoredTrack` should be treated as a domain-model candidate, not only a file-wrapper rename.
