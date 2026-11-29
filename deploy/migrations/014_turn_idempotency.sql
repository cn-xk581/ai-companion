-- 014: turn 级幂等键；防止同一 session + client_msg_id 重复执行
ALTER TABLE turns ADD COLUMN IF NOT EXISTS client_msg_id VARCHAR(64);
CREATE UNIQUE INDEX IF NOT EXISTS uq_turns_session_client_msg
  ON turns (session_id, client_msg_id) WHERE client_msg_id IS NOT NULL;
