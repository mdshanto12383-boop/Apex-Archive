-- Apex Archive — 14-Platform Automated Video Factory Schema
-- Run via Supabase Management API or SQL Editor

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE IF NOT EXISTS public.videos (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    topic_key TEXT NOT NULL,
    topic_title TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('short', 'medium', 'deep_dive')),
    slot_name TEXT NOT NULL DEFAULT 'short_1',
    language TEXT NOT NULL CHECK (language IN ('en', 'es', 'de', 'fr', 'pt', 'ja', 'ko')),
    title TEXT NOT NULL,
    description TEXT,
    caption TEXT,
    tags JSONB DEFAULT '[]'::jsonb,
    era_badge TEXT,
    hook_text TEXT,
    first_comment_text TEXT,
    duration_seconds NUMERIC(8,2) DEFAULT 0,
    scheduled_publish_at TIMESTAMPTZ,
    youtube_video_id TEXT,
    youtube_url TEXT,
    youtube_status TEXT NOT NULL DEFAULT 'pending',
    youtube_error TEXT,
    facebook_post_id TEXT,
    facebook_video_id TEXT,
    facebook_url TEXT,
    facebook_status TEXT NOT NULL DEFAULT 'pending',
    facebook_error TEXT,
    facebook_comment_id TEXT,
    facebook_comment_status TEXT NOT NULL DEFAULT 'pending',
    facebook_comment_at TIMESTAMPTZ,
    thumbnail_prompt TEXT,
    thumbnail_bg_hash TEXT,
    thumbnail_headline TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.publish_logs (
    id BIGSERIAL PRIMARY KEY,
    video_id UUID REFERENCES public.videos(id) ON DELETE CASCADE,
    platform TEXT NOT NULL CHECK (platform IN ('youtube', 'facebook', 'telegram', 'comment')),
    language TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.used_topics (
    topic_key TEXT PRIMARY KEY,
    topic_title TEXT NOT NULL,
    format TEXT NOT NULL,
    used_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.thumbnail_history (
    id BIGSERIAL PRIMARY KEY,
    video_id UUID REFERENCES public.videos(id) ON DELETE SET NULL,
    language TEXT NOT NULL,
    bg_hash TEXT NOT NULL,
    prompt TEXT,
    headline TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_videos_lang_created ON public.videos (language, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_videos_fb_comment ON public.videos (facebook_comment_status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_videos_scheduled ON public.videos (scheduled_publish_at);
CREATE INDEX IF NOT EXISTS idx_thumb_history_created ON public.thumbnail_history (created_at DESC);

-- Ensure service_role has full access
GRANT USAGE ON SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO service_role;
GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO service_role;

-- Disable RLS for backend service_role simplicity (or keep service_role bypass)
ALTER TABLE public.videos ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.publish_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.used_topics ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.thumbnail_history ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "service_role_all_videos" ON public.videos;
CREATE POLICY "service_role_all_videos" ON public.videos FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "service_role_all_publish_logs" ON public.publish_logs;
CREATE POLICY "service_role_all_publish_logs" ON public.publish_logs FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "service_role_all_used_topics" ON public.used_topics;
CREATE POLICY "service_role_all_used_topics" ON public.used_topics FOR ALL TO service_role USING (true) WITH CHECK (true);

DROP POLICY IF EXISTS "service_role_all_thumbnail_history" ON public.thumbnail_history;
CREATE POLICY "service_role_all_thumbnail_history" ON public.thumbnail_history FOR ALL TO service_role USING (true) WITH CHECK (true);
