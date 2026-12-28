// UI code talks only to `Api`. Set USE_MOCK to false when FastAPI is ready.
const CONFIG = { USE_MOCK: true, API_BASE: "/api" };

const Session = {
  get() {
    try {
      return JSON.parse(sessionStorage.getItem("leo-session"));
    } catch (e) {
      return this.mem || null;
    }
  },
  set(s) {
    this.mem = s;
    try {
      sessionStorage.setItem("leo-session", JSON.stringify(s));
    } catch (e) {}
  },
  clear() {
    this.mem = null;
    try {
      sessionStorage.removeItem("leo-session");
    } catch (e) {}
  },
};

// State Schema v2 record -> UI model
const fromRecord = (r) => ({
  id: r.video_id,
  master: r.master_video_id,
  title: r.topic,
  series: r.series,
  hook: r.hook_type,
  status: r.status,
  rev: r.revision,
  segment: r.audience.segment_id,
  script: { v: r.script.version, text: r.script.text || "" },
  checks: r.script.checks || CHECKS.map(() => false),
  production: r.production,
  approvals: r.approvals,
  log: r.approval_log,
  posts: r.posts,
  metrics: r.metrics,
  cost: r.cost.total,
});

const HttpBackend = (() => {
  async function req(method, path, body) {
    const token = Session.get()?.token;
    const res = await fetch(CONFIG.API_BASE + path, {
      method,
      headers: {
        "Content-Type": "application/json",
        ...(token && { Authorization: "Bearer " + token }),
      },
      body: body && JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok)
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : "Request failed (" + res.status + ").",
      );
    return data;
  }
  return {
    login: (body) => req("POST", "/auth/login", body),
    getState: async () => {
      const s = await req("GET", "/state");
      return { ...s, videos: s.videos.map(fromRecord) };
    },
    createVideo: (body) => req("POST", "/videos", body),
    action: (id, name, body) =>
      req("POST", "/videos/" + encodeURIComponent(id) + "/" + name, body),
    saveSettings: (body) => req("PUT", "/settings", body),
    reset: () => req("POST", "/demo/reset"),
  };
})();
