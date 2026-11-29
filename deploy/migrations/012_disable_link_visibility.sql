-- 012: link 可见性暂未开放，历史 link 角色降为私有
UPDATE characters SET visibility = 2 WHERE visibility = 3;
