-- Before the source-agnostic pipeline, extracted source text was stored under
-- record_type='transcript' and debug_artifacts.artifact_type='transcript'.
-- The pipeline now reads and writes record_type='content', so normalize the
-- legacy rows instead of leaving them orphaned.

DELETE FROM learning_records AS lr
USING sources AS s
WHERE lr.source_id = s.id
  AND s.source_type = 'youtube_url'
  AND lr.record_type = 'transcript'
  AND EXISTS (
      SELECT 1
      FROM learning_records AS current
      WHERE current.source_id = lr.source_id
        AND current.record_type = 'content'
  );

UPDATE learning_records AS lr
SET record_type = 'content'
FROM sources AS s
WHERE lr.source_id = s.id
  AND s.source_type = 'youtube_url'
  AND lr.record_type = 'transcript';

UPDATE debug_artifacts
SET artifact_type = 'content'
WHERE artifact_type = 'transcript'
  AND source_type = 'youtube_url';
