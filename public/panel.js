"use strict";

let managerToken = "";
let dashboard = null;
let panelVersion = 0;

function publicLink(login) {
  return new URL(login === "admin" ? "" : login, siteRoot).href;
}

function signedOut(message = "") {
  ++panelVersion;
  managerToken = "";
  dashboard = null;
  clearDialog();
  for (const form of $("#admin").querySelectorAll("form")) {
    form.reset();
    showError(form, "");
  }
  $("#my-groups").replaceChildren();
  $("#accounts").replaceChildren();
  $("#management").hidden = true;
  $("#signin").hidden = false;
  $("#login-form").elements.login.value = pageOwner || "admin";
  $("#panel-message").textContent = "";
  if (message) showError($("#login-form"), message);
}

async function panelRequest(path, options = {}) {
  const auth = managerToken;
  try {
    return await requestApi(path, { ...options, authorization: "Bearer " + auth });
  } catch (err) {
    if (err.status === 401 && auth === managerToken) signedOut(err.message);
    throw err;
  }
}

async function enterPanel() {
  if (!managerToken) return signedOut();
  try {
    await refreshPanel();
  } catch (err) {
    if (managerToken) $("#panel-message").textContent = err.message;
  }
}

function action(label, callback, danger = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button" + (danger ? " danger" : "");
  button.textContent = label;
  button.onclick = callback;
  return button;
}

function share(login) {
  const address = publicLink(login);
  modal('<h2 id="dialog-title">Compartilhar página</h2><p>Envie este endereço aos participantes.</p>' +
    '<label>Link público<input readonly></label><p role="status"></p><div class="actions"></div>');
  const field = body.querySelector("input");
  field.value = address;
  const status = body.querySelector('[role="status"]');
  const copy = action("Copiar link", async () => {
    try {
      await navigator.clipboard.writeText(address);
      status.textContent = "Link copiado.";
    } catch {
      field.select();
      status.textContent = "Selecione e copie o endereço acima.";
    }
  });
  body.querySelector(".actions").append(copy);
  return copy;
}

function bindForm(form, handler) {
  form.onsubmit = async event => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    showError(form, "");
    try {
      await handler(new FormData(form));
    } catch (err) {
      if (form.isConnected) showError(form, err.message);
    } finally { button.disabled = false; }
  };
}

function confirmAction(title, content, label, perform) {
  modal('<h2 id="dialog-title">' + title + '</h2><form>' + content + errorSlot +
    '<button class="button primary">' + label + '</button></form>');
  bindForm(body.querySelector("form"), async fields => {
    try {
      await perform(fields);
    } catch (err) {
      if (err.status !== 409) throw err;
      await refreshPanel();
      modal('<h2 id="dialog-title">Ação não concluída</h2><p>' + escapeHtml(err.message) +
        '</p><button class="button primary full">Voltar ao painel</button>');
      body.querySelector("button").onclick = clearDialog;
      return;
    }
    clearDialog();
    await enterPanel();
  });
}

function groupRow(group, accounts) {
  const row = document.createElement("div");
  row.className = "manage-row";
  const title = document.createElement("strong");
  title.textContent = groupLabel(group);
  const actions = document.createElement("div");
  actions.className = "actions";
  row.append(title, actions);
  if (accounts.length > 1) {
    actions.append(action("Transferir", () => {
      const options = accounts.filter(a => a.id !== group.owner_id)
        .map(a => '<option value="' + escapeHtml(a.id) + '">' + escapeHtml(a.login) + '</option>').join("");
      confirmAction("Transferir grupo", '<p>' + escapeHtml(group.name) + '</p>' +
        '<label>Novo proprietário<select name="destination">' + options + '</select></label>',
        "Confirmar transferência", fields => panelRequest("/panel/groups/" + group.id + "/transfer", {
          data: { owner: group.owner_id, destination: fields.get("destination") }
        }));
    }));
  }
  if (group.owner_id === dashboard.id) {
    actions.append(action("Editar data", () => confirmAction("Editar data do evento",
      '<p>' + escapeHtml(group.name) + '</p><label>Data do evento (opcional)<input type="date" name="event_date" max="9999-12-31" value="' +
      escapeHtml(group.event_date || "") + '"></label><small>Deixe em branco para remover a data.</small>',
      "Salvar data", fields => panelRequest("/panel/groups/" + group.id + "/date", {
        data: { event_date: fields.get("event_date") || null }
      }))));
    actions.append(action("Excluir grupo", () => confirmAction("Excluir grupo",
      '<p>O sorteio de <strong>' + escapeHtml(group.name) + '</strong> e seus PINs serão apagados.</p>' +
      '<label>Digite o nome do grupo para confirmar<input name="name" required autocomplete="off"></label>',
      "Confirmar exclusão", fields => panelRequest("/panel/groups/" + group.id + "/delete", {
        data: { name: fields.get("name") }
      })), true));
  }
  return row;
}

function accountCard(account, groups, accounts) {
  const card = document.createElement("details");
  const heading = document.createElement("summary");
  heading.textContent = account.login + " · " + groups.length + (groups.length === 1 ? " grupo" : " grupos");
  card.append(heading, action("Copiar link", () => share(account.login).click()));
  for (const group of groups) card.append(groupRow(group, accounts));
  card.append(action("Excluir conta", () => {
    const list = groups.length ? "<ul>" + groups.map(g => "<li>" + escapeHtml(groupLabel(g)) + "</li>").join("") +
      "</ul>" : "<p>Esta conta não possui grupos.</p>";
    confirmAction("Excluir conta", "<p>Excluir <strong>" + escapeHtml(account.login) +
      "</strong> e todos os grupos listados? Para preservar um grupo, volte e transfira-o antes.</p>" + list,
      "Excluir conta e grupos", () => panelRequest("/panel/accounts/" + account.id + "/delete", {
        data: { groups: groups.map(g => g.id) }
      }));
  }, true));
  return card;
}

async function refreshPanel() {
  const version = ++panelVersion;
  const data = await panelRequest("/panel");
  if (version !== panelVersion || !managerToken) return;
  dashboard = data;
  const main = data.id === "main";
  $("#signin").hidden = true;
  $("#management").hidden = false;
  $("#identity").textContent = main ? "Administrador principal" : "Organizador · " + data.login;
  $("#my-link").href = publicLink(data.login);
  $("#copy-link").onclick = () => share(data.login).click();
  $("#change-pass").hidden = main;
  $("#accounts-section").hidden = !main;
  const owned = data.groups.filter(g => g.owner_id === data.id);
  $("#my-groups").replaceChildren(...owned.map(g => groupRow(g, data.accounts)));
  if (!owned.length) $("#my-groups").textContent = "Você ainda não tem grupos.";
  $("#accounts").replaceChildren(...data.accounts.filter(a => a.id !== "main")
    .map(a => accountCard(a, data.groups.filter(g => g.owner_id === a.id), data.accounts)));
}

$("#signout").onclick = () => signedOut();
bindForm($("#login-form"), async fields => {
  const result = await requestApi("/panel/login", { data: Object.fromEntries(fields) });
  managerToken = result.token;
  $("#login-form").reset();
  await refreshPanel();
});
bindForm($("#invite-form"), async fields => {
  const account = await panelRequest("/panel/accounts", { data: Object.fromEntries(fields) });
  $("#invite-form").reset();
  await refreshPanel();
  share(account.login);
});
bindForm($("#password-form"), async fields => {
  await panelRequest("/panel/password", { data: Object.fromEntries(fields) });
  signedOut("Senha alterada. Entre com sua nova senha.");
});
window.addEventListener("pagehide", () => signedOut());
