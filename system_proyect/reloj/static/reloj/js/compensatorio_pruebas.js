/* <--- hecho por claude code (16-sep-2026): pantalla "Pruebas" del Reloj.
   Los modales (días no laborables, tiempo extra, tiempo tomado) y el lápiz de la vacación
   acumulada los maneja el JS compartido de Cálculo Compensatorio. Como en esta pantalla los
   tabs 2, 3 y 4 dependen de esos datos, al cerrar cualquiera de esos modales se recarga la
   página para que todos los números vuelvan a cuadrar. */
(function () {
  // En Pruebas el modal de tiempo tomado NO muestra las horas de permiso de los 3 días (van en el tab 4)
  if (window._PAGE && window._PAGE.urlGetTomado) window._PAGE.urlGetTomado = window._PAGE.urlGetTomado + '?pruebas=1';
  var ids = ['modalDiasNoLab', 'modalTiempoExtra', 'modalTomado'];
  var tocado = false;
  // Cualquier POST hecho desde un modal marca la página como "sucia"
  var _fetch = window.fetch;
  window.fetch = function (url, opts) {
    if (opts && String(opts.method || 'GET').toUpperCase() === 'POST') tocado = true;
    return _fetch.apply(this, arguments);
  };
  ids.forEach(function (id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('hidden.bs.modal', function () {
      if (tocado) location.reload();
    });
  });
  // Valores fijados a mano (vacío = volver al cálculo): tab 1 "Saldo para gastar", tab 4 "Tomado de los 3 días"
  var pc = document.getElementById('pruebas-config');
  function editorManual(selector, url, campo, titulo) {
    document.querySelectorAll(selector).forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (!pc) return;
        var val = window.prompt(titulo + ' — ' + (btn.dataset.nombre || '') + '\n(deja vacío para volver al valor calculado):', btn.dataset.valor || '');
        if (val === null) return;
        val = val.trim().replace(',', '.');
        if (val !== '' && isNaN(parseFloat(val))) { alert('Número inválido.'); return; }
        var body = { emp_code: btn.dataset.emp }; body[campo] = val;
        fetch(url, { method: 'POST', credentials: 'same-origin',
                     headers: { 'Content-Type': 'application/json', 'X-CSRFToken': pc.dataset.csrf },
                     body: JSON.stringify(body) })
          .then(function (r) { return r.json(); })
          .then(function (d) { if (d.ok) location.reload(); else alert(d.error || 'Error'); })
          .catch(function () { alert('Error de conexión.'); });
      });
    });
  }
  if (pc) {
    editorManual('.btn-edit-permtom', pc.dataset.permtom, 'horas', 'Horas tomadas de los 3 días de permiso');
    editorManual('.btn-edit-saldo', pc.dataset.saldo, 'saldo', 'Saldo de vacación acumulada (días)');
    // <--- hecho por claude code (16-nov-2026): columna «Fecha» del tab Vacaciones — se guarda sola al cambiarla (sin recargar)
    document.querySelectorAll('.p-fecha-corte').forEach(function (inp) {
      inp.addEventListener('change', function () {
        inp.classList.remove('is-valid', 'is-invalid');
        // Mientras se escribe el año (0002, 0020, 0201…) el navegador ya dispara «change»: solo se guarda desde el año 2000
        if (inp.value && parseInt(inp.value.slice(0, 4), 10) < 2000) return;
        fetch(pc.dataset.fecha, { method: 'POST', credentials: 'same-origin',
                     headers: { 'Content-Type': 'application/json', 'X-CSRFToken': pc.dataset.csrf },
                     body: JSON.stringify({ emp_code: inp.dataset.emp, fecha: inp.value }) })
          .then(function (r) { return r.json(); })
          .then(function (d) { inp.classList.add(d.ok ? 'is-valid' : 'is-invalid'); if (!d.ok) alert(d.error || 'Error'); })
          .catch(function () { inp.classList.add('is-invalid'); });
      });
    });
  }

  // Recordar el tab activo entre recargas
  // <--- hecho por claude code (02-dic-2026): en Cálculo Compensatorio los tabs 1·2·3·4 y la hoja (beta) viven dentro de
  // «Control de adeudados compensatorio» (#adeudados-tabs): se recuerda la pestaña de arriba y la sub-pestaña por separado
  try {
    var porDefecto = { 'pruebas-tabs': '#ptab-vac', 'adeudados-tabs': '#ptab-vac' };
    var sub = document.getElementById('adeudados-tabs');
    // Enlaces viejos con #ptab-… o #tab-hoja: abrir «Control de adeudados» y esa sub-pestaña
    if (sub && location.hash && sub.querySelector('[data-bs-target="' + location.hash + '"]')) {
      try { localStorage.setItem('tc-tab-adeudados-tabs', location.hash); localStorage.setItem('tc-tab-comp-tabs', '#tab-adeudados'); } catch (e2) {}
      history.replaceState(null, '', '#tab-adeudados');
    }
    ['pruebas-tabs', 'adeudados-tabs', 'comp-tabs'].forEach(function (id) {
      var lista = document.getElementById(id);
      if (!lista) return;
      var clave = 'tc-tab-' + id, activo = null;
      try { activo = localStorage.getItem(clave); } catch (e3) {}
      if (activo && !lista.querySelector('[data-bs-target="' + activo + '"]')) activo = null;
      // Los paneles de estos tabs no vienen activos del servidor: sin tab guardado, abrir el primero
      if (!activo) activo = porDefecto[id] || null;
      if (activo) { var b = lista.querySelector('[data-bs-target="' + activo + '"]'); if (b && window.bootstrap) new bootstrap.Tab(b).show(); }
      lista.querySelectorAll('[data-bs-target]').forEach(function (b) {
        b.addEventListener('shown.bs.tab', function () { try { localStorage.setItem(clave, b.dataset.bsTarget); } catch (e4) {} });
      });
    });
  } catch (e) {}
})();

/* <--- hecho por claude code (11-nov-2026): tooltip de la «i» de Año laboral (tab 1 · Vacaciones); clic/toque también lo muestra */
(function () {
  function iniciarAlInfo() {
    if (!window.bootstrap || !bootstrap.Tooltip) return;
    document.querySelectorAll('.al-info[data-bs-toggle="tooltip"]').forEach(function (el) {
      bootstrap.Tooltip.getOrCreateInstance(el, { trigger: 'hover focus click' });
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciarAlInfo);
  else iniciarAlInfo();
})();
