"use strict";

const $ = (selector) => document.querySelector(selector);
const dialog = $("#dialog");
const body = $("#dialog-body");
const states = { new: "Envelope lacrado", locked: "Conteúdo já acessado e protegido por PIN", open: "Conteúdo já acessado e desprotegido" };
const siteRoot = new URL(document.documentElement.dataset.root, location.origin);
const pagePath = location.pathname.slice(siteRoot.pathname.length).replace(/\/$/, "");
const pageOwner = pagePath === "index.html" ? "" : pagePath;
let group = null;
let token = "";
let view = "";
let setupId = crypto.randomUUID();
let rosterVersion = 0;
let homeVersion = 0;

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}

async function requestApi(path, { data, authorization, method } = {}) {
  const headers = {};
  if (data !== undefined) headers["Content-Type"] = "application/json";
  if (authorization) headers.Authorization = authorization;
  let response;
  try {
    response = await fetch((window.AMIGO_API || "") + "/api" + path, {
      method: method || (data === undefined ? "GET" : "POST"),
      headers, body: data === undefined ? undefined : JSON.stringify(data),
      cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer"
    });
  } catch {
    throw new Error("Não foi possível conectar. Confira sua conexão e tente novamente.");
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const err = new Error(result.detail || "O serviço está indisponível. Tente novamente.");
    err.status = response.status;
    throw err;
  }
  return result;
}

function api(path, options) {
  return requestApi("/groups" + path, options);
}

function clearDialog() {
  if (dialog.open) dialog.close();
  body.replaceChildren();
}

function modal(html) {
  body.innerHTML = html;
  if (!dialog.open) dialog.showModal();
  const focus = body.querySelector("input:not([type=radio]), button");
  if (focus) focus.focus({ preventScroll: true });
}

function showError(form, message) {
  const p = form.querySelector(".error");
  p.textContent = message;
  p.hidden = !message;
}

function display(viewName) {
  view = viewName;
  for (const section of ["home", "admin", "roster"]) {
    $("#" + section).hidden = section !== view;
  }
}

function closeModal() {
  clearDialog();
  if (view === "roster") refreshRoster();
}

$("#close-dialog").onclick = closeModal;
dialog.addEventListener("cancel", event => { event.preventDefault(); closeModal(); });

function route() {
  clearDialog();
  const hash = location.hash;
  if (hash === "#grupo" && group && token) {
    display("roster");
    $("#roster-title").textContent = group.name;
    refreshRoster();
  } else {
    group = null;
    token = "";
    $("#members").replaceChildren();
    $("#roster-title").textContent = "";
    if (hash === "#administrador") {
      display("admin");
      enterPanel();
    } else {
      $("#setup").reset();
      showError($("#setup"), "");
      display("home");
      loadGroups();
      if (hash === "#grupos") $("#grupos").scrollIntoView();
    }
  }
  if (hash !== "#grupos") window.scrollTo(0, 0);
}

function emptyBox(title, message) {
  return '<div class="empty"><span class="avatar" aria-hidden="true">✉</span><div><strong>' +
    escapeHtml(title) + '</strong><p>' + escapeHtml(message) + '</p></div></div>';
}

function groupLabel(group) {
  if (!group.event_date) return group.name;
  const [year, month, day] = group.event_date.split("-");
  return group.name + " (" + day + "/" + month + "/" + year + ")";
}





const envelopeShapes = {
  new: '<rect x="3" y="7" width="26" height="19" rx="3"/><path d="m4 9 12 9 12-9"/>',
  open: '<path d="M3 13 15 4a1.7 1.7 0 0 1 2 0l12 9v12a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3z"/>' +
    '<path d="M8 16v-5h16v5M3 13l13 9 13-9"/>',
  locked: '<path d="M28.2 11.2c.67.5 1.07 1.3 1.07 2.13v13.34A2.67 2.67 0 0 1 26.6 29.33H5.4a2.67 2.67 0 0 1-2.67-2.66V13.33c0-.84.4-1.62 1.07-2.13l10.67-8a2.67 2.67 0 0 1 3.2 0l10.53 8Z" />  <path d="M29.27 13.33 17.3 20.93a2.6 2.6 0 0 1-2.6 0L2.73 13.33" />  <rect x="12" y="10" width="8" height="6" rx="1.5" fill="white" />  <path d="M14 10v-2a2 2 0 0 1 4 0v2" />'
};

function envelopeIcon(state) {
  return '<svg viewBox="0 0 32 32" width="30" height="30" fill="none" stroke="currentColor" ' +
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false">' +
    envelopeShapes[state] + '</svg>';
}

function listButton(name, state) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "row";
  const badge = state ? envelopeIcon(state) : escapeHtml(Array.from(name.trim())[0].toLocaleUpperCase("pt-BR"));
  button.innerHTML = '<span aria-hidden="true" class="avatar ' + (state ? "state-" + state : "") +
    '">' + badge + '</span><span class="member-text"><strong>' + escapeHtml(name) +
    '</strong>' + (state ? '<span class="status">' + states[state] + '</span>' : "") +
    '</span><span class="chevron" aria-hidden="true">›</span>';
  return button;
}

async function loadGroups() {
  const version = ++homeVersion;
  const container = $("#groups");
  try {
    const page = pageOwner ? await requestApi("/pages/" + encodeURIComponent(pageOwner)) : null;
    const groups = page ? page.groups : await api("");
    if (version !== homeVersion || view !== "home") return;
    if (page) $("#group-heading").textContent = "Grupos de " + page.display_name;
    container.className = "rows";
    container.replaceChildren();
    if (!groups.length) {
      container.innerHTML = emptyBox("Nenhum grupo disponível", "Os grupos aparecem aqui assim que o organizador finaliza o sorteio.");
    }
    for (const item of groups) {
      const button = listButton(groupLabel(item));
      button.onclick = () => joinDialog(item);
      container.append(button);
    }
  } catch (err) {
    if (version !== homeVersion || view !== "home") return;
    if (err.status === 404) {
      container.innerHTML = emptyBox("Organizador não encontrado", "Confira o endereço compartilhado.");
      return;
    }
    container.innerHTML = emptyBox("Não foi possível carregar os grupos", err.message) +
      '<button class="button" type="button">Tentar novamente</button>';
    container.querySelector("button").onclick = loadGroups;
  }
}

const errorSlot = '<p class="error" role="alert" hidden></p>';

function joinDialog(item, message = "") {
  modal('<h2 id="dialog-title">' + escapeHtml(item.name) + '</h2><p>' +
    escapeHtml(message || "Digite o código compartilhado pelo administrador para ver os participantes.") +
    '</p><form><label>Código do grupo<input name="code" type="password" required maxlength="128" autocomplete="off"></label>' +
    errorSlot + '<button class="button primary">Entrar no grupo →</button></form>');
  const form = body.querySelector("form");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      const result = await api("/" + item.id + "/join", { data: { passcode: form.elements.code.value } });
      if (!form.isConnected) return;
      group = item;
      token = result.token;
      clearDialog();
      if (location.hash === "#grupo") route();
      else location.hash = "grupo";
    } catch (err) {
      if (form.isConnected) showError(form, err.message);
    } finally { button.disabled = false; }
  };
}

async function refreshRoster() {
  const version = ++rosterVersion;
  const current = group;
  if (!current || !token) return;
  try {
    const players = await api("/" + current.id + "/players", { authorization: "Bearer " + token });
    if (group !== current || view !== "roster" || version !== rosterVersion) return;
    const container = $("#members");
    container.replaceChildren();
    for (const player of players) {
      const button = listButton(player.name, player.state);
      button.onclick = () => participantDialog(player);
      container.append(button);
    }
  } catch (err) {
    if (group !== current || view !== "roster" || version !== rosterVersion) return;
    $("#members").replaceChildren();
    if (err.status === 401) expireSession(current);
    else {
      $("#members").innerHTML = emptyBox("Não foi possível carregar os nomes", err.message) +
        '<button class="button" type="button">Tentar novamente</button>';
      $("#members button").onclick = refreshRoster;
    }
  }
}

function expireSession(item) {
  clearDialog();
  token = "";
  group = null;
  history.replaceState(null, "", "#inicio");
  route();
  joinDialog(item, "Sua sessão terminou. Digite o código para entrar novamente.");
}

const pinInput = '<label id="pin-field">PIN de 6 dígitos<input name="pin" type="password" inputmode="numeric" pattern="[0-9]{6}" minlength="6" maxlength="6" required autocomplete="off"></label>';

function participantDialog(player, addingPin = false) {
  const isNew = player.state === "new";
  const firstOptions = '<label class="check"><input type="checkbox" required>Este é o meu nome</label>' +
    '<fieldset><legend>Como deseja abrir?</legend><label class="choice"><input type="radio" name="mode" value="protect" checked>Criar PIN de 6 dígitos</label>' +
    '<label class="choice"><input type="radio" name="mode" value="open">Continuar sem PIN</label></fieldset>';
  let intro, fields = "", submitLabel = "Revelar amigo secreto →";
  if (addingPin) {
    intro = "Crie um PIN de seis dígitos para proteger as próximas consultas a este envelope.";
    fields = pinInput;
    submitLabel = "Salvar PIN";
  } else if (isNew) {
    intro = "O evelope ficará permanentemente marcado como aberto. Crie uma senha (PIN) para proteger as próximas consultas ou deixe o resultado aberto a todos do grupo. Não há como recuperar senhas esquecidas.";
    fields = firstOptions + pinInput;
  } else if (player.state === "locked") {
    intro = "Digite a senha criada para consultar novamente o resultado do sorteio.";
    fields = pinInput;
  } else {
    intro = "Este envelope foi aberto e não foi definido um PIN.";
  }
  const offerPin = player.state === "open" && !addingPin;
  modal('<h2 id="dialog-title">' + escapeHtml(player.name) + '</h2><p>' + intro + '</p><form>' +
    fields + errorSlot + '<button type="submit" class="button primary">' + submitLabel + '</button>' +
    (offerPin ? '<button type="button" class="button" data-add-pin>Proteger este envelope com uma senha</button>' : "") +
    '</form>');
  const form = body.querySelector("form");
  if (offerPin) form.querySelector("[data-add-pin]").onclick = () => participantDialog(player, true);
  if (isNew) form.onchange = () => {
    const protect = form.elements.mode.value === "protect";
    form.querySelector("#pin-field").hidden = !protect;
    form.elements.pin.disabled = !protect;
    if (!protect) form.elements.pin.value = "";
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    const current = group;
    const path = "/" + current.id + "/players/" + player.id;
    const data = addingPin ? {} : { action: isNew ? form.elements.mode.value : "reopen" };
    if (form.elements.pin && !form.elements.pin.disabled) data.pin = form.elements.pin.value;
    if (offerPin) form.querySelector("[data-add-pin]").disabled = true;
    try {
      const result = await api(path + (addingPin ? "/pin" : "/reveal"),
        { data, authorization: "Bearer " + token });
      if (!form.isConnected || group !== current) return;
      if (addingPin) {
        closeModal();
        return;
      }
      if (document.hidden) return;
      modal('<h2 id="dialog-title">Você tirou…</h2><div class="reveal"><span aria-hidden="true">✷</span><strong>' +
        escapeHtml(result.recipient) + '</strong></div><button class="button primary full">Ocultar e voltar</button>');
      body.querySelector("button").onclick = closeModal;
    } catch (err) {
      if (!form.isConnected || group !== current) return;
      if (err.status === 401) expireSession(current);
      else if (err.status === 409 || (offerPin && err.status === 403)) {
        const message = err.status === 409 ? err.message : "Este envelope agora exige um PIN.";
        modal('<h2 id="dialog-title">Nome atualizado</h2><p>' + escapeHtml(message) +
          '</p><button class="button primary full">Voltar à lista</button>');
        body.querySelector("button").onclick = closeModal;
      } else showError(form, err.message);
    } finally {
      button.disabled = false;
      if (offerPin) form.querySelector("[data-add-pin]").disabled = false;
    }
  };
}

$("#setup").onsubmit = async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = form.elements;
  const players = fields.players.value.split(/\r?\n/).map(n => n.trim()).filter(Boolean);
  if (players.length < 2 || players.length > 49) {
    showError(form, "Informe de 2 a 49 participantes."); return;
  }
  const normalized = players.map(n => n.normalize("NFC").replace(/\s+/g, " ").toLocaleLowerCase("pt-BR"));
  if (new Set(normalized).size !== players.length) {
    showError(form, "Há nomes repetidos. Use um sobrenome ou apelido."); return;
  }
  showError(form, "");
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const result = await panelRequest("/groups", { data: {
      request_id: setupId, group: fields.group.value, event_date: fields.event_date.value || null, passcode: fields.passcode.value, players
    } });
    setupId = crypto.randomUUID();
    form.reset();
    if (view !== "admin") return;
    $("#new-group").open = false;
    await refreshPanel();
    $("#panel-message").textContent = "Sorteio pronto! Compartilhe sua página e o código do grupo " + result.name + ".";
  } catch (err) { showError(form, err.message); }
  finally { button.disabled = false; }
};

window.addEventListener("hashchange", route);
window.addEventListener("pagehide", () => { clearDialog(); token = ""; group = null; $("#members").replaceChildren(); });
window.addEventListener("pageshow", event => { if (event.persisted) route(); });
document.addEventListener("visibilitychange", () => {
  if (document.hidden && body.querySelector(".reveal")) clearDialog();
  if (!document.hidden && view === "roster") refreshRoster();
  if (!document.hidden && view === "home") loadGroups();
});
window.addEventListener("DOMContentLoaded", route);
