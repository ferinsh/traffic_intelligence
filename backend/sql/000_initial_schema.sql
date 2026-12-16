-- Base schema for a fresh Supabase project.
-- Apply this before 001_processing_session_ownership.sql.

CREATE TABLE IF NOT EXISTS public.cameras (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
    location TEXT CHECK (location IS NULL OR char_length(location) <= 255),
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'offline'
        CHECK (status IN ('online', 'offline', 'error')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.processing_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    camera_id UUID REFERENCES public.cameras(id) ON DELETE SET NULL,
    owner_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL DEFAULT 'video'
        CHECK (source_type IN ('video')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'completed', 'failed')),
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at TIMESTAMPTZ,
    total_vehicles BIGINT NOT NULL DEFAULT 0 CHECK (total_vehicles >= 0),
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS public.vehicle_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES public.processing_sessions(id) ON DELETE CASCADE,
    tracking_id BIGINT NOT NULL,
    vehicle_type TEXT NOT NULL
        CHECK (vehicle_type IN ('car', 'motorcycle', 'bus', 'truck')),
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    video_time_seconds DOUBLE PRECISION NOT NULL CHECK (video_time_seconds >= 0),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS public.traffic_statistics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES public.processing_sessions(id) ON DELETE CASCADE,
    video_time_seconds DOUBLE PRECISION NOT NULL CHECK (video_time_seconds >= 0),
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    visible_vehicles INTEGER NOT NULL DEFAULT 0 CHECK (visible_vehicles >= 0),
    cars INTEGER NOT NULL DEFAULT 0 CHECK (cars >= 0),
    motorcycles INTEGER NOT NULL DEFAULT 0 CHECK (motorcycles >= 0),
    buses INTEGER NOT NULL DEFAULT 0 CHECK (buses >= 0),
    trucks INTEGER NOT NULL DEFAULT 0 CHECK (trucks >= 0),
    congestion_level TEXT
        CHECK (congestion_level IS NULL OR congestion_level IN ('Low', 'Moderate', 'High'))
);

CREATE INDEX IF NOT EXISTS idx_cameras_owner ON public.cameras(owner_id);
CREATE INDEX IF NOT EXISTS idx_processing_sessions_camera_started
    ON public.processing_sessions(camera_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_processing_sessions_owner_started
    ON public.processing_sessions(owner_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_vehicle_events_session_time
    ON public.vehicle_events(session_id, video_time_seconds);
CREATE INDEX IF NOT EXISTS idx_traffic_statistics_session_time
    ON public.traffic_statistics(session_id, video_time_seconds);

ALTER TABLE public.cameras ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.processing_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.vehicle_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.traffic_statistics ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Users can access their own cameras" ON public.cameras;
CREATE POLICY "Users can access their own cameras"
    ON public.cameras
    FOR ALL
    USING (auth.uid() = owner_id)
    WITH CHECK (auth.uid() = owner_id);

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.cameras, public.processing_sessions,
        public.vehicle_events, public.traffic_statistics
    TO authenticated, service_role;
