// Hand-written ES module (no build step): React and @decky/ui come from the globals Decky Loader provides.
const manifest = { name: "ROG Ally" };
const conn = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!conn) throw new Error("[ROG Ally] Decky loader API not initialised");
let api;
try { api = conn.connect(2, manifest.name); } catch { api = conn.connect(1, manifest.name); }

const getState = api.callable("get_state");
const setValue = api.callable("set_value");
const resetAll = api.callable("reset");
const setGame = api.callable("set_game");
const setGameProfile = api.callable("set_game_profile");
const pdbUpdate = api.callable("pdb_update");
const pdbSuggest = api.callable("pdb_suggest");
const pdbMerge = api.callable("pdb_merge");
const getStatus = api.callable("get_status");
const setDownload = api.callable("set_download");
const updateInfo = api.callable("update_info");
const updateCheck = api.callable("update_check");
const updateInstall = api.callable("update_install");
const setAutoUpdate = api.callable("set_auto_update");
const optiInfo = api.callable("opti_info");
const setOptiPacing = api.callable("set_opti_pacing");

// Tell the backend which game is in front, so it can switch to that game's profile.
let runningId = "";
const reportGame = (appid, name) => {
  runningId = appid ? String(appid) : "";
  setGame(runningId, name || "").catch((e) => console.error("[ROG Ally] set_game", e));
};
const gameName = (appid) => {
  try { return window.appStore?.GetAppOverviewByAppID?.(Number(appid))?.display_name || ""; } catch { return ""; }
};

const React = window.SP_REACT;
const h = React.createElement;
const { PanelSection, PanelSectionRow, SliderField, ToggleField, DropdownItem, ButtonItem, staticClasses } = DFL;

const PROFILES = [
  { data: "quiet", label: "Silencieux" },
  { data: "balanced", label: "Équilibré" },
  { data: "performance", label: "Performance" },
];
const EPPS = [
  { data: "power", label: "Économie" },
  { data: "balance_power", label: "Équilibré économie" },
  { data: "balance_performance", label: "Équilibré perf" },
  { data: "performance", label: "Performance" },
];
const EFFECTS = [
  { data: "static", label: "Fixe" },
  { data: "breathe", label: "Respiration" },
  { data: "pulse", label: "Pulsation" },
  { data: "flash", label: "Clignotement" },
  { data: "rainbow", label: "Arc-en-ciel" },
  { data: "wave", label: "Vague arc-en-ciel" },
  { data: "ambilight", label: "Ambilight (couleurs de l'écran)" },
  { data: "battery", label: "Batterie (vert → rouge)" },
];
const hueToCss = (hue) => `hsl(${hue}, 100%, 50%)`;
const TIERS = { platinum: "Platinum", gold: "Gold", silver: "Silver", bronze: "Bronze", borked: "Cassé", pending: "En attente" };
const TIER_COLOR = { platinum: "#b4c7dc", gold: "#cfb53b", silver: "#a6a6a6", bronze: "#cd7f32", borked: "#ff4d4d" };
const sub = { fontSize: "0.85em", opacity: 0.75, wordBreak: "break-word" };

const appDetails = (appid) => new Promise((resolve) => {
  const t = setTimeout(() => resolve(null), 3000);
  const reg = SteamClient.Apps.RegisterForAppDetails(Number(appid), (d) => {
    clearTimeout(t); reg?.unregister?.(); resolve(d);
  });
});

// Shown only for games that have an OptiScaler.ini.
function OptiSection({ appid }) {
  const [o, setO] = React.useState(null);
  React.useEffect(() => { optiInfo(appid).then(setO).catch(() => setO(null)); }, [appid]);
  if (!o?.found) return null;
  return h(PanelSection, { title: "OptiScaler" },
    h(PanelSectionRow, null, h(ToggleField, {
      label: "Cadencement économe",
      description: o.pacing === null ? "Demande OptiScaler 0.9.5 ou plus récent."
        : "La génération d'images FSR attend au lieu de tourner en boucle : la puissance va à la puce graphique. Prend effet au prochain lancement du jeu.",
      checked: !!o.pacing, disabled: o.pacing === null,
      onChange: (v) => setOptiPacing(appid, v).then(setO),
    })));
}

function ProtonSection({ appid }) {
  const [d, setD] = React.useState(null);
  const [cur, setCur] = React.useState("");
  const [sel, setSel] = React.useState([]);
  const [msg, setMsg] = React.useState("");
  const [busy, setBusy] = React.useState(false);

  const load = async () => {
    const det = await appDetails(appid);
    const lo = det?.strLaunchOptions || "";
    const r = await pdbSuggest(appid, lo);
    setCur(lo); setD(r); setSel(r.opts.filter((o) => o.on).map((o) => o.tok));
  };
  React.useEffect(() => { setD(null); setMsg(""); load().catch((e) => setMsg(String(e))); }, [appid]);

  const update = async () => {
    setBusy(true); setMsg("Téléchargement de la base ProtonDB…");
    const r = await pdbUpdate().catch((e) => ({ ok: false, error: String(e) }));
    setMsg(r.ok ? `Base à jour (${r.source}, ${r.games} jeux)` : "Échec : " + r.error);
    setBusy(false);
    if (r.ok) await load();
  };
  const apply = async () => {
    const merged = await pdbMerge(cur, sel);
    SteamClient.Apps.SetAppLaunchOptions(Number(appid), merged);
    setMsg("Options ajoutées. Elles prendront effet au prochain lancement du jeu.");
    setTimeout(() => load().catch(() => {}), 500);
  };

  const rows = [];
  if (!d) rows.push(h(PanelSectionRow, { key: "l" }, msg || "Chargement…"));
  else {
    const sum = d.summary;
    rows.push(h(PanelSectionRow, { key: "t" }, h("div", null,
      sum ? h("div", null, "Note ", h("b", { style: { color: TIER_COLOR[sum.tier] } }, TIERS[sum.tier] || sum.tier),
        h("span", { style: sub }, ` · ${sum.total} avis`)) : h("div", null, "Note indisponible"),
      d.proton.length ? h("div", { style: sub },
        "Proton le plus utilisé : " + d.proton.map(([n, c]) => `${n} (${c})`).join(", ")) : null,
      h("div", { style: { ...sub, wordBreak: "break-all" } },
        "Options de lancement : " + (cur || "aucune")))));
    if (!d.source) rows.push(h(PanelSectionRow, { key: "n" }, "Base ProtonDB pas encore téléchargée."));
    else if (!d.opts.length) rows.push(h(PanelSectionRow, { key: "n" },
      `Aucune option récurrente chez les ${d.n} joueurs AMD récents : le jeu tourne tel quel.`));
    for (const o of d.opts) {
      rows.push(h(PanelSectionRow, { key: o.tok }, h(ToggleField, {
        label: o.tok,
        description: `${o.count}/${d.n} joueurs AMD` + (o.present ? " — déjà présent" : o.clash ? " — tu as déjà une autre valeur" : ""),
        checked: o.present || sel.includes(o.tok), disabled: o.present || o.clash,
        onChange: (v) => setSel((old) => v ? [...old, o.tok] : old.filter((t) => t !== o.tok)),
      })));
    }
    if (d.opts.length) rows.push(h(PanelSectionRow, { key: "a" }, h(ButtonItem, {
      layout: "below", disabled: !sel.length || busy, onClick: apply,
    }, `Appliquer ${sel.length ? `(${sel.length})` : ""}`)));
    if (msg) rows.push(h(PanelSectionRow, { key: "m" }, msg));
    rows.push(h(PanelSectionRow, { key: "u" }, h(ButtonItem, {
      layout: "below", disabled: busy, onClick: update,
      description: d.source ? "Version : " + d.source : "Environ 70 Mo d'avis publics, nécessaire pour les suggestions",
    }, d.source ? "Mettre à jour la base" : "Télécharger la base ProtonDB")));
  }
  return h(PanelSection, { title: "ProtonDB" }, ...rows);
}

const PROFILE_HINT = {
  quiet: "Silencieux et économe en batterie",
  balanced: "Bon compromis bruit / performances",
  performance: "Performances maximales, ventilateur plus présent",
  custom: "Puissance fixée par la limite manuelle",
};
const COLORLESS = ["rainbow", "wave", "ambilight", "battery"];
const SPEEDLESS = ["static", "battery"];
const TAB_KEY = "rog-ally:tab";
const TABS = [
  { id: "perf", label: "Performance", d: "M9 9h6v6H9zM5 5h14v14H5zM3 10h2M3 14h2M19 10h2M19 14h2M10 3v2M14 3v2M10 19v2M14 19v2" },
  { id: "game", label: "Jeu", d: "M6 8h12a4 4 0 0 1 0 8h-1l-2-2H9l-2 2H6a4 4 0 0 1 0-8zM8 11v3M6.5 12.5h3M15 12h.01M17 13h.01" },
  { id: "light", label: "Lumière", d: "M9 18h6M10 21h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3z" },
  { id: "info", label: "Infos", d: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM12 8h.01M11 12h1v4h1" },
];
const svgIcon = (d) => h("svg", { viewBox: "0 0 24 24", width: 20, height: 20, fill: "none", stroke: "currentColor",
  strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" }, h("path", { d }));

// Selecting follows focus (like Steam's own tabs): moving with the D-pad switches tab, so the lit tab is
// always the one shown. The focused tab also gets a white outline.
function TabBar({ tab, onTab }) {
  const [focus, setFocus] = React.useState(null);
  return h(DFL.Focusable, { "flow-children": "horizontal",
    style: { display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: 6, padding: "4px 16px 8px",
      borderBottom: "1px solid #2a303a", marginBottom: 4 } },
  ...TABS.map((t) => {
    const on = tab === t.id, f = focus === t.id;
    const go = () => { setFocus(t.id); onTab(t.id); };
    return h(DFL.DialogButton, {
      key: t.id, onClick: go, onFocus: go, onGamepadFocus: go, onBlur: () => setFocus((x) => x === t.id ? null : x),
      style: { minWidth: 0, height: 54, padding: "6px 0", display: "flex", flexDirection: "column", alignItems: "center",
        justifyContent: "center", gap: 3, fontSize: 11, fontWeight: on ? 600 : 400, borderRadius: 6,
        background: on ? "#1a9fff" : "#2a303a", color: on ? "#fff" : "#b8bcbf",
        outline: f ? "2px solid #fff" : "none", outlineOffset: 1 },
    }, svgIcon(t.d), t.label);
  }));
}

const Stat = ({ label, value }) => h("div", { style: { background: "#232a35", borderRadius: 6, padding: 8 } },
  h("div", { style: { fontSize: 12, color: "#8b929a" } }, label),
  h("div", { style: { fontSize: 15, fontWeight: 500, color: "#fff" } }, value ?? "—"));
const grid = (...items) => h("div", { style: { display: "grid", gridTemplateColumns: "1fr 1fr", gap: 6, width: "100%" } }, ...items);
const fmtHours = (x) => x == null ? null : `≈ ${Math.floor(x)} h ${String(Math.round((x % 1) * 60)).padStart(2, "0")}`;
const STATUS = { Charging: "En charge", Discharging: "Sur batterie", "Not charging": "Branchée, limite atteinte", Full: "Pleine" };

function UpdateSection() {
  const [u, setU] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  React.useEffect(() => { updateInfo().then(setU).catch(() => {}); }, []);
  if (!u) return null;
  const run = async (fn) => {
    setBusy(true);
    const r = await fn().catch((e) => ({ ...u, error: String(e) }));
    setU(r); setBusy(false);
  };
  const line = u.newer ? `Version ${u.latest} disponible (installée : ${u.version})`
    : u.latest ? `Version ${u.version} · à jour` : `Version ${u.version}`;
  return h(PanelSection, { title: "Mises à jour" },
    h(PanelSectionRow, null, h("div", { style: { fontSize: 12, color: u.error ? "#ff6b6b" : "#8b929a" } },
      busy ? "Patiente…" : u.installed ? "Installé. Decky redémarre dans quelques secondes." : (u.error || line))),
    h(PanelSectionRow, null, h(ToggleField, {
      label: "Mise à jour automatique", description: "Vérifie chaque jour et installe hors jeu",
      checked: u.auto, onChange: (v) => setAutoUpdate(v).then(setU),
    })),
    h(PanelSectionRow, null, h(ButtonItem, {
      layout: "below", disabled: busy || u.installed,
      onClick: () => run(u.newer ? updateInstall : updateCheck),
    }, u.newer ? `Installer la version ${u.latest}` : "Vérifier maintenant")),
  );
}

function InfoTab({ s, onReset }) {
  const [st, setSt] = React.useState(null);
  React.useEffect(() => {
    let alive = true;
    const tick = () => getStatus().then((v) => alive && setSt(v)).catch(() => {});
    tick();
    const id = setInterval(tick, 2000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  const v = st || {};
  const dev = s.device || {};
  const unit = (x, u) => x == null ? null : `${x}${u}`;
  return h(React.Fragment, null,
    h(PanelSection, { title: "En direct" }, h(PanelSectionRow, null, grid(
      h(Stat, { label: "CPU", value: unit(v.cpu_temp, " °C") }),
      h(Stat, { label: "GPU", value: v.gpu_temp == null ? null : `${v.gpu_temp} °C · ${v.gpu_mhz} MHz` }),
      h(Stat, { label: "Ventilateur", value: unit(v.fan_rpm, " tr/min") }),
      h(Stat, { label: "Consommation", value: unit(v.watts, " W") }),
    ))),
    h(PanelSection, { title: "Batterie" + (v.status ? " · " + (STATUS[v.status] || v.status) : "") }, h(PanelSectionRow, null, grid(
      h(Stat, { label: "Charge", value: v.capacity == null ? null : `${v.capacity} %` + (v.charge_limit ? ` / ${v.charge_limit} %` : "") }),
      h(Stat, { label: "Santé", value: unit(v.health, " %") }),
      h(Stat, { label: "Capacité", value: v.energy_full == null ? null : `${Math.round(v.energy_full)} / ${Math.round(v.energy_design)} Wh` }),
      h(Stat, { label: "Autonomie", value: fmtHours(v.hours_left) }),
    ))),
    h(UpdateSection, null),
    h(PanelSection, { title: "Appareil" },
      h(PanelSectionRow, null, h("div", { style: { fontSize: 12, color: "#8b929a", lineHeight: 1.7 } },
        `${dev.model || "ROG Ally"} · BIOS ${dev.bios || "?"}`, h("br"),
        `${(dev.cpu || "").replace("AMD ", "")} · ${dev.ram_gb || "?"} Go de RAM`, h("br"),
        `Noyau ${dev.kernel || "?"}`)),
      h(PanelSectionRow, null, h(ButtonItem, {
        layout: "below", onClick: onReset,
        description: "Supprime les profils par jeu et rend le TDP et le GPU à Steam",
      }, "Tout réinitialiser")),
    ),
  );
}

function Content() {
  const [s, setS] = React.useState(null);
  const [err, setErr] = React.useState(null);
  const [tab, setTab] = React.useState(() => localStorage.getItem(TAB_KEY) || "perf");
  const pending = React.useRef({});

  React.useEffect(() => { getState().then(setS).catch((e) => setErr(String(e))); }, []);

  // sliders fire on every step: show the value now, send only the last one every 150 ms
  const set = (key, value) => {
    setS((old) => ({ ...old, [key]: value }));
    clearTimeout(pending.current[key]);
    pending.current[key] = setTimeout(() => {
      setValue(key, value).then((st) => st && setS(st)).catch((e) => setErr(String(e)));
    }, 150);
  };
  const onTab = (t) => { setTab(t); localStorage.setItem(TAB_KEY, t); };
  const confirmReset = () => !DFL.showModal ? resetAll().then(setS) : DFL.showModal(h(DFL.ConfirmModal, {
    strTitle: "Tout réinitialiser ?",
    strDescription: "Les profils par jeu sont supprimés et Steam reprend la main sur le TDP et le GPU. La limite de charge est conservée.",
    strOKButtonText: "Réinitialiser",
    onOK: () => resetAll().then(setS),
  }));

  if (err) return h(PanelSection, null, h(PanelSectionRow, null, "Erreur : " + err));
  if (!s) return h(PanelSection, null, h(PanelSectionRow, null, "Chargement…"));

  const row = (el) => el && h(PanelSectionRow, null, el);
  const profileOpts = s.profile && !PROFILES.some((o) => o.data === s.profile)
    ? [...PROFILES, { data: s.profile, label: s.profile === "custom" ? "Personnalisé" : s.profile }]
    : PROFILES;
  const steamGame = s.game && Number(s.game) < 2 ** 31;  // non-Steam shortcuts have huge ids
  const led = s.led_on;
  const who = s.game ? (s.game_name || "Jeu " + s.game) : null;

  const perf = h(React.Fragment, null,
    h(PanelSection, { title: "Puissance" },
      row(h("div", { style: { fontSize: 12, color: "#8b929a" } },
        who ? `Réglages de ${who} (${s.per_game ? "profil du jeu" : "profil par défaut"})` : "Réglages par défaut, valables pour tous les jeux")),
      row(h(DropdownItem, {
        label: "Profil", description: PROFILE_HINT[s.profile],
        rgOptions: profileOpts, selectedOption: s.profile,
        onChange: (o) => PROFILES.some((p) => p.data === o.data) && set("profile", o.data),
      })),
      row(h(ToggleField, {
        label: "Limite de puissance manuelle", description: "Remplace le réglage TDP de Steam",
        checked: s.tdp_enabled, onChange: (v) => set("tdp_enabled", v),
      })),
      s.tdp_enabled && row(h(SliderField, {
        label: "TDP", value: s.tdp, min: s.tdp_min, max: s.tdp_max, step: 1,
        showValue: true, valueSuffix: " W", onChange: (v) => set("tdp", v),
      })),
    ),
    h(PanelSection, { title: "CPU" },
      row(h(DropdownItem, {
        label: "Mode d'énergie", description: "Vitesse de montée en fréquence, dans la limite du profil",
        rgOptions: EPPS, selectedOption: s.epp, onChange: (o) => set("epp", o.data),
      })),
      row(h(ToggleField, {
        label: "Boost", description: "Plus réactif, mais chauffe et consomme davantage",
        checked: s.boost, onChange: (v) => set("boost", v),
      })),
      row(h(ToggleField, {
        label: "SMT (16 threads)", description: "Le désactiver peut faire gagner un peu d'autonomie",
        checked: s.smt, onChange: (v) => set("smt", v),
      })),
    ),
    h(PanelSection, { title: "GPU" },
      row(h(ToggleField, {
        label: "Fréquence manuelle", description: "Remplace le réglage GPU de Steam",
        checked: s.gpu_manual, onChange: (v) => set("gpu_manual", v),
      })),
      s.gpu_manual && row(h(SliderField, {
        label: "Minimum", value: s.gpu_min, min: s.gpu_lo, max: s.gpu_hi, step: 100,
        showValue: true, valueSuffix: " MHz", onChange: (v) => set("gpu_min", Math.min(v, s.gpu_max)),
      })),
      s.gpu_manual && row(h(SliderField, {
        label: "Maximum", value: s.gpu_max, min: s.gpu_lo, max: s.gpu_hi, step: 100,
        showValue: true, valueSuffix: " MHz", onChange: (v) => set("gpu_max", Math.max(v, s.gpu_min)),
      })),
    ),
    h(PanelSection, { title: "Batterie" },
      row(h(SliderField, {
        label: "Limite de charge", value: s.battery_limit, min: 50, max: 100, step: 5,
        showValue: true, valueSuffix: " %", description: "80 % ou moins prolonge la durée de vie de la batterie",
        onChange: (v) => set("battery_limit", v),
      })),
      row(h(ButtonItem, {
        layout: "below", onClick: () => setDownload(true).then(setS),
        description: "Écran et lumières éteints, profil Silencieux. Une touche rallume tout.",
      }, "Mode téléchargement")),
    ),
  );

  const game = h(React.Fragment, null,
    h(PanelSection, { title: who || "Aucun jeu lancé" },
      row(h(ToggleField, {
        label: "Réglages dédiés à ce jeu",
        description: !s.game ? "Lance un jeu pour lui créer ses propres réglages."
          : s.per_game ? "Ce jeu garde ses propres réglages, lumières comprises."
          : "Ce jeu utilise les réglages par défaut.",
        checked: s.per_game, disabled: !s.game,
        onChange: (v) => setGameProfile(v).then(setS),
      })),
    ),
    steamGame && h(OptiSection, { appid: s.game }),
    steamGame ? h(ProtonSection, { appid: s.game })
      : h(PanelSection, { title: "ProtonDB" }, row(h("div", { style: { fontSize: 12, color: "#8b929a" } },
        s.game ? "Disponible pour les jeux Steam uniquement." : "Lance un jeu Steam pour voir ses suggestions."))),
  );

  const light = h(React.Fragment, null,
    h(PanelSection, { title: "Anneaux lumineux" },
      row(h(ToggleField, { label: "Allumés", checked: led, onChange: (v) => set("led_on", v) })),
      led && row(h(DropdownItem, {
        label: "Effet", rgOptions: EFFECTS, selectedOption: s.led_effect, onChange: (o) => set("led_effect", o.data),
        description: s.led_effect === "ambilight" ? "Les anneaux reprennent les couleurs de l'écran"
          : s.led_effect === "battery" ? "Vert quand la batterie est pleine, rouge quand elle est vide" : null,
      })),
      led && s.led_effect === "ambilight" && row(h(ToggleField, {
        label: "Zone autour des joysticks",
        description: s.ambi_stick ? "Seule une zone près de chaque joystick compte" : "Tout le bord gauche et droit de l'écran compte",
        checked: s.ambi_stick, onChange: (v) => set("ambi_stick", v),
      })),
      led && !COLORLESS.includes(s.led_effect) && row(h(SliderField, {
        label: h("span", null, "Couleur ", h("span", { style: { color: hueToCss(s.led_hue) } }, "●")),
        value: s.led_hue, min: 0, max: 359, step: 1, onChange: (v) => set("led_hue", v),
      })),
      led && row(h(SliderField, {
        label: "Luminosité", value: s.led_brightness, min: 5, max: 100, step: 5,
        showValue: true, valueSuffix: " %", onChange: (v) => set("led_brightness", v),
      })),
      led && !SPEEDLESS.includes(s.led_effect) && row(h(SliderField, {
        label: s.led_effect === "ambilight" ? "Réactivité" : "Vitesse", value: s.led_speed, min: 1, max: 3, step: 1, notchCount: 3,
        notchLabels: [{ notchIndex: 0, label: "Lente" }, { notchIndex: 1, label: "Moyenne" }, { notchIndex: 2, label: "Rapide" }],
        onChange: (v) => set("led_speed", v),
      })),
    ),
    s.has_rumble && h(PanelSection, { title: "Manette" },
      row(h(SliderField, {
        label: "Vibrations", value: s.rumble, min: 0, max: 100, step: 10,
        showValue: true, valueSuffix: " %", description: s.rumble === 0 ? "Désactivées" : null,
        onChange: (v) => set("rumble", v),
      })),
    ),
  );

  const body = { perf, game, light, info: h(InfoTab, { s, onReset: confirmReset }) }[tab] || perf;
  return h(React.Fragment, null,
    s.download && h(PanelSection, { title: "Mode téléchargement actif" },
      row(h(ButtonItem, { layout: "below", onClick: () => setDownload(false).then(setS) }, "Rallumer l'écran"))),
    h(TabBar, { tab, onTab }),
    body,
  );
}

const icon = h("svg", { viewBox: "0 0 24 24", width: "1em", height: "1em", fill: "currentColor" },
  h("path", { d: "M13 2 4 14h6l-1 8 9-12h-6z" }));

export default function () {
  let reg = null;
  try {
    const m = DFL.Router?.MainRunningApp;
    reportGame(m?.appid, m?.display_name);
    reg = SteamClient.GameSessions.RegisterForAppLifetimeNotifications((n) => {
      if (n.bRunning) reportGame(n.unAppID, gameName(n.unAppID));
      else if (String(n.unAppID) === runningId) reportGame("", "");
    });
  } catch (e) {
    console.error("[ROG Ally] game detection unavailable", e);
  }
  return {
    name: "ROG Ally",
    titleView: h("div", { className: staticClasses.Title }, "ROG Ally"),
    content: h(Content, null),
    icon,
    onDismount() { reg?.unregister?.(); },
  };
}
