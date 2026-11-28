-- 007: 一个用户 × 一个角色/预设 只保留一段对话
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS preset_id VARCHAR(64);
CREATE INDEX IF NOT EXISTS idx_sessions_preset ON sessions (user_id, preset_id);

-- 回填旧预设会话（按人设名映射到预设 id，仅未绑定角色的会话）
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
