import { useCallback, useEffect, useMemo, useRef, useState } from "react";

const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
const VIDEO_LIMIT = 2 * 1024 * 1024 * 1024;
const SUPPORTED_VIDEO_TYPES = ".mp4,.avi,.mov,.mkv";
const AUTH_STORAGE_KEY = "traffic-intelligence-auth";
const AUTH_CHANGE_EVENT = "traffic-intelligence-auth-change";
let authGeneration = 0;
let refreshInFlight = null;

function readPersistedAuth() {
  try {
    const saved = window.localStorage.getItem(AUTH_STORAGE_KEY);
    if (!saved) return null;
    const auth = JSON.parse(saved);
    return auth?.access_token && auth?.refresh_token && auth?.user ? auth : null;
  } catch {
    return null;
  }
}

function persistAuth(auth) {
  try {
    if (auth) window.localStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(auth));
    else window.localStorage.removeItem(AUTH_STORAGE_KEY);
  } catch {
    // Keep the current in-memory session usable if browser storage is unavailable.
  }
}

function publishAuth(auth) {
  window.dispatchEvent(new CustomEvent(AUTH_CHANGE_EVENT, { detail: auth }));
}

async function refreshStoredSession(refreshToken) {
  const generation = authGeneration;
  if (!refreshInFlight
    || refreshInFlight.refreshToken !== refreshToken
    || refreshInFlight.generation !== generation) {
    const operation = (async () => {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refreshToken }),
      });
      let body = {};
      try {
        body = await response.json();
      } catch {
        // A malformed response is handled as a failed refresh below.
      }
      if (!response.ok) throw new Error(body.detail || "Session refresh failed");
      if (generation !== authGeneration) throw new Error("Authentication changed during refresh");
      persistAuth(body);
      publishAuth(body);
      return body;
    })();
    refreshInFlight = { refreshToken, generation, promise: operation };
  }

  const pending = refreshInFlight;
  try {
    return await pending.promise;
  } catch (error) {
    if (generation === authGeneration) {
      persistAuth(null);
      publishAuth(null);
    }
    throw error;
  } finally {
    if (refreshInFlight === pending) refreshInFlight = null;
  }
}

async function request(path, { token, ...options } = {}) {
  const headers = new Headers(options.headers || {});
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && typeof options.body === "string") {
    headers.set("Content-Type", "application/json");
  }

  let response = await fetch(`${API_BASE}${path}`, { ...options, headers });
  if (response.status === 401 && !path.startsWith("/auth/")) {
    const savedAuth = readPersistedAuth();
    if (savedAuth?.refresh_token) {
      try {
        const renewed = await refreshStoredSession(savedAuth.refresh_token);
        headers.set("Authorization", `Bearer ${renewed.access_token}`);
        response = await fetch(`${API_BASE}${path}`, { ...options, headers });
      } catch {
        throw new Error("Your session expired. Please sign in again.");
      }
    }
  }
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      message = body.detail || body.message || message;
    } catch {
      // Keep the HTTP status message when the response isn't JSON.
    }
    throw new Error(message);
  }
  if (response.status === 204) return null;
  return response;
}

async function requestJson(path, options) {
  return (await request(path, options)).json();
}

async function fetchCompleteAnalytics(sessionId, token) {
  const result = { vehicle_events: [], traffic_statistics: [] };
  const limit = 1000;
  for (let offset = 0; ; offset += limit) {
    const page = await requestJson(
      `/processing/sessions/${sessionId}/analytics?limit=${limit}&offset=${offset}`,
      { token },
    );
    result.vehicle_events.push(...(page.vehicle_events || []));
    result.traffic_statistics.push(...(page.traffic_statistics || []));
    if ((page.vehicle_events || []).length < limit && (page.traffic_statistics || []).length < limit) break;
  }
  return result;
}

function Icon({ name, size = 19 }) {
  const shared = {
    width: size,
    height: size,
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    strokeWidth: 1.7,
    strokeLinecap: "round",
    strokeLinejoin: "round",
    "aria-hidden": true,
  };
  const paths = {
    grid: <><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></>,
    camera: <><rect x="3" y="6" width="13" height="12" rx="2" /><path d="m16 10 5-3v10l-5-3" /><circle cx="9.5" cy="12" r="2.5" /></>,
    upload: <><path d="M12 16V4m0 0L7 9m5-5 5 5" /><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" /></>,
    play: <><path d="m8 5 11 7-11 7z" /></>,
    stop: <><rect x="6" y="6" width="12" height="12" rx="1.5" /></>,
    chart: <><path d="M4 19V5m0 14h17" /><path d="m7 15 4-4 3 2 5-6" /><path d="M16 7h3v3" /></>,
    clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
    plus: <><path d="M12 5v14M5 12h14" /></>,
    logout: <><path d="M10 17l5-5-5-5" /><path d="M15 12H3" /><path d="M12 3h6a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-6" /></>,
    close: <><path d="m18 6-12 12M6 6l12 12" /></>,
    download: <><path d="M12 3v12m0 0 4-4m-4 4-4-4" /><path d="M4 17v3h16v-3" /></>,
    check: <><path d="m5 12 4 4L19 6" /></>,
    arrow: <><path d="M5 12h14m-6-6 6 6-6 6" /></>,
    trash: <><path d="M4 7h16M10 11v6m4-6v6M5 7l1 14h12l1-14M9 7V4h6v3" /></>,
    edit: <><path d="m4 16.5-.8 4.3 4.3-.8L19 8.5 15.5 5z" /><path d="m13.5 7 3.5 3.5" /></>,
    file: <><path d="M13 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V10z" /><path d="M13 3v7h7" /></>,
    car: <><path d="m5 11 1.5-4h11L19 11l2 2v5h-2v-2H5v2H3v-5z" /><path d="M6.5 11h11M6 14h.01M18 14h.01" /></>,
  };
  return <svg {...shared}>{paths[name] || paths.grid}</svg>;
}

function Brand({ compact = false }) {
  return (
    <div className={`brand ${compact ? "brand-compact" : ""}`}>
      <span className="brand-mark"><span /><span /><span /></span>
      {!compact && <span className="brand-name">traffic<span>intel</span></span>}
    </div>
  );
}

function Login({ onLogin }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const data = await requestJson("/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      onLogin(data);
    } catch (err) {
      setError(err.message || "Unable to sign in");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-shell">
      <section className="login-story">
        <Brand />
        <div className="story-copy">
          <div className="eyebrow light"><span className="eyebrow-dot" /> TRAFFIC OPERATIONS, MADE CLEAR</div>
          <h1>See the flow.<br /><em>Understand the road.</em></h1>
          <p>Turn traffic footage into a clear picture of vehicle flow, road activity, and congestion.</p>
        </div>
        <div className="story-foot"><span>YOLO26m</span><i /><span>ByteTrack</span><i /><span>SegFormer B2</span></div>
        <div className="story-orbit orbit-one" /><div className="story-orbit orbit-two" />
      </section>
      <section className="login-panel">
        <form className="login-card" onSubmit={submit}>
          <Brand compact />
          <div className="eyebrow">YOUR WORKSPACE</div>
          <h2>Welcome back</h2>
          <p className="muted">Sign in with your Traffic Intelligence account.</p>
          <label className="field-label" htmlFor="email">Email address</label>
          <input id="email" autoComplete="username" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" />
          <label className="field-label" htmlFor="password">Password</label>
          <input id="password" autoComplete="current-password" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Enter your password" />
          {error && <div className="inline-error">{error}</div>}
          <button className="button button-primary login-button" disabled={busy} type="submit">{busy ? "Signing in…" : "Sign in"}<Icon name="arrow" size={17} /></button>
          <div className="login-note"><span className="secure-dot" /> Secure sign-in powered by Supabase Auth</div>
        </form>
      </section>
    </main>
  );
}

function StatCard({ icon, label, value, note, tone = "mint" }) {
  return (
    <article className="stat-card">
      <div className={`stat-icon ${tone}`}><Icon name={icon} /></div>
      <div className="stat-label">{label}</div>
      <div className="stat-value">{value}</div>
      <div className="stat-note">{note}</div>
    </article>
  );
}

function LineChart({ values, color, fill, suffix = "", emptyText = "No samples yet" }) {
  if (!values.length) return <div className="chart-empty">{emptyText}</div>;
  const max = Math.max(1, ...values.map((item) => item.value));
  const points = values.map((item, index) => {
    const x = values.length === 1 ? 50 : 5 + (index / (values.length - 1)) * 90;
    const y = 82 - (item.value / max) * 66;
    return { ...item, x, y };
  });
  const line = points.map((item) => `${item.x},${item.y}`).join(" ");
  const area = `5,84 ${line} 95,84`;
  const formatTime = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  return (
    <div className="chart-wrap">
      <div className="chart-topline"><span>Vehicles</span><span>Video time</span></div>
      <svg className="line-chart" viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label={`Traffic chart with ${values.length} samples`}>
        {[18, 40, 62, 84].map((y) => <line key={y} x1="4" x2="96" y1={y} y2={y} className="chart-gridline" />)}
        <polygon points={area} fill={fill} />
        <polyline points={line} fill="none" stroke={color} strokeWidth="1.6" vectorEffect="non-scaling-stroke" />
        {points.map((point, index) => <circle key={`${point.time}-${index}`} cx={point.x} cy={point.y} r="1.4" fill={color} vectorEffect="non-scaling-stroke"><title>{formatTime(point.time)} · {point.value}{suffix}</title></circle>)}
      </svg>
      <div className="chart-axis"><span>{formatTime(values[0].time)}</span><span>{formatTime(values[values.length - 1].time)}</span></div>
    </div>
  );
}

function ComparisonChart({ series }) {
  const colors = ["#378b72", "#c78149", "#557da8", "#bd6d60"];
  const allValues = series.flatMap((item) => item.values);
  if (!allValues.length) return <div className="chart-empty">No traffic flow samples are available for these sessions.</div>;
  const maxTime = Math.max(1, ...allValues.map((item) => item.time));
  const maxValue = Math.max(1, ...allValues.map((item) => item.value));
  const formatTime = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  return (
    <div className="chart-wrap comparison-chart-wrap">
      <div className="chart-topline"><span>Vehicles per minute</span><span>Elapsed video time</span></div>
      <svg className="line-chart" viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label="Traffic flow comparison across selected sessions">
        {[18, 40, 62, 84].map((y) => <line key={y} x1="4" x2="96" y1={y} y2={y} className="chart-gridline" />)}
        {series.map((item, seriesIndex) => {
          const points = item.values.map((point) => ({
            ...point,
            x: 5 + (point.time / maxTime) * 90,
            y: 82 - (point.value / maxValue) * 66,
          }));
          const line = points.map((point) => `${point.x},${point.y}`).join(" ");
          return <g key={item.session.session_id}><polyline points={line} fill="none" stroke={colors[seriesIndex % colors.length]} strokeWidth="1.7" vectorEffect="non-scaling-stroke" />{points.map((point, index) => <circle key={`${point.time}-${index}`} cx={point.x} cy={point.y} r="1.2" fill={colors[seriesIndex % colors.length]} vectorEffect="non-scaling-stroke" />)}</g>;
        })}
      </svg>
      <div className="chart-axis"><span>0:00</span><span>{formatTime(maxTime)}</span></div>
      <div className="comparison-legend">{series.map((item, index) => <span key={item.session.session_id}><i style={{ background: colors[index % colors.length] }} />{item.session.source_type === "camera" ? "Camera" : "Video"} · {String(item.session.session_id).slice(0, 8)}</span>)}</div>
    </div>
  );
}

function StatusPill({ status }) {
  return <span className={`status-pill status-${String(status || "offline").toLowerCase()}`}><i />{status || "offline"}</span>;
}

function CameraForm({ camera, onClose, onSave, busy }) {
  const [name, setName] = useState(camera?.name || "");
  const [location, setLocation] = useState(camera?.location || "");
  const [sourceUrl, setSourceUrl] = useState(camera?.source_url || "");
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <form className="modal-card" onSubmit={(event) => { event.preventDefault(); onSave({ name, location: location || null, source_url: sourceUrl.trim() || null }); }}>
        <div className="modal-heading"><div><div className="eyebrow">CAMERA SETUP</div><h2>{camera ? "Edit camera" : "Add a camera"}</h2></div><button className="icon-button" type="button" onClick={onClose} aria-label="Close"><Icon name="close" /></button></div>
        <label className="field-label" htmlFor="camera-name">Camera name</label>
        <input id="camera-name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. North Gate" />
        <label className="field-label" htmlFor="camera-location">Location</label>
        <input id="camera-location" maxLength={255} value={location} onChange={(e) => setLocation(e.target.value)} placeholder="Street, junction, or area" />
        <label className="field-label" htmlFor="camera-source">Stream source <span className="optional">optional</span></label>
        <input id="camera-source" value={sourceUrl} onChange={(e) => setSourceUrl(e.target.value)} placeholder="RTSP URL, HTTP stream, or webcam index (0)" />
        <p className="helper-copy">Start processing from the camera card. A single stream can run at a time.</p>
        <div className="modal-actions"><button className="button button-quiet" type="button" onClick={onClose}>Cancel</button><button className="button button-primary" disabled={busy}>{busy ? "Saving…" : camera ? "Save changes" : "Add camera"}</button></div>
      </form>
    </div>
  );
}

function App() {
  const [auth, setAuth] = useState(readPersistedAuth);
  const [view, setView] = useState("overview");
  const [cameras, setCameras] = useState([]);
  const [historySessions, setHistorySessions] = useState([]);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [historyHasMore, setHistoryHasMore] = useState(false);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [comparisonSelection, setComparisonSelection] = useState([]);
  const [comparisonSessions, setComparisonSessions] = useState([]);
  const [isLoadingComparison, setIsLoadingComparison] = useState(false);
  const [reportFilters, setReportFilters] = useState({ date_from: "", date_to: "", camera_id: "" });
  const [historicalReport, setHistoricalReport] = useState(null);
  const [isLoadingReport, setIsLoadingReport] = useState(false);
  const [reportProgress, setReportProgress] = useState("");
  const [session, setSession] = useState(null);
  const [queueInfo, setQueueInfo] = useState({ jobs: [], queued_count: 0, running_count: 0 });
  const [analytics, setAnalytics] = useState({ vehicle_events: [], traffic_statistics: [] });
  const [liveProgress, setLiveProgress] = useState(null);
  const [videoObjectUrl, setVideoObjectUrl] = useState("");
  const [liveFrameObjectUrl, setLiveFrameObjectUrl] = useState("");
  const [selectedCameraId, setSelectedCameraId] = useState("");
  const [file, setFile] = useState(null);
  const [dragOver, setDragOver] = useState(false);
  const [isUploading, setIsUploading] = useState(false);
  const [isLoadingAnalytics, setIsLoadingAnalytics] = useState(false);
  const [isLoadingVideo, setIsLoadingVideo] = useState(false);
  const [cameraModal, setCameraModal] = useState(null);
  const [cameraBusy, setCameraBusy] = useState(false);
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const fileInputRef = useRef(null);
  const historyRequestRef = useRef(0);
  const comparisonRequestRef = useRef(0);
  const reportRequestRef = useRef(0);
  const authToken = auth?.access_token;

  useEffect(() => {
    const handleAuthChange = (event) => setAuth(event.detail);
    const handleStorageChange = (event) => {
      if (event.key !== AUTH_STORAGE_KEY) return;
      authGeneration += 1;
      setAuth(readPersistedAuth());
    };
    window.addEventListener(AUTH_CHANGE_EVENT, handleAuthChange);
    window.addEventListener("storage", handleStorageChange);
    return () => {
      window.removeEventListener(AUTH_CHANGE_EVENT, handleAuthChange);
      window.removeEventListener("storage", handleStorageChange);
    };
  }, []);

  useEffect(() => {
    if (!auth?.refresh_token || !auth?.expires_at) return undefined;
    const expirationTime = Number(auth.expires_at) * 1000;
    if (!Number.isFinite(expirationTime)) return undefined;

    const delay = Math.max(0, expirationTime - Date.now() - 60_000);
    const timer = window.setTimeout(() => {
      refreshStoredSession(auth.refresh_token).catch(() => {});
    }, delay);
    return () => window.clearTimeout(timer);
  }, [auth?.refresh_token, auth?.expires_at]);

  const loadCameras = useCallback(async () => {
    const data = await requestJson("/cameras/", { token: authToken });
    setCameras(data.cameras || []);
    setSelectedCameraId((current) => current || data.cameras?.[0]?.id || "");
  }, [authToken]);

  const loadQueue = useCallback(async () => {
    const data = await requestJson("/processing/queue", { token: authToken });
    setQueueInfo(data || { jobs: [], queued_count: 0, running_count: 0 });
  }, [authToken]);

  const loadHistory = useCallback(async (offset = 0, append = false) => {
    const requestId = ++historyRequestRef.current;
    setIsLoadingHistory(true);
    try {
      const data = await requestJson(
        `/processing/sessions?limit=25&offset=${offset}`,
        { token: authToken },
      );
      const rows = data.sessions || [];
      if (requestId === historyRequestRef.current) {
        setHistorySessions((current) => append ? [...current, ...rows] : rows);
        setHistoryOffset(offset + rows.length);
        setHistoryHasMore(Boolean(data.has_more));
      }
    } finally {
      if (requestId === historyRequestRef.current) setIsLoadingHistory(false);
    }
  }, [authToken]);

  const loadAnalytics = useCallback(async (sessionId) => {
    setIsLoadingAnalytics(true);
    try {
      const result = { vehicle_events: [], traffic_statistics: [] };
      const limit = 1000;
      for (let offset = 0; ; offset += limit) {
        const page = await requestJson(`/processing/sessions/${sessionId}/analytics?limit=${limit}&offset=${offset}`, { token: authToken });
        result.vehicle_events.push(...(page.vehicle_events || []));
        result.traffic_statistics.push(...(page.traffic_statistics || []));
        if ((page.vehicle_events || []).length < limit && (page.traffic_statistics || []).length < limit) break;
      }
      setAnalytics(result);
      return result;
    } finally {
      setIsLoadingAnalytics(false);
    }
  }, [authToken]);

  const loadProcessedVideo = useCallback(async (sessionId) => {
    setIsLoadingVideo(true);
    try {
      const response = await request(`/processing/sessions/${sessionId}/video`, { token: authToken });
      const url = URL.createObjectURL(await response.blob());
      setVideoObjectUrl((current) => {
        if (current) URL.revokeObjectURL(current);
        return url;
      });
    } finally {
      setIsLoadingVideo(false);
    }
  }, [authToken]);

  useEffect(() => {
    if (!authToken) return;
    loadCameras().catch((err) => setError(err.message));
  }, [authToken, loadCameras]);

  useEffect(() => {
    if (!authToken) {
      setQueueInfo({ jobs: [], queued_count: 0, running_count: 0 });
      return undefined;
    }
    let cancelled = false;
    async function refreshQueue() {
      try {
        const data = await requestJson("/processing/queue", { token: authToken });
        if (!cancelled) setQueueInfo(data || { jobs: [], queued_count: 0, running_count: 0 });
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    }
    refreshQueue();
    const timer = window.setInterval(refreshQueue, 2000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [authToken]);

  useEffect(() => {
    if (!authToken || view !== "history") return;
    loadHistory().catch((err) => setError(err.message));
  }, [authToken, view, loadHistory]);

  useEffect(() => () => {
    if (videoObjectUrl) URL.revokeObjectURL(videoObjectUrl);
  }, [videoObjectUrl]);

  useEffect(() => () => {
    if (liveFrameObjectUrl) URL.revokeObjectURL(liveFrameObjectUrl);
  }, [liveFrameObjectUrl]);

  useEffect(() => {
    if (!authToken || session?.source_type !== "camera" || !session?.session_id
      || !["pending", "processing"].includes(session.status)) return undefined;
    let cancelled = false;
    let timer;

    async function pollLiveFrame() {
      try {
        const response = await request(
          `/processing/sessions/${session.session_id}/live-frame`,
          { token: authToken },
        );
        if (response && !cancelled) {
          const nextUrl = URL.createObjectURL(await response.blob());
          setLiveFrameObjectUrl((current) => {
            if (current) URL.revokeObjectURL(current);
            return nextUrl;
          });
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) timer = window.setTimeout(pollLiveFrame, 250);
      }
    }

    pollLiveFrame();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [authToken, session?.session_id, session?.source_type, session?.status]);

  useEffect(() => {
    if (!authToken || !session?.session_id || ["completed", "failed", "cancelled"].includes(session.status)) return undefined;
    let cancelled = false;
    async function poll() {
      try {
        const updated = await requestJson(`/processing/jobs/${session.session_id}`, { token: authToken });
        if (cancelled) return;
        let progress = null;
        if (updated.source_type === "camera" && ["pending", "processing"].includes(updated.status)) {
          progress = await requestJson(
            `/processing/sessions/${session.session_id}/live-analytics`,
            { token: authToken },
          );
          if (cancelled) return;
          setLiveProgress(progress);
          setAnalytics({
            vehicle_events: progress.vehicle_events || [],
            traffic_statistics: progress.traffic_statistics || [],
          });
        } else if (updated.status === "completed") {
          setLiveProgress(null);
        }
        setSession((current) => ({
          ...updated,
          total_vehicles: progress?.total_vehicles ?? updated.total_vehicles,
          input_filename: current?.input_filename,
          camera_name: current?.camera_name,
        }));
        if (updated.status === "completed") {
          await loadAnalytics(updated.session_id);
          await loadCameras();
        } else if (updated.status === "failed") {
          setError(updated.error || "Video processing failed");
          await loadCameras();
        }
        if (["completed", "failed", "cancelled"].includes(updated.status)) {
          setLiveFrameObjectUrl((current) => {
            if (current) URL.revokeObjectURL(current);
            return "";
          });
        }
      } catch (err) {
        if (!cancelled) setError(err.message);
      }
    }
    const timer = window.setInterval(poll, 2500);
    poll();
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [authToken, session?.session_id, session?.status, loadAnalytics, loadCameras, loadProcessedVideo]);

  useEffect(() => {
    if (!toast) return undefined;
    const timeout = window.setTimeout(() => setToast(""), 3000);
    return () => window.clearTimeout(timeout);
  }, [toast]);

  const processing = session && ["queued", "pending", "processing"].includes(session.status);
  const completed = session?.status === "completed";
  const eventCounts = useMemo(() => {
    const result = { car: 0, motorcycle: 0, bus: 0, truck: 0 };
    for (const event of analytics.vehicle_events) if (event.vehicle_type in result) result[event.vehicle_type] += 1;
    return result;
  }, [analytics.vehicle_events]);
  const flowRows = useMemo(() => analytics.traffic_statistics.filter((row) => row.congestion_level == null).sort((a, b) => a.video_time_seconds - b.video_time_seconds), [analytics.traffic_statistics]);
  const congestionRows = useMemo(() => analytics.traffic_statistics.filter((row) => row.congestion_level != null).sort((a, b) => a.video_time_seconds - b.video_time_seconds), [analytics.traffic_statistics]);
  const flowChartValues = flowRows.map((row) => ({ time: row.video_time_seconds, value: row.cars + row.motorcycles + row.buses + row.trucks }));
  const congestionChartValues = congestionRows.map((row) => ({ time: row.video_time_seconds, value: row.visible_vehicles }));
  const highSamples = congestionRows.filter((row) => row.congestion_level === "High").length;
  const liveCameraProcessing = session?.source_type === "camera" && processing;
  const showAnalytics = completed || liveCameraProcessing;
  const chartReady = (completed && !isLoadingAnalytics)
    || (liveCameraProcessing && analytics.traffic_statistics.length > 0);
  const displayedVehicleCounts = liveCameraProcessing
    ? liveProgress?.vehicle_counts || eventCounts
    : eventCounts;
  async function handleLogin(credentials) {
    authGeneration += 1;
    persistAuth(credentials);
    setAuth(credentials);
    setError("");
  }

  function handleLogout() {
    authGeneration += 1;
    historyRequestRef.current += 1;
    comparisonRequestRef.current += 1;
    reportRequestRef.current += 1;
    persistAuth(null);
    setAuth(null);
    setView("overview");
    setCameras([]);
    setHistorySessions([]);
    setHistoryOffset(0);
    setHistoryHasMore(false);
    setComparisonSelection([]);
    setComparisonSessions([]);
    setHistoricalReport(null);
    setReportProgress("");
    setIsLoadingReport(false);
    setIsLoadingHistory(false);
    setSession(null);
    setQueueInfo({ jobs: [], queued_count: 0, running_count: 0 });
    setAnalytics({ vehicle_events: [], traffic_statistics: [] });
    setLiveProgress(null);
    setSelectedCameraId("");
    if (liveFrameObjectUrl) URL.revokeObjectURL(liveFrameObjectUrl);
    setLiveFrameObjectUrl("");
    if (videoObjectUrl) URL.revokeObjectURL(videoObjectUrl);
    setVideoObjectUrl("");
  }

  async function cancelVideo(sessionId) {
    try {
      const result = await requestJson(`/processing/sessions/${sessionId}/cancel`, {
        method: "POST",
        token: authToken,
      });
      setSession((current) => current?.session_id === sessionId
        ? { ...current, cancellation_requested: true, status: result.status === "cancelled" ? "cancelled" : current.status }
        : current);
      setToast(result.status === "cancelled" ? "Queued video cancelled." : "Cancellation requested. The worker is stopping cleanly.");
      await loadQueue();
    } catch (err) {
      setError(err.message || "Could not cancel video processing");
    }
  }

  async function submitVideo(event) {
    event.preventDefault();
    if (!file) return;
    if (file.size > VIDEO_LIMIT) {
      setError("This video is larger than the 2 GB upload limit.");
      return;
    }
    setIsUploading(true);
    setError("");
    setAnalytics({ vehicle_events: [], traffic_statistics: [] });
    setLiveProgress(null);
    if (liveFrameObjectUrl) URL.revokeObjectURL(liveFrameObjectUrl);
    setLiveFrameObjectUrl("");
    if (videoObjectUrl) URL.revokeObjectURL(videoObjectUrl);
    setVideoObjectUrl("");
    try {
      const params = new URLSearchParams({ filename: file.name });
      if (selectedCameraId) params.set("camera_id", selectedCameraId);
      const response = await request(`/processing/jobs?${params}`, {
        method: "POST",
        token: authToken,
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      const created = await response.json();
      setSession(created);
      setView("overview");
      setFile(null);
      setToast("Video uploaded. Analysis has started.");
    } catch (err) {
      setError(err.message || "Video upload failed");
    } finally {
      setIsUploading(false);
    }
  }

  function acceptFile(candidate) {
    if (!candidate) return;
    const ext = candidate.name.split(".").pop()?.toLowerCase();
    if (!["mp4", "avi", "mov", "mkv"].includes(ext)) {
      setError("Choose an MP4, AVI, MOV, or MKV video.");
      return;
    }
    setError("");
    setFile(candidate);
  }

  async function saveCamera(values) {
    setCameraBusy(true);
    setError("");
    try {
      if (cameraModal?.id) {
        await requestJson(`/cameras/${cameraModal.id}`, { method: "PUT", token: authToken, body: JSON.stringify(values) });
        setToast("Camera details updated.");
      } else {
        await requestJson("/cameras/", { method: "POST", token: authToken, body: JSON.stringify(values) });
        setToast("Camera added.");
      }
      setCameraModal(null);
      await loadCameras();
    } catch (err) {
      setError(err.message);
    } finally {
      setCameraBusy(false);
    }
  }

  async function controlCamera(camera) {
    const activeSession = session?.camera_id === camera.id
      && ["pending", "processing"].includes(session.status);
    const shouldStop = activeSession || camera.status === "online";
    setError("");
    try {
      if (shouldStop) {
        await requestJson(`/processing/cameras/${camera.id}/stop`, {
          method: "POST",
          token: authToken,
        });
        setToast(`Stopping ${camera.name}…`);
      } else {
        const created = await requestJson(`/processing/cameras/${camera.id}/start`, {
          method: "POST",
          token: authToken,
        });
        setAnalytics({ vehicle_events: [], traffic_statistics: [] });
        setLiveProgress(null);
        if (liveFrameObjectUrl) URL.revokeObjectURL(liveFrameObjectUrl);
        setLiveFrameObjectUrl("");
        if (videoObjectUrl) URL.revokeObjectURL(videoObjectUrl);
        setVideoObjectUrl("");
        setSession(created);
        setView("overview");
        setToast(`${camera.name} stream started.`);
      }
      await loadCameras();
    } catch (err) {
      setError(err.message || `Could not ${shouldStop ? "stop" : "start"} camera processing`);
    }
  }

  async function removeCamera(camera) {
    if (!window.confirm(`Remove “${camera.name}”?`)) return;
    try {
      await requestJson(`/cameras/${camera.id}`, { method: "DELETE", token: authToken });
      if (selectedCameraId === camera.id) setSelectedCameraId("");
      await loadCameras();
      setToast("Camera removed.");
    } catch (err) {
      setError(err.message);
    }
  }

  async function downloadOutput(path, filename) {
    try {
      const response = await request(path, { token: authToken });
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err.message);
    }
  }

  async function openHistorySession(selected) {
    setError("");
    try {
      if (selected.status === "completed") {
        await loadAnalytics(selected.session_id);
      } else {
        setAnalytics({ vehicle_events: [], traffic_statistics: [] });
      }
      setLiveProgress(null);
      setFile(null);
      setLiveFrameObjectUrl((current) => {
        if (current) URL.revokeObjectURL(current);
        return "";
      });
      setVideoObjectUrl((current) => {
        if (current) URL.revokeObjectURL(current);
        return "";
      });
      setSession({
        ...selected,
        input_filename: selected.source_type === "camera" ? "Camera session" : "Video analysis",
      });
      setView("overview");
    } catch (err) {
      setError(err.message || "Could not load this session");
    }
  }

  function toggleComparisonSession(sessionId) {
    setComparisonSelection((current) => {
      if (current.includes(sessionId)) return current.filter((id) => id !== sessionId);
      if (current.length >= 4) {
        setToast("Compare up to four sessions at a time.");
        return current;
      }
      return [...current, sessionId];
    });
  }

  async function compareSelectedSessions() {
    const selected = historySessions.filter((item) => comparisonSelection.includes(item.session_id));
    if (selected.length < 2 || selected.some((item) => item.status !== "completed")) return;
    const requestId = ++comparisonRequestRef.current;
    setIsLoadingComparison(true);
    setError("");
    try {
      const results = await Promise.all(selected.map(async (item) => ({
        session: item,
        analytics: await fetchCompleteAnalytics(item.session_id, authToken),
      })));
      if (requestId !== comparisonRequestRef.current) return;
      setComparisonSessions(results);
      setView("compare");
    } catch (err) {
      if (requestId === comparisonRequestRef.current) setError(err.message || "Could not load the selected session analytics");
    } finally {
      if (requestId === comparisonRequestRef.current) setIsLoadingComparison(false);
    }
  }

  async function generateHistoricalReport(event) {
    event.preventDefault();
    if (reportFilters.date_from && reportFilters.date_to
      && reportFilters.date_from > reportFilters.date_to) {
      setError("The start date must be on or before the end date.");
      return;
    }
    const requestId = ++reportRequestRef.current;
    setError("");
    setHistoricalReport(null);
    setIsLoadingReport(true);
    setReportProgress("Finding completed sessions…");
    try {
      const sessions = [];
      for (let offset = 0; ; offset += 100) {
        const params = new URLSearchParams({ limit: "100", offset: String(offset), completed_only: "true" });
        if (reportFilters.date_from) params.set("date_from", reportFilters.date_from);
        if (reportFilters.date_to) params.set("date_to", reportFilters.date_to);
        if (reportFilters.camera_id) params.set("camera_id", reportFilters.camera_id);
        const page = await requestJson(`/processing/sessions?${params}`, { token: authToken });
        if (requestId !== reportRequestRef.current) return;
        sessions.push(...(page.sessions || []));
        if (!page.has_more) break;
      }

      const totals = {
        sessions: sessions.length,
        vehicles: 0,
        classes: { car: 0, motorcycle: 0, bus: 0, truck: 0 },
        highSamples: 0,
        congestionSamples: 0,
        visibleVehicles: 0,
      };
      const daily = new Map();
      for (let index = 0; index < sessions.length; index += 1) {
        const item = sessions[index];
        setReportProgress(`Reading analytics for session ${index + 1} of ${sessions.length}…`);
        const data = await fetchCompleteAnalytics(item.session_id, authToken);
        if (requestId !== reportRequestRef.current) return;
        const startedAt = item.started_at ? new Date(item.started_at) : null;
        const day = startedAt && !Number.isNaN(startedAt.getTime())
          ? startedAt.toISOString().slice(0, 10)
          : "unknown";
        if (!daily.has(day)) {
          daily.set(day, {
            date: day, sessions: 0, vehicles: 0,
            classes: { car: 0, motorcycle: 0, bus: 0, truck: 0 },
            highSamples: 0, congestionSamples: 0, visibleVehicles: 0,
          });
        }
        const dailyRow = daily.get(day);
        dailyRow.sessions += 1;
        totals.vehicles += Number(item.total_vehicles || 0);
        dailyRow.vehicles += Number(item.total_vehicles || 0);
        for (const row of data.vehicle_events) {
          const type = row.vehicle_type;
          if (type in totals.classes) {
            totals.classes[type] += 1;
            dailyRow.classes[type] += 1;
          }
        }
        for (const row of data.traffic_statistics) {
          if (row.congestion_level == null) continue;
          totals.congestionSamples += 1;
          dailyRow.congestionSamples += 1;
          totals.visibleVehicles += Number(row.visible_vehicles || 0);
          dailyRow.visibleVehicles += Number(row.visible_vehicles || 0);
          if (row.congestion_level === "High") {
            totals.highSamples += 1;
            dailyRow.highSamples += 1;
          }
        }
      }
      setHistoricalReport({
        filters: { ...reportFilters },
        totals,
        daily: [...daily.values()].sort((a, b) => a.date.localeCompare(b.date)),
      });
      setReportProgress("");
    } catch (err) {
      if (requestId === reportRequestRef.current) {
        setError(err.message || "Could not generate the historical report");
        setReportProgress("");
      }
    } finally {
      if (requestId === reportRequestRef.current) setIsLoadingReport(false);
    }
  }

  function downloadHistoricalReport() {
    if (!historicalReport) return;
    const columns = ["date_utc", "sessions", "vehicle_crossings", "cars", "motorcycles", "buses", "trucks", "high_congestion_samples", "congestion_samples", "high_congestion_share_percent", "average_visible_vehicles"];
    const rows = historicalReport.daily.map((item) => [
      item.date, item.sessions, item.vehicles, item.classes.car, item.classes.motorcycle,
      item.classes.bus, item.classes.truck, item.highSamples, item.congestionSamples,
      item.congestionSamples ? ((item.highSamples / item.congestionSamples) * 100).toFixed(1) : "0.0",
      item.congestionSamples ? (item.visibleVehicles / item.congestionSamples).toFixed(1) : "0.0",
    ]);
    const csv = [columns, ...rows].map((row) => row.map((value) => `"${String(value).replaceAll("\"", "\"\"")}"`).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = "traffic-historical-report.csv";
    anchor.click();
    URL.revokeObjectURL(url);
  }

  if (!auth) return <Login onLogin={handleLogin} />;

  const recentEvents = analytics.vehicle_events.slice(-8).reverse();
  const comparisonSummaries = comparisonSessions.map(({ session: comparedSession, analytics: comparedAnalytics }) => {
    const counts = { car: 0, motorcycle: 0, bus: 0, truck: 0 };
    comparedAnalytics.vehicle_events.forEach((event) => {
      if (event.vehicle_type in counts) counts[event.vehicle_type] += 1;
    });
    const congestion = comparedAnalytics.traffic_statistics.filter((row) => row.congestion_level != null);
    const highSamples = congestion.filter((row) => row.congestion_level === "High").length;
    const averageVisible = congestion.length
      ? congestion.reduce((total, row) => total + Number(row.visible_vehicles || 0), 0) / congestion.length
      : 0;
    return {
      session: comparedSession,
      counts,
      total: comparedSession.total_vehicles ?? comparedAnalytics.vehicle_events.length,
      highSamples,
      congestionSamples: congestion.length,
      highRate: congestion.length ? (highSamples / congestion.length) * 100 : 0,
      averageVisible,
      flow: comparedAnalytics.traffic_statistics
        .filter((row) => row.congestion_level == null)
        .sort((a, b) => a.video_time_seconds - b.video_time_seconds)
        .map((row) => ({
          time: Number(row.video_time_seconds || 0),
          value: Number(row.cars || 0) + Number(row.motorcycles || 0)
            + Number(row.buses || 0) + Number(row.trucks || 0),
        })),
    };
  });

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Brand />
        <div className="workspace-label">WORKSPACE</div>
        <nav className="side-nav" aria-label="Main navigation">
          <button className={`nav-item ${view === "overview" ? "active" : ""}`} onClick={() => setView("overview")}><Icon name="grid" /><span>Overview</span></button>
          <button className={`nav-item ${view === "history" ? "active" : ""}`} onClick={() => setView("history")}><Icon name="clock" /><span>History</span></button>
          <button className={`nav-item ${view === "compare" ? "active" : ""}`} onClick={() => setView("compare")}><Icon name="chart" /><span>Compare</span></button>
          <button className={`nav-item ${view === "reports" ? "active" : ""}`} onClick={() => setView("reports")}><Icon name="file" /><span>Reports</span></button>
          <button className={`nav-item ${view === "cameras" ? "active" : ""}`} onClick={() => setView("cameras")}><Icon name="camera" /><span>Cameras</span><span className="nav-count">{cameras.length}</span></button>
        </nav>
        <div className="sidebar-bottom">
          <div className="engine-card"><div className="engine-orb"><span /><span /><span /></div><div><b>Analysis engine</b><small><i className="online-dot" /> Ready for video</small></div></div>
          <div className="user-card"><div className="avatar">{(auth.user?.email || "U").slice(0, 1).toUpperCase()}</div><div className="user-meta"><b>{auth.user?.email || "Account"}</b><small>Authenticated</small></div><button className="icon-button sidebar-logout" title="Sign out" onClick={handleLogout}><Icon name="logout" size={17} /></button></div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar"><div className="breadcrumb"><span>Traffic Intelligence</span><span className="crumb-sep">/</span><b>{view === "overview" ? "Overview" : view === "cameras" ? "Cameras" : view === "compare" ? "Compare sessions" : view === "reports" ? "Historical reports" : "History"}</b></div><div className="topbar-right"><span className="local-indicator"><i /> LOCAL INSTANCE</span><button className="mobile-logout icon-button" onClick={handleLogout} title="Sign out"><Icon name="logout" /></button></div></header>

        <div className="page-content">
          {error && <div className="alert alert-error"><span>{error}</span><button className="icon-button" onClick={() => setError("")} aria-label="Dismiss"><Icon name="close" size={16} /></button></div>}
          {view === "overview" ? (
            <>
              <section className="page-heading"><div><div className="eyebrow"><span className="eyebrow-dot" /> LIVE WORKSPACE</div><h1>Traffic overview</h1><p>Upload a road video to turn movement into measurable traffic insights.</p></div><button className="button button-primary" onClick={() => fileInputRef.current?.click()}><Icon name="plus" size={17} /> New analysis</button></section>

              <form className={`upload-strip ${dragOver ? "drag-over" : ""}`} onSubmit={submitVideo} onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)} onDrop={(e) => { e.preventDefault(); setDragOver(false); acceptFile(e.dataTransfer.files?.[0]); }}>
                <input ref={fileInputRef} className="visually-hidden" type="file" accept={SUPPORTED_VIDEO_TYPES} onChange={(e) => acceptFile(e.target.files?.[0])} />
                <button className="upload-drop" type="button" onClick={() => fileInputRef.current?.click()}><span className="upload-icon"><Icon name="upload" size={21} /></span><span className="upload-copy"><b>{file ? file.name : "Drop a traffic video here"}</b><small>{file ? `${(file.size / (1024 * 1024)).toFixed(1)} MB · ready to analyze` : "or browse to choose a file · MP4, MOV, AVI, MKV · up to 2 GB"}</small></span><span className="browse-link">{file ? "Change file" : "Browse files"}</span></button>
                <div className="upload-divider" />
                <label className="camera-select-label" htmlFor="source-camera">Associate camera <span>optional</span></label>
                <select id="source-camera" value={selectedCameraId} onChange={(e) => setSelectedCameraId(e.target.value)}><option value="">Uploaded video</option>{cameras.map((camera) => <option key={camera.id} value={camera.id}>{camera.name}</option>)}</select>
                <button className="button button-primary analyze-button" disabled={!file || isUploading || processing}>{isUploading ? "Uploading…" : processing ? "Processing…" : <><Icon name="play" size={16} /> Analyze video</>}</button>
              </form>

              {processing && <section className="processing-banner"><div className="processing-spinner" /><div><b>{session.source_type === "camera" ? `Processing ${session.camera_name || "live camera"}` : `Analyzing ${session.input_filename || "your video"}`}</b><p>{session.source_type === "camera" ? "The camera stream is being analyzed. Stop it from the Cameras page to save the results." : session.cancellation_requested ? "Cancellation requested. The current frame will finish before the worker exits." : "The video is queued for the CV worker. This page updates automatically."}</p></div><span className={`job-status ${session.cancellation_requested ? "cancellation_requested" : session.status}`}>{session.cancellation_requested ? "stopping" : session.status}</span>{session.source_type === "video" && <button className="button button-quiet cancel-job-button" disabled={session.cancellation_requested} onClick={() => cancelVideo(session.session_id)}>{session.cancellation_requested ? "Stopping…" : "Cancel video"}</button>}</section>}

              {session?.status === "failed" && <section className="processing-banner failed-banner"><div className="failed-icon">!</div><div><b>Analysis could not be completed</b><p>{session.error || "Review the processing log and try another video."}</p></div><span className="job-status failed">failed</span></section>}
              {session?.status === "cancelled" && <section className="processing-banner cancelled-banner"><div className="failed-icon">×</div><div><b>Video processing cancelled</b><p>The worker stopped at a frame boundary and saved no partial analytics.</p></div><span className="job-status cancelled">cancelled</span></section>}

              {queueInfo.jobs.length > 0 && <section className="panel queue-panel" aria-label="Processing queue"><div className="queue-heading"><div><div className="eyebrow">WORKER QUEUE</div><h2>Processing jobs</h2></div><span>{queueInfo.running_count} running · {queueInfo.queued_count} queued</span></div><div className="queue-list">{queueInfo.jobs.map((job) => <article className="queue-row" key={job.session_id}><span className={`queue-type-icon ${job.source_type}`}><Icon name={job.source_type === "camera" ? "camera" : "file"} size={16} /></span><span className="queue-job-info"><b>{job.source_type === "camera" ? "Camera stream" : "Uploaded video"}</b><small>Session {job.session_id.slice(0, 8)}{job.cancellation_requested ? " · stopping gracefully" : ""}</small></span><span className={`job-status ${job.status}`}>{job.status === "processing" || job.status === "finalizing" ? "running" : job.status === "cancellation_requested" ? "stopping" : job.queue_position ? `#${job.queue_position} in queue` : job.status}</span>{job.source_type === "video" && <button className="queue-cancel-button" disabled={job.cancellation_requested || job.status === "finalizing"} onClick={() => cancelVideo(job.session_id)}>{job.cancellation_requested ? "Stopping…" : job.status === "finalizing" ? "Saving…" : "Cancel"}</button>}</article>)}</div></section>}

              <section className="stats-grid">
                <StatCard icon="car" label="Vehicles counted" value={showAnalytics ? session.total_vehicles : "—"} note={liveCameraProcessing ? "Unique crossings · live" : completed ? "Unique line crossings" : "Run an analysis to see counts"} tone="mint" />
                <StatCard icon="chart" label="Cars" value={showAnalytics ? displayedVehicleCounts.car : "—"} note={liveCameraProcessing ? "Crossings · live" : "Vehicle events"} tone="blue" />
                <StatCard icon="camera" label="Other vehicles" value={showAnalytics ? displayedVehicleCounts.bus + displayedVehicleCounts.truck + displayedVehicleCounts.motorcycle : "—"} note={liveCameraProcessing ? `${displayedVehicleCounts.bus} buses · ${displayedVehicleCounts.truck} trucks · ${displayedVehicleCounts.motorcycle} motorcycles` : completed ? `${eventCounts.bus} buses · ${eventCounts.truck} trucks · ${eventCounts.motorcycle} motorcycles` : "Buses, trucks, motorcycles"} tone="sand" />
                <StatCard icon="clock" label="High congestion samples" value={showAnalytics ? liveProgress?.high_congestion_samples ?? highSamples : "—"} note={liveCameraProcessing ? `Across ${liveProgress?.traffic_statistics?.filter((row) => row.congestion_level != null).length || 0} live samples` : completed ? `Across ${congestionRows.length} one-second samples` : "Density-based classification"} tone="rose" />
              </section>

              <section className="analysis-grid">
                <article className="panel chart-panel"><div className="panel-heading"><div><div className="eyebrow">TRAFFIC FLOW</div><h2>Vehicles per minute</h2></div><span className="panel-unit">video time</span></div>{chartReady ? <LineChart values={flowChartValues} color="#378b72" fill="rgba(55,139,114,.13)" emptyText="No flow samples were recorded." /> : <div className="chart-placeholder"><span className="placeholder-chart"><i /><i /><i /><i /><i /><i /></span><p>{isLoadingAnalytics ? "Loading traffic flow…" : liveCameraProcessing ? "Waiting for live traffic samples…" : "Flow analytics appear after your first video."}</p></div>}{showAnalytics && flowRows.length > 0 && <div className="flow-summary"><span><i className="legend-dot flow-dot" /> {liveCameraProcessing ? "Live per-minute totals" : "Per-minute totals"}</span><b>{flowRows.reduce((sum, row) => sum + row.cars + row.motorcycles + row.buses + row.trucks, 0)} <small>vehicles</small></b></div>}</article>
                <article className="panel chart-panel"><div className="panel-heading"><div><div className="eyebrow">ROAD DENSITY</div><h2>Visible vehicles</h2></div><span className="panel-unit">vehicles / second</span></div>{chartReady ? <LineChart values={congestionChartValues} color="#c78149" fill="rgba(199,129,73,.14)" emptyText="No congestion samples were recorded." /> : <div className="chart-placeholder"><span className="placeholder-chart warm"><i /><i /><i /><i /><i /><i /></span><p>{isLoadingAnalytics ? "Loading congestion samples…" : liveCameraProcessing ? "Waiting for live density samples…" : "Density samples appear after analysis."}</p></div>}{showAnalytics && congestionRows.length > 0 && <div className="congestion-legend"><span><i className="legend-dot low-dot" /> Low</span><span><i className="legend-dot moderate-dot" /> Moderate</span><span><i className="legend-dot high-dot" /> High</span><b>{congestionRows.length} samples</b></div>}</article>
              </section>

              <section className="lower-grid">
                <article className="panel video-panel"><div className="panel-heading"><div><div className="eyebrow">{liveCameraProcessing ? "LIVE CAMERA PREVIEW" : "PROCESSED FOOTAGE"}</div><h2>{liveCameraProcessing ? session.camera_name || "Live camera" : completed ? session.input_filename || "Video analysis" : "Video preview"}</h2></div>{completed && <span className="complete-badge"><Icon name="check" size={14} /> Complete</span>}</div>{liveCameraProcessing && liveFrameObjectUrl ? <img className="processed-video live-preview" src={liveFrameObjectUrl} alt="Live annotated camera stream" /> : videoObjectUrl ? <video className="processed-video" controls preload="metadata" src={videoObjectUrl} /> : <div className="video-empty"><div className="video-frame"><span className="frame-corner top-left" /><span className="frame-corner top-right" /><span className="frame-corner bottom-left" /><span className="frame-corner bottom-right" /><div className="road-lines"><i /><i /><i /></div><div className="vehicle-box box-one" /><div className="vehicle-box box-two" /><div className="video-center-icon"><Icon name="play" size={20} /></div><span className="video-time">00:00 / —</span></div><p>{completed ? (isLoadingVideo ? "Loading protected video…" : "Load the processed video when you're ready to review it.") : liveCameraProcessing ? "Waiting for the first annotated camera frame…" : "Your annotated video will appear here after processing."}</p>{completed && !isLoadingVideo && <button className="video-load-button" onClick={() => loadProcessedVideo(session.session_id).catch((err) => setError(err.message))}><Icon name="play" size={15} /> Load processed video</button>}</div>}{completed && <div className="download-row"><button onClick={() => downloadOutput(`/processing/jobs/${session.session_id}/traffic-flow`, "traffic_flow.csv")}><Icon name="download" size={16} /> Traffic flow CSV</button><button onClick={() => downloadOutput(`/processing/jobs/${session.session_id}/vehicle-events`, "vehicle_events.csv")}><Icon name="download" size={16} /> Vehicle events CSV</button><button onClick={() => downloadOutput(`/processing/jobs/${session.session_id}/congestion`, "congestion_analysis.csv")}><Icon name="download" size={16} /> Congestion CSV</button></div>}</article>
                <article className="panel events-panel"><div className="panel-heading"><div><div className="eyebrow">CROSSING LOG</div><h2>Recent vehicle events</h2></div><span className="event-count">{showAnalytics ? (liveCameraProcessing ? liveProgress?.total_vehicles || 0 : analytics.vehicle_events.length) : 0}</span></div>{recentEvents.length ? <div className="event-list">{recentEvents.map((event) => <div className="event-row" key={event.id}><span className={`vehicle-avatar ${event.vehicle_type}`}><Icon name="car" size={16} /></span><span className="event-name"><b>{capitalize(event.vehicle_type)}</b><small>Tracking ID {event.tracking_id}</small></span><span className="event-time">{formatVideoTime(event.video_time_seconds)}</span><span className="confidence">{Math.round(event.confidence * 100)}%</span></div>)}</div> : <div className="events-empty"><div className="empty-icon"><Icon name="file" /></div><b>No vehicle events yet</b><p>{liveCameraProcessing ? "Live crossing events will appear here." : "Crossing events from your latest analysis will show here."}</p></div>}<div className="panel-foot"><span>Detection and tracking by YOLO26m + ByteTrack</span><span className="green-dot" /></div></article>
              </section>

              {session && <div className="session-caption"><Icon name="clock" size={14} /> Session {session.session_id} <span>·</span> {session.source_type === "video" ? "Uploaded video" : session.source_type}</div>}
            </>
          ) : view === "cameras" ? (
            <>
              <section className="page-heading"><div><div className="eyebrow"><span className="eyebrow-dot" /> CAMERA DIRECTORY</div><h1>Your cameras</h1><p>Manage stream sources and start or stop live traffic analysis.</p></div><button className="button button-primary" onClick={() => setCameraModal({})}><Icon name="plus" size={17} /> Add camera</button></section>
              <section className="camera-summary"><div className="camera-summary-icon"><Icon name="camera" size={22} /></div><div><b>{cameras.length} registered {cameras.length === 1 ? "camera" : "cameras"}</b><p>One live stream can run at a time and shares the video analysis worker.</p></div><div className="camera-summary-status"><span className="green-dot" /> API connected</div></section>
              {cameras.length ? (
                <section className="camera-grid">
                  {cameras.map((camera) => {
                    const active = session?.camera_id === camera.id && processing;
                    const running = active || camera.status === "online";
                    return (
                      <article className="camera-card" key={camera.id}>
                        <div className="camera-card-top">
                          <div className="camera-card-icon"><Icon name="camera" size={20} /></div>
                          <StatusPill status={camera.status} />
                        </div>
                        <h2>{camera.name}</h2>
                        <p className="camera-location">{camera.location || "Location not set"}</p>
                        <div className="camera-card-meta">
                          <span>ADDED {camera.created_at ? new Date(camera.created_at).toLocaleDateString() : "—"}</span>
                          <span className="camera-id">{camera.id.slice(0, 8)}</span>
                        </div>
                        <div className="camera-card-actions">
                          <button disabled={!running && !camera.source_url} onClick={() => controlCamera(camera)}>
                            <Icon name={running ? "stop" : "play"} size={15} />
                            {running ? "Stop stream" : "Start stream"}
                          </button>
                          <button disabled={running} onClick={() => setCameraModal(camera)}>
                            <Icon name="edit" size={15} /> Edit
                          </button>
                          <button className="danger-action" disabled={running} onClick={() => removeCamera(camera)}>
                            <Icon name="trash" size={15} /> Remove
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </section>
              ) : (
                <div className="empty-cameras">
                  <div className="empty-camera-art"><span /><i /><b /></div>
                  <h2>No cameras registered</h2>
                  <p>Add a camera source to start live traffic processing.</p>
                  <button className="button button-primary" onClick={() => setCameraModal({})}>
                    <Icon name="plus" size={17} /> Add your first camera
                  </button>
                </div>
              )}
            </>
          ) : view === "reports" ? (
            <>
              <section className="page-heading"><div><div className="eyebrow"><span className="eyebrow-dot" /> HISTORICAL ANALYTICS</div><h1>Traffic reports</h1><p>Summarize completed traffic analyses over a date range and optional camera.</p></div>{historicalReport && <button className="button button-quiet" onClick={downloadHistoricalReport}><Icon name="download" size={15} /> Export CSV</button>}</section>
              <form className="panel report-filter-panel" onSubmit={generateHistoricalReport}>
                <label className="report-field"><span>From date <small>UTC</small></span><input type="date" value={reportFilters.date_from} onChange={(e) => { setReportFilters((current) => ({ ...current, date_from: e.target.value })); setHistoricalReport(null); }} /></label>
                <label className="report-field"><span>To date <small>UTC</small></span><input type="date" value={reportFilters.date_to} onChange={(e) => { setReportFilters((current) => ({ ...current, date_to: e.target.value })); setHistoricalReport(null); }} /></label>
                <label className="report-field report-camera-field"><span>Camera</span><select value={reportFilters.camera_id} onChange={(e) => { setReportFilters((current) => ({ ...current, camera_id: e.target.value })); setHistoricalReport(null); }}><option value="">All cameras and uploaded videos</option>{cameras.map((camera) => <option key={camera.id} value={camera.id}>{camera.name}</option>)}</select></label>
                <button className="button button-primary report-generate-button" disabled={isLoadingReport}>{isLoadingReport ? "Building report…" : "Generate report"}</button>
                {reportProgress && <p className="report-progress" role="status">{reportProgress}</p>}
              </form>
              {!historicalReport && !isLoadingReport && <section className="panel comparison-empty"><b>Build a historical report</b><p>Choose an optional UTC date range and camera, then generate a report from completed sessions.</p></section>}
              {historicalReport && (
                <>
                  <section className="stats-grid report-stats-grid">
                    <StatCard icon="file" label="Completed sessions" value={historicalReport.totals.sessions.toLocaleString()} note="Matching filters" tone="blue" />
                    <StatCard icon="car" label="Vehicle crossings" value={historicalReport.totals.vehicles.toLocaleString()} note="Unique counted crossings" tone="mint" />
                    <StatCard icon="chart" label="High congestion" value={`${historicalReport.totals.congestionSamples ? ((historicalReport.totals.highSamples / historicalReport.totals.congestionSamples) * 100).toFixed(1) : "0.0"}%`} note={`${historicalReport.totals.highSamples.toLocaleString()} of ${historicalReport.totals.congestionSamples.toLocaleString()} samples`} tone="rose" />
                    <StatCard icon="camera" label="Average visible vehicles" value={historicalReport.totals.congestionSamples ? (historicalReport.totals.visibleVehicles / historicalReport.totals.congestionSamples).toFixed(1) : "0.0"} note="Across congestion samples" tone="sand" />
                  </section>
                  <section className="panel report-panel"><div className="history-heading"><div><div className="eyebrow">VEHICLE MIX</div><h2>Vehicle crossings by class</h2></div></div><div className="report-class-grid">{[["Cars", "car", "mint"], ["Motorcycles", "motorcycle", "blue"], ["Buses", "bus", "sand"], ["Trucks", "truck", "rose"]].map(([label, type, tone]) => <div className="report-class-card" key={type}><span className={`stat-icon ${tone}`}><Icon name="car" size={17} /></span><small>{label}</small><b>{historicalReport.totals.classes[type].toLocaleString()}</b></div>)}</div></section>
                  <section className="panel report-panel report-daily-panel"><div className="history-heading"><div><div className="eyebrow">DAILY BREAKDOWN · UTC</div><h2>Traffic by day</h2></div><span>{historicalReport.daily.length} days</span></div>{historicalReport.daily.length ? <div className="comparison-table-wrap"><table className="comparison-table report-daily-table"><thead><tr><th>Date (UTC)</th><th>Sessions</th><th>Crossings</th><th>Cars</th><th>Motorcycles</th><th>Buses</th><th>Trucks</th><th>High congestion</th><th>Avg. visible</th></tr></thead><tbody>{historicalReport.daily.map((item) => <tr key={item.date}><th>{item.date}</th><td>{item.sessions.toLocaleString()}</td><td>{item.vehicles.toLocaleString()}</td><td>{item.classes.car.toLocaleString()}</td><td>{item.classes.motorcycle.toLocaleString()}</td><td>{item.classes.bus.toLocaleString()}</td><td>{item.classes.truck.toLocaleString()}</td><td>{item.congestionSamples ? `${((item.highSamples / item.congestionSamples) * 100).toFixed(1)}%` : "—"}<small>{item.highSamples} / {item.congestionSamples} samples</small></td><td>{item.congestionSamples ? (item.visibleVehicles / item.congestionSamples).toFixed(1) : "—"}</td></tr>)}</tbody></table></div> : <div className="history-empty report-no-data"><b>No matching completed sessions</b><p>Adjust the date range or camera filter and generate the report again.</p></div>}</section>
                </>
              )}
            </>
          ) : view === "compare" ? (
            <>
              <section className="page-heading">
                <div><div className="eyebrow"><span className="eyebrow-dot" /> HISTORICAL ANALYTICS</div><h1>Compare sessions</h1><p>Compare traffic volumes, vehicle mix, congestion, and flow trends across completed analyses.</p></div>
                <button className="button button-quiet" onClick={() => setView("history")}>Back to history</button>
              </section>
              {comparisonSummaries.length < 2 ? (
                <section className="panel comparison-empty"><b>No sessions selected</b><p>Choose at least two completed sessions from History to build a comparison.</p><button className="button button-primary" onClick={() => setView("history")}>Choose sessions</button></section>
              ) : (
                <>
                  <section className="panel comparison-panel">
                    <div className="history-heading"><div><div className="eyebrow">SESSION METRICS</div><h2>Traffic and congestion summary</h2></div><span>{comparisonSummaries.length} sessions</span></div>
                    <div className="comparison-table-wrap"><table className="comparison-table"><thead><tr><th>Metric</th>{comparisonSummaries.map((item) => <th key={item.session.session_id}>{item.session.source_type === "camera" ? "Camera" : "Video"}<small>{formatDateTime(item.session.started_at)}</small><small>Session {String(item.session.session_id).slice(0, 8)}</small></th>)}</tr></thead><tbody>
                      <tr><th>Total vehicle crossings</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.total.toLocaleString()}</td>)}</tr>
                      <tr><th>Cars</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.counts.car.toLocaleString()}</td>)}</tr>
                      <tr><th>Motorcycles</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.counts.motorcycle.toLocaleString()}</td>)}</tr>
                      <tr><th>Buses</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.counts.bus.toLocaleString()}</td>)}</tr>
                      <tr><th>Trucks</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.counts.truck.toLocaleString()}</td>)}</tr>
                      <tr><th>High congestion samples</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.highSamples.toLocaleString()} <small>of {item.congestionSamples.toLocaleString()}</small></td>)}</tr>
                      <tr><th>High congestion share</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.highRate.toFixed(1)}%</td>)}</tr>
                      <tr><th>Average visible vehicles</th>{comparisonSummaries.map((item) => <td key={item.session.session_id}>{item.averageVisible.toFixed(1)}</td>)}</tr>
                    </tbody></table></div>
                  </section>
                  <section className="panel comparison-panel comparison-flow-panel"><div className="panel-heading"><div><div className="eyebrow">TRAFFIC FLOW</div><h2>Vehicles per minute over video time</h2></div></div><ComparisonChart series={comparisonSummaries.map((item) => ({ session: item.session, values: item.flow }))} /></section>
                </>
              )}
            </>
          ) : (
            <>
              <section className="page-heading">
                <div><div className="eyebrow"><span className="eyebrow-dot" /> PAST ANALYSES</div><h1>Session history</h1><p>Select completed sessions to compare their traffic metrics.</p></div>
                <div className="history-toolbar"><button className="button button-primary" disabled={comparisonSelection.length < 2 || isLoadingComparison} onClick={compareSelectedSessions}>{isLoadingComparison ? "Loading comparison…" : `Compare selected (${comparisonSelection.length})`}</button><button className="button button-quiet" disabled={isLoadingHistory} onClick={() => loadHistory().catch((err) => setError(err.message))}>{isLoadingHistory ? "Refreshing…" : "Refresh history"}</button></div>
              </section>
              <section className="panel history-panel" aria-label="Processing session history">
                <div className="history-heading"><div><div className="eyebrow">PROCESSING SESSIONS</div><h2>Your recent analyses</h2></div><span>{historySessions.length} loaded</span></div>
                {isLoadingHistory && historySessions.length === 0 ? (
                  <div className="history-empty">Loading session history…</div>
                ) : historySessions.length === 0 ? (
                  <div className="history-empty"><b>No analyses yet</b><p>Completed and failed video or camera sessions will appear here.</p></div>
                ) : (
                  <div className="history-list">
                    {historySessions.map((item) => (
                      <article className="history-row" key={item.session_id}>
                        <input className="comparison-checkbox" type="checkbox" aria-label={`Select session ${String(item.session_id).slice(0, 8)} for comparison`} checked={comparisonSelection.includes(item.session_id)} disabled={item.status !== "completed" || (comparisonSelection.length >= 4 && !comparisonSelection.includes(item.session_id))} onChange={() => toggleComparisonSession(item.session_id)} />
                        <div className="history-session-icon"><Icon name={item.source_type === "camera" ? "camera" : "file"} size={17} /></div>
                        <div className="history-session-main">
                          <b>{item.source_type === "camera" ? "Camera session" : "Uploaded video"}</b>
                          <small>{formatDateTime(item.started_at)} · Session {String(item.session_id).slice(0, 8)}</small>
                          {item.error && <small className="history-error">{item.error}</small>}
                        </div>
                        <span className={`job-status ${item.status}`}>{item.status}</span>
                        <div className="history-count"><b>{item.total_vehicles ?? 0}</b><small>vehicles</small></div>
                        <button className="history-open-button" disabled={isLoadingAnalytics || isLoadingHistory} onClick={() => openHistorySession(item)}>
                          {isLoadingAnalytics ? "Loading…" : "View results"}
                        </button>
                      </article>
                    ))}
                  </div>
                )}
                {historyHasMore && <div className="history-more"><button className="button button-quiet" disabled={isLoadingHistory} onClick={() => loadHistory(historyOffset, true).catch((err) => setError(err.message))}>{isLoadingHistory ? "Loading…" : "Load more sessions"}</button></div>}
              </section>
            </>
          )}
          <footer className="page-footer"><span>Traffic Intelligence</span><span>YOLO26m <i /> ByteTrack <i /> SegFormer B2</span></footer>
        </div>
      </main>

      {cameraModal && <CameraForm camera={cameraModal.id ? cameraModal : null} onClose={() => setCameraModal(null)} onSave={saveCamera} busy={cameraBusy} />}
      {toast && <div className="toast"><span className="toast-check"><Icon name="check" size={15} /></span>{toast}</div>}
    </div>
  );
}

function capitalize(value = "") { return value.charAt(0).toUpperCase() + value.slice(1); }
function formatVideoTime(seconds = 0) { return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`; }
function formatDateTime(value) {
  if (!value) return "Start time unavailable";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export default App;
