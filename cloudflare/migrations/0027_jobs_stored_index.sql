-- Library listing (GET /api/jobs?status=completed) shows only jobs whose video is still in R2.
-- Partial index: only uploaded jobs (r2_key 'jobs/...') since the floor date, so it costs one index row per stored
-- video (a few thousand at most) and zero for loop clips completed with 'skipped:no-upload'. The ~280k pre-November
-- rows whose objects were deleted in the Oct 2026 cleanup are excluded by the floor.
-- The WHERE text must match STORED_JOBS_FLOOR and the query in src/routes/jobs.ts exactly.
CREATE INDEX IF NOT EXISTS idx_jobs_stored_recent ON jobs(updated_at)
  WHERE status = 'completed' AND r2_key LIKE 'jobs/%' AND updated_at >= '2026-11-26 00:00:00';
