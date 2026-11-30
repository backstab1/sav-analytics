(() => {
  const byId = (name) => document.getElementById(`survey-${name}`);
  const endpoint = "/api/survey-programming";
  const sourceForm = byId("source");
  const submit = byId("submit");
  const send = byId("send");
  const message = byId("message");
  const statuses = {
    ready: "Проверена",
    clarification: "Нужны уточнения",
    blocked: "Есть замечания",
  };
  let configured = false;
  let provider = "";
  let busy = false;
  let draft = null;
  let opened = false;

  async function api(url, options = {}) {
    const response = await fetch(url, options);
    const payload = await response.json();
    if (!response.ok) throw new Error(typeof payload.detail === "string" ? payload.detail : "Не удалось выполнить запрос.");
    return payload;
  }

  function notice(element, text) {
    element.textContent = text;
    element.hidden = !text;
  }

  async function run(progress, work) {
    if (busy) return;
    busy = true;
    notice(byId("error"), "");
    notice(byId("progress"), progress);
    syncButtons();
    try {
      await work();
    } catch (error) {
      notice(byId("error"), error.message);
    } finally {
      busy = false;
      notice(byId("progress"), "");
      syncButtons();
    }
  }

  function syncButtons() {
    byId("new").disabled = busy;
    submit.disabled = busy || !configured;
    send.disabled = busy || !configured;
    byId("draft-list").querySelectorAll("button").forEach(button => { button.disabled = busy; });
  }

  function mode() {
    return sourceForm.querySelector('input[name="survey-mode"]:checked').value;
  }

  function showMode() {
    for (const field of ["description", "brief", "file"]) {
      byId(`${field}-fields`).hidden = field !== mode();
    }
  }

  function showDraft(current) {
    draft = current;
    sourceForm.hidden = !!draft;
    byId("intro").hidden = !!draft;
    byId("active").hidden = !draft;
    byId("draft-list").querySelectorAll("button").forEach(button => {
      button.setAttribute("aria-pressed", String(button.dataset.id === draft?.id));
    });
    if (!draft) return;
    byId("result-title").textContent = draft.name;
    byId("outline").replaceChildren(...(draft.questionnaire?.Questions || []).map((question) => {
      const row = document.createElement("article");
      const code = document.createElement("span");
      code.textContent = `Q${question.Number}`;
      const text = document.createElement("p");
      text.textContent = question.Text.replace(/<[^>]*>/g, "");
      const type = document.createElement("small");
      type.textContent = question.QuestionType;
      row.append(code, text, type);
      return row;
    }));

    const conversation = byId("chat-messages");
    conversation.replaceChildren(...draft.messages.map((item) => {
      const entry = document.createElement("p");
      entry.dataset.role = item.role;
      entry.textContent = item.text;
      return entry;
    }));
    conversation.scrollTop = conversation.scrollHeight;
    const ready = draft.status === "ready";
    const hasVersion = !!draft.questionnaire;
    const version = `Версия ${draft.version}`;
    const state = ready ? `${version} прошла серверную проверку и сверку с исходником.` :
      draft.status === "clarification" ? "Ответьте на уточнения в чате." :
        "Проверка нашла ошибки. Уточните задачу или попросите исправить замечания.";
    byId("result-status").textContent = state + (!ready && hasVersion ? ` Для скачивания доступна версия ${draft.version}.` : "");
    const findings = byId("findings");
    findings.replaceChildren(...[...draft.errors, ...draft.warnings].map((text) => {
      const item = document.createElement("li");
      item.textContent = text;
      return item;
    }));
    findings.hidden = !findings.childElementCount;
    byId("preview").hidden = !hasVersion;
    byId("json").textContent = hasVersion ? JSON.stringify(draft.questionnaire, null, 2) : "";
    const download = byId("download");
    download.hidden = !hasVersion;
    download.textContent = hasVersion ? `Скачать JSON · версия ${draft.version}` : "Скачать JSON";
    if (hasVersion) download.href = `${endpoint}/${draft.id}/export/questionnaire.json`;
    else download.removeAttribute("href");
    const date = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
    byId("expires").textContent = `Хранится до ${date.format(new Date(draft.expires_at))}`;
    notice(byId("reconsent"), draft.needs_consent ?
      `Провайдер изменился. По нажатию кнопки анкета и переписка будут переданы ${provider}.` : "");
    send.textContent = draft.needs_consent ? "Согласиться и отправить" : "Отправить";
  }

  async function loadDrafts(selectLatest = false) {
    const data = await api(endpoint);
    configured = data.configured;
    provider = data.provider || "настроенному провайдеру ИИ";
    byId("consent-info").textContent = configured ?
      `По нажатию кнопки текст анкеты и дальнейшие правки будут переданы ${provider}. Черновик хранится 7 дней.` :
      "Для программирования анкет администратор должен подключить провайдера ИИ.";
    const latest = data.drafts[0];
    const list = byId("draft-list");
    list.replaceChildren(...data.drafts.map(item => {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.id = item.id;
      const name = document.createElement("strong");
      name.textContent = item.name;
      const status = document.createElement("small");
      status.textContent = statuses[item.status];
      button.append(name, status);
      button.addEventListener("click", () => run("Открываем анкету…", async () => {
        showDraft(await api(`${endpoint}/${item.id}`));
        message.value = "";
      }));
      return button;
    }));
    if (!data.drafts.length) {
      const empty = document.createElement("p");
      empty.textContent = "Здесь появятся ваши анкеты. Создайте первую, чтобы продолжить работу с ней позже.";
      list.append(empty);
    }
    const selection = draft?.id || (selectLatest ? latest?.id : null);
    if (selection && data.drafts.some((item) => item.id === selection)) {
      showDraft(await api(`${endpoint}/${selection}`));
    } else {
      showDraft(null);
    }
  }

  window.SurveyProgramming = { open: () => {
    if (opened) return;
    run("Загружаем анкеты…", async () => { await loadDrafts(true); opened = true; });
  } };
  byId("new").addEventListener("click", () => {
    notice(byId("error"), "");
    showDraft(null);
    sourceForm.querySelector('input[name="survey-mode"]:checked').focus();
  });
  sourceForm.addEventListener("change", showMode);
  byId("file").addEventListener("change", () => {
    byId("file-name").textContent = byId("file").files[0]?.name || "Выберите файл анкеты";
  });
  sourceForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (busy || !configured) return;
    const selected = mode();
    const body = new FormData();
    body.set("mode", selected);
    body.set("consent", "true");
    if (selected === "file") {
      const file = byId("file").files[0];
      if (!file) return notice(byId("error"), "Выберите файл анкеты.");
      if (file.size > 30 * 1024 * 1024) return notice(byId("error"), "Файл больше 30 МБ.");
      body.set("file", file);
    } else {
      const text = selected === "description" ? byId("description").value.trim() : [
        ["goal", "Название и цель"], ["audience", "Аудитория и отбор"],
        ["questions", "Вопросы и варианты ответов"], ["logic", "Правила и дизайн"],
      ].map(([field, title]) => [title, byId(`brief-${field}`).value.trim()])
        .filter(([, value]) => value).map(([title, value]) => `${title}\n${value}`).join("\n\n");
      if (!text) return notice(byId("error"), "Заполните описание анкеты.");
      body.set("text", text);
    }
    run("Читаем исходник и проверяем анкету…", async () => {
      showDraft(await api(endpoint, { method: "POST", body }));
      sourceForm.reset();
      byId("file-name").textContent = "Выберите файл анкеты";
      showMode();
      message.value = "";
      await loadDrafts();
    });
  });
  byId("chat-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = message.value.trim();
    if (!draft || !text || busy || !configured) return;
    run("Применяем правку и проверяем результат…", async () => {
      const body = JSON.stringify({ message: text, turn: draft.turn, consent: draft.needs_consent });
      showDraft(await api(`${endpoint}/${draft.id}/messages`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body,
      }));
      message.value = "";
      const saved = byId("draft-list").querySelector(`button[data-id="${draft.id}"]`);
      if (saved) {
        saved.querySelector("strong").textContent = draft.name;
        saved.querySelector("small").textContent = statuses[draft.status];
      }
    });
  });
})();
