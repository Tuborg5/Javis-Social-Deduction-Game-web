/* Host Gamemaster Console (Localhost Only) — Light/Dark Theme, Copy Invite & Memoized DOM */
(() => {
  "use strict";

  const HOST_TOKEN_KEY = "agm_host_token";

  let ws = null;
  let reconnectDelay = 800;
  let state = null;
  let showGrimoire = false;
  let autoOpenedLiveGrimoire = false;
  let expandedPlayerId = null;
  let lastQrUrl = "";
  let toastTimer = null;
  let clockOffsetMs = 0;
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
    if (lastKeys[id] === key) return false;
    lastKeys[id] = key;
    $(id).innerHTML = buildFn();
    return true;
  }

  function showToast(msg, ok = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = "toast" + (ok ? " toast-ok" : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 3800);
  }

  function send(payload) {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return showToast("Disconnected from server...");
    }
    ws.send(JSON.stringify(payload));
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    ws = new WebSocket(`${proto}//${location.host}/ws`);

    ws.onopen = () => {
      reconnectDelay = 800;
      $("hostConnDot").className = "dot online";
      $("hostConnText").textContent = "Host Connected";
      const savedHostToken = localStorage.getItem(HOST_TOKEN_KEY) || null;
      send({ type: "hello", role: "host", host_token: savedHostToken });
    };

    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.type === "error") {
        showToast(msg.message || "Error");
        return;
      }
      if (msg.type === "host_auth_required") {
        $("hostLoginView").classList.remove("hidden");
        $("hostMainShell").classList.add("hidden");
        return;
      }
      if (msg.type === "host_authed") {
        localStorage.setItem(HOST_TOKEN_KEY, msg.host_token);
        $("hostLoginView").classList.add("hidden");
        $("hostMainShell").classList.remove("hidden");
        showToast("Host Console unlocked!", true);
        return;
      }
      if (msg.type === "state") {
        state = msg;
        if (msg.game?.vote_timer?.server_now) {
          clockOffsetMs = msg.game.vote_timer.server_now * 1000 - Date.now();
        }
        $("hostLoginView").classList.add("hidden");
        $("hostMainShell").classList.remove("hidden");
        render();
      }
    };

    ws.onclose = () => {
      $("hostConnDot").className = "dot offline";
      $("hostConnText").textContent = "Reconnecting...";
      setTimeout(() => {
        reconnectDelay = Math.min(reconnectDelay * 1.5, 5000);
        connect();
      }, reconnectDelay);
    };

    ws.onerror = () => {
      try { ws.close(); } catch {}
    };
  }

  // ---- Static Controls ----
  $("hostPinBtn").addEventListener("click", () => {
    const pin = $("hostPinInput").value.trim().toUpperCase();
    if (!pin) return showToast("Enter the Host PIN shown in your terminal.");
    send({ type: "host_login", pin });
  });
  $("hostPinInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("hostPinBtn").click();
  });

  $("hostOptVoteTimer").addEventListener("change", (e) => {
    send({ type: "set_config", vote_timer_seconds: parseInt(e.target.value, 10) || 0 });
  });

  setInterval(() => {
    const vt = state?.game?.vote_timer;
    const el = document.getElementById("hostLiveTimer");
    if (!vt || !el) return;
    const rem = Math.max(0, vt.deadline - (Date.now() + clockOffsetMs) / 1000);
    const secs = Math.ceil(rem);
    const m = Math.floor(secs / 60);
    const s = String(secs % 60).padStart(2, "0");
    const clock = document.getElementById("hostLiveClock");
    const fill = document.getElementById("hostLiveFill");
    if (clock) clock.textContent = `${m}:${s}`;
    if (fill && vt.duration > 0) fill.style.width = `${Math.max(0, Math.min(100, (rem / vt.duration) * 100))}%`;
    el.classList.toggle("urgent", secs <= 10);
  }, 250);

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
    return `<div class="board-grid">${tiles}</div>` + (board.note ? `<div class="small muted" style="margin-top:6px;">${esc(board.note)}</div>` : "");
  }

  $("copyInviteBtn").addEventListener("click", async () => {
    if (!state?.room) return;
    const text = `Join my game at ${state.room.join_url} — Room Code: ${state.room.room_code}`;
    try {
      await navigator.clipboard.writeText(text);
      showToast("Copied invite link & room code!", true);
    } catch {
      showToast(text, true);
    }
  });

  $("regenCodeBtn").addEventListener("click", () => send({ type: "regenerate_code" }));
  $("hostAddBotBtn").addEventListener("click", () => send({ type: "add_bot" }));
  $("hostRemBotBtn").addEventListener("click", () => send({ type: "remove_bot" }));
  $("hostShuffleBtn").addEventListener("click", () => send({ type: "shuffle_seats" }));
  $("hostResetRoomBtn").addEventListener("click", () => {
    if (confirm("Kick all players and generate a fresh 4-letter code?")) {
      send({ type: "reset_room" });
    }
  });
  $("hostStartBtn").addEventListener("click", () => send({ type: "start_game" }));

  const BOTC_AUTO_MAP = { tb: "botc", bmr: "botc_bmr", snv: "botc_snv" };
  const BOTC_LIVE_MAP = { tb: "botc_live", bmr: "botc_bmr_live", snv: "botc_snv_live" };
  const EDITION_LABELS = {
    tb: "Trouble Brewing",
    bmr: "Bad Moon Rising",
    snv: "Sects & Violets",
  };
  function parseGameType(gt) {
    if (gt === "botc") return { isBotc: true, isLive: false, script: "tb" };
    if (gt === "botc_bmr") return { isBotc: true, isLive: false, script: "bmr" };
    if (gt === "botc_snv") return { isBotc: true, isLive: false, script: "snv" };
    if (gt === "botc_live") return { isBotc: true, isLive: true, script: "tb" };
    if (gt === "botc_bmr_live") return { isBotc: true, isLive: true, script: "bmr" };
    if (gt === "botc_snv_live") return { isBotc: true, isLive: true, script: "snv" };
    return { isBotc: false, isLive: false, script: null };
  }
  function selectBotcEdition(script) {
    const cur = parseGameType(state?.room?.game_type || "botc");
    const gt = cur.isLive ? BOTC_LIVE_MAP[script] : BOTC_AUTO_MAP[script];
    send({ type: "set_config", game_type: gt });
  }
  function selectBotcStyle(live) {
    const cur = parseGameType(state?.room?.game_type || "botc");
    const script = cur.script || "tb";
    const gt = live ? BOTC_LIVE_MAP[script] : BOTC_AUTO_MAP[script];
    send({ type: "set_config", game_type: gt });
  }

  $("hostPickTb").addEventListener("click", () => selectBotcEdition("tb"));
  $("hostPickBmr").addEventListener("click", () => selectBotcEdition("bmr"));
  $("hostPickSnv").addEventListener("click", () => selectBotcEdition("snv"));
  $("hostPickJavis").addEventListener("click", () => send({ type: "set_config", game_type: "javis" }));
  $("hostStyleAuto").addEventListener("click", () => selectBotcStyle(false));
  $("hostStyleLive").addEventListener("click", () => selectBotcStyle(true));
  $("hostOptSmallEvil").addEventListener("change", (e) => {
    send({ type: "set_config", small_game_evil_info: e.target.checked });
  });
  $("hostOptMisreg").addEventListener("change", (e) => {
    send({ type: "set_config", misregister_prob: parseFloat(e.target.value) });
  });

  $("hostLogPresets").querySelectorAll("[data-log-preset]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const [tag, kind] = btn.dataset.logPreset.split("|");
      $("liveLogTag").value = tag;
      $("liveLogKind").value = kind;
      if (!$("liveLogInput").value.trim()) {
        $("liveLogInput").value = tag;
      }
      $("liveLogInput").focus();
    });
  });

  function submitLiveLog() {
    const inp = $("liveLogInput");
    const text = inp.value.trim();
    if (!text) return showToast("Enter a log note first.");
    send({
      type: "gm_live_log_event",
      text,
      kind: $("liveLogKind").value,
      tag: $("liveLogTag").value.trim() || null,
      actor_id: $("liveLogActor").value || null,
      target_id: $("liveLogTarget").value || null,
      public: $("liveLogPublic").checked,
    });
    inp.value = "";
    $("liveLogTag").value = "";
    $("liveLogPublic").checked = false;
    showToast("Logged!", true);
  }
  $("liveLogSubmitBtn").addEventListener("click", submitLiveLog);
  $("liveLogInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") submitLiveLog();
  });

  $("toggleGrimoireBtn").addEventListener("click", () => {
    showGrimoire = !showGrimoire;
    render();
  });

  $("announceBtn").addEventListener("click", () => {
    const inp = $("announceInput");
    const text = inp.value.trim();
    if (!text) return;
    send({ type: "gm_announce", text });
    inp.value = "";
    showToast("Announcement sent!", true);
  });
  $("announceInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("announceBtn").click();
  });

  $("whisperBtn").addEventListener("click", () => {
    const pid = $("whisperSelect").value;
    const inp = $("whisperInput");
    const text = inp.value.trim();
    if (!pid || !text) return;
    send({ type: "gm_whisper", target_id: pid, text });
    inp.value = "";
    showToast("Private whisper sent!", true);
  });
  $("whisperInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") $("whisperBtn").click();
  });

  function render() {
    if (!state) return;
    const { room, game, gm } = state;

    if (window.AGMTheme) {
      window.AGMTheme.setGameTheme(game?.theme || room.theme || "tb");
    }

    $("hostRoomCode").textContent = room.room_code || "----";
    $("hostRoomCode2").textContent = room.room_code || "----";
    $("hostJoinUrl").textContent = room.join_url;
    $("hostJoinUrl2").textContent = room.join_url;

    if (room.join_url && room.join_url !== lastQrUrl) {
      lastQrUrl = room.join_url;
      const qrSrc = "/qr.png?u=" + encodeURIComponent(room.join_url);
      $("hostQr").src = qrSrc;
      $("hostLobbyQr").src = qrSrc;
    }

    if (!game) {
      autoOpenedLiveGrimoire = false;
      expandedPlayerId = null;
      $("hostLobbyView").classList.remove("hidden");
      $("hostGameView").classList.add("hidden");
      renderLobby(room);
    } else {
      if (parseGameType(game.game_type).isLive && !autoOpenedLiveGrimoire) {
        showGrimoire = true;
        autoOpenedLiveGrimoire = true;
      }
      $("hostLobbyView").classList.add("hidden");
      $("hostGameView").classList.remove("hidden");
      renderGame(room, game, gm);
    }
  }

  function renderLobby(room) {
    const count = room.lobby_players.length;
    $("hostHeadline").textContent = `Lobby — ${count} Player${count === 1 ? "" : "s"} Seated`;
    $("hostLobbyCount").textContent = `${count} / ${room.max_players} players`;

    const info = parseGameType(room.game_type);
    $("hostPickTb").classList.toggle("active", info.isBotc && info.script === "tb");
    $("hostPickBmr").classList.toggle("active", info.isBotc && info.script === "bmr");
    $("hostPickSnv").classList.toggle("active", info.isBotc && info.script === "snv");
    $("hostPickJavis").classList.toggle("active", !info.isBotc);
    $("hostBotcStyleBox").classList.toggle("hidden", !info.isBotc);
    $("hostStyleAuto").classList.toggle("active", info.isBotc && !info.isLive);
    $("hostStyleLive").classList.toggle("active", info.isBotc && info.isLive);
    $("hostLiveIntro").classList.toggle("hidden", !info.isLive);
    $("hostVoteTimerCard").classList.toggle("hidden", info.isLive);
    $("hostBotcOpts").classList.toggle("hidden", !info.isBotc);
    $("hostMisregRow").classList.toggle("hidden", info.isLive || info.script !== "tb");
    $("hostBotcOptsTitle").textContent = info.isLive
      ? `Live Storyteller Options (${EDITION_LABELS[info.script] || "BotC"})`
      : `Autonomous Storyteller Options (${EDITION_LABELS[info.script] || "BotC"})`;
    $("hostOptSmallEvil").checked = !!room.config.small_game_evil_info;
    $("hostOptMisreg").value = String(room.config.misregister_prob ?? 0.5);
    $("hostOptVoteTimer").value = String(room.config.vote_timer_seconds ?? 45);

    const lbBoard = $("hostLobbyBoard");
    if (room.board) {
      lbBoard.classList.remove("hidden");
      memoHtml("hostLobbyBoard", JSON.stringify(room.board), () => renderBoardHtml(room.board));
    } else {
      lbBoard.classList.add("hidden");
    }

    const canStart = count >= room.min_players && count <= room.max_players;
    const modeTitle = info.isBotc
      ? `${EDITION_LABELS[info.script]} (${info.isLive ? "Live GM" : "Auto GM"})`
      : "Town of Javis";
    $("hostStepReady").classList.toggle("active", canStart);
    $("hostStartBtn").disabled = !canStart;
    $("hostStartBtn").textContent = canStart
      ? `▶ Start ${modeTitle} (${count} Players)`
      : `Need at least ${room.min_players} players (${count}/${room.min_players})`;

    if (memoHtml("hostLobbyList", JSON.stringify(room.lobby_players), () => {
      if (!count) {
        return `<div class="muted small" style="padding:12px 0;">No players yet. Share the URL and 4-letter code above!</div>`;
      }
      return room.lobby_players
        .map((p, idx) => {
          const dot = `<span class="dot ${p.connected ? "online" : "offline"}"></span>`;
          const botTag = p.is_bot ? `<span class="badge badge-purple">Bot</span>` : "";
          return `
            <div class="seat-row">
              <div class="row">
                ${dot}
                <strong>#${p.seat} ${esc(p.name)}</strong>
                ${botTag}
              </div>
              <div class="row" style="gap:4px;">
                <button class="btn-xs" data-move="${esc(p.id)}" data-dir="up" ${idx === 0 ? "disabled" : ""}>▲</button>
                <button class="btn-xs" data-move="${esc(p.id)}" data-dir="down" ${idx === count - 1 ? "disabled" : ""}>▼</button>
                <button class="btn-xs btn-evil" data-kick="${esc(p.id)}">Kick</button>
              </div>
            </div>`;
        })
        .join("");
    })) {
      const list = $("hostLobbyList");
      list.querySelectorAll("[data-move]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "move_seat", player_id: b.dataset.move, direction: b.dataset.dir }));
      });
      list.querySelectorAll("[data-kick]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "kick_player", player_id: b.dataset.kick }));
      });
    }
  }

  function renderGame(room, game, gm) {
    const info = parseGameType(game.game_type);
    const isLive = info.isLive;
    const modeName = info.isBotc
      ? `${game.script_name || EDITION_LABELS[info.script] || "Clocktower"}${isLive ? " (Live GM)" : ""}`
      : "Town of Javis";
    const headlineMap = {
      night: `${modeName} — Night ${game.night} (In-Person Waking)`,
      day: `${modeName} — Day ${game.day} (Town Square)`,
      night_actions: `${modeName} — Night ${game.night} (Collecting Actions)`,
      night_ravenkeeper: `${modeName} — Night ${game.night} (Ravenkeeper Waking)`,
      night_results: `${modeName} — Night ${game.night} Report`,
      day_discussion: `${modeName} — Day ${game.day} Discussion`,
      day_vote: `${modeName} — Day ${game.day} ${isLive ? "Manual Vote" : "Public Vote"}`,
      day_nominations: `${modeName} — Day ${game.day} Nominations`,
      day_trial: `${modeName} — Day ${game.day} Trial`,
      game_over: `GAME OVER — ${game.winner} Wins!`,
    };
    $("hostHeadline").textContent = headlineMap[game.phase] || game.phase;
    $("hostPhaseBadge").textContent = game.phase.replace(/_/g, " ");

    let statusText = `${game.alive_count} / ${game.players.length} players alive.`;
    if (isLive && game.phase === "night" && gm?.pending_night_deaths?.length) {
      statusText += ` Queued night death(s): <strong>${esc(gm.pending_night_deaths.join(", "))}</strong>.`;
    }
    if (game.progress) {
      statusText += ` Progress: <strong>${game.progress.done} / ${game.progress.total}</strong> (${esc(game.progress.label)}).`;
    }
    if (game.vote) {
      statusText += isLive
        ? ` Manual vote on <strong>${esc(game.vote.nominee_label)}</strong>: ${game.vote.yes_count}/${game.vote.needed} hands up.`
        : ` Voting on <strong>${esc(game.vote.nominee_label)}</strong>: ${game.vote.yes_count}/${game.vote.needed} hands up (${game.vote.responded_count}/${game.vote.eligible_count} responded).`;
    }
    if (game.block_label) {
      statusText += ` On the Block: <strong>${esc(game.block_label)}</strong> (${game.block_votes} votes).`;
    }
    if (game.trial) {
      statusText += ` Trial of <strong>${esc(game.trial.accused_label)}</strong>: ${game.trial.voted_count}/${game.trial.eligible_count} voted.`;
    }
    if (game.phase === "game_over") {
      statusText = `<strong>${esc(game.winner)} wins!</strong> ${esc(game.win_reason || "")}`;
    }
    $("hostPhaseStatus").innerHTML = statusText;

    // Host Vote Timer Banner
    const timerBox = $("hostVoteTimerBox");
    if (game.vote_timer) {
      timerBox.classList.remove("hidden");
      const vt = game.vote_timer;
      const rem = Math.max(0, vt.deadline - (Date.now() + clockOffsetMs) / 1000);
      const secs = Math.ceil(rem);
      const m = Math.floor(secs / 60);
      const s = String(secs % 60).padStart(2, "0");
      const pct = vt.duration > 0 ? Math.max(0, Math.min(100, (rem / vt.duration) * 100)) : 0;
      memoHtml("hostVoteTimerBox", `${vt.deadline}:${vt.duration}`, () => `
        <div id="hostLiveTimer" class="timer-banner ${secs <= 10 ? "urgent" : ""}" style="margin:0;">
          <div class="timer-row">
            <span class="small">⏱ Auto-Close Vote Timer</span>
            <span id="hostLiveClock" class="timer-clock">${m}:${s}</span>
          </div>
          <div class="progress-bar"><div id="hostLiveFill" class="progress-fill" style="width:${pct}%"></div></div>
        </div>
      `);
    } else {
      timerBox.classList.add("hidden");
    }

    // Host Game Board Card
    const hbCard = $("hostGameBoardCard");
    if (game.board) {
      hbCard.classList.remove("hidden");
      $("hostGameBoardBadge").textContent = `${game.board.players} players`;
      memoHtml("hostGameBoardBox", JSON.stringify(game.board), () => renderBoardHtml(game.board));
    } else {
      hbCard.classList.add("hidden");
    }

    const hasBots = room.lobby_players.some((p) => p.is_bot);
    const hasTimer = !!game.vote_timer;
    const queuedDeaths = gm?.pending_night_deaths?.length || 0;
    const phaseBtnKey = `${game.game_type}:${game.phase}:${game.night}:${game.day}:${hasBots}:${hasTimer}:${game.block_id}:${queuedDeaths}:${gm?.evil_info_sent}`;
    if (memoHtml("hostPhaseButtons", phaseBtnKey, () => {
      const btns = [];
      if (isLive) {
        if (game.phase === "night") {
          const deathNote = queuedDeaths > 0 ? ` (${queuedDeaths} Night Death${queuedDeaths === 1 ? "" : "s"})` : "";
          btns.push(`<button class="btn-primary" data-host-act="gm_live_start_day">☀️ Wake Town — Start Day ${game.day + 1}${deathNote}</button>`);
          if (game.night === 1 && gm?.show_evil_info && !gm?.evil_info_sent) {
            btns.push(`<button class="btn-blue btn-sm" data-host-act="gm_live_send_evil_info">😈 Push Evil Info to Phones</button>`);
          }
        } else if (game.phase === "day") {
          if (game.block_id) {
            btns.push(`<button class="btn-evil" data-host-act="gm_live_start_night" data-exec-block="1">⚖️ Execute ${esc(game.block_label)} &amp; Start Night ${game.night + 1}</button>`);
          }
          btns.push(`<button class="btn-primary" data-host-act="gm_live_start_night" data-exec-block="0">🌙 Start Night ${game.night + 1} (No Execution)</button>`);
        } else if (game.phase === "day_vote") {
          btns.push(`<button class="btn-ghost" data-host-act="gm_live_cancel_vote">✕ Cancel Active Vote</button>`);
        } else if (game.phase === "game_over") {
          btns.push(`<button class="btn-primary" data-host-act="play_again">▶ Play Again (Same Players)</button>`);
        }
      } else if (game.phase === "night_actions" || game.phase === "night_ravenkeeper") {
        btns.push(`<button class="btn-primary" data-host-act="gm_force_resolve_night">⚡ Force Resolve Night Now</button>`);
      } else if (game.phase === "night_results") {
        btns.push(`<button class="btn-primary" data-host-act="gm_force_dawn">☀ Advance to Day Now</button>`);
      } else if (game.phase === "day_vote") {
        btns.push(`<button class="btn-primary" data-host-act="gm_close_vote">🔨 Close &amp; Tally Vote</button>`);
        btns.push(`<button class="btn-blue" data-host-act="gm_extend_vote_timer">⏱ +15s Timer</button>`);
      } else if (game.phase === "day_discussion") {
        btns.push(`<button class="btn-primary" data-host-act="gm_end_day">🌙 End Day &amp; Execute Block</button>`);
        if (hasBots) btns.push(`<button class="btn-blue" data-host-act="demo_bot_nominate">🤖 Let a Bot Nominate</button>`);
      } else if (game.phase === "day_nominations") {
        btns.push(`<button class="btn-primary" data-host-act="gm_skip_day">🌙 Skip Day → Start Night</button>`);
        if (hasBots) btns.push(`<button class="btn-blue" data-host-act="demo_bot_nominate">🤖 Let Bots Nominate</button>`);
      } else if (game.phase === "day_trial") {
        btns.push(`<button class="btn-primary" data-host-act="gm_close_trial">🔨 Close Trial &amp; Tally</button>`);
        btns.push(`<button class="btn-blue" data-host-act="gm_extend_vote_timer">⏱ +15s Timer</button>`);
        btns.push(`<button class="btn-ghost" data-host-act="gm_skip_day">Cancel Trial → Start Night</button>`);
      } else if (game.phase === "game_over") {
        btns.push(`<button class="btn-primary" data-host-act="play_again">▶ Play Again (Same Players)</button>`);
      }
      return btns.join("");
    })) {
      $("hostPhaseButtons").querySelectorAll("[data-host-act]").forEach((b) => {
        b.addEventListener("click", () => {
          const payload = { type: b.dataset.hostAct };
          if (b.dataset.execBlock !== undefined) {
            payload.execute_block = b.dataset.execBlock === "1";
          }
          send(payload);
        });
      });
    }

    // Live Storyteller Specific Panels (Night Wake Order, Manual Vote, Event Logger & Log)
    renderLiveNightCard(isLive, game, gm);
    renderLiveVoteCard(isLive, game, gm);
    renderLiveLoggerAndLog(isLive, game, gm);

    // Grimoire & Players Table
    const revealSecrets = showGrimoire || game.phase === "game_over";
    $("toggleGrimoireBtn").textContent = showGrimoire ? "🙈 Hide Secret Roles" : "👁 Show Secret Roles";
    $("grimoireHiddenNote").classList.toggle("hidden", revealSecrets);

    const metaBox = $("hostGrimoireMeta");
    if (revealSecrets && gm) {
      metaBox.classList.remove("hidden");
      const metaKey = JSON.stringify([gm.bluffs, gm.red_herring_label, gm.good_twin_label, gm.lunatic_shown_as, gm.poisoned_label, gm.lovebirds]);
      memoHtml("hostGrimoireMeta", metaKey, () => {
        const metaParts = [];
        if (gm.bluffs?.length) {
          metaParts.push(`<div class="alert-banner alert-gold" style="margin:0;"><strong>Demon Bluffs:</strong> ${esc(gm.bluffs.join(", "))}</div>`);
        }
        if (gm.red_herring_label) {
          metaParts.push(`<div class="alert-banner alert-blue" style="margin:0;"><strong>Red Herring:</strong> ${esc(gm.red_herring_label)}</div>`);
        }
        if (gm.good_twin_label) {
          metaParts.push(`<div class="alert-banner alert-blue" style="margin:0;"><strong>Good Twin:</strong> ${esc(gm.good_twin_label)}</div>`);
        }
        if (gm.lunatic_shown_as) {
          metaParts.push(`<div class="alert-banner alert-crimson" style="margin:0;"><strong>Lunatic thinks they are:</strong> ${esc(gm.lunatic_shown_as)}</div>`);
        }
        if (gm.poisoned_label) {
          metaParts.push(`<div class="alert-banner alert-crimson" style="margin:0;"><strong>Currently Poisoned:</strong> ${esc(gm.poisoned_label)}</div>`);
        }
        if (gm.lovebirds?.length) {
          metaParts.push(`<div class="alert-banner alert-crimson" style="margin:0;"><strong>Lovebirds:</strong> ${esc(gm.lovebirds.join(" ♥ "))}</div>`);
        }
        return metaParts.join("");
      });
    } else {
      metaBox.classList.add("hidden");
    }

    const gmPlayers = gm?.players || game.players;
    const pListKey = `${isLive}:${revealSecrets}:${game.phase}:${expandedPlayerId}:${JSON.stringify(gmPlayers)}`;
    if (memoHtml("hostPlayerList", pListKey, () =>
      gmPlayers
        .map((p) => {
          const pendingBadge = p.pending ? `<span class="badge badge-gold">⏳ Waiting</span>` : "";
          const deadBadge = !p.alive
            ? `<span class="badge badge-dead">Dead</span>` + (isLive && p.has_ghost_vote ? ` <span class="badge badge-blue">👻</span>` : "")
            : `<span class="badge badge-good">Alive</span>`;
          let roleHtml = "";
          if (revealSecrets && p.role) {
            const teamCls = p.team === "Evil" || p.team === "Mafia" ? "badge-evil" : p.team === "Neutral" ? "badge-purple" : "badge-blue";
            const flags = p.flags?.length ? `<span class="small muted">(${esc(p.flags.join(" • "))})</span>` : "";
            roleHtml = `<span class="badge ${teamCls}">${esc(p.role)}</span> ${flags}`;
          }
          const actionBtns = [];
          if (isLive && game.phase !== "game_over") {
            if (game.phase === "night" && p.alive) {
              actionBtns.push(
                `<button class="btn-xs ${p.queued_death ? "btn-evil" : ""}" data-queue-death="${esc(p.id)}" title="Queue night death for Dawn">${p.queued_death ? "☠ Queued" : "☠ Night"}</button>`
              );
            }
            if ((game.phase === "day" || game.phase === "day_vote") && p.alive) {
              actionBtns.push(`<button class="btn-xs btn-evil" data-exec="${esc(p.id)}" title="Execute player">⚖️ Exec</button>`);
            }
            if (!p.alive) {
              actionBtns.push(
                `<button class="btn-xs ${p.has_ghost_vote ? "btn-blue" : ""}" data-ghost="${esc(p.id)}" title="Toggle ghost vote">${p.has_ghost_vote ? "👻 Spend" : "👻 Restore"}</button>`
              );
            }
            actionBtns.push(
              `<button class="btn-xs ${expandedPlayerId === p.id ? "btn-primary" : ""}" data-drawer="${esc(p.id)}" title="Reminder tokens &amp; role change">🏷</button>`
            );
          }
          actionBtns.push(`<button class="btn-xs" data-quick-whisper="${esc(p.id)}" title="Whisper this player">💬</button>`);
          if (game.phase !== "game_over") {
            actionBtns.push(
              p.alive
                ? `<button class="btn-xs btn-evil" data-kill="${esc(p.id)}">Kill</button>`
                : `<button class="btn-xs btn-good" data-revive="${esc(p.id)}">Revive</button>`
            );
          }

          let drawerHtml = "";
          if (isLive && expandedPlayerId === p.id && game.phase !== "game_over") {
            const pTokens = new Set(p.tokens || []);
            const presetBtns = (gm?.preset_tokens || [])
              .map(
                (tok) =>
                  `<button class="btn-xs ${pTokens.has(tok) ? "btn-primary" : ""}" data-tok-pid="${esc(p.id)}" data-tok="${esc(tok)}">${pTokens.has(tok) ? "✓ " : "+ "}${esc(tok)}</button>`
              )
              .join("");
            const customActive = (p.tokens || [])
              .filter((t) => !(gm?.preset_tokens || []).includes(t))
              .map(
                (tok) =>
                  `<button class="btn-xs btn-purple" data-tok-pid="${esc(p.id)}" data-tok="${esc(tok)}">✕ ${esc(tok)}</button>`
              )
              .join("");
            const roleOpts = (gm?.all_roles || [])
              .map((r) => `<option value="${esc(r)}" ${r === p.role ? "selected" : ""}>${esc(r)}</option>`)
              .join("");
            drawerHtml = `
              <div class="gm-drawer stack" style="gap:8px;">
                <div>
                  <div class="small muted" style="font-weight:800; margin-bottom:5px;">REMINDER TOKENS</div>
                  <div class="row-wrap" style="gap:5px;">${presetBtns}${customActive}</div>
                </div>
                <div class="row" style="gap:6px;">
                  <input type="text" class="custom-tok-input" data-custom-tok-for="${esc(p.id)}" maxlength="40" placeholder="Custom token (e.g. Virgin Used)..." style="padding:6px 10px; font-size:0.84rem;" />
                  <button class="btn-xs btn-blue" data-add-custom-tok="${esc(p.id)}">+ Add</button>
                </div>
                <div class="row" style="gap:6px;">
                  <select class="role-change-sel" data-role-sel="${esc(p.id)}" style="padding:6px 10px; font-size:0.84rem;">${roleOpts}</select>
                  <button class="btn-xs btn-primary" data-apply-role="${esc(p.id)}">Change Role</button>
                </div>
              </div>`;
          }

          return `
            <div class="gm-row-wrap">
              <div class="gm-row ${!p.alive ? "dead" : ""} ${p.pending ? "pending" : ""}">
                <div class="row-wrap">
                  <strong>#${p.seat} ${esc(p.name)}</strong>
                  ${deadBadge}
                  ${pendingBadge}
                  ${roleHtml}
                </div>
                <div class="row-wrap" style="gap:5px;">
                  ${actionBtns.join("")}
                </div>
              </div>
              ${drawerHtml}
            </div>`;
        })
        .join("")
    )) {
      const container = $("hostPlayerList");
      container.querySelectorAll("[data-kill]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_kill", target_id: b.dataset.kill }));
      });
      container.querySelectorAll("[data-revive]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_revive", target_id: b.dataset.revive }));
      });
      container.querySelectorAll("[data-queue-death]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_queue_death", target_id: b.dataset.queueDeath }));
      });
      container.querySelectorAll("[data-exec]").forEach((b) => {
        b.addEventListener("click", () => {
          if (confirm("Execute this player right now?")) {
            send({ type: "gm_live_execute", target_id: b.dataset.exec });
          }
        });
      });
      container.querySelectorAll("[data-ghost]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_toggle_ghost_vote", target_id: b.dataset.ghost }));
      });
      container.querySelectorAll("[data-drawer]").forEach((b) => {
        b.addEventListener("click", () => {
          expandedPlayerId = expandedPlayerId === b.dataset.drawer ? null : b.dataset.drawer;
          render();
        });
      });
      container.querySelectorAll("[data-tok]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_toggle_token", target_id: b.dataset.tokPid, token: b.dataset.tok }));
      });
      container.querySelectorAll("[data-add-custom-tok]").forEach((b) => {
        b.addEventListener("click", () => {
          const pid = b.dataset.addCustomTok;
          const inp = container.querySelector(`[data-custom-tok-for="${pid}"]`);
          const val = inp ? inp.value.trim() : "";
          if (!val) return;
          send({ type: "gm_live_toggle_token", target_id: pid, token: val });
        });
      });
      container.querySelectorAll("[data-apply-role]").forEach((b) => {
        b.addEventListener("click", () => {
          const pid = b.dataset.applyRole;
          const sel = container.querySelector(`[data-role-sel="${pid}"]`);
          if (!sel) return;
          send({ type: "gm_live_change_role", target_id: pid, role: sel.value, notify_player: true });
          showToast(`Updated role to ${sel.value}`, true);
        });
      });
      container.querySelectorAll("[data-quick-whisper]").forEach((b) => {
        b.addEventListener("click", () => {
          $("whisperSelect").value = b.dataset.quickWhisper;
          $("whisperInput").focus();
        });
      });
    }

    // Whisper dropdown (preserve selection)
    const sel = $("whisperSelect");
    const prevVal = sel.value;
    const selKey = JSON.stringify(game.players.map((p) => [p.id, p.seat, p.name, p.alive]));
    if (memoHtml("whisperSelect", selKey, () =>
      game.players
        .map((p) => `<option value="${esc(p.id)}">#${p.seat} ${esc(p.name)}${!p.alive ? " (Dead)" : ""}</option>`)
        .join("")
    )) {
      if (prevVal && game.players.some((p) => p.id === prevVal)) sel.value = prevVal;
    }

    // Public Log
    const logs = (game.public_log || []).slice().reverse();
    memoHtml("hostPublicLog", JSON.stringify(logs), () =>
      logs.length
        ? logs.map((l) => `<div class="log-item kind-${esc(l.kind)}">${mdBold(l.text)}</div>`).join("")
        : `<div class="muted small">No public events yet.</div>`
    );

    // Secret GM Decision Notes (for autonomous modes; Live GM has its own dedicated Chronological Log)
    const notes = gm?.storyteller_notes || [];
    $("hostNotesCard").classList.toggle("hidden", isLive || !(revealSecrets && notes.length));
    memoHtml("hostNotesList", JSON.stringify(notes), () =>
      notes.slice().reverse().map((n) => `<div class="log-item">${esc(n)}</div>`).join("")
    );

    // End / Override Buttons
    const endKey = `${game.game_type}:${game.phase === "game_over"}`;
    if (memoHtml("hostEndButtons", endKey, () => {
      const endBtns = [];
      if (game.phase !== "game_over") {
        if (info.isBotc) {
          endBtns.push(`<button class="btn-sm btn-good" data-win="Good">Declare Good Win</button>`);
          endBtns.push(`<button class="btn-sm btn-evil" data-win="Evil">Declare Evil Win</button>`);
        } else {
          endBtns.push(`<button class="btn-sm btn-good" data-win="Town">Declare Town Win</button>`);
          endBtns.push(`<button class="btn-sm btn-evil" data-win="Mafia">Declare Mafia Win</button>`);
        }
        endBtns.push(`<button class="btn-sm btn-ghost" id="hostAbortBtn">Abort to Lobby</button>`);
      } else {
        endBtns.push(`<button class="btn-sm btn-primary" id="hostPlayAgainBtn">Return to Lobby (Keep Players)</button>`);
      }
      endBtns.push(`<button class="btn-sm btn-evil" id="hostResetBtn">Reset Room &amp; New Code</button>`);
      return endBtns.join("");
    })) {
      $("hostEndButtons").querySelectorAll("[data-win]").forEach((b) => {
        b.addEventListener("click", () => {
          const reason = isLive
            ? prompt(`Optional win reason for ${b.dataset.win} (leave blank for default):`, "")
            : "";
          if (isLive && reason === null) return;
          if (!isLive && !confirm(`Declare ${b.dataset.win} as the winner and end the game?`)) return;
          send({ type: "gm_end_game", winner: b.dataset.win, reason: reason || undefined });
        });
      });
      if ($("hostAbortBtn")) {
        $("hostAbortBtn").addEventListener("click", () => {
          if (confirm("Abort current game and return everyone to the lobby?")) send({ type: "abort_game" });
        });
      }
      if ($("hostPlayAgainBtn")) {
        $("hostPlayAgainBtn").addEventListener("click", () => send({ type: "play_again" }));
      }
      if ($("hostResetBtn")) {
        $("hostResetBtn").addEventListener("click", () => {
          if (confirm("End everything, kick all players, and generate a brand-new 4-letter code?")) {
            send({ type: "reset_room" });
          }
        });
      }
    }
  }

  // ---- Live Storyteller Sub-Renderers ----
  function renderLiveNightCard(isLive, game, gm) {
    const card = $("hostLiveNightCard");
    if (!isLive || game.phase !== "night" || !gm) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const steps = gm.night_order || [];
    const doneCount = steps.filter((s) => s.done).length;
    $("hostLiveNightTitle").textContent = `🌙 Night ${game.night} Wake Order (In Person)`;
    $("hostLiveNightProgress").textContent = `${doneCount} / ${steps.length} done`;

    const key = `${game.night}:${JSON.stringify(steps)}`;
    if (memoHtml("hostLiveNightList", key, () => {
      if (!steps.length) {
        return `<div class="muted small">Nobody wakes on Night ${game.night}. Click "Wake Town" when ready!</div>`;
      }
      return steps
        .map((s, idx) => {
          const badges = [];
          if (!s.alive) badges.push(`<span class="badge badge-dead">Dead</span>`);
          if (s.is_drunk) badges.push(`<span class="badge badge-purple">Really Drunk</span>`);
          if (s.is_poisoned) badges.push(`<span class="badge badge-evil">Poisoned</span>`);
          if (s.queued_death) badges.push(`<span class="badge badge-evil">☠ Dying</span>`);

          const extraBtns = [];
          if (s.label === "Spy" && s.pid) {
            extraBtns.push(`<button class="btn-xs btn-blue" data-send-grim="${esc(s.pid)}">👁 Send Grimoire</button>`);
          }
          if (s.pid) {
            extraBtns.push(`<button class="btn-xs" data-wake-whisper="${esc(s.pid)}" title="Send private message to phone">💬</button>`);
          }
          return `
            <div class="wake-step ${s.done ? "done" : ""} ${!s.alive ? "dead-step" : ""}">
              <div class="row" style="justify-content:space-between; align-items:flex-start;">
                <div class="row-wrap" style="gap:6px;">
                  <button class="btn-xs ${s.done ? "btn-good" : ""}" data-wake-toggle="${esc(s.id)}">${s.done ? "✓ Done" : `${idx + 1}. Wake`}</button>
                  <strong>${esc(s.label)}</strong>
                  <span class="badge badge-gold">${esc(s.seat_label)}</span>
                  ${badges.join(" ")}
                </div>
                <div class="row" style="gap:4px;">${extraBtns.join("")}</div>
              </div>
              <div class="small soft" style="margin-top:5px;">${esc(s.hint)}</div>
            </div>`;
        })
        .join("");
    })) {
      const box = $("hostLiveNightList");
      box.querySelectorAll("[data-wake-toggle]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_toggle_wake", step_id: b.dataset.wakeToggle }));
      });
      box.querySelectorAll("[data-send-grim]").forEach((b) => {
        b.addEventListener("click", () => {
          send({ type: "gm_live_send_grimoire", target_id: b.dataset.sendGrim });
          showToast("Sent Grimoire snapshot to Spy's phone!", true);
        });
      });
      box.querySelectorAll("[data-wake-whisper]").forEach((b) => {
        b.addEventListener("click", () => {
          $("whisperSelect").value = b.dataset.wakeWhisper;
          $("whisperInput").focus();
        });
      });
    }
  }

  function renderLiveVoteCard(isLive, game, gm) {
    const card = $("hostLiveVoteCard");
    if (!isLive || (game.phase !== "day" && game.phase !== "day_vote") || !gm) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");

    if (game.phase === "day") {
      $("hostLiveVoteTitle").textContent = `⚖️ Day ${game.day} — Open Manual Vote`;
      $("hostLiveVoteBadge").textContent = `Needs ${game.votes_needed} votes`;
      const blockInfo = game.block_id
        ? `<div class="alert-banner alert-crimson" style="margin:0;">
             <div class="row-wrap" style="justify-content:space-between;">
               <span>⚖️ On Block: <strong>${esc(game.block_label)}</strong> (${game.block_votes} votes • need ${game.block_votes + 1} to replace)</span>
               <div class="row" style="gap:6px;">
                 <button class="btn-xs btn-evil" id="liveExecBlockBtn">⚖️ Execute Now</button>
                 <button class="btn-xs" id="liveClearBlockBtn">✕ Clear</button>
               </div>
             </div>
           </div>`
        : `<div class="alert-banner alert-gold" style="margin:0;">Nobody is on the block yet. Needs <strong>${game.votes_needed}</strong> votes.</div>`;

      const opts = game.players
        .map((p) => `<option value="${esc(p.id)}">#${p.seat} ${esc(p.name)}${!p.alive ? " (Dead)" : ""}</option>`)
        .join("");

      const key = `day:${game.day}:${game.block_id}:${game.block_votes}:${JSON.stringify(game.players.map((p) => [p.id, p.alive]))}`;
      if (memoHtml("hostLiveVoteBody", key, () => `
        ${blockInfo}
        <div class="row-wrap" style="gap:6px;">
          <div style="flex:1; min-width:140px;">
            <div class="small muted" style="font-weight:700; margin-bottom:4px;">NOMINATOR (OPTIONAL)</div>
            <select id="liveVoteNominator"><option value="">— Unspecified —</option>${opts}</select>
          </div>
          <div style="flex:1; min-width:140px;">
            <div class="small muted" style="font-weight:700; margin-bottom:4px;">NOMINEE</div>
            <select id="liveVoteNominee">${opts}</select>
          </div>
        </div>
        <button id="liveStartVoteBtn" class="btn-primary btn-full">⚖️ Open Manual Hand-Raise Vote</button>
      `)) {
        $("liveStartVoteBtn").addEventListener("click", () => {
          const nominee = $("liveVoteNominee").value;
          const nominator = $("liveVoteNominator").value || null;
          send({ type: "gm_live_start_vote", nominee_id: nominee, nominator_id: nominator });
        });
        if ($("liveExecBlockBtn")) {
          $("liveExecBlockBtn").addEventListener("click", () => send({ type: "gm_live_execute", target_id: game.block_id }));
        }
        if ($("liveClearBlockBtn")) {
          $("liveClearBlockBtn").addEventListener("click", () => send({ type: "gm_live_set_block", target_id: null, votes: 0 }));
        }
      }
      return;
    }

    // Active Manual Vote ("day_vote")
    const v = game.vote;
    $("hostLiveVoteTitle").textContent = `⚖️ Counting Hands: ${v.nominee_label}`;
    $("hostLiveVoteBadge").textContent = `${v.yes_count} / ${v.needed} needed`;
    const gmPlayers = gm.players || [];
    const key = `vote:${v.nominee_id}:${JSON.stringify(v.yes_ids)}:${JSON.stringify(gmPlayers.map((p) => [p.id, p.alive, p.can_vote]))}`;
    if (memoHtml("hostLiveVoteBody", key, () => {
      const voterBtns = gmPlayers
        .map((p) => {
          const raised = p.vote_yes;
          const disabled = !p.can_vote && !raised;
          const tag = !p.alive ? (p.has_ghost_vote ? " 👻" : " (No vote)") : "";
          return `<button class="pick-btn ${raised ? "selected" : ""} ${!p.alive ? "dead-seat" : ""}" data-manual-voter="${esc(p.id)}" ${disabled ? "disabled" : ""}>
            <span class="seat-num">Seat #${p.seat}${tag}</span>
            <span class="seat-name">${raised ? "✋ " : ""}${esc(p.name)}</span>
          </button>`;
        })
        .join("");
      return `
        <div class="alert-banner alert-gold" style="margin:0;">
          Nominated by <strong>${esc(v.nominator_label)}</strong> • Tap each player who raises their hand around the circle!
        </div>
        <div class="pick-grid">${voterBtns}</div>
        <div class="row" style="gap:8px; flex-wrap:wrap;">
          <input id="liveVoteOverride" type="text" inputmode="numeric" placeholder="Optional manual total (default: ${v.yes_count})" style="flex:1; min-width:160px; padding:8px 10px; font-size:0.9rem;" />
          <button id="liveFinishVoteBtn" class="btn-primary">🔨 Record Result (${v.yes_count} Votes)</button>
          <button id="liveCancelVoteBtn" class="btn-ghost btn-sm">Cancel</button>
        </div>
      `;
    })) {
      const body = $("hostLiveVoteBody");
      body.querySelectorAll("[data-manual-voter]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_toggle_vote", target_id: b.dataset.manualVoter }));
      });
      $("liveFinishVoteBtn").addEventListener("click", () => {
        const raw = $("liveVoteOverride").value.trim();
        const payload = { type: "gm_live_finish_vote" };
        if (raw !== "") {
          const parsed = parseInt(raw, 10);
          if (Number.isNaN(parsed) || parsed < 0) return showToast("Override total must be a non-negative number.");
          payload.override_votes = parsed;
        }
        send(payload);
      });
      $("liveCancelVoteBtn").addEventListener("click", () => send({ type: "gm_live_cancel_vote" }));
    }
  }

  function renderLiveLoggerAndLog(isLive, game, gm) {
    $("hostLiveLoggerCard").classList.toggle("hidden", !isLive || game.phase === "game_over");
    $("hostLiveLogCard").classList.toggle("hidden", !isLive);
    if (!isLive || !gm) return;

    // Populate optional Actor & Target dropdowns (preserving selection)
    const pKey = JSON.stringify(game.players.map((p) => [p.id, p.seat, p.name, p.alive]));
    const buildPlayerOpts = (placeholder) =>
      `<option value="">${placeholder}</option>` +
      game.players.map((p) => `<option value="${esc(p.id)}">#${p.seat} ${esc(p.name)}${!p.alive ? " (Dead)" : ""}</option>`).join("");

    const prevActor = $("liveLogActor").value;
    if (memoHtml("liveLogActor", pKey, () => buildPlayerOpts("Actor (optional)"))) {
      if (prevActor) $("liveLogActor").value = prevActor;
    }
    const prevTarget = $("liveLogTarget").value;
    if (memoHtml("liveLogTarget", pKey, () => buildPlayerOpts("Target (optional)"))) {
      if (prevTarget) $("liveLogTarget").value = prevTarget;
    }

    const entries = (gm.gm_log || []).slice().reverse();
    $("hostLiveLogCount").textContent = `${entries.length} entr${entries.length === 1 ? "y" : "ies"}`;
    if (memoHtml("hostLiveLogList", JSON.stringify(entries), () =>
      entries.length
        ? entries
            .map((e) => {
              const visBadge = e.visibility === "public"
                ? `<span class="badge badge-blue">Public</span>`
                : `<span class="badge badge-purple">Secret</span>`;
              const tagBadge = e.tag ? `<span class="badge badge-gold">${esc(e.tag)}</span>` : "";
              return `
                <div class="log-item kind-${esc(e.kind)}" style="display:flex; justify-content:space-between; align-items:flex-start; gap:8px;">
                  <div>
                    <div class="row-wrap" style="gap:4px; margin-bottom:3px;">
                      <span class="small muted" style="font-weight:800;">[N${e.night}/D${e.day}]</span>
                      ${visBadge} ${tagBadge}
                    </div>
                    <div>${mdBold(e.text)}</div>
                  </div>
                  <button class="btn-xs btn-ghost" data-del-log="${e.id}" title="Delete entry" style="min-height:24px; padding:2px 6px;">✕</button>
                </div>`;
            })
            .join("")
        : `<div class="muted small">No Storyteller log entries yet.</div>`
    )) {
      $("hostLiveLogList").querySelectorAll("[data-del-log]").forEach((b) => {
        b.addEventListener("click", () => send({ type: "gm_live_delete_log", log_id: parseInt(b.dataset.delLog, 10) }));
      });
    }
  }

  connect();
})();
