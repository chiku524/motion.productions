# Discovery priorities from delivered clips

The Core 4 can now use [verification reports](OUTPUT_VERIFICATION.md) to steer later discovery. In the free Compose profile the Python containers share a small SQLite database at `/app/knowledge/feedback/priorities.sqlite3`. It stays on the desktop. There is no D1 migration, new Worker endpoint or unbudgeted cloud task. Set `DISCOVERY_FEEDBACK_DIR=` to disable the feature. Without the variable, standalone scripts leave scheduling unchanged.

| Worker | Use of feedback | Independent outcome |
| --- | --- | --- |
| Explorer | First tile in one existing exact-color survey clip per burst can target a missed RGB value. | The decoded flat tile must have the exact target median. |
| Sound | One slot per v2 survey can target a failed sound cell. With no failure it can revisit an observed cell with few attempts. Other slots continue exploring unseen cells. | Check decoded WAV segments. Existing registry tier rules and per-clip caps still apply. |
| Balanced | At most once every eight loop iterations run a separate two-second 256×144 motion and audio probe using a primitive ball. | Inspect the muxed file with the same verifier. No upload, recursion or remote model calls. |
| Interpret | Prioritize pending or backfill prompts matching a local fingerprint. Substitute one controlled setting or theme test into an existing generated language batch. | Retire processed priorities and check the resulting instruction against the selected primitive. |

A probe hit means the focused test succeeded. It does not certify the original video, fix an encoder, verify narrative fidelity or directly promote a registry entry. An unattainable cell can still fail. The normal color queue, underfilled-family weighting, unseen sound survey, cross-axis pairing, novelty gates, discovery/production split and D1 write limits remain active.

Each target is deduplicated and ranked by request frequency discounted by attempts. Claims use a transaction and a cooldown. After three reservations another failure after a day is required for a new round. Rows expire after seven days without demand. The table holds at most 256 priorities. Interpretation matching uses a stable local digest, so treat the database as private. It contains no raw user prompts or media. An inaccessible database logs a warning and leaves generation available.

Inspect locally with `docker compose -f docker-compose.local.yml --profile free exec explorer python -m src.knowledge.feedback`. Rows mark the demand, attempts, next eligible time and latest outcome. The queue does not replay user content. To test without a fleet, run `python -m pytest tests/test_discovery_feedback.py`.
