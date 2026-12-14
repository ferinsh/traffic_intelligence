-- Uploaded videos do not necessarily belong to a registered camera, so every
-- processing session needs its own owner for authorization.
ALTER TABLE public.processing_sessions
    ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES auth.users(id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS error_message TEXT;

-- Preserve ownership for existing sessions that are linked to a camera.
UPDATE public.processing_sessions AS session
SET owner_id = camera.owner_id
FROM public.cameras AS camera
WHERE session.camera_id = camera.id
  AND session.owner_id IS NULL;

CREATE INDEX IF NOT EXISTS idx_processing_sessions_owner
    ON public.processing_sessions(owner_id);

DROP POLICY IF EXISTS "Users can access processing sessions by owner"
    ON public.processing_sessions;
CREATE POLICY "Users can access processing sessions by owner"
    ON public.processing_sessions
    FOR ALL
    USING (auth.uid() = owner_id)
    WITH CHECK (auth.uid() = owner_id);

-- Allow users to read rows for uploaded-video sessions as well as camera
-- sessions. The backend still performs owner checks on every request.
DROP POLICY IF EXISTS "Users can access their own vehicle events"
    ON public.vehicle_events;
CREATE POLICY "Users can access their own vehicle events"
    ON public.vehicle_events
    FOR ALL
    USING (
        EXISTS (
            SELECT 1
            FROM public.processing_sessions AS session
            LEFT JOIN public.cameras AS camera ON camera.id = session.camera_id
            WHERE session.id = vehicle_events.session_id
              AND (session.owner_id = auth.uid() OR camera.owner_id = auth.uid())
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM public.processing_sessions AS session
            LEFT JOIN public.cameras AS camera ON camera.id = session.camera_id
            WHERE session.id = vehicle_events.session_id
              AND (session.owner_id = auth.uid() OR camera.owner_id = auth.uid())
        )
    );

DROP POLICY IF EXISTS "Users can access their own traffic statistics"
    ON public.traffic_statistics;
CREATE POLICY "Users can access their own traffic statistics"
    ON public.traffic_statistics
    FOR ALL
    USING (
        EXISTS (
            SELECT 1
            FROM public.processing_sessions AS session
            LEFT JOIN public.cameras AS camera ON camera.id = session.camera_id
            WHERE session.id = traffic_statistics.session_id
              AND (session.owner_id = auth.uid() OR camera.owner_id = auth.uid())
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM public.processing_sessions AS session
            LEFT JOIN public.cameras AS camera ON camera.id = session.camera_id
            WHERE session.id = traffic_statistics.session_id
              AND (session.owner_id = auth.uid() OR camera.owner_id = auth.uid())
        )
    );

GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE public.processing_sessions TO service_role;
