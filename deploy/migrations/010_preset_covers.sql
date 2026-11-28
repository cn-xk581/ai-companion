-- 010: 给已存在的预设影子角色补封面（静态立绘）
UPDATE characters
SET cover_url = '/presets/' || preset_id || '.webp'
WHERE import_source = 'preset'
  AND preset_id IS NOT NULL
  AND (cover_url IS NULL OR cover_url = '');
