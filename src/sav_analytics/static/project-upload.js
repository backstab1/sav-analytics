const ProjectUpload = (() => {
  "use strict";

  const form = document.querySelector("#upload-form");
  const fileInput = document.querySelector("#file");
  const fileTitle = document.querySelector("#file-title");
  const fileCaption = document.querySelector("#file-caption");
  const errorBox = document.querySelector("#form-error");
  const submit = document.querySelector("#submit");
  const dropZone = document.querySelector("#drop-zone");

  fileInput.addEventListener("change", updateFileLabel);
  ["dragenter", "dragover"].forEach(name => dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.add("dragging");
  }));
  ["dragleave", "drop"].forEach(name => dropZone.addEventListener(name, event => {
    event.preventDefault();
    dropZone.classList.remove("dragging");
  }));
  dropZone.addEventListener("drop", event => {
    const file = event.dataTransfer.files[0];
    if (!file) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    fileInput.files = transfer.files;
    updateFileLabel();
  });

  const schemaInput = document.querySelector("#schema-file");
  const schemaClear = document.querySelector("#schema-clear");

  function updateSchemaLabel() {
    const file = schemaInput.files[0];
    schemaInput.closest(".schema-field").classList.toggle("has-file", Boolean(file));
    schemaClear.hidden = !file;
    document.querySelector("#schema-title").innerHTML = file
      ? escapeHtml(file.name)
      : "Анкета JSON <em>необязательно</em>";
    document.querySelector("#schema-caption").textContent = file
      ? "Подписи и тексты вопросов возьмутся из анкеты"
      : "Вернёт подписи кодов и тексты вопросов, которых нет в Excel или не хватает в SAV";
  }

  schemaInput.addEventListener("change", updateSchemaLabel);
  schemaClear.addEventListener("click", () => {
    schemaInput.value = "";
    updateSchemaLabel();
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const generation = ProjectState.generation;
    const navigation = routeRequest;
    const hash = location.hash;
    const isCurrent = () => generation === ProjectState.generation
      && navigation === routeRequest && hash === location.hash;
    errorBox.hidden = true;
    setBusy(submit, true, "Загружаем файл…");
    try {
      // Сервер принимает файл и разбирает его фоновым заданием (P5): кнопка
      // показывает стадию и прогресс, пока задание не закончится.
      let job = await api("/api/imports", { method: "POST", body: new FormData(form) });
      while (job.status === "queued" || job.status === "running") {
        setBusy(submit, true, `${job.stage || "В очереди"}… ${job.progress}%`);
        await new Promise(resolve => setTimeout(resolve, 400));
        job = await api(`/api/imports/${job.job_id}`);
      }
      if (job.status !== "complete") {
        throw new Error(job.error || "Файл не удалось разобрать.");
      }
      const project = await api(`/api/projects/${job.project_id}`);
      if (isCurrent()) showProject(project);
      const schema = project.survey_schema;
      showToast(schema
        ? `Проект создан · по анкете ${/\.sav$/i.test(project.original_filename) ? "дополнено" : "описано"} переменных: ${schema.completed}`
        : "Проект создан");
    } catch (error) {
      if (isCurrent()) showError(errorBox, error);
    } finally {
      setBusy(submit, false, "Создать проект");
    }
  });

  /* Выбранный файл показывается в самой зоне: значок формата, имя и размер.
     Пустое название проекта сервер заменит именем файла — подсказка в поле
     говорит об этом заранее. */
  function updateFileLabel() {
    const file = fileInput.files[0];
    const nameInput = form.elements.name;
    dropZone.classList.toggle("has-file", Boolean(file));
    if (!file) {
      fileTitle.textContent = "Перетащите файл сюда";
      fileCaption.textContent = "или нажмите, чтобы выбрать на диске";
      nameInput.placeholder = "Если пусто — по имени файла";
      return;
    }
    const extension = file.name.includes(".") ? file.name.split(".").pop().toUpperCase() : "";
    const megabytes = file.size / 1024 / 1024;
    dropZone.querySelector(".drop-icon b").textContent = extension;
    fileTitle.textContent = file.name;
    fileCaption.textContent = `${megabytes < 0.1 ? "< 0,1" : megabytes.toLocaleString("ru-RU", { maximumFractionDigits: 1 })} МБ · нажмите, чтобы заменить`;
    nameInput.placeholder = file.name.replace(/\.[^.]+$/, "");
  }

  function reset() {
    form.reset();
    updateFileLabel();
    updateSchemaLabel();
  }

  return { reset };
})();
