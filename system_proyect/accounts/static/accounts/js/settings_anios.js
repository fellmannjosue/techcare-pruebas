/* <--- hecho por claude code (17-dic-2026): Configuración → Años del sistema. Un solo ámbito: IIFE. */
(function () {
  var cfg = document.getElementById('an-cfg');
  if (!cfg || cfg.dataset.editar !== '1') {
    document.querySelectorAll('.an-barra').forEach(function (b) { b.style.width = b.dataset.pct + '%'; });
    return;
  }
  document.querySelectorAll('.an-barra').forEach(function (b) { b.style.width = b.dataset.pct + '%'; });
  var tokenEl = document.querySelector('input[name=csrfmiddlewaretoken]');
  var msg = document.getElementById('an-msg');
  var caja = document.getElementById('an-confirma');
  var pendiente = null;

  function aviso(ok, texto) {
    msg.className = 'alert ' + (ok ? 'alert-success' : 'alert-danger');
    msg.textContent = texto;
  }

  function enviar(datos) {
    var fd = new FormData();
    Object.keys(datos).forEach(function (k) { fd.append(k, datos[k]); });
    fetch(cfg.dataset.url, {
      method: 'POST', body: fd, credentials: 'same-origin',
      headers: { 'X-CSRFToken': tokenEl ? tokenEl.value : '', 'X-Requested-With': 'XMLHttpRequest' }
    }).then(function (r) { return r.json().then(function (j) { return { ok: r.ok, j: j }; }); })
      .then(function (x) {
        if (x.ok && x.j.ok) { window.location.reload(); }
        else { aviso(false, (x.j && x.j.error) || 'No se pudo guardar.'); setTimeout(function () { window.location.reload(); }, 2500); }
      })
      .catch(function () { aviso(false, 'Error de conexión.'); });
  }

  function pedirConfirmacion(texto, datos) {
    pendiente = datos;
    document.getElementById('an-confirma-txt').textContent = texto;
    caja.classList.remove('d-none');
    caja.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }

  document.getElementById('an-si').addEventListener('click', function () {
    var d = pendiente; pendiente = null; caja.classList.add('d-none');
    if (d) { enviar(d); }
  });
  document.getElementById('an-no').addEventListener('click', function () {
    pendiente = null; caja.classList.add('d-none'); window.location.reload();
  });

  document.addEventListener('change', function (e) {
    var t = e.target, fila = t.closest('tr[data-anio]');
    if (!fila) { return; }
    var anio = fila.dataset.anio;
    if (t.classList.contains('an-vig')) {
      pedirConfirmacion('¿Marcar el ' + anio + ' como año vigente? El vigente anterior deja de serlo.', { accion: 'vigente', anio: anio });
    } else if (t.classList.contains('an-vis')) {
      enviar({ accion: 'visible', anio: anio, valor: t.checked ? '1' : '0' });
    } else if (t.classList.contains('an-cer')) {
      if (t.checked) { pedirConfirmacion('¿Cerrar el ' + anio + '? Por ahora solo queda marcado.', { accion: 'cerrado', anio: anio, valor: '1' }); }
      else { enviar({ accion: 'cerrado', anio: anio, valor: '0' }); }
    } else if (t.classList.contains('an-nota')) {
      enviar({ accion: 'nota', anio: anio, nota: t.value });
    }
  });

  document.getElementById('an-agregar').addEventListener('click', function () {
    var a = document.getElementById('an-nuevo').value.trim();
    var n = parseInt(a, 10);
    if (!/^\d{4}$/.test(a) || n < +cfg.dataset.min || n > +cfg.dataset.max) { aviso(false, 'Escribe un año de 4 dígitos entre ' + cfg.dataset.min + ' y ' + cfg.dataset.max + '.'); return; }
    enviar({ accion: 'agregar', anio: a, nota: document.getElementById('an-nuevo-nota').value });
  });
})();
