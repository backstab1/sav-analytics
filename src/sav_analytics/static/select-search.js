/* Поиск в длинных выпадающих списках переменных (P2, GAP-018).

   Список остаётся родным <select>: его значение, событие change и клавиатура
   те же, на них опираются редакторы и браузерные тесты. Над списком от
   SEARCH_MIN вариантов встаёт поле поиска по коду и подписи: несовпадающие
   варианты скрываются, группа без совпадений — тоже, Enter выбирает первый
   найденный, стрелка вниз переводит фокус в сам список. Списки собираются
   редакторами на лету, поэтому поле ставится наблюдателем, а не каждым
   редактором отдельно. Классический скрипт после app.js (см. решение 016). */

const SEARCH_MIN = 12;

function selectSearchLabel(select) {
  const label = select.closest("label")?.firstChild?.textContent?.trim()
    || select.getAttribute("aria-label")
    || "список";
  return `Поиск: ${label}`;
}

function filterSelectOptions(select, query) {
  const needle = query.trim().toLowerCase();
  [...select.options].forEach(option => {
    option.hidden = Boolean(needle)
      && !option.textContent.toLowerCase().includes(needle)
      && !option.value.toLowerCase().includes(needle);
  });
  select.querySelectorAll("optgroup").forEach(group => {
    group.hidden = [...group.children].every(option => option.hidden);
  });
}

function enhanceSelect(select) {
  select.classList.add("select-search-ready");
  const input = document.createElement("input");
  input.type = "search";
  input.className = "select-search";
  input.placeholder = "Поиск по коду и подписи";
  input.autocomplete = "off";
  input.setAttribute("aria-label", selectSearchLabel(select));
  input.hidden = select.hidden;
  select.before(input);
  input.addEventListener("input", () => filterSelectOptions(select, input.value));
  input.addEventListener("keydown", event => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      select.focus();
      return;
    }
    if (event.key === "Escape" && input.value) {
      event.preventDefault();
      event.stopPropagation();
      input.value = "";
      filterSelectOptions(select, "");
      return;
    }
    if (event.key !== "Enter") return;
    // Enter в поле поиска не должен отправлять форму редактора.
    event.preventDefault();
    const first = [...select.options].find(option => !option.hidden && !option.disabled && option.value);
    if (!first) return;
    select.value = first.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    input.value = "";
    filterSelectOptions(select, "");
    select.focus();
  });
}

function scanSelects() {
  document.querySelectorAll("#workspace select:not(.select-search-ready)").forEach(select => {
    // В редакторе переменной поле поиска над каждым выбором вопроса удваивало
    // строки условия и шумело больше, чем помогало (решение 026).
    if (select.options.length >= SEARCH_MIN && !select.multiple && !select.dataset.noSearch
      && !select.closest(".variable-editor")) {
      enhanceSelect(select);
    }
  });
  // Поле живёт рядом со своим списком: скрыт список — скрыто и поле.
  document.querySelectorAll("#workspace .select-search").forEach(input => {
    const select = input.nextElementSibling;
    // Присваиваем только при расхождении: запись того же значения — тоже
    // мутация, и наблюдатель крутился бы каждый кадр.
    if (select?.tagName === "SELECT" && input.hidden !== select.hidden) input.hidden = select.hidden;
  });
}

let selectScanPending = false;
new MutationObserver(() => {
  if (selectScanPending) return;
  selectScanPending = true;
  requestAnimationFrame(() => {
    selectScanPending = false;
    scanSelects();
  });
}).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });

/* Список с поиском внутри для редакторов шапки и веса. */
let variableSelectMenuId = 0;

function enhanceVariableSelect(select, onChoose) {
  const menu = document.createElement("div");
  if (!menu.showPopover) return;
  const label = select.getAttribute("aria-label");
  menu.id = `variable-select-menu-${++variableSelectMenuId}`;
  menu.className = "variable-select-popover";
  menu.setAttribute("popover", "auto");
  menu.setAttribute("role", "dialog");
  menu.setAttribute("aria-label", label);
  menu.innerHTML = `<input type="search" class="variable-select-search" placeholder="Поиск по коду и названию" aria-label="Поиск переменных" autocomplete="off" />
    <div class="variable-select-options"></div><p class="muted" role="status" hidden>Переменные не найдены</p>`;
  const trigger = document.createElement("button");
  trigger.className = "variable-select-trigger";
  trigger.type = "button";
  trigger.setAttribute("aria-haspopup", "dialog");
  trigger.setAttribute("aria-controls", menu.id);
  trigger.setAttribute("aria-expanded", "false");
  trigger.popoverTargetElement = menu;
  trigger.innerHTML = "<span></span>";
  select.hidden = true;
  select.dataset.noSearch = "true";
  select.after(trigger, menu);

  const search = menu.querySelector("input");
  const list = menu.querySelector(".variable-select-options");
  const empty = menu.querySelector("p");
  const options = [...select.options];
  const buttons = options.map(option => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = option.textContent;
    button.disabled = option.disabled;
    button.addEventListener("click", () => {
      if (select.value !== option.value) {
        select.value = option.value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
        onChoose?.();
      }
      menu.hidePopover();
      trigger.focus();
    });
    return button;
  });
  list.append(...buttons);

  const sync = () => {
    const value = select.selectedOptions[0]?.textContent || "Выберите переменную";
    trigger.firstElementChild.textContent = value;
    trigger.title = value;
    trigger.setAttribute("aria-label", `${label}: ${value}`);
    buttons.forEach((button, index) => {
      button.setAttribute("aria-pressed", String(options[index].selected));
    });
  };
  const filter = () => {
    const query = search.value.trim().toLocaleLowerCase("ru");
    buttons.forEach((button, index) => {
      button.hidden = !button.textContent.toLocaleLowerCase("ru").includes(query)
        && !options[index].value.toLowerCase().includes(query);
    });
    empty.hidden = buttons.some(button => !button.hidden);
    list.scrollTop = 0;
  };
  menu.place = () => {
    const anchor = trigger.getBoundingClientRect();
    const body = trigger.closest(".insp-body").getBoundingClientRect();
    if (anchor.bottom <= body.top || anchor.top >= body.bottom) {
      menu.hidePopover();
      return;
    }
    const width = Math.min(Math.max(300, anchor.width), window.innerWidth - 16);
    const below = window.innerHeight - anchor.bottom - 12;
    const above = anchor.top - 12;
    const opensAbove = below < 220 && above > below;
    menu.style.width = `${width}px`;
    menu.style.left = `${Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8))}px`;
    menu.style.maxHeight = `${Math.min(320, Math.max(0, opensAbove ? above : below))}px`;
    menu.style.top = `${opensAbove ? anchor.top - menu.offsetHeight - 4 : anchor.bottom + 4}px`;
  };
  select.addEventListener("change", sync);
  search.addEventListener("input", () => { filter(); menu.place(); });
  menu.addEventListener("beforetoggle", event => {
    if (event.newState !== "open") return;
    // toggle is asynchronous: resetting there can discard a freshly typed query.
    search.value = "";
    filter();
  });
  menu.addEventListener("toggle", () => {
    const open = menu.matches(":popover-open");
    trigger.setAttribute("aria-expanded", String(open));
    if (!open) return;
    menu.place();
    search.focus({ preventScroll: true });
  });
  trigger.addEventListener("keydown", event => {
    if (event.key !== "ArrowDown" || menu.matches(":popover-open")) return;
    event.preventDefault();
    menu.showPopover({ source: trigger });
  });
  menu.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      menu.hidePopover();
      trigger.focus();
      return;
    }
    const choices = buttons.filter(button => !button.hidden && !button.disabled);
    const index = choices.indexOf(event.target);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (event.key === "ArrowUp" && index <= 0) search.focus();
      else choices[Math.min(choices.length - 1, index + (event.key === "ArrowDown" ? 1 : -1))]?.focus();
    } else if (event.key === "Enter" && event.target === search) {
      event.preventDefault();
      choices[0]?.click();
    }
  });
  menu.addEventListener("focusout", event => {
    if (event.relatedTarget && !menu.contains(event.relatedTarget) && event.relatedTarget !== trigger
        && menu.matches(":popover-open")) menu.hidePopover();
  });
  const syncDisabled = () => {
    trigger.disabled = select.disabled;
    if (trigger.disabled && menu.matches(":popover-open")) menu.hidePopover();
  };
  new MutationObserver(syncDisabled).observe(select, { attributes: true, attributeFilter: ["disabled"] });
  sync();
  syncDisabled();
}

function placeOpenVariableSelect(event) {
  const menu = document.querySelector(".variable-select-popover:popover-open");
  if (menu && (event.type === "resize" || event.target.contains(menu))) menu.place();
}

document.addEventListener("scroll", placeOpenVariableSelect, true);
window.addEventListener("resize", placeOpenVariableSelect);
