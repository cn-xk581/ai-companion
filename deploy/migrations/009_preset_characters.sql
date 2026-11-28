-- 009: 预设角色影子记录（让预设会话也绑定 character，从而有记忆/关系/音色）
ALTER TABLE characters ADD COLUMN IF NOT EXISTS preset_id VARCHAR(64);

CREATE UNIQUE INDEX IF NOT EXISTS uk_characters_creator_preset
  ON characters (creator_id, preset_id) WHERE preset_id IS NOT NULL;
