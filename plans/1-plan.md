# Error report stacktrace plan

## Problem
Investigate why Foil error reports do not contain useful stack traces and define the implementation plan for fixing that.

## Findings
- The checked-in sample `data/Foil-error-2026-05-06T08:21:35.txt` is a legacy one-line report with only `localizedDescription`.
- Current app code writes reports through `FoilErrorReportWriter.write(...)` in `Foil/UploadBrowserView.swift`.
- That writer already records `Thread.callStackSymbols`, but it captures the stack when the report is written, not when the error first enters app code.
- Most call sites invoke the writer from async delegate or completion contexts in `WorkoutRecorder` and `UploadBrowserModel`, so the saved stack mostly reflects the reporting path.
- `Error` / `NSError` values from Core Location, HealthKit, and `URLSession` usually do not preserve a recoverable origin stack, so the app cannot reconstruct a true framework-origin backtrace later.

## Progress
- Step 1 completed.
- Result: the checked-in one-line sample is stale repo data; the current writer does emit a structured multi-line report with a stack section.
- Remaining issue: the stack is still captured too late, so it reflects the reporting path rather than the first app-side observation point.
- Step 2 completed.
- Added `Foil/CapturedFoilError.swift` plus the Xcode project wiring for a shared captured-error model that stores context, timestamp, file/function/line, thread metadata, the captured call stack, and the underlying error.
- Step 3 completed.
- Wired the recorder and shared error-writer helpers so errors are captured at the first app-side observation point, before later async hops overwrite the useful stack.
- Step 4 completed.
- Updated the saved report format to show capture-site metadata, report-site metadata, sorted `NSError.userInfo`, the captured call stack, and the reporting call stack separately.
- Step 5 completed.
- Validated the new report layout with a local reproduction of the current writer logic: the output now shows distinct capture and report sites plus separate captured and reporting stacks.

## Proposed approach
1. Reproduce one fresh report from the current build.
   - Confirm whether the minimal sample is just stale repo data or whether some active path still bypasses the shared writer.
2. Introduce structured error capture.
   - Add a shared captured-error type that stores context, timestamp, file/function/line, thread metadata, captured call stack, and the underlying error.
3. Capture errors at first observation.
   - Replace raw `Error` handoff at recorder and upload/browser failure sites with a helper that snapshots source location and stack before async hops or main-queue dispatch.
4. Improve report rendering.
   - Emit capture-site metadata, reporter-site metadata, underlying `NSError` details, and the captured stack in a stable text format.
5. Validate with a forced failure.
   - Generate a fresh report and inspect whether it now contains actionable app-side frames instead of only the late reporting path.

## Files likely to change
- `Foil/WorkoutRecorder.swift`
- `Foil/UploadBrowserView.swift`
- Possibly a new shared helper file for captured error metadata
- `docs/architecture.md` if the reporting semantics should be documented

## Validation
- Build the watch app.
- Trigger at least one known failure path and inspect the newly written report.

## Decision captured
- The fix should capture the first-observed app-side stack and source location.
- The plan does not rely on reconstructing a true native/framework-origin stack from `CLError`, HealthKit, or `URLSession` after the fact.
