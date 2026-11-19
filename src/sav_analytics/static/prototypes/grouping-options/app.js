(() => {
  const brands = ['Delko', 'КИТ', 'БС', 'ПЭК'];
  const traits = ['Скорость доставки', 'Точность сроков', 'Коммуникация'];
  const counts = [
    [6,10,22,46,36], [4,8,18,50,40], [8,12,26,44,30],
    [8,12,24,44,32], [10,16,26,40,28], [5,11,24,48,32],
    [4,10,20,46,40], [7,9,24,44,36], [8,10,22,42,38],
    [12,16,28,38,26], [9,15,26,40,30], [8,14,28,42,28],
  ];
  const rows = counts.map((answers, index) => ({
    brand: brands[Math.floor(index / 3)], trait: traits[index % 3],
    code: index < 3 ? `Q38_${index+1}` : `Q${39+index-3}`,
    counts: answers, index,
  }));
  const variants = {
    block: {
      kind:'Организация списка', title:'Общий блок отдельных таблиц', count:'10 таблиц · настройки раздельно',
      description:'Внешняя папка объединяет вопросы визуально. Готовая группа Delko остаётся матрицей из трёх строк; остальные девять вопросов остаются самостоятельными.',
      footnote:'Папка не создаёт новое среднее и общую базу. У каждой исходной таблицы сохраняются собственные настройки, шкала и фильтр.',
    },
    flat: {
      kind:'Один вопрос-матрица', title:'Единая плоская матрица', count:'1 таблица · 12 строк',
      description:'Готовая группа раскрывается в три пункта. Эти пункты и девять одиночных вопросов становятся строками одной матрицы. Бренд включён в подпись каждой строки.',
      footnote:'N показан для каждой строки. Ни базы, ни ответы разных характеристик не складываются. Общий средний балл по всем строкам автоматически не создаётся.',
    },
    nested: {
      kind:'Иерархия из двух уровней', title:'Матрица «бренд → характеристики»', count:'4 бренда × 3 характеристики',
      description:'Те же двенадцать переменных располагаются по брендам. Внутри каждого бренда — скорость, точность и коммуникация. Заголовки брендов можно сворачивать.',
      footnote:'Бренд — уровень структуры, а не новая вычисляемая оценка. Средний балл бренда не выводится без отдельного правила расчёта.',
    },
  };
  let variant = 'nested';
  const scenario = document.getElementById('scenario');
  const metric = document.getElementById('metric');
  const format = value => value.toLocaleString('ru-RU', {maximumFractionDigits:1,minimumFractionDigits:1});
  const source = document.getElementById('source-list');
  source.innerHTML = `<details class="source-group" open><summary>Delko · характеристики <span class="count">Группа</span></summary><div class="source-items">${rows.slice(0,3).map(row=>`<div>${row.trait}<span class="source-code">${row.code}</span></div>`).join('')}</div></details>`
    + rows.slice(3).map(row=>`<div class="source-row"><input type="checkbox" checked disabled aria-label="Выбран ${row.brand}: ${row.trait}"><div>${row.brand} · ${row.trait}<span class="source-code">${row.code} · одиночный вопрос</span></div></div>`).join('');

  function statistics(row) {
    let answers = [...row.counts];
    const scale10 = scenario.value === 'scale' && row.brand === 'ПЭК';
    if (scale10) answers = [4,3,6,7,9,12,15,20,18,15,11];
    if (scenario.value === 'base' && row.index === 11) {
      answers = answers.map(value=>Math.round(value*2/3));
      answers[4] += 80 - answers.reduce((a,b)=>a+b,0);
    }
    const n = answers.reduce((a,b)=>a+b,0);
    return {n, mean:answers.reduce((sum,value,index)=>sum+value*(scale10 ? index : index+1),0)/n,
      percentages:answers.map(value=>value/n*100),scale10};
  }

  function tableHeader(scale10 = false) {
    const distribution = metric.value === 'distribution';
    return `<thead><tr><th>Характеристика</th>${distribution?(scale10?Array.from({length:11},(_,index)=>String(index)):['1','2','3','4','5']).map(value=>`<th>${value}</th>`).join(''):''}<th>N</th><th>Среднее</th></tr></thead>`;
  }

  function tableRow(row, fullLabel = true, nested = false) {
    const stats = statistics(row);
    return `<tr${nested?' class="nested-row"':''}><td>${fullLabel?row.brand+' · ':''}${row.trait}${stats.scale10?'<span class="scale-label">Шкала 0–10</span>':''}</td>${metric.value==='distribution'?stats.percentages.map(value=>`<td>${format(value)}%</td>`).join(''):''}<td class="base">${stats.n}</td><td class="mean">${format(stats.mean)}</td></tr>`;
  }

  function structure() {
    const root = '<div class="tree-root">Качество доставки';
    if (variant === 'block') return `<div class="tree">${root}<em>Папка · 10 вопросов</em></div><div class="tree-branch"><details open><summary>Delko · характеристики</summary><div class="tree-branch">${rows.slice(0,3).map(row=>`<div class="tree-leaf">${row.trait}<span>${row.code}</span></div>`).join('')}</div></details>${rows.slice(3).map(row=>`<div class="tree-leaf">${row.brand} · ${row.trait}<span>${row.code}</span></div>`).join('')}</div></div>`;
    if (variant === 'flat') return `<div class="tree">${root}<em>Матрица · 12 строк</em></div><div class="tree-branch">${rows.map(row=>`<div class="tree-leaf">${row.brand} · ${row.trait}<span>${row.code}</span></div>`).join('')}</div></div>`;
    return `<div class="tree">${root}<em>Вложенная матрица</em></div><div class="tree-branch">${brands.map(brand=>`<details open><summary>${brand}</summary><div class="tree-branch">${rows.filter(row=>row.brand===brand).map(row=>`<div class="tree-leaf">${row.trait}<span>${row.code}</span></div>`).join('')}</div></details>`).join('')}</div></div>`;
  }

  function output() {
    const columns = metric.value === 'distribution' ? 8 : 3;
    if (variant !== 'block' && scenario.value !== 'compatible') {
      const issue = scenario.value === 'scale'
        ? ['Объединение в одну шкалу сейчас небезопасно','У Delko, КИТ и БС шкала 1–5, у ПЭК — 0–10. Просто поместить ответы в общие колонки нельзя. Нужны согласованные правила приведения шкал либо отдельные таблицы.']
        : ['Нужно сохранить индивидуальную базу строки','У «ПЭК · Коммуникация» N=80, у остальных строк N=120. Плоский вывод с разными базами возможен, но текущая модель одной группы хранит базу на уровне вопроса. Нужна доработка модели, иначе база одной из строк потеряется.'];
      return `<div class="blocked"><h3>${issue[0]}</h3><p>${issue[1]}</p><button type="button" data-open-block>Посмотреть отдельные таблицы</button></div>`;
    }
    if (variant === 'block') {
      const groups = [rows.slice(0,3), ...rows.slice(3).map(row=>[row])];
      return groups.map((group,index)=>{
        const stats=statistics(group[0]);
        const label=index===0?'Delko · характеристики':`${group[0].brand} · ${group[0].trait}`;
        return `<details class="table-block" ${index===0?'open':''}><summary>${index+1}. ${label}<small>${index===0?'Матрица, 3 строки':'Одиночный вопрос'} · шкала ${stats.scale10?'0–10':'1–5'}</small></summary><div class="table-scroll"><table>${tableHeader(stats.scale10)}<tbody>${group.map(row=>tableRow(row,false)).join('')}</tbody></table></div></details>`;
      }).join('');
    }
    const body = variant === 'flat'
      ? rows.map(row=>tableRow(row)).join('')
      : brands.map(brand=>`<tr class="brand-band"><th colspan="${columns}">${brand}<small>3 характеристики · база каждой строки N=120</small></th></tr>${rows.filter(row=>row.brand===brand).map(row=>tableRow(row,false,true)).join('')}`).join('');
    return `<div class="table-caption">Качество доставки<small>Шкала 1–5 · условные данные</small></div><div class="table-scroll"><table>${tableHeader()}<tbody>${body}</tbody></table></div>`;
  }

  function render() {
    const selected=variants[variant];
    document.getElementById('variant-kind').textContent=selected.kind;
    document.getElementById('variant-title').textContent=selected.title;
    document.getElementById('variant-count').textContent=selected.count;
    document.getElementById('variant-description').textContent=selected.description;
    document.getElementById('variant-footnote').textContent=selected.footnote;
    const status=document.getElementById('compatibility');
    status.className='compatibility';
    if(scenario.value==='compatible') status.innerHTML='<strong>Совместимо для примера.</strong> У всех пунктов одна шкала 1–5, одна база N=120 и одинаковая обработка специальных ответов.';
    else if(variant==='block') {status.classList.add('warning');status.innerHTML='<strong>Различия сохранены.</strong> Отдельные таблицы допускают разные шкалы и базы; каждая сохраняет свои настройки.';}
    else {status.classList.add('error');status.innerHTML='<strong>Нужен отдельный шаг согласования.</strong> Общая таблица не должна молча менять шкалу или базу исходных вопросов.';}
    document.getElementById('structure').innerHTML=structure();
    document.getElementById('output').innerHTML=output();
    document.getElementById('output-caption').textContent=variant==='block'?'Раскройте нужные таблицы':'Числа не агрегируются между строками';
    document.getElementById('proposal-panel').setAttribute('aria-labelledby','tab-'+variant);
    document.querySelectorAll('[data-variant]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.variant===variant)));
  }
  function selectVariant(value) {variant=value;render();}
  document.querySelectorAll('[data-variant]').forEach(button=>button.addEventListener('click',()=>selectVariant(button.dataset.variant)));
  document.querySelector('.tabs').addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    const tabs=[...document.querySelectorAll('[data-variant]')];
    let index=tabs.findIndex(tab=>tab.dataset.variant===variant);
    index=event.key==='Home'?0:event.key==='End'?tabs.length-1:(index+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
    event.preventDefault();selectVariant(tabs[index].dataset.variant);tabs[index].focus();
  });
  scenario.addEventListener('change',render);
  metric.addEventListener('change',render);
  document.getElementById('output').addEventListener('click',event=>{if(event.target.closest('[data-open-block]'))selectVariant('block');});
  render();
})();
