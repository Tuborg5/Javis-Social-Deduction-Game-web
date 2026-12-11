/* Jarvis Game Suite — Public Town Square (TV / Host Screen) with Light/Dark Theme & Render Memoization */
(() => {
  "use strict";

  const HOST_TOKEN_KEY = "agm_host_token";

  let ws = null;
  let reconnectDelay = 800;
  let state = null;
  let lastQrUrl = "";
  let savedTvCode = "";
  let clockOffsetMs = 0;
  let toastTimer = null;
  const lastKeys = Object.create(null);

  const $ = (id) => document.getElementById(id);

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function mdBold(str) {
    return esc(str).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  }

  function memoHtml(id, key, buildFn) {
    if (lastKeys[id] === key) return;
    lastKeys[id] = key;
    $(id).innerHTML = buildFn();
  }

  function cssVar(name, fallback) {
    const val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return val || fallback;
  }

  function showToast(msg) {
    const el = $("tvToast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 3800);
  }

  function renderBoardHtml(board) {
    if (!board || !board.items) return "";
    const tiles = board.items
      .map(
        (it) => `<div class="board-tile tone-${esc(it.tone)}">
          <div class="board-num">${it.count}</div>
          <div class="board-label">${esc(it.label)}</div>
        </div>`
      )
      .join("");
    return `<div class="board-grid">${tiles}</div>` + (board.note ? `<div class="small muted" style="margin-top:6px; text-align:center;">${esc(board.note)}</div>` : "");
  }

  function buildTimerHtml(vt) {
    if (!vt) return "";
    const rem = Math.max(0, vt.deadline - (Date.now() + clockOffsetMs) / 1000);
    const secs = Math.ceil(rem);
    const m = Math.floor(secs / 60);
    const s = String(secs % 60).padStart(2, "0");
    const pct = vt.duration > 0 ? Math.max(0, Math.min(100, (rem / vt.duration) * 100)) : 0;
    return `
      <div id="tvLiveTimer" class="timer-banner ${secs <= 10 ? "urgent" : ""}">
        <div class="timer-row">
          <span class="small">⏱ Voting Time Remaining</span>
          <span id="tvLiveClock" class="timer-clock">${m}:${s}</span>
        </div>
        <div class="progress-bar"><div id="tvLiveFill" class="progress-fill" style="width:${pct}%"></div></div>
      </div>`;
  }

  setInterval(() => {
    const vt = state?.game?.vote_timer;
    const el = document.getElementById("tvLiveTimer");
    if (!vt || !el) return;
    const rem = Math.max(0, vt.deadline - (Date.now() + clockOffsetMs) / 1000);
    const secs = Math.ceil(rem);
    const m = Math.floor(secs / 60);
    const s = String(secs % 60).padStart(2, "0");
    const clock = document.getElementById("tvLiveClock");
    const fill = document.getElementById("tvLiveFill");
    if (clock) clock.textContent = `${m}:${s}`;
    if (fill && vt.duration > 0) fill.style.width = `${Math.max(0, Math.min(100, (rem / vt.duration) * 100))}%`;
    el.classList.toggle("urgent", secs <= 10);
  }, 250);

  $("tvCodeBtn").addEventListener("click", () => {
    const code = $("tvCodeInput").value.trim().toUpperCase();
    if (!code) return showToast("Enter the 4-letter Room Code or Host PIN.");
    savedTvCode = code;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "tv_login", code }));
    }
  });
  $("tvCodeInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("tvCodeBtn").click();
  });

  function connect() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws`);

    ws.onopen = () => {
      reconnectDelay = 800;
      $("tvConnDot").className = "dot online";
      $("tvConnText").textContent = "Live (Public)";
      const hostToken = localStorage.getItem(HOST_TOKEN_KEY) || null;
      ws.send(JSON.stringify({ type: "hello", role: "tv", host_token: hostToken, code: savedTvCode || undefined }));
    };

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === "error") {
        showToast(msg.message || "Error");
        return;
      }
      if (msg.type === "tv_auth_required") {
        $("tvLoginView").classList.remove("hidden");
        $("tvMainShell").classList.add("hidden");
        return;
      }
      if (msg.type === "state") {
        state = msg;
        if (msg.game?.vote_timer?.server_now) {
          clockOffsetMs = msg.game.vote_timer.server_now * 1000 - Date.now();
        }
        $("tvLoginView").classList.add("hidden");
        $("tvMainShell").classList.remove("hidden");
        render();
      }
    };

    ws.onclose = () => {
      $("tvConnDot").className = "dot offline";
      $("tvConnText").textContent = "Reconnecting...";
      setTimeout(() => {
        reconnectDelay = Math.min(reconnectDelay * 1.5, 5000);
        connect();
      }, reconnectDelay);
    };

    ws.onerror = () => {
      try { ws.close(); } catch {}
    };
  }

  if (window.AGMTheme) {
    window.AGMTheme.onChange(() => {
      delete lastKeys["tvTableWrap"];
      if (state) render();
    });
  }

  function render() {
    if (!state) return;
    const { room, game } = state;

    if (window.AGMTheme) {
      window.AGMTheme.setGameTheme(game?.theme || room.theme || "tb");
    }

    $("tvRoomCode").textContent = room.room_code;
    $("tvLobbyCode").textContent = room.room_code;
    $("tvJoinUrl").textContent = room.join_url;
    if (room.join_url && room.join_url !== lastQrUrl) {
      lastQrUrl = room.join_url;
      const qrSrc = "/qr.png?u=" + encodeURIComponent(room.join_url);
      $("tvMainQr").src = qrSrc;
      $("tvCornerQr").src = qrSrc;
    }
    $("tvJoinHint").innerHTML = room.is_tunneled
      ? `Scan the QR code from <strong>any phone</strong> (works on eduroam, Wi-Fi, or cellular!) and enter the 4-letter code.<br /><strong>Zero-Spoiler Screen:</strong> Secret roles are never shown here until Game Over.`
      : `Connect to the same Wi-Fi, scan the QR code, and enter the 4-letter code.<br /><strong>Zero-Spoiler Screen:</strong> Secret roles are never shown here until Game Over.`;

    const tvModeTitles = {
      botc: "Blood on the Clocktower — Trouble Brewing",
      botc_bmr: "Blood on the Clocktower — Bad Moon Rising",
      botc_snv: "Blood on the Clocktower — Sects & Violets",
      botc_live: "Blood on the Clocktower — Trouble Brewing (Live Storyteller)",
      botc_bmr_live: "Blood on the Clocktower — Bad Moon Rising (Live Storyteller)",
      botc_snv_live: "Blood on the Clocktower — Sects & Violets (Live Storyteller)",
      javis: "Town of Javis — 25 Roles Mafia",
    };
    $("tvGameMode").textContent = tvModeTitles[game?.game_type || room.game_type] || "Jarvis Game Suite";

    // Board of the Game (Role Counts)
    const activeBoard = game?.board || room.board;
    const bWrap = $("tvBoardWrap");
    if (activeBoard && activeBoard.items) {
      bWrap.classList.remove("hidden");
      memoHtml("tvBoardWrap", JSON.stringify(activeBoard), () => renderBoardHtml(activeBoard));
    } else {
      bWrap.classList.add("hidden");
    }

    if (!game) {
      $("tvPhaseTitle").textContent = "Lobby Open — Scan & Enter Code!";
      $("tvPhaseSub").textContent =
        `${room.lobby_players.length} seated (need ${room.min_players}–${room.max_players} players)`;
      $("tvAliveBadge").textContent = `${room.lobby_players.length} / ${room.max_players} seated`;
      $("tvTableHeading").textContent = "Seating Circle (Clockwise)";

      $("tvLobbyCard").classList.remove("hidden");
      $("tvCornerQr").classList.add("hidden");
      $("tvSpotlightCard").classList.add("hidden");
      $("tvFeedCard").classList.add("hidden");
      $("tvRevealCard").classList.add("hidden");

      const seats = room.lobby_players.map((p) => ({
        id: p.id,
        seat: p.seat,
        name: p.name,
        alive: true,
        sublabel: p.is_bot ? "Bot" : p.connected ? "Ready" : "Offline",
      }));
      const center = { centerTop: `${room.lobby_players.length}`, centerBottom: "players" };
      const theme = window.AGMTheme ? `${window.AGMTheme.get()}:${window.AGMTheme.getGameTheme()}` : "dark:tb";
      memoHtml("tvTableWrap", theme + ":" + JSON.stringify([seats, center]), () => buildTableSvg(seats, center));
      return;
    }

    $("tvLobbyCard").classList.add("hidden");
    $("tvCornerQr").classList.remove("hidden");
    $("tvFeedCard").classList.remove("hidden");
    $("tvAliveBadge").textContent = `${game.alive_count} / ${game.players.length} alive`;

    const headlines = {
      night: [`Night ${game.night} — Eyes Closed`, "The real-world Storyteller is waking players around the circle"],
      day: [`Day ${game.day} — Town Square`, `Discuss, nominate & raise hands in person! Needs ${game.votes_needed} votes for the block`],
      night_actions: [`Night ${game.night} — Check Your Phones`, "Submit your night choice (or tap Confirm Ready)"],
      night_ravenkeeper: [`Night ${game.night} — Finalizing...`, "A night event is resolving..."],
      night_results: [`Night ${game.night} — Read Your Report`, "Tap Ready for Day once you've read your phone"],
      day_discussion: [`Day ${game.day} — Town Square`, `Discuss & nominate! Needs ${game.votes_needed} votes for the block`],
      day_vote: [
        `${game.live_gm ? "Manual Vote" : "Vote"} on ${game.vote?.nominee_label || ""}`,
        game.live_gm ? "Raise your hand in person as the Storyteller counts around the circle!" : "Raise or lower your hand on your phone!",
      ],
      day_nominations: [`Day ${game.day} — Nominations`, `Needs ${game.nominations?.needed || "?"} votes to put someone on trial`],
      day_trial: [`Trial: ${game.trial?.accused_label || ""}`, "Hear the defense, then cast your secret verdict!"],
      game_over: [`${game.winner} Wins!`, game.win_reason || "Full role reveal below"],
    };
    const [hTitle, hSub] = headlines[game.phase] || [game.phase, ""];
    $("tvPhaseTitle").textContent = hTitle;
    $("tvPhaseSub").textContent = hSub;
    $("tvTableHeading").textContent = game.phase === "game_over" ? "Final Grimoire Reveal" : "Town Square";

    const yesSet = new Set(game.vote?.yes_ids || []);
    const tablePlayers = game.players.map((p) => {
      let sub = "";
      let badge = "";
      let highlight = null;

      if (game.phase === "game_over") {
        sub = p.role || "";
        highlight = p.team === "Evil" || p.team === "Mafia" ? "evil" : p.team === "Neutral" ? "neutral" : "good";
      } else {
        if (!p.alive) {
          sub = p.role ? p.role : p.has_ghost_vote ? "Dead • 👻" : "Dead";
        } else if (p.revealed_mayor) {
          sub = `👑 Mayor (${p.vote_weight}x)`;
        }
        if (game.vote?.nominee_id === p.id || game.trial?.accused_id === p.id) {
          highlight = "accused";
        } else if (game.block_id === p.id) {
          highlight = "block";
        }
        if (yesSet.has(p.id)) {
          badge = "✋";
        }
      }
      return { id: p.id, seat: p.seat, name: p.name, alive: p.alive, sublabel: sub, badge, highlight };
    });

    const center = {
      centerTop:
        game.phase === "game_over"
          ? `${game.winner}`
          : game.phase.startsWith("night")
          ? `Night ${game.night}`
          : `Day ${game.day}`,
      centerBottom: game.phase === "game_over" ? "WINS!" : `${game.alive_count} alive`,
    };
    const theme = window.AGMTheme ? `${window.AGMTheme.get()}:${window.AGMTheme.getGameTheme()}` : "dark:tb";
    memoHtml("tvTableWrap", theme + ":" + JSON.stringify([tablePlayers, center]), () => buildTableSvg(tablePlayers, center));

    // Spotlight Card
    const spot = $("tvSpotlightCard");
    if (game.phase === "day_vote" && game.vote) {
      const v = game.vote;
      const namesById = Object.fromEntries(game.players.map((p) => [p.id, p.name]));
      const hands = v.yes_ids.map((id) => namesById[id] || id).join(", ") || "None yet";
      spot.classList.remove("hidden");
      memoHtml("tvSpotlightCard", "vote:" + JSON.stringify([v, game.vote_timer?.deadline]), () => `
        <div class="card-title">
          <span>${v.manual ? "Manual Vote" : "Active Vote"}: ${esc(v.nominee_label)}</span>
          <span class="badge badge-evil">${v.yes_count} / ${v.needed} needed</span>
        </div>
        ${buildTimerHtml(game.vote_timer)}
        <div class="alert-banner alert-gold" style="margin:6px 0;">
          <strong>Hands Raised (${v.yes_count}):</strong> ${esc(hands)}
        </div>
        <div class="small muted">${
          v.manual
            ? `Nominated by ${esc(v.nominator_label)} • Storyteller counting hands live (${v.eligible_count} eligible).`
            : `${v.responded_count} / ${v.eligible_count} eligible voters have responded.`
        }</div>
      `);
    } else if (game.phase === "day_trial" && game.trial) {
      const tr = game.trial;
      spot.classList.remove("hidden");
      memoHtml("tvSpotlightCard", "trial:" + JSON.stringify([tr, game.vote_timer?.deadline]), () => `
        <div class="card-title">
          <span>On Trial: ${esc(tr.accused_label)}</span>
          <span class="badge badge-evil">${tr.voted_count} / ${tr.eligible_count} voted</span>
        </div>
        ${buildTimerHtml(game.vote_timer)}
        <div class="muted">Secret votes are being cast on phones...</div>
      `);
    } else if (game.block_label) {
      spot.classList.remove("hidden");
      memoHtml("tvSpotlightCard", "block:" + game.block_label + ":" + game.block_votes, () => `
        <div class="card-title">
          <span>On the Execution Block</span>
          <span class="badge badge-evil">${game.block_votes} votes</span>
        </div>
        <div style="font-size:1.25rem; font-weight:900; color:var(--crimson);">${esc(game.block_label)}</div>
        <div class="small muted" style="margin-top:4px;">Needs ${game.block_votes + 1} votes to replace.</div>
      `);
    } else if (game.progress) {
      const pct = game.progress.total > 0 ? Math.min(100, Math.round((game.progress.done / game.progress.total) * 100)) : 0;
      spot.classList.remove("hidden");
      memoHtml("tvSpotlightCard", "prog:" + JSON.stringify(game.progress), () => `
        <div class="card-title">
          <span>${esc(game.progress.label)}</span>
          <span class="badge badge-gold">${game.progress.done} / ${game.progress.total}</span>
        </div>
        <div class="progress-bar" style="height:12px;"><div class="progress-fill" style="width:${pct}%"></div></div>
      `);
    } else {
      spot.classList.add("hidden");
    }

    // Announcements Feed (memoized)
    const logs = (game.public_log || []).slice().reverse();
    memoHtml("tvFeedList", JSON.stringify(logs), () =>
      logs.length
        ? logs.map((l) => `<div class="log-item kind-${esc(l.kind)}">${mdBold(l.text)}</div>`).join("")
        : `<div class="muted">Game started!</div>`
    );

    // Game Over Reveal
    const revCard = $("tvRevealCard");
    if (game.phase === "game_over" && game.reveal) {
      revCard.classList.remove("hidden");
      memoHtml("tvRevealDetails", JSON.stringify(game.reveal), () => {
        const parts = [];
        if (game.reveal.bluffs?.length) {
          parts.push(`<div class="alert-banner alert-gold" style="margin:0;"><strong>Demon Bluffs:</strong> ${esc(game.reveal.bluffs.join(", "))}</div>`);
        }
        if (game.reveal.drunk_shown_as) {
          parts.push(`<div class="alert-banner alert-blue" style="margin:0;"><strong>The Drunk</strong> thought they were the <strong>${esc(game.reveal.drunk_shown_as)}</strong></div>`);
        }
        if (game.reveal.lunatic_shown_as) {
          parts.push(`<div class="alert-banner alert-crimson" style="margin:0;"><strong>The Lunatic</strong> thought they were the <strong>${esc(game.reveal.lunatic_shown_as)}</strong></div>`);
        }
        if (game.reveal.good_twin_label) {
          parts.push(`<div class="alert-banner alert-blue" style="margin:0;"><strong>Good Twin:</strong> ${esc(game.reveal.good_twin_label)}</div>`);
        }
        if (game.reveal.red_herring_label) {
          parts.push(`<div class="alert-banner alert-blue" style="margin:0;"><strong>Fortune Teller Red Herring:</strong> ${esc(game.reveal.red_herring_label)}</div>`);
        }
        if (game.reveal.lovebirds?.length) {
          parts.push(`<div class="alert-banner alert-crimson" style="margin:0;"><strong>Lovebirds:</strong> ${esc(game.reveal.lovebirds.join(" ♥ "))}</div>`);
        }
        if (game.reveal.secondary_winners?.length) {
          parts.push(`<div class="alert-banner alert-green" style="margin:0;"><strong>Secondary Winners:</strong> ${esc(game.reveal.secondary_winners.join(", "))}</div>`);
        }
        if (game.reveal.storyteller_notes?.length) {
          parts.push(
            `<div class="log-list" style="max-height:220px;">${game.reveal.storyteller_notes
              .map((n) => `<div class="log-item">${esc(n)}</div>`)
              .join("")}</div>`
          );
        }
        return parts.join("") || `<div class="muted small">Complete!</div>`;
      });
    } else {
      revCard.classList.add("hidden");
    }
  }

  function buildTableSvg(players, { centerTop, centerBottom }) {
    const W = 720, H = 560, CX = W / 2, CY = H / 2;
    const RX = 265, RY = 205;
    const n = Math.max(players.length, 1);

    const cTableBg = cssVar("--svg-table-bg", "#172031");
    const cTableStroke = cssVar("--svg-table-stroke", "#324261");
    const cTableDash = cssVar("--svg-table-dash", "rgba(232,188,98,0.22)");
    const cSeatBg = cssVar("--svg-seat-bg", "#1f2b42");
    const cSeatStroke = cssVar("--svg-seat-stroke", "#5b74a3");
    const cDeadBg = cssVar("--svg-seat-dead-bg", "#181c24");
    const cDeadStroke = cssVar("--svg-seat-dead-stroke", "#475569");
    const cText = cssVar("--svg-text", "#f8fafc");
    const cMuted = cssVar("--svg-muted", "#94a3b8");
    const cAccent = cssVar("--svg-accent", "#e8bc62");
    const cAccused = cssVar("--svg-accused-bg", "#4c1d24");
    const cBlock = cssVar("--svg-block-bg", "#3d2614");
    const cEvil = cssVar("--svg-evil-bg", "#4b181d");
    const cGood = cssVar("--svg-good-bg", "#163326");
    const cNeutral = cssVar("--svg-neutral-bg", "#2e1f47");

    const nodes = players
      .map((p, i) => {
        const angle = -Math.PI / 2 + (2 * Math.PI * i) / n;
        const x = CX + RX * Math.cos(angle);
        const y = CY + RY * Math.sin(angle);

        let fill = p.alive ? cSeatBg : cDeadBg;
        let stroke = p.alive ? cSeatStroke : cDeadStroke;
        let sw = 2.5;

        if (p.highlight === "accused") { fill = cAccused; stroke = "#ef4444"; sw = 4; }
        else if (p.highlight === "block") { fill = cBlock; stroke = cAccent; sw = 3.5; }
        else if (p.highlight === "evil") { fill = cEvil; stroke = "#ef4444"; sw = 3; }
        else if (p.highlight === "good") { fill = cGood; stroke = "#22c55e"; sw = 3; }
        else if (p.highlight === "neutral") { fill = cNeutral; stroke = "#a78bfa"; sw = 3; }

        const nameTrunc = p.name.length > 11 ? p.name.slice(0, 10) + "…" : p.name;
        const subTrunc = (p.sublabel || "").length > 15 ? p.sublabel.slice(0, 14) + "…" : (p.sublabel || "");

        return `
          <g transform="translate(${x.toFixed(1)}, ${y.toFixed(1)})" opacity="${p.alive || p.highlight ? 1 : 0.65}">
            <circle r="44" fill="${fill}" stroke="${stroke}" stroke-width="${sw}" />
            <text y="-16" text-anchor="middle" fill="${cMuted}" font-size="11" font-weight="700">#${p.seat}</text>
            <text y="2" text-anchor="middle" fill="${cText}" font-size="14" font-weight="800">${esc(nameTrunc)}</text>
            <text y="19" text-anchor="middle" fill="${cAccent}" font-size="11" font-weight="700">${esc(subTrunc)}</text>
            ${p.badge ? `<circle cx="32" cy="-30" r="16" fill="#d97706" /><text x="32" y="-25" text-anchor="middle" font-size="16">${p.badge}</text>` : ""}
          </g>`;
      })
      .join("");

    const emptyHint =
      players.length === 0
        ? `<text x="${CX}" y="${CY + 52}" text-anchor="middle" fill="${cMuted}" font-size="15">Scan the QR code &amp; enter the 4-letter code</text>`
        : "";

    return `
      <svg class="table-svg" viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg">
        <ellipse cx="${CX}" cy="${CY}" rx="175" ry="125" fill="${cTableBg}" stroke="${cTableStroke}" stroke-width="3" />
        <ellipse cx="${CX}" cy="${CY}" rx="163" ry="113" fill="none" stroke="${cTableDash}" stroke-width="1.5" stroke-dasharray="6 6" />
        <text x="${CX}" y="${CY - 8}" text-anchor="middle" fill="${cAccent}" font-size="30" font-weight="900">${esc(centerTop)}</text>
        <text x="${CX}" y="${CY + 22}" text-anchor="middle" fill="${cMuted}" font-size="16" font-weight="700">${esc(centerBottom)}</text>
        ${emptyHint}
        ${nodes}
      </svg>`;
  }

  connect();
})();
