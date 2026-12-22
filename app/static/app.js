const TOKEN_KEY = "kwisatz_token";
let activeConversationId = null;
let ws = null;

function getToken() {
  return localStorage.getItem(TOKEN_KEY) || "";
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, { ...options, headers });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    const detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
    throw new Error(detail || `HTTP ${resp.status}`);
  }
  return resp.status === 204 ? null : resp.json();
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text ?? "";
  // innerHTML não escapa aspas, e o texto também vai dentro de atributos
  return div.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

async function loadConversations() {
  const select = document.getElementById("conversation-select");
  const list = await api("/api/v1/conversations");
  if (list.length === 0) {
    const created = await api("/api/v1/conversations", {
      method: "POST",
      body: JSON.stringify({ title: "Conversa inicial" }),
    });
    list.push(created);
  }
  if (!activeConversationId || !list.some((c) => c.id === activeConversationId)) {
    activeConversationId = list[0].id;
  }
  select.innerHTML = list
    .map((c) => `<option value="${c.id}" ${c.id === activeConversationId ? "selected" : ""}>${escapeHtml(c.title)}</option>`)
    .join("");
  await loadMessages();
}

async function loadMessages() {
  if (!activeConversationId) return;
  const box = document.getElementById("messages-list");
  const msgs = await api(`/api/v1/conversations/${activeConversationId}/messages`);
  box.innerHTML = msgs
    .map(
      (m) => `
      <div class="msg ${escapeHtml(m.role)}">
        <div>${escapeHtml(m.content)}</div>
        <div class="meta">${escapeHtml(m.role)}${m.model ? " · " + escapeHtml(m.model) : ""}</div>
      </div>`
    )
    .join("");
  box.scrollTop = box.scrollHeight;
}

async function loadTasks() {
  const box = document.getElementById("tasks-list");
  const tasks = await api("/api/v1/tasks");
  if (tasks.length === 0) {
    box.innerHTML = `<div class="card small">Nenhuma tarefa criada ainda.</div>`;
    return;
  }
  box.innerHTML = tasks
    .map((t) => {
      const canPause = t.status === "queued" || t.status === "running";
      const canResume = t.status === "paused";
      const canApprove = t.status === "waiting_approval";
      const canCancel = t.status !== "completed" && t.status !== "cancelled";
      const summary = t.result_json?.summary || "";
      const source = t.result_json?.source_url || "";
      return `
      <div class="card">
        <div class="card-head">
          <strong>${escapeHtml(t.title)}</strong>
          <span class="badge">${escapeHtml(t.status)}</span>
        </div>
        <div class="small">Tipo: ${escapeHtml(t.type)} · Tentativas: ${t.attempts}/${t.max_attempts}</div>
        ${t.result_json?.progress ? `<div class="small">Andamento: ${escapeHtml(t.result_json.progress)}</div>` : ""}
        ${summary ? `<div><span style="white-space:pre-wrap;overflow-wrap:anywhere">${escapeHtml(summary)}</span></div>` : ""}
        ${Object.keys(t.result_json?.files || {})
          .map((name) => `<button class="secondary" data-task="${t.id}" data-file="${escapeHtml(name)}" onclick="downloadFile(this)">Baixar ${escapeHtml(name)}</button>`)
          .join("")}
        ${source ? `<div class="small">Fonte: ${escapeHtml(source)}</div>` : ""}
        ${t.error ? `<div class="small badge err">Erro: ${escapeHtml(t.error)}</div>` : ""}
        <div class="actions">
          ${canPause ? `<button class="secondary" onclick="taskAction('${t.id}','pause')">Pausar</button>` : ""}
          ${canResume ? `<button onclick="taskAction('${t.id}','resume')">Retomar</button>` : ""}
          ${canApprove ? `<button onclick="taskAction('${t.id}','approve')">${t.type === "codigo" ? "Aprovar, testar e aplicar" : "Aprovar estratégias"}</button>` : ""}
          ${t.result_json?.backup ? `<button class="secondary" onclick="taskAction('${t.id}','rollback')">Reverter código</button>` : ""}
          ${canCancel ? `<button class="danger" onclick="taskAction('${t.id}','cancel')">Cancelar</button>` : ""}
        </div>
      </div>`;
    })
    .join("");
}

async function downloadFile(button) {
  const task = await api(`/api/v1/tasks/${button.dataset.task}`);
  const link = document.createElement("a");
  // sempre texto puro: um .html gerado pelo modelo não pode abrir na origem do app
  link.href = URL.createObjectURL(new Blob([task.result_json.files[button.dataset.file]], { type: "text/plain" }));
  link.download = button.dataset.file;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function loadModels() {
  const data = await api("/api/v1/models");
  const lines = data.providers.map(
    (p) => `${p.name}: ${p.model}${p.cooling ? " (falhou há pouco)" : ""}`
  );
  for (const [model, s] of Object.entries(data.stats)) {
    lines.push(`${model} — ${s.calls} chamadas, ${s.failures} falhas, média ${s.avg_ms ?? "-"} ms, custo ${s.cost_usd == null ? "não informado" : "US$ " + s.cost_usd.toFixed(4)}`);
  }
  document.getElementById("models-list").innerHTML = lines.map((l) => `<div>${escapeHtml(l)}</div>`).join("");
}

async function loadLogs() {
  const box = document.getElementById("logs-list");
  const logs = await api("/api/v1/logs?limit=50");
  if (logs.length === 0) {
    box.innerHTML = `<div class="card small">Nenhum log registrado ainda.</div>`;
    return;
  }
  box.innerHTML = logs
    .map(
      (l) => `
      <div class="card">
        <div class="card-head">
          <strong>${escapeHtml(l.action)}</strong>
          <span class="badge ${l.status === "completed" ? "ok" : l.status === "failed" ? "err" : "warn"}">${escapeHtml(l.status)}</span>
        </div>
        <div class="small">
          ID: ${escapeHtml(l.id)} · Modelo: ${escapeHtml(l.model || "-")} ·
          Duração: ${l.duration_ms}ms · Custo: ${l.cost_usd ?? "-"} ·
          Tentativas: ${l.attempts} · Verificado: ${l.verified ? "sim" : "não"}
        </div>
        ${l.error ? `<div class="small">Erro: ${escapeHtml(l.error)}</div>` : ""}
      </div>`
    )
    .join("");
}

async function loadMemories() {
  const box = document.getElementById("memories-list");
  const memories = await api("/api/v1/memories");
  if (memories.length === 0) {
    box.innerHTML = `<div class="card small">Nenhuma memória salva ainda. Use esta aba ou digite /lembrar no chat.</div>`;
    return;
  }
  box.innerHTML = memories
    .map(
      (m) => `
      <div class="card">
        <div class="card-head">
          <span class="badge">${escapeHtml(m.kind)}</span>
          <span class="actions">
            <button class="secondary" onclick="editMemory('${m.id}')">Corrigir</button>
            <button class="danger" onclick="removeMemory('${m.id}')">Excluir</button>
          </span>
        </div>
        <div id="mem-${m.id}">${escapeHtml(m.content)}</div>
        <div class="small">${m.tags_json.includes("inferido") ? "Inferido pelo agente · " : ""}Importância: ${m.importance}</div>
      </div>`
    )
    .join("");
}

window.editMemory = async (id) => {
  const content = prompt("Corrigir memória:", document.getElementById(`mem-${id}`).textContent);
  if (!content?.trim()) return;
  try {
    await api(`/api/v1/memories/${id}`, { method: "PATCH", body: JSON.stringify({ content }) });
    await loadMemories();
  } catch (err) {
    alert(err.message);
  }
};

window.removeMemory = async (id) => {
  try {
    await api(`/api/v1/memories/${id}`, { method: "DELETE" });
    await loadMemories();
  } catch (err) {
    alert(err.message);
  }
};

window.taskAction = async (id, action) => {
  try {
    await api(`/api/v1/tasks/${id}/${action}`, { method: "POST" });
    await refreshAll();
  } catch (err) {
    alert(err.message);
  }
};

async function refreshAll() {
  if (!getToken()) return;
  try {
    await Promise.all([loadConversations(), loadTasks(), loadMemories(), loadLogs(), loadModels()]);
  } catch (err) {
    console.error(err);
  }
}

function connectWs() {
  if (ws) {
    ws.onclose = null;
    ws.close();
  }
  const token = getToken();
  const statusEl = document.getElementById("ws-status");
  if (!token) {
    statusEl.textContent = "sem token";
    return;
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${location.host}/ws/v1/events`);
  ws.onopen = () => {
    ws.send(token);
    statusEl.textContent = "conectado";
    statusEl.className = "badge ok";
  };
  ws.onmessage = () => {
    loadTasks().catch(() => {});
    loadLogs().catch(() => {});
    statusEl.textContent = "conectado";
    statusEl.className = "badge ok";
  };
  ws.onclose = () => {
    statusEl.textContent = "desconectado";
    statusEl.className = "badge warn";
    setTimeout(connectWs, 5000);
  };
}

document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
  });
});

// o KWISATZ.exe abre a janela com #token=..., para não precisar digitar
const urlToken = new URLSearchParams(location.hash.slice(1)).get("token");
if (urlToken) {
  localStorage.setItem(TOKEN_KEY, urlToken);
  history.replaceState(null, "", location.pathname);
}
document.getElementById("token-input").value = getToken();
document.getElementById("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  localStorage.setItem(TOKEN_KEY, document.getElementById("token-input").value.trim());
  try {
    await api("/api/v1/conversations");
  } catch (err) {
    alert(`Não conectou: ${err.message}`);
    return;
  }
  connectWs();
  await refreshAll();
});

document.getElementById("conversation-select").addEventListener("change", async (e) => {
  activeConversationId = e.target.value;
  await loadMessages();
});

document.getElementById("new-conversation-btn").addEventListener("click", async () => {
  const title = prompt("Título da conversa:", "Nova conversa");
  if (!title) return;
  const created = await api("/api/v1/conversations", {
    method: "POST",
    body: JSON.stringify({ title }),
  });
  activeConversationId = created.id;
  await loadConversations();
});

document.getElementById("delete-conversation-btn").addEventListener("click", async () => {
  if (!activeConversationId || !confirm("Excluir esta conversa e suas mensagens?")) return;
  try {
    await api(`/api/v1/conversations/${activeConversationId}`, { method: "DELETE" });
    activeConversationId = null;
    await refreshAll();
  } catch (err) {
    alert(`Erro ao excluir: ${err.message}`);
  }
});

// escreve a resposta na tela conforme chega: uma linha JSON por pedaço
async function streamReply(content, target) {
  const resp = await fetch(`/api/v1/conversations/${activeConversationId}/stream`, {
    method: "POST",
    headers: { Authorization: `Bearer ${getToken()}`, "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({}));
    throw new Error(typeof err.detail === "string" ? err.detail : `HTTP ${resp.status}`);
  }
  const reader = resp.body.pipeThrough(new TextDecoderStream()).getReader();
  const box = document.getElementById("messages-list");
  let buffer = "";
  let answer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    const lines = (buffer + value).split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      const event = JSON.parse(line);
      if (event.error) throw new Error(event.error);
      answer += event.text;
      target.textContent = answer;
      box.scrollTop = box.scrollHeight;
    }
  }
}

document.getElementById("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("chat-input");
  const content = input.value.trim();
  if (!content || !activeConversationId) return;
  const button = e.target.querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  input.value = "";
  const box = document.getElementById("messages-list");
  box.insertAdjacentHTML(
    "beforeend",
    `<div class="msg user">${escapeHtml(content)}</div><div class="msg assistant">Pensando… (modelo local pode demorar)</div>`
  );
  box.scrollTop = box.scrollHeight;
  try {
    await streamReply(content, box.lastElementChild);
  } catch (err) {
    input.value = content;
    alert(`Erro no chat: ${err.message}`);
  } finally {
    button.disabled = false;
    await refreshAll();
  }
});

document.getElementById("chat-input").addEventListener("keydown", (e) => {
  // Enter envia no computador; no celular continua quebrando linha
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && matchMedia("(pointer: fine)").matches) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
});

document.getElementById("task-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("task-topic");
  const topic = input.value.trim();
  const kind = document.getElementById("task-type").value;
  if (!topic && kind !== "evolve") return;
  input.value = "";
  try {
    await api("/api/v1/tasks", {
      method: "POST",
      body: JSON.stringify({
        type: kind,
        title: `${{ agent: "Agente", evolve: "Evolução", codigo: "Código", research_topic: "Pesquisar" }[kind]}: ${topic || "desempenho"}`.slice(0, 240),
        payload: { topic, goal: topic },
      }),
    });
    await loadTasks();
    await loadLogs();
  } catch (err) {
    alert(`Erro ao criar tarefa: ${err.message}`);
  }
});

document.getElementById("memory-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const kind = document.getElementById("memory-kind").value;
  const input = document.getElementById("memory-content");
  const content = input.value.trim();
  if (!content) return;
  input.value = "";
  try {
    await api("/api/v1/memories", {
      method: "POST",
      body: JSON.stringify({ kind, content, importance: 0.8 }),
    });
    await loadMemories();
  } catch (err) {
    alert(`Erro ao salvar memória: ${err.message}`);
  }
});

document.getElementById("export-btn").addEventListener("click", async () => {
  try {
    const data = await api("/api/v1/export");
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `kwisatz-export-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    alert(`Erro ao exportar: ${err.message}`);
  }
});

document.getElementById("refresh-logs-btn").addEventListener("click", () => loadLogs());

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

if (getToken()) {
  connectWs();
  refreshAll();
}
