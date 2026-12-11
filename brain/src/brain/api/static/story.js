/* The story the screen tells: one plain sentence per timeline event that matters, tagged with the layer that acts and its step on the relay.
   Both views read this table, so the canopy and the strip cannot disagree. An event with no entry returns null and belongs to the Details drawer.
   A plain script, loaded by index.html; Node loads it too (tests/test_story_js.py). */
(function (root) {
  "use strict";
  const STEPS = ["Twin", "Guardian", "Brain", "Safety gate", "City"];
  /* What each element is for, in the words the presenter uses: one short line for the bar, one longer for the tooltip and the walkthrough. */
  const ROLES = [
    { name: "Twin", job: "Senses the city", long: "The partner's simulated city. Its sensors report what happens, and it carries out what the Brain orders. It decides nothing." },
    { name: "Guardian", job: "Judges each reading", long: "The partner's trust layer. It says whether each reading is trusted, doubted or not trusted. It never acts." },
    { name: "Brain", job: "Decides what to do", long: "Our layer. It works out what is happening and what to do: a written rule for a clear case, a team of agents for a hard one." },
    { name: "Safety gate", job: "Checks and signs", long: "The only way out of the Brain. Code, never a model, checks every order and signs it, or holds it and says why." },
    { name: "City", job: "Does it", long: "The Twin carrying out a signed order: a unit moves, a warning goes out. It answers that it did." },
  ];
  const zone = (s, id) => (s && s.zones && s.zones.get && (s.zones.get(id) || {}).name) || String(id || "the city").replace(/^zone-0?/, "zone ");
  const sensorWord = { water_level: "water gauge", traffic_camera: "traffic camera", cctv_anomaly: "security camera", citizen_activity: "citizen sensor",
    power_load: "power meter", air_quality: "air sensor", unit_status: "unit report", emergency_call: "emergency call" };
  const incidentWord = { crime: "crime", flood: "flood", fire: "fire", accident: "accident", jam: "traffic jam", overload: "power overload", smog: "smog" };
  const unitWord = { police: "police unit", fire: "fire engine", ambulance: "ambulance", tow: "tow truck" };
  const unitState = { en_route: "is on its way", in_position: "is in position", pursuing: "is pursuing the suspect", apprehended: "has caught the suspect", returning: "is heading home", idle: "is free" };
  const ago = n => `${n} minute${n === 1 ? "" : "s"}`;
  const a = word => `${/^[aeiou]/i.test(word) ? "an" : "a"} ${word}`;

  function phrase(action, params, s) {
    const where = zone(s, params.zone_id);
    if (action === "dispatch_unit" && params.mode === "pursuit") return `send a police unit after the suspect from ${where}`;
    if (action === "dispatch_unit" && params.mode === "contain") return `post a police unit in ${where}`;
    if (action === "dispatch_unit") return `send ${a(unitWord[params.unit_type] || "unit")} to ${where}`;
    if (action === "broadcast_alert") return `warn ${where}`;
    if (action === "set_valve_state") return `${params.state === "closed" ? "close" : "open"} the valve`;
    if (action === "set_pump_state") return `${params.state === "off" ? "stop" : "start"} the drainage pump`;
    if (action === "set_grid_connection") return `${params.state === "disconnected" ? "cut" : "reconnect"} the power in ${where}`;
    if (action === "set_signal_phase") return `turn a traffic signal ${params.phase || "green"}`;
    if (action === "recall_unit") return "send a unit home";
    return String(action || "act").replace(/_/g, " ");
  }
  /* A message id means nothing from the back of a room: say what sent it and where. The id stays under Evidence. */
  const SENDER = { wl: "water gauge", tcam: "traffic camera", cam: "security camera", "cit-feed": "citizen sensor", pwr: "power meter", aq: "air sensor", "call-feed": "emergency call" };
  const sender = (id, s) => {
    const bare = String(id || "").replace(/#\d+$/, ""), m = bare.match(/^(wl|tcam|cam|cit-feed|pwr|aq|call-feed)-(\d\d)/);
    if (m) return `the ${SENDER[m[1]]} in ${zone(s, `zone-${m[2]}`)}`;
    return bare.startsWith("call-") ? `the emergency call ${bare.slice(5)}` : `the reading from ${bare}`;
  };
  const plain = (text, s) => String(text)
    .replace(/^the Guardian judged (\S+) untrusted$/, (m, id) => `the Guardian does not trust ${sender(id, s)}`)
    .replace(/^the Guardian judged (\S+) suspicious$/, (m, id) => `the Guardian doubts ${sender(id, s)}`)
    .replace(/^the Guardian gave no verdict on (\S+)$/, (m, id) => `the Guardian gave no verdict on ${sender(id, s)}`)
    .replace(/police-dispatch-0?(\d+)/g, "police station $1");
  const heldWhy = (d, s) => d.check === "trust_ref" ? (/^the Guardian /.test(d.reason || "") ? plain(d.reason, s) : "no trusted Guardian verdict stands behind it")
    : d.check === "evidence" ? "it needs two independent trusted sources and only one agrees"
    : d.check === "human_approval" ? "a person must approve it first"
    : plain(String(d.reason || "a safety check failed").replace(/\.$/, ""), s);

  const UNIT_NAME = { p: "Police car", f: "Fire engine", a: "Ambulance", t: "Tow truck" };
  const unitName = id => { const m = String(id || "").match(/^unit-([pfat])-0?(\d+)$/); return m ? `${UNIT_NAME[m[1]]} ${m[2]}` : String(id || "A unit").replace(/^unit-/, "Unit "); };
  /* What a "set" answer changed, from the order it answers. */
  const changed = (d, s) => {
    const order = s && s.decisions && s.decisions.get && s.decisions.get(d.decision_id), p = (order && order.params) || {};
    if (order && order.action === "set_valve_state") return `The valve is ${p.state === "closed" ? "closed" : "open"}.`;
    if (order && order.action === "set_grid_connection") return `The power in ${zone(s, p.zone_id)} is ${p.state === "disconnected" ? "cut" : "back on"}.`;
    if (order && order.action === "set_pump_state") return `The drainage pump is ${p.state === "off" ? "stopped" : "running"}.`;
    return d.current_phase ? `The traffic signal turns ${d.current_phase}.` : "The city has done it.";
  };
  const TABLE = {
    "brain.reading.received": (e, s, d) => ({ layer: "TWIN", step: 0, tone: "go", quiet: true,
      say: `The ${sensorWord[d.type] || "sensor"} in ${zone(s, d.zone_id)} reports${d.summary ? `: ${d.summary}` : ""}.`,
      why: "Every reading enters here, signed, and is checked before anything depends on it." }),
    "brain.verdict.received": (e, s, d) => d.status === "trusted"
      ? { layer: "GUARDIAN", step: 1, tone: "go", quiet: true, say: "The Guardian says the reading is trusted.",
          why: "The Brain never acts on a reading the Guardian has not vouched for." }
      : d.status === "untrusted" || d.status === "suspicious"
        ? { layer: "GUARDIAN", step: 1, tone: "hold", say: `The Guardian ${d.status === "untrusted" ? "does not trust" : "doubts"} that reading.`,
            why: "The Brain will still look at it, but it cannot be the reason for any order." }
        : null,  /* no verdict at all is said once, by brain.guardian.unavailable */
    "brain.guardian.unavailable": () => ({ layer: "GUARDIAN", step: 1, tone: "hold",
      say: "The Guardian has stopped answering, so the Brain keeps watching but acts on nothing new until it returns.",
      why: "Every action needs a trusted verdict: no verdict, no action, which is also the Guardian's own fail-safe rule." }),
    "brain.incident.opened": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The Brain opens ${a(incidentWord[d.type] || String(d.type))} incident in ${zone(s, d.zone_id)}${d.evidence_verdict === "untrusted" ? ", though its evidence is not trusted" : ""}.`,
      why: "An incident is the Brain's file on one event: it collects every reading about it and tracks it until it closes." }),
    "brain.workspace.ignited": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The Brain gives the ${incidentWord[d.type] || d.type} in ${zone(s, d.zone_id)} its full attention${d.slot === false ? ", without needing a team of agents" : ", with a seat for the team of agents"}.`,
      why: "Attention is limited on purpose: only the most urgent incidents get the team, so a flood of alerts cannot swamp it." }),
    "brain.pack.bid": (e, s, d) => { const won = (d.recruited || []).map(x => String(x).toLowerCase()); return won.length ? ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The departments say how well they can answer; the ${won.join(" and ")} team takes it.`,
      why: "Each department (police, fire, medical, traffic, disaster, utilities) bids for the incidents it knows how to handle." }) : null; },
    "brain.suspect.assessed": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The Brain rates ${d.entity_id} a ${d.level === "suspect" ? "suspect" : "person of interest"} (score ${Number(d.score).toFixed(2)}).`,
      why: "The score adds up evidence: who was at the scene, who ran, and how far each source is trusted. Nobody is named on one clue." }),
    "brain.suspect.tracked": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "go",
      say: `The suspect (${d.entity_id}) is seen again, now in ${zone(s, d.zone_id)}.`,
      why: "The Brain follows the suspect so the units can be placed where they are going, not where they were." }),
    "brain.forecast.warned": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The water in ${zone(s, d.zone_id)} is rising fast and would pass the flood line in about ${ago(Math.max(1, Math.round(d.seconds_to_threshold / 60)))}, so the Brain warns people early.`,
      why: "A filter estimates how fast the level is rising from the trusted readings, so people are warned before the line, not after." }),
    "brain.green.report": (e, s, d) => {
      const worst = (d.sectors || []).reduce((w, r) => (!w || r.aqi > w.aqi ? r : w), null);
      return { layer: "BRAIN", step: 2, tone: "now",
        say: `Green check: the air is worst in ${zone(s, worst.zone_id)} (AQI ${Math.round(worst.aqi)})${worst.co2_index == null ? "" : `, and its traffic CO2 is estimated at ${worst.co2_index} out of 100`}.`,
        why: "Every minute the Brain averages each sector's trusted air readings. The CO2 figure is an estimate from how crowded and slow the roads are, not a measurement." };
    },
    "brain.green.warned": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: d.kind === "rising"
        ? `The air in ${zone(s, d.zone_id)} is getting worse and would reach smog in about ${ago(Math.max(1, Math.round(d.seconds_to_smog / 60)))}, so the Brain warns people early.`
        : `The air in ${zone(s, d.zone_id)} is poor for sensitive people (AQI ${Math.round(d.aqi)}), so the Brain warns people early.`,
      why: "The Brain checks the trusted air readings every minute and warns early, before the air is bad enough to count as smog." }),
    "brain.deliberation.started": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: d.reason === "plan" ? "The police team starts planning how to catch the suspect." : "The responsible team starts reviewing the incident.",
      why: "A rule has already acted. The team (an Analyst, a Tactician and a Chief) now works on the harder part, in the background." }),
    "brain.case.reviewed": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The Analyst reviews the evidence and recommends to ${String(d.recommendation || "wait")}${d.confidence ? ` (${d.confidence} confidence)` : ""}.`,
      why: "The Analyst may only read and cite: it cannot act, and every claim must point to a reading." }),
    "brain.options.prepared": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now",
      say: `The Tactician prepares ${(d.options || []).length || "several"} ways to respond, from a tight perimeter to sealing the exits.`,
      why: "The Tactician proposes options with their costs and risks; it does not choose." }),
    "brain.perimeter.checked": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "go",
      say: `Code checks the perimeter: the team holds ${d.team_units} zones and a calculation says ${d.optimal_units} would be enough.`,
      why: "A calculation gives the best possible answer as a yardstick, so the team's plan is measured, not just trusted." }),
    "brain.plan.verified": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "go",
      say: `The Chief picks ${String(d.option || "a plan").replace(/-/g, " ")}, and code checks it before it goes anywhere near the city.`,
      why: "A model proposes; code verifies. A plan that breaks a rule is thrown out before it becomes an order." }),
    "brain.deliberation.finished": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: d.status === "completed" ? "go" : "hold",
      say: d.status === "completed" ? `The team is done: ${d.actions} order${d.actions === 1 ? "" : "s"} for the Safety gate.` : "The team stops: the incident closed before it finished.",
      why: "Nothing the team decided has any effect until the Safety gate lets it through." }),
    "brain.decision.made": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "now", say: `The Brain decides to ${phrase(d.action, d.params || {}, s)}.`,
      why: d.tier === "reflex" ? "A written rule fits this case exactly, so it answers at once, without waiting for the team." : "This order comes from the team's verified plan." }),
    "brain.action.requested": (e, s, d) => ({ layer: "GATE", step: 3, tone: "now", say: `The Safety gate checks the order to ${phrase(d.action, d.params || {}, s)} and signs it.`,
      why: "The gate checks the order's trust, evidence, limits and who may approve it, then signs it. Only a signed order reaches the city." }),
    "brain.action.blocked": (e, s, d) => ({ layer: "GATE", step: 3, tone: "hold",
      say: `The Safety gate holds the order to ${phrase(d.would_have, d.params || {}, s)}: ${heldWhy(d, s)}.`,
      why: "Holding back is the gate doing its job: a wrong action in a real city costs more than a late one." }),
    "brain.action.result": (e, s, d) => ({ layer: "CITY", step: 4, tone: "go",
      say: d.status === "dispatched" ? `${unitName(d.unit_id)} is on its way${d.eta_minutes ? `, arriving in ${ago(d.eta_minutes)}` : ""}.`
        : d.status === "broadcast" ? `The warning reaches ${zone(s, d.zone_id)}.`
        : d.status === "recalled" ? "The unit goes home."
        : d.status === "set" ? changed(d, s)
        : d.status === "mutual_aid" ? "Help is called in from outside the city."
        : `The city could not do it: ${plain(d.reason || String(d.status || "no answer").replace(/_/g, " "), s)}.`,
      why: "The Twin carries out the signed order and answers that it did, so the Brain knows it happened." }),
    "brain.unit.status": (e, s, d) => ({ layer: "CITY", step: 4, tone: "go", say: `${unitName(d.unit_id)} ${unitState[d.state] || String(d.state || "reports").replace(/_/g, " ")}.`,
      why: "The Twin reports back, and the Guardian vouches for the report, so the Brain sees the result of its own order." }),
    "brain.units.released": (e, s, d) => { const units = d.units || [], one = units.length === 1; return {
      layer: "CITY", step: 4, tone: "go",
      say: units.length && units.every(u => u.recalled) ? `The Brain calls ${one ? unitName(units[0].unit_id) : `${units.length} units`} home.` : `${one ? unitName(units[0].unit_id) : `${["No", "One", "Two", "Three", "Four", "Five", "Six"][units.length] || "Several"} units`} ${one ? "is" : "are"} free again.`,
      why: "A unit that has finished, or is no longer needed, can be sent somewhere else." }; },
    "brain.incident.closed": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "go",
      say: `The incident closes: ${d.outcome === "cleared" ? "the danger has passed" : d.outcome === "apprehended" ? "the suspect was caught" : d.outcome === "returned" ? "the units have come back" : String(d.outcome || "finished").replace(/_/g, " ")}.`,
      why: "A closed incident is kept as a story, so the Brain can learn from it while the city is quiet." }),
    "brain.incident.reopened": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: "hold", quiet: true,
      say: "The danger came back, so the Brain reopens the same incident.",
      why: "A sensor that flickers around its line is one incident, not a new one each time." }),
    "brain.human.needed": (e, s, d) => ({ layer: "GATE", step: 3, tone: "hold", say: `A person is needed: ${String(d.message || d.why || "the Brain cannot decide this alone").replace(/_/g, " ").replace(/\.$/, "")}.`,
      why: "When no rule or plan fits, the Brain asks instead of guessing." }),
    "brain.reading.rejected": (e, s, d) => ({ layer: "TWIN", step: 0, tone: "hold", say: `A message was refused: ${String(d.message || d.code || "it was not valid").replace(/\.$/, "")}.`,
      why: "Every message is validated at the door and refused with a named reason, never silently." }),
    "brain.verdict.rejected": (e, s, d) => ({ layer: "GUARDIAN", step: 1, tone: "hold", say: `A message from the Guardian was not believed: ${d.reason || "it was not a valid verdict"}.`,
      why: "A verdict counts only if it is well formed and carries the Guardian's signature." }),
    "brain.degraded": () => ({ layer: "TWIN", step: 0, tone: "hold", say: "The Twin has stopped answering. The Brain keeps what it holds and tries again.",
      why: "A partner can fail. The Brain says so once, keeps its state and sends nothing twice." }),
    "brain.recovered": () => ({ layer: "TWIN", step: 0, tone: "go", say: "The Twin answers again and the Brain reads on from where it stopped.",
      why: "Nothing was lost while it was away." }),
    "brain.scenario.finished": (e, s, d) => ({ layer: "BRAIN", step: 2, tone: d.passed ? "go" : "hold",
      say: d.passed ? "The scenario is over and every expectation was met." : "The scenario is over, but an expectation was not met.",
      why: "Each scenario states in advance what each layer must do; this is the check against it." }),
  };

  function storyOf(e, s) {
    const make = TABLE[e && e.type];
    if (!make) return null;
    try { return make(e, s, e.data || {}); } catch (error) { return null; }
  }

  /* The "why" replay: an explanation's steps (/api/.../explanation) told as a few scenes in everyday words. Steps in a row that belong to
     the same moment make one scene; the facts stay in the Details drawer, word for word. */
  const SCENE = {  /* event type -> [scene, short name on the progress bar, title, region of the brain to light] */
    "brain.reading.received": ["report", "Report", "A report came in", "senses"], "brain.verdict.received": ["report", "Report", "A report came in", "senses"],
    "brain.reading.rejected": ["report", "Report", "A report came in", "senses"], "brain.verdict.rejected": ["report", "Report", "A report came in", "senses"],
    "brain.percept.surprise": ["odd", "Unusual?", "Is this normal?", "forward"],
    "brain.incident.opened": ["case", "Case", "The Brain opened a case", "triage"],
    "brain.workspace.ignited": ["who", "Who", "It chose who handles it", "packs"], "brain.pack.bid": ["who", "Who", "It chose who handles it", "packs"],
    "brain.suspect.assessed": ["suspect", "Suspect", "It sized up a suspect", "reflex"],
    "brain.deliberation.started": ["team", "Team", "A team of agents made a plan", "team"], "brain.case.reviewed": ["team", "Team", "A team of agents made a plan", "team"],
    "brain.options.prepared": ["team", "Team", "A team of agents made a plan", "team"], "brain.plan.verified": ["team", "Team", "A team of agents made a plan", "team"],
    "brain.perimeter.checked": ["team", "Team", "A team of agents made a plan", "team"], "brain.deliberation.finished": ["team", "Team", "A team of agents made a plan", "team"],
    "brain.decision.made": ["decision", "Decision", "The decision", null],  /* reflex or team: the step says which */
    "brain.action.requested": ["gate", "Safety gate", "The safety gate checked it", "gate"], "brain.action.blocked": ["gate", "Safety gate", "The safety gate stopped it", "gate"],
    "brain.action.result": ["city", "City", "The city did it", "twin"],
    "brain.incident.closed": ["closed", "Closed", "The case is closed", "memory"],
  };
  const CALCULATED = ["maths", "Calculation", "It worked out the best move", "team"];  /* the solvers, the forecast and the green watch */
  const SOURCE = { "cctv anomaly": "security camera", "citizen activity": "citizen sensor", "water level": "water gauge", "traffic camera": "traffic camera",
    "emergency call": "emergency call", "air quality": "air sensor", "power load": "power meter", "unit status": "unit report" };
  const TRUST = { trusted: "The Guardian says it can be trusted.", untrusted: "The Guardian says it cannot be trusted.",
    suspicious: "The Guardian is not sure about it.", unavailable: "The Guardian gave no answer." };
  const everyday = text => String(text || "").replace(/\b[\w.-]+#\d+/g, "the reading").replace(/\bcit-\d+\b/g, "the suspect").replace(/\binc-\d+\b/g, "this case")
    .replace(/\bverdict-\d+\b/g, "its verdict").replace(/\bdec-\d+\b/g, "the decision").replace(/\s*\([^()]*(inputs|scripted)[^()]*\)/g, "").replace(/\b[A-Z]{3}-\d{3}\b/g, "a written rule").replace(/\bunit unit-/gi, "unit ").replace(/_/g, " ");
  const listed = words => words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}` : words[0];
  function sayStep(step) {
    const f = step.fact || "";
    let m;
    switch (step.event_type) {
      case "brain.reading.received":
        m = /^A (.+?) reading arrived from \S+: (.+?)\.?$/.exec(f);
        return m ? `A ${SOURCE[m[1]] || m[1]} reported: ${everyday(m[2]).replace(/\s*\([\d.]+\)/g, "")}.` : everyday(f);
      case "brain.verdict.received": m = /judged \S+ (\w+)/.exec(f); return (m && TRUST[m[1]]) || everyday(f);
      case "brain.percept.surprise": return "This reading is far from what the sensor normally shows.";
      case "brain.incident.opened": m = /^A (.+?) incident opened in (.+?), on/.exec(f); return m ? `New case: ${m[1]} in ${m[2]}.` : everyday(f);
      case "brain.workspace.ignited": return "It gave this case its attention.";
      case "brain.pack.bid":
        m = /bid; (.+?) answered/.exec(f);
        return m && m[1] !== "nobody" ? `${listed(m[1].toLowerCase().replace(/_/g, " ").split(", ")).replace(/^./, c => c.toUpperCase())} took it on.` : "No department could take it.";
      case "brain.suspect.assessed": m = /scored ([\d.]+) \((\w+)\)/.exec(f); return m ? `One person at the scene scores ${Math.round(m[1] * 100)} out of 100 for suspicion.` : everyday(f);
      case "brain.deliberation.started": return "A team of agents took the case.";
      case "brain.case.reviewed": m = /recommended '([^']+)'/.exec(f); return m ? `The Analyst advised: ${everyday(m[1])}.` : "The Analyst studied the case.";
      case "brain.options.prepared": m = /offered (\d+) option/.exec(f); return m ? `The Tactician drew up ${m[1]} possible plan${m[1] === "1" ? "" : "s"}.` : "The Tactician drew up plans.";
      case "brain.perimeter.checked": return "A calculation checked how many units it takes to surround the area.";
      case "brain.plan.verified": return /found no problem/.test(f) ? "The Chief picked one, and code double-checked it." : "The Chief picked one, and code found a problem with it.";
      case "brain.decision.made":
        m = /^Decision \S+ \((\w+)\): (.+?)\.(\s|$)/.exec(f);
        return m ? `${everyday(m[2])}. ${m[1] === "reflex" ? "A written rule decided this instantly." : "The team of agents decided this."}` : everyday(f);
      case "brain.action.requested": return "Every safety check passed, so the order was signed and sent.";
      case "brain.action.blocked": return `Stopped: ${everyday(f.replace(/^Held at the \w+: /, ""))}`;
      case "brain.action.result":
        m = /answered '(\w+)'/.exec(f);
        return !m ? everyday(f) : m[1] === "dispatched" ? "The unit is on its way." : m[1] === "broadcast" ? "The warning went out to the public."
          : m[1] === "set" ? "The city made the change." : m[1] === "recalled" ? "The unit is heading back." : `The city answered: ${everyday(m[1])}.`;
      case "brain.incident.closed": return "The case is closed.";
      case "brain.solver.solved": return "It worked out which station should send the unit.";
      case "brain.corridor.opened": return "It planned green lights along the unit's route.";
      case "brain.shed.planned": return "It worked out which power to switch off.";
      case "brain.forecast.warned": return "It saw the water rising and warned before the flood line.";
      case "brain.green.warned": return "It saw the air getting worse and proposed an early warning.";
      default: return everyday(f);
    }
  }
  function scenes(steps) {
    const out = [];
    for (const step of steps || []) {
      const [key, short, title, region] = SCENE[step.event_type] || CALCULATED;
      let scene = out[out.length - 1];
      if (!scene || scene.key !== key) {
        const again = key === "report" && out.some(s => s.key === "report");
        scene = { key, short, title: again ? "More evidence came in" : title, region: region || step.region, layer: step.layer, at_ms: step.at_ms, items: [], said: [] };
        out.push(scene);
      }
      if (step.event_type === "brain.action.blocked") scene.title = "The safety gate stopped it";
      scene.items.push(step);
      const sentence = sayStep(step);
      if (!scene.said.includes(sentence)) scene.said.push(sentence);
    }
    return out.map(({ said, ...scene }) => ({ ...scene, say: said.slice(-3).join(" ") }));
  }

  const api = { storyOf, STEPS, ROLES, TABLE, phrase, heldWhy, scenes };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.STORY = api;
})(typeof window !== "undefined" ? window : globalThis);
