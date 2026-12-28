(() => {
  const status = document.getElementById('bot-swagger-status');
  if (!status) return;
  if (typeof window.SwaggerUIBundle !== 'function') {
    status.textContent = 'Swagger не загрузился. Откройте OpenAPI JSON по ссылке выше.';
    return;
  }
  window.SwaggerUIBundle({
    dom_id: '#bot-swagger',
    url: "/admin/bots/api/v2/openapi.json",
    validatorUrl: null,
    queryConfigEnabled: false,
    persistAuthorization: false,
    supportedSubmitMethods: ['get', 'post'],
    docExpansion: 'list',
    deepLinking: true,
    onComplete: () => { status.hidden = true; },
  });
})();
