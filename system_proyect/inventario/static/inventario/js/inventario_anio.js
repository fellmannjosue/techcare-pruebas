/* <--- hecho por claude code (16-dic-2026): inventario por año («Confirmar equipos»).
   1) Los enlaces de Excel/PDF de inventario llevan ?anio= del selector.
   2) Panel «Pendientes de pasar a <año>»: buscador, marcar todos, botón por equipo y botón masivo (POST, anti doble clic, sin confirm()). */
(function iniciarInvAnio() {
  if (document.readyState === 'loading') {   // el script va dentro del bloque content: esperar al resto de la página (enlaces de exportar)
    document.addEventListener('DOMContentLoaded', iniciarInvAnio);
    return;
  }
  var sel = document.querySelector('[data-anio-selector]');
  var RE = /\/registros\/(excel|pdf)\//;
  if (sel) {
    document.querySelectorAll('a[href]').forEach(function (a) {
      var u = new URL(a.href, window.location.href);
      if (u.origin !== window.location.origin || !RE.test(u.pathname)) return;
      u.searchParams.set('anio', sel.value);
      a.href = u.toString();
      if (a.dataset.base) {   // Computadoras: el filtro por prefijo parte de esta base
        var b = new URL(a.dataset.base, window.location.href);
        b.searchParams.set('anio', sel.value);
        a.dataset.base = b.pathname + b.search;
      }
    });
  }

  var panel = document.getElementById('inv-anio-panel');
  if (!panel) return;
  var URL_PASAR = panel.dataset.url, TIPO = panel.dataset.tipo, ANIO = panel.dataset.anio;
  var tokenEl = panel.querySelector('input[name=csrfmiddlewaretoken]');
  var msg = document.getElementById('inv-anio-msg');
  var busy = false;

  function filas() { return Array.prototype.slice.call(panel.querySelectorAll('[data-inv-fila]')); }
  function marcados() { return filas().filter(function (f) { return f.querySelector('.inv-chk').checked && !f.hidden; }); }
  function refrescar() {
    var n = marcados().length;
    var btn = document.getElementById('inv-anio-pasar-sel');
    btn.disabled = busy || n === 0;
    btn.querySelector('.inv-n').textContent = n;
  }
  function aviso(texto, tipo) {
    msg.className = 'alert alert-' + tipo + ' py-2 mb-2';
    msg.textContent = texto;
    msg.hidden = false;
  }
  function enviar(ids) {
    if (busy || !ids.length) return;
    busy = true;
    panel.querySelectorAll('button').forEach(function (b) { b.disabled = true; });
    var fd = new FormData();
    fd.append('tipo', TIPO); fd.append('anio', ANIO);
    ids.forEach(function (i) { fd.append('ids', i); });
    fetch(URL_PASAR, { method: 'POST', body: fd, credentials: 'same-origin',
                       headers: { 'X-CSRFToken': tokenEl.value, 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.json().catch(function () { return { ok: false, error: 'Respuesta no válida (' + r.status + ').' }; }); })
      .then(function (d) {
        if (d.ok) { window.location.reload(); return; }
        busy = false;
        panel.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
        aviso(d.error || 'No se pudo pasar el equipo.', 'danger');
        refrescar();
      })
      .catch(function () {
        busy = false;
        panel.querySelectorAll('button').forEach(function (b) { b.disabled = false; });
        aviso('Sin conexión con el servidor. Intenta de nuevo.', 'danger');
        refrescar();
      });
  }

  panel.addEventListener('change', function (e) {
    if (e.target.id === 'inv-anio-todos') {
      filas().forEach(function (f) { if (!f.hidden) f.querySelector('.inv-chk').checked = e.target.checked; });
    }
    refrescar();
  });
  document.getElementById('inv-anio-buscar').addEventListener('input', function (e) {
    var q = e.target.value.trim().toLowerCase();
    filas().forEach(function (f) { f.hidden = q && f.textContent.toLowerCase().indexOf(q) < 0; });
    refrescar();
  });
  panel.addEventListener('click', function (e) {
    var uno = e.target.closest('[data-inv-uno]');
    if (uno) { enviar([uno.dataset.invUno]); return; }
    if (e.target.closest('#inv-anio-pasar-sel')) {
      enviar(marcados().map(function (f) { return f.dataset.invFila; }));
    }
  });
  refrescar();
})();
