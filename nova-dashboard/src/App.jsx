import { useEffect, useMemo, useRef, useState } from "react";
import "./App.css";

const MODES = {
  standby: { title: "Standby", sub: "Waiting for wake word" },
  listening: { title: "Listening", sub: "Nova is hearing you" },
  thinking: { title: "Thinking", sub: "Processing command" },
  speaking: { title: "Speaking", sub: "Voice output active" },
  offline: { title: "Offline", sub: "Nova is disconnected" },
};

const NAV = [
  { icon: "⌂", label: "Home" },
  { icon: "◻", label: "Conversations" },
  { icon: "◎", label: "Memory" },
  { icon: "☑", label: "Tasks" },
  { icon: "◇", label: "Skills" },
  { icon: "⚙", label: "Settings" },
];

const THEME_COLORS = {
  gold: [245, 158, 11],
  blue: [0, 166, 255],
  magenta: [255, 43, 214],
  emerald: [0, 245, 200],
};

const THEMES = [
  { key: "gold", label: "Gold" },
  { key: "blue", label: "Blue" },
  { key: "magenta", label: "Magenta" },
  { key: "emerald", label: "Emerald" },
];

const DEFAULT_AGENDA = [
  { time: "--", title: "No calendar events loaded", badge: "", active: true },
];

const RING_DEFS = [
  [1.04, 0.1, 1.0, 8, 0.018, 0.04],
  [0.96, 0.16, 1.0, 10, 0.016, -0.06],
  [0.88, 0.28, 1.3, 16, 0.012, 0.08],
  [0.8, 0.46, 1.5, 22, 0.01, -0.12],
  [0.7, 1.0, 6.0, 120, 0, 0.18],
  [0.62, 0.82, 3.1, 70, 0, -0.22],
  [0.52, 0.42, 1.7, 28, 0.02, 0.1],
  [0.42, 0.3, 1.2, 18, 0.025, -0.08],
  [0.31, 0.2, 1.0, 12, 0.03, 0.05],
];

function OrbCanvas({ mode, rgb }) {
  const canvasRef = useRef(null);
  const frameRef = useRef(null);
  const stateRef = useRef({ t: 0, particles: [] });
  const modeRef = useRef(mode);

  modeRef.current = mode;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);

    function resize() {
      const parent = canvas.parentElement;
      if (!parent) return;
      const { width, height } = parent.getBoundingClientRect();
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
    }

    resize();

    const observer = new ResizeObserver(resize);
    observer.observe(canvas.parentElement);

    const ringFracs = RING_DEFS.map((ring) => ring[0]);

    stateRef.current.particles = Array.from({ length: 4200 }, () => {
      const baseFrac = ringFracs[Math.floor(Math.random() * ringFracs.length)];
      return {
        angle: Math.random() * Math.PI * 2,
        frac: baseFrac + (Math.random() - 0.5) * 0.055,
        size: 0.25 + Math.random() * 1.9,
        phase: Math.random() * Math.PI * 2,
        speed:
          (0.00035 + Math.random() * 0.0012) * (Math.random() > 0.5 ? 1 : -1),
      };
    });

    const [r, g, b] = rgb;

    function draw() {
      const ctx = canvas.getContext("2d");
      const W = canvas.width;
      const H = canvas.height;
      const t = stateRef.current.t;
      const m = modeRef.current;

      const cx = W * 0.5;
      const cy = H * 0.405;

      const modePower = {
        standby: 1.45,
        listening: 2.55,
        thinking: 2.85,
        speaking: 3.1,
        offline: 0.25,
      };

      const pulse =
        m === "listening"
          ? 1 + Math.sin(t * 4.5) * 0.12
          : m === "speaking"
            ? 1 + Math.sin(t * 9.5) * 0.17
            : m === "thinking"
              ? 1 + Math.sin(t * 2.8) * 0.08
              : 1 + Math.sin(t * 1.3) * 0.025;

      const maxR = Math.min(W, H) * 0.78 * pulse;
      const mult = modePower[m] || 1.45;
      const isOffline = m === "offline";

      ctx.clearRect(0, 0, W, H);

      if (isOffline) {
        stateRef.current.t += 0.003;
        frameRef.current = requestAnimationFrame(draw);
        return;
      }

      const bg = ctx.createRadialGradient(cx, cy, 0, cx, cy, maxR * 1.85);
      bg.addColorStop(0, `rgba(${r},${g},${b},${0.38 * mult})`);
      bg.addColorStop(0.26, `rgba(${r},${g},${b},${0.16 * mult})`);
      bg.addColorStop(0.6, `rgba(${r},${g},${b},0.05)`);
      bg.addColorStop(1, "transparent");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, W, H);

      for (const [frac, op, lw, blur, dashFrac, rotSpd] of RING_DEFS) {
        const radius = maxR * frac;
        const finalOp = Math.min(op * (frac < 0.75 ? mult : 1), 1);

        ctx.save();
        ctx.shadowBlur = blur * dpr * (frac < 0.75 ? mult : 1);
        ctx.shadowColor = `rgba(${r},${g},${b},${finalOp})`;
        ctx.strokeStyle = `rgba(${r},${g},${b},${finalOp})`;
        ctx.lineWidth = lw * dpr * (frac === 0.7 ? 1.45 : 1);

        if (dashFrac > 0) {
          const circ = 2 * Math.PI * radius;
          ctx.setLineDash([circ * dashFrac, circ * dashFrac * 0.58]);
          ctx.lineDashOffset = -t * rotSpd * 100;
        } else {
          ctx.setLineDash([]);
        }

        ctx.beginPath();
        ctx.arc(cx, cy, radius, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      }

      if (m === "listening" || m === "speaking") {
        for (let i = 0; i < 3; i += 1) {
          const rippleR =
            maxR * (0.72 + i * 0.13 + (Math.sin(t * 3 + i) + 1) * 0.025);
          const rippleOp = Math.max(0.05, 0.25 - i * 0.055);

          ctx.save();
          ctx.strokeStyle = `rgba(${r},${g},${b},${rippleOp})`;
          ctx.lineWidth = 1.2 * dpr;
          ctx.shadowBlur = 28 * dpr;
          ctx.shadowColor = `rgba(${r},${g},${b},${rippleOp})`;
          ctx.beginPath();
          ctx.arc(cx, cy, rippleR, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
      }

      const groundY = cy + maxR * 0.58;

      [1.02, 0.82, 0.62, 0.46, 0.3].forEach((scale, index) => {
        const rx = maxR * scale;
        const ry = rx * 0.16;
        const op = Math.max(0, 0.5 - index * 0.07) * mult;

        ctx.save();
        ctx.shadowBlur = 18 * dpr;
        ctx.shadowColor = `rgba(${r},${g},${b},${op})`;
        ctx.strokeStyle = `rgba(${r},${g},${b},${op})`;
        ctx.lineWidth = (1.9 - index * 0.2) * dpr;
        ctx.beginPath();
        ctx.ellipse(cx, groundY, rx, ry, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      });

      const beam = ctx.createLinearGradient(cx, cy, cx, groundY + maxR * 0.24);
      beam.addColorStop(0, `rgba(${r},${g},${b},${0.78 * mult})`);
      beam.addColorStop(0.5, `rgba(${r},${g},${b},${0.28 * mult})`);
      beam.addColorStop(1, "transparent");

      ctx.save();
      ctx.filter = `blur(${5 * dpr}px)`;
      ctx.fillStyle = beam;
      ctx.fillRect(cx - 2 * dpr, cy, 4 * dpr, groundY - cy + maxR * 0.16);
      ctx.restore();

      const floorGlowRadius = maxR * 0.6;
      const floorGlow = ctx.createRadialGradient(cx, groundY, 0, cx, groundY, floorGlowRadius);
      floorGlow.addColorStop(0, `rgba(${r},${g},${b},${0.58 * mult})`);
      floorGlow.addColorStop(1, "transparent");

      ctx.save();
      ctx.filter = `blur(${20 * dpr}px)`;
      ctx.scale(1, 0.18);
      ctx.fillStyle = floorGlow;
      ctx.beginPath();
      ctx.arc(cx, groundY / 0.18, floorGlowRadius, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      for (const particle of stateRef.current.particles) {
        const modeSpeed =
          m === "thinking" ? 2.15 : m === "speaking" ? 2.65 : m === "listening" ? 1.8 : 1;

        particle.angle += particle.speed * modeSpeed;

        const radius = particle.frac * maxR;
        const wave = Math.sin(t * 2.4 + particle.phase) * (m === "speaking" ? 6 : 2);
        const x = cx + Math.cos(particle.angle) * (radius + wave);
        const y = cy + Math.sin(particle.angle) * (radius + wave);

        const inner = particle.frac < 0.34;
        const flicker = 0.18 + 0.82 * Math.abs(Math.sin(t * 2.1 + particle.phase));
        const brightness = inner ? 1 : particle.frac < 0.72 ? 0.85 : 0.56;

        ctx.save();
        ctx.shadowBlur = (inner ? 34 : 20) * dpr;
        ctx.shadowColor = `rgba(${r},${g},${b},0.98)`;
        ctx.fillStyle = `rgba(255,232,165,${flicker * brightness})`;
        ctx.beginPath();
        ctx.arc(x, y, particle.size * dpr, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      stateRef.current.t += 0.007;
      frameRef.current = requestAnimationFrame(draw);
    }

    draw();

    return () => {
      cancelAnimationFrame(frameRef.current);
      observer.disconnect();
    };
  }, [rgb]);

  return <canvas ref={canvasRef} className="orb-canvas" />;
}

export default function App() {
  const [status, setStatus] = useState({ online: false, mode: "offline" });
  const [theme, setTheme] = useState(() => localStorage.getItem("nova-theme") || "gold");
  const [serverTheme, setServerTheme] = useState(null);
  const [clock, setClock] = useState(new Date());
  const [nav, setNav] = useState("Home");
  const [agendaOpen, setAgendaOpen] = useState(false);
  const [agenda, setAgenda] = useState(DEFAULT_AGENDA);

  useEffect(() => {
    localStorage.setItem("nova-theme", theme);
  }, [theme]);

  useEffect(() => {
    const timer = setInterval(() => setClock(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    async function loadAgenda() {
      try {
        const res = await fetch(`/nova-agenda.json?t=${Date.now()}`, {
          cache: "no-store",
        });

        if (!res.ok) return;

        const data = await res.json();

        if (Array.isArray(data.agenda)) {
          setAgenda(data.agenda);
        }
      } catch {
        setAgenda(DEFAULT_AGENDA);
      }
    }

    loadAgenda();
    const timer = setInterval(loadAgenda, 15000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    async function poll() {
      try {
        const res = await fetch(`/nova-status.json?t=${Date.now()}`, {
          cache: "no-store",
        });

        if (!res.ok) return;

        const data = await res.json();
        setStatus((prev) => ({ ...prev, ...data }));

        if (data.theme && THEME_COLORS[data.theme]) {
          if (serverTheme === null) {
            setServerTheme(data.theme);
          } else if (data.theme !== serverTheme) {
            setServerTheme(data.theme);
            setTheme(data.theme);
          }
        }
      } catch {
        setStatus((prev) => ({ ...prev, online: false, mode: "offline" }));
      }
    }

    poll();
    const timer = setInterval(poll, 700);
    return () => clearInterval(timer);
  }, [serverTheme]);

  function changeTheme(nextTheme) {
    if (!THEME_COLORS[nextTheme]) return;
    setTheme(nextTheme);
    localStorage.setItem("nova-theme", nextTheme);
  }

  const mode = status.online ? status.mode || "standby" : "offline";
  const current = MODES[mode] || MODES.standby;
  const rgb = THEME_COLORS[theme] || THEME_COLORS.gold;

  const timeStr = useMemo(() => {
    return clock.toLocaleTimeString([], {
      hour: "numeric",
      minute: "2-digit",
    });
  }, [clock]);

  const dateStr = useMemo(() => {
    return clock.toLocaleDateString([], {
      weekday: "long",
      month: "long",
      day: "numeric",
    });
  }, [clock]);

  const visibleAgenda = agendaOpen ? agenda : agenda.slice(0, 3);

  return (
    <div className={`app t-${theme} mode-${mode} ${status.online ? "is-on" : "is-off"}`}>
      <div className="amb" />

      <aside className="sb">
        <div className="sb-logo">
          <div className="sb-orb">
            <div className="sb-r1" />
            <div className="sb-r2" />
            <div className="sb-core" />
          </div>
          <span className="sb-wordmark">NOVA CORE</span>
        </div>

        <nav className="sb-nav">
          {NAV.map(({ icon, label }) => (
            <button
              key={label}
              className={`sb-btn ${nav === label ? "sb-active" : ""}`}
              onClick={() => setNav(label)}
            >
              <span className="sb-ico">{icon}</span>
              <span>{label}</span>
            </button>
          ))}
        </nav>

        <div className="sb-foot">
          <div className="sb-sys-label">
            <span className="sb-sys-dot" />
            <span>SYSTEM STATUS</span>
          </div>

          <div className="sb-sys-row">
            <span className="sb-sys-icon">◎</span>
            <div>
              <div className="sb-sys-name">All Systems</div>
              <div className={`sb-sys-st ${status.online ? "ok" : "err"}`}>
                {status.online ? "Operational" : "Offline"}
              </div>
            </div>
          </div>

          <div className="sb-user">
            <div className="sb-av">S</div>
            <div>
              <div className="sb-uname">Sir</div>
              <div className="sb-uplan">Pro Plan</div>
            </div>
            <span className="sb-chev">⌄</span>
          </div>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <div>
            <h1 className="tb-h1">Welcome back, Sir</h1>
            <p className="tb-sub">
              <span className="tb-dot" />
              {status.online ? "Nova is online and ready." : "Nova is currently offline."}
            </p>
          </div>

          <div className="tb-right">
            <div className={`s-pill ${status.online ? "" : "s-off"}`}>
              <span className="s-dot" />
              {status.online ? "Nova Online" : "Nova Offline"}
            </div>

            <button className="ib" onClick={() => changeTheme("gold")}>⌁</button>
            <button className="ib" onClick={() => changeTheme("blue")}>◌</button>
          </div>
        </header>

        <div className="grid3">
          <section className="lcol">
            <div className="card">
              <div className="kicker">TODAY'S BRIEFING</div>

              <div className="br-top">
                <div className="br-sun">☀</div>
                <div>
                  <div className="br-date">{dateStr}</div>
                  <div className="br-time">{timeStr}</div>
                </div>
              </div>

              <div className="sched">
                {visibleAgenda.map((item, index) => (
                  <div
                    key={`${item.time}-${item.title}-${index}`}
                    className={`srow ${item.active ? "srow-hi" : ""}`}
                  >
                    <span className={`sdot ${item.active ? "sdot-on" : ""}`} />
                    <span className="stime">{item.time}</span>
                    <span className="stitle">{item.title}</span>
                    {item.badge && <span className="sbadge">{item.badge}</span>}
                  </div>
                ))}
              </div>

              <button className="lbtn" onClick={() => setAgendaOpen((v) => !v)}>
                {agendaOpen ? "Collapse agenda" : "View full agenda"} <span>→</span>
              </button>
            </div>

            <div className="card">
              <div className="kicker">NOVA SESSION</div>

              <div className="session-list">
                <div className="session-row">
                  <span>Current mode</span>
                  <strong>{current.title}</strong>
                </div>

                <div className="session-row">
                  <span>Last heard</span>
                  <strong>{status.heard || "Waiting for input."}</strong>
                </div>

                <div className="session-row">
                  <span>Last response</span>
                  <strong>{status.response || "Standing by."}</strong>
                </div>
              </div>
            </div>
          </section>

          <section className="ccol">
            <OrbCanvas mode={mode} rgb={rgb} />

            <div className={`orb-core mode-${mode}`}>
              <div className="orb-core-glow" />
              <div className="orb-label">NOVA</div>
              <div className="orb-mode">{current.title}</div>
              <div className="orb-sub">{status.status || current.sub}</div>

              <div className="waverow">
                {Array.from({ length: 18 }).map((_, index) => (
                  <span key={index} className="wbar" style={{ "--i": index }} />
                ))}
              </div>
            </div>

            <div className="orb-hint">
              Say <strong>“Nova”</strong> then ask about your calendar, apps, or dashboard.
            </div>
          </section>

          <section className="rcol">
            <div className="card">
              <div className="card-hd">
                <div className="kicker" style={{ marginBottom: 0 }}>SYSTEM STATUS</div>
                <span className="live">● Live</span>
              </div>

              <div className="sys-body">
                <div className="radar">
                  <div className="radar-r1" />
                  <div className="radar-r2" />
                  <div className="radar-dot" />
                </div>

                <div className="mlist">
                  <div className="mrow">
                    <span className="mdot mg" />
                    <span className="mlabel">AI Model</span>
                    <span className="mval">{status.online ? "Running" : "Offline"}</span>
                  </div>

                  <div className="mrow">
                    <span className="mdot mg" />
                    <span className="mlabel">Local LLM</span>
                    <span className="mval">Ollama / LLaMA3</span>
                  </div>

                  <div className="mrow">
                    <span className="mdot mg" />
                    <span className="mlabel">Voice</span>
                    <span className="mval">Coqui TTS</span>
                  </div>

                  <div className="mrow">
                    <span className="mdot ma" />
                    <span className="mlabel">Mode</span>
                    <span className="mval">{current.title}</span>
                  </div>
                </div>
              </div>
            </div>

            <div className="card">
              <div className="kicker">COLOR THEME</div>

              <div className="theme-grid">
                {THEMES.map((item) => (
                  <button
                    key={item.key}
                    className={`theme-option ${theme === item.key ? "active" : ""}`}
                    onClick={() => changeTheme(item.key)}
                  >
                    <span className={`theme-dot ${item.key}`}></span>
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="card">
              <div className="kicker">MEMORY &amp; CONTEXT</div>

              <div className="mem-body">
                <div className="mem-ring">
                  <svg viewBox="0 0 100 100" className="mem-svg">
                    <circle
                      cx="50"
                      cy="50"
                      r="42"
                      fill="none"
                      stroke="rgba(255,255,255,0.08)"
                      strokeWidth="8"
                    />
                    <circle
                      cx="50"
                      cy="50"
                      r="42"
                      fill="none"
                      stroke="var(--accent)"
                      strokeWidth="8"
                      strokeDasharray={`${2 * Math.PI * 42 * 0.78} ${2 * Math.PI * 42}`}
                      strokeLinecap="round"
                      transform="rotate(-90 50 50)"
                    />
                  </svg>

                  <div className="mem-pct">
                    <div className="mem-num">78%</div>
                    <div className="mem-lbl">Context Used</div>
                  </div>
                </div>

                <div className="mem-info">
                  <div className="mem-row">
                    <div className="mem-rl">Active Context</div>
                    <div className="mem-rv">Nova Voice System</div>
                  </div>

                  <div className="mem-row">
                    <div className="mem-rl">Loaded Memories</div>
                    <div className="mem-rv">24 / 128</div>
                  </div>

                  <div className="mem-row">
                    <div className="mem-rl">Last Updated</div>
                    <div className="mem-rv">Now</div>
                  </div>
                </div>
              </div>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}