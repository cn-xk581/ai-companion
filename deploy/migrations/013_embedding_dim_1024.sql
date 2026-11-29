-- 013: 切换到在线 text-embedding-v4（1024 维）
-- 旧向量维度不兼容，直接删表；启动时由 PGVectorVectorStore 重建。
-- 部署后需用原始 relation_episodes 文本重新生成向量（否则语义召回为空，facts/摘要仍可用）。
DROP TABLE IF EXISTS memory_vectors;
