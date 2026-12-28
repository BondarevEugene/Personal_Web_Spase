(() => {
  const status = document.getElementById('bot-swagger-status');
  if (!status) return;
  if (typeof window.SwaggerUIBundle !== 'function') {
    status.textContent = 'Swagger не загрузился. Откройте OpenAPI JSON по ссылке выше.';
  } else {
    window.SwaggerUIBundle({
      dom_id: '#bot-swagger',
      url: '/admin/bots/api/v2/openapi.json',
      validatorUrl: null,
      queryConfigEnabled: false,
      persistAuthorization: false,
      supportedSubmitMethods: ['get', 'post'],
      docExpansion: 'list',
      filter: true,
      deepLinking: true,
      onComplete: () => { status.hidden = true; },
    });
  }

  // A session-only workbench. Never accept an arbitrary URL, token or
  // operation from the DOM/response; the API remains the authorization boundary.
  const get = (id) => document.getElementById('dp-' + id);
  if (!get('load')) return;
  const base = '/api/v2/bots';
  const names = {
    card: 'Карточка бота и перечень прав', health: 'Последний сигнал', 'order-metrics': 'Заказы меню и коллажей',
    'pdf-metrics': 'Выдача PDF', 'support-metrics': 'Заявки поддержки',
    build: 'Наблюдаемая сборка', scenarios: 'Опубликованные сценарии',
    presentation: 'Контент Telegram', channels: 'Каналы и готовность',
    commerce: 'Политика WayForPay', 'pdf-pricing': 'Тариф PDF',
  };
  let bots = [], scenarios = [], active = null, busy = false;
  const bot = () => bots.find(item => item.id === get('bot').value);
  const resources = () => bot() ? [{name: 'card', scope: 'bots:registry'}, ...bot().resources
    .filter(item => item.name !== 'card' && Object.hasOwn(names, item.name))] : [];
  const resource = () => resources().find(item => item.name === get('resource').value);
  const scenario = () => scenarios.find(item => item.key === get('scenario').value);
  const botPath = () => base + '/' + encodeURIComponent(bot().id);
  const scenarioPath = () => botPath() + '/scenarios/' + encodeURIComponent(scenario().key);
  const option = (label, value) => new Option(label, value);
  const choices = (element, items, placeholder) => element.replaceChildren(option(placeholder, ''), ...items);
  function sync() {
    get('load').disabled = busy;
    get('bot').disabled = busy || !bots.length;
    get('resource').disabled = busy || !bot();
    get('execute').disabled = busy || !resource();
    get('scenario').disabled = busy || !scenarios.length;
    get('graph').disabled = busy || !scenario();
    get('preview').disabled = busy || !active;
    get('days').disabled = busy;
    get('body').disabled = busy;
    get('copy-result').disabled = busy || !get('result').textContent;
    get('copy-code').disabled = busy || !get('code').textContent;
    get('days-label').hidden = !['order-metrics', 'support-metrics'].includes(resource()?.name);
  }
  function clearScenario() {
    scenarios = []; active = null;
    choices(get('scenario'), [], 'Выберите сценарий');
    get('scenario-panel').hidden = true;
    get('preview-panel').hidden = true;
    get('body').value = '';
  }
  function showRequest(method, path, scope, payload) {
    get('request').textContent = method + ' ' + path;
    get('scope').textContent = scope;
    // POSIX shell single-quote escaping, only same-origin paths, no secrets.
    const quote = v => "'" + v.replace(/'/g, "'\"'\"'") + "'";
    get('code').textContent = 'curl --fail-with-body -H "Authorization: Bearer $OMNI_API_KEY" ' +
      (method === 'POST' ? '-X POST -H "Content-Type: application/json" --data-binary ' + quote(JSON.stringify(payload)) + ' ' : '') +
      quote(location.origin + path);
  }
  const hints = {
    401: 'Войдите повторно в OmniFactory.', 403: 'Недостаточно прав доступа.',
    404: 'Ресурс или сценарий больше не доступен. Обновите список.',
    422: 'Проверьте обязательные параметры и JSON.', 429: 'Лимит запросов. Соблюдайте Retry-After.',
    503: 'Источник временно недоступен.',
  };
  async function call(method, path, scope, payload, onSuccess) {
    if (busy) return;
    busy = true; sync();
    showRequest(method, path, scope, payload);
    get('status').textContent = 'Запрос выполняется…';
    get('result').textContent = '';
    try {
      const response = await fetch(path, {
        method, credentials: 'same-origin', cache: 'no-store', redirect: 'error',
        signal: AbortSignal.timeout(20000),
        headers: {'Accept': 'application/json', ...(method === 'POST' ? {'Content-Type': 'application/json'} : {})},
        ...(method === 'POST' ? {body: JSON.stringify(payload)} : {}),
      });
      const data = await response.json();
      get('result').textContent = JSON.stringify(data, null, 2);
      get('result-panel').open = true;
      get('status').textContent = 'HTTP ' + response.status + (response.ok ? ' · выполнено' : ' · ' + (hints[response.status] || 'Запрос не выполнен.'));
      if (response.status === 429) {
        const retry = response.headers.get('Retry-After');
        if (retry && /^\d+$/.test(retry)) get('status').textContent += ' Подождите ' + retry + ' с.';
      }
      if (response.ok) onSuccess?.(data);
    } catch {
      get('status').textContent = 'Нет корректного JSON-ответа. Проверьте соединение и вход; запрос автоматически не повторяется.';
    } finally {
      busy = false; sync();
    }
  }
  get('load').addEventListener('click', () => {
    bots = []; clearScenario();
    choices(get('bot'), [], 'Выберите бот');
    choices(get('resource'), [], 'Выберите метод');
    call('GET', base, 'bots:registry', undefined, data => {
      bots = data.bots.filter(item => /^[a-z0-9_]+$/.test(item.id));
      choices(get('bot'), bots.map(item => option(item.title + ' · ' + item.id, item.id)), 'Выберите бот');
    });
  });
  get('bot').addEventListener('change', () => {
    clearScenario();
    choices(get('resource'), resources()
      .map(item => option(names[item.name] + ' · ' + item.name, item.name)), 'Выберите метод');
    sync();
  });
  get('resource').addEventListener('change', () => { clearScenario(); sync(); });
  get('execute').addEventListener('click', () => {
    if (!resource()) return;
    clearScenario();
    const selected = resource();
    const days = get('days-label').hidden ? '' : '?days=' + encodeURIComponent(get('days').value);
    call('GET', botPath() + (selected.name === 'card' ? '' : '/' + selected.name) + days, selected.scope, undefined, data => {
      if (selected.name !== 'scenarios') return;
      scenarios = data.items.filter(item => /^[a-z0-9-]+$/.test(item.key));
      choices(get('scenario'), scenarios.map(item => option(item.title + ' · ' + item.key, item.key)), 'Выберите сценарий');
      get('scenario-panel').hidden = false;
    });
  });
  get('scenario').addEventListener('change', () => {
    active = null; get('preview-panel').hidden = true; get('body').value = ''; sync();
  });
  get('graph').addEventListener('click', () => {
    if (!scenario()) return;
    active = null; get('preview-panel').hidden = true;
    call('GET', scenarioPath(), 'bots:configuration', undefined, data => {
      active = scenarioPath();
      get('body').value = JSON.stringify({graph: data.graph}, null, 2);
      get('preview-panel').hidden = false;
    });
  });
  get('preview').addEventListener('click', () => {
    if (!active || active !== scenarioPath()) return;
    let payload;
    try {
      payload = JSON.parse(get('body').value);
      if (!payload || typeof payload !== 'object' || !payload.graph) throw new Error();
    } catch {
      get('status').textContent = 'Введите JSON-объект с полем graph.';
      return;
    }
    call('POST', active + '/preview', 'bots:configuration', payload, data => {
      if (data.external_calls === false) get('status').textContent += ' · без внешних вызовов и публикации';
    });
  });
  for (const id of ['result', 'code']) {
    get('copy-' + id).addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(get(id).textContent);
        get('status').textContent = 'Скопировано.';
      } catch {
        get('status').textContent = 'Копирование недоступно. Выделите текст вручную.';
      }
    });
  }
  sync();
})();
