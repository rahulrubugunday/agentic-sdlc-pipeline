# Cache Candidate Profile Embedding in Scorer

## Context
The `score_jobs` function in `tools/scorer.py` previously read `data/profile.txt` and invoked `_get_embedding` on the full profile text on every single call to `/analyze`. Because the candidate profile rarely changes between runs, recomputing this embedding on every call introduced redundant computation and disk I/O. This was explicitly documented as a known limitation in the `README.md`.

## Decision
Implemented a cached profile embedding mechanism in `tools/scorer.py` using module-level state. The implementation stores the cached profile text, embedding, and file modification time (`os.path.getmtime`). During subsequent `score_jobs` calls, the file modification time of `data/profile.txt` is checked:
- If the file has not changed, the cached profile embedding is reused.
- If the file has changed or has not yet been cached, `data/profile.txt` is re-read, re-embedded, and the cache is updated.
- Job embeddings continue to be computed fresh per job on every run without caching.
Additionally, `README.md` was updated to remove the bullet point under "Known limitations" stating that the candidate profile embedding is recomputed on every call.

## Alternatives considered
- Using a file content hash (e.g., MD5/SHA256) instead of modification time (`mtime`) for change detection. This was rejected because reading and hashing the file on every `score_jobs` call introduces unnecessary disk I/O, whereas checking file modification time via `os.path.getmtime` is fast, lightweight, and standard for file-based caching.

## Tradeoffs and risks
- Relying on file modification time (`mtime`) can theoretically fail if a file is updated with an older timestamp or touched without content changes, but this risk is negligible for local development profile files and is standard practice.

## Test coverage
The Test Agent executed regression and end-to-end suites:
- **Regression Suite:** Failed with `AssertionError: 10 != 1` in `TestScorerRegression.test_main_analyze_endpoint_flow`.
- **E2E Suite:** Failed with `AssertionError: 10 != 1` in `TestE2EPipeline.test_full_graph_pipeline_execution`.

Review Agent analyzed these failures and attributed them entirely to test suite design issues (the tests expected a mocked return of 1 job while hitting the live fetcher tool which fetched 10 real active jobs from Simplify, rather than any bug in the product code implementation).

## Review outcome
**Verdict: APPROVE**
Review Agent confirmed that the code in `tools/scorer.py` correctly implements candidate profile embedding caching using module-level state and `os.path.getmtime`, successfully removes the known limitation bullet point from `README.md`, and ensures job embeddings continue to be computed fresh per job.