-- 008: 合并重复会话 + 唯一约束（一个用户 × 一个角色/预设只能有一段）
--
-- 保留「好感最高（并列取最近更新）」的那一段作为主会话，
-- 把其它重复会话的消息按时间合并进来，再删除重复会话，最后加唯一索引。
--
--   docker exec -i companion-postgres-1 psql -U companion -d companion \
--     < deploy/migrations/008_merge_duplicate_sessions.sql

BEGIN;

ALTER TABLE sessions ADD COLUMN IF NOT EXISTS preset_id VARCHAR(64);

-- 旧预设会话按人设名回填（幂等）
UPDATE sessions SET preset_id = CASE persona->>'name'
    WHEN '小柔' THEN 'xiaorou'
    WHEN '阿雪' THEN 'axue'
    WHEN '林晚' THEN 'linwan'
    WHEN '苏苏' THEN 'susu'
    WHEN '江迟' THEN 'jiangchi'
    WHEN '暖暖' THEN 'nuannuan'
    WHEN '夜七' THEN 'yeqi'
    WHEN '小满' THEN 'xiaoman'
    ELSE NULL END
WHERE character_id IS NULL
  AND preset_id IS NULL
  AND persona->>'name' IN ('小柔','阿雪','林晚','苏苏','江迟','暖暖','夜七','小满');


DO $$
DECLARE
  grp RECORD;
  keeper RECORD;
  ids TEXT[];
BEGIN
  CREATE TEMP TABLE IF NOT EXISTS _merge_msgs (
    role VARCHAR(16),
    content TEXT,
    tool_name VARCHAR(64),
    created_at TIMESTAMPTZ
  ) ON COMMIT DROP;

  -- 角色会话
  FOR grp IN
    SELECT user_id, character_id
    FROM sessions
    WHERE character_id IS NOT NULL
    GROUP BY user_id, character_id
    HAVING count(*) > 1
  LOOP
    SELECT * INTO keeper
    FROM sessions
    WHERE user_id = grp.user_id AND character_id = grp.character_id
    ORDER BY score DESC, updated_at DESC NULLS LAST
    LIMIT 1;

    SELECT array_agg(session_id) INTO ids
    FROM sessions
    WHERE user_id = grp.user_id AND character_id = grp.character_id;

    TRUNCATE _merge_msgs;
    INSERT INTO _merge_msgs
      SELECT role, content, tool_name, created_at
      FROM messages WHERE session_id = ANY(ids)
      ORDER BY created_at, id;

    DELETE FROM messages WHERE session_id = ANY(ids);
    INSERT INTO messages (session_id, role, content, tool_name, created_at)
      SELECT keeper.session_id, role, content, tool_name, created_at FROM _merge_msgs;

    UPDATE turns SET session_id = keeper.session_id WHERE session_id = ANY(ids);
    DELETE FROM session_summaries WHERE session_id = ANY(ids);
    DELETE FROM sessions WHERE session_id = ANY(ids) AND session_id <> keeper.session_id;
  END LOOP;

  -- 预设会话
  FOR grp IN
    SELECT user_id, preset_id
    FROM sessions
    WHERE preset_id IS NOT NULL
    GROUP BY user_id, preset_id
    HAVING count(*) > 1
  LOOP
    SELECT * INTO keeper
    FROM sessions
    WHERE user_id = grp.user_id AND preset_id = grp.preset_id
    ORDER BY score DESC, updated_at DESC NULLS LAST
    LIMIT 1;

    SELECT array_agg(session_id) INTO ids
    FROM sessions
    WHERE user_id = grp.user_id AND preset_id = grp.preset_id;

    TRUNCATE _merge_msgs;
    INSERT INTO _merge_msgs
      SELECT role, content, tool_name, created_at
      FROM messages WHERE session_id = ANY(ids)
      ORDER BY created_at, id;

    DELETE FROM messages WHERE session_id = ANY(ids);
    INSERT INTO messages (session_id, role, content, tool_name, created_at)
      SELECT keeper.session_id, role, content, tool_name, created_at FROM _merge_msgs;

    UPDATE turns SET session_id = keeper.session_id WHERE session_id = ANY(ids);
    DELETE FROM session_summaries WHERE session_id = ANY(ids);
    DELETE FROM sessions WHERE session_id = ANY(ids) AND session_id <> keeper.session_id;
  END LOOP;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uk_sessions_user_character
  ON sessions (user_id, character_id) WHERE character_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uk_sessions_user_preset
  ON sessions (user_id, preset_id) WHERE preset_id IS NOT NULL;

COMMIT;
