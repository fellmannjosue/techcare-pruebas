/* <--- hecho por claude code: extraído del template (JS fuera del HTML) */
/* <--- hecho por claude code: se retiró el modo oscuro; el sistema queda siempre claro. */
if('serviceWorker' in navigator){window.addEventListener('load',function(){navigator.serviceWorker.register('/sw.js',{scope:'/'}).catch(function(){});});}

/* <--- hecho por claude code (01-dic-2026): Modo Mantenimiento rehecho. La pantalla SIEMPRE parte del estado real del
   servidor (al recargar ya no parece desactivado) y cada botón pide una acción explícita: 'activar' o 'desactivar'. */
(function () {
  var cfg = document.getElementById('page-config');
  var btnOn = document.getElementById('mant-activate-btn');
  var btnOff = document.getElementById('mant-deactivate-btn');
  if (!cfg || !btnOn || !btnOff) return;

  var CSRF = cfg.dataset.csrf, URL_ESTADO = cfg.dataset.urlEstadoMantenimiento, URL_TOGGLE = cfg.dataset.urlToggleMantenimiento;
  function el(id) { return document.getElementById(id); }
  var badge = el('mant-badge'), badgeTxt = el('mant-badge-txt'), barra = el('mant-status-bar');
  var mensaje = el('mant-message'), fin = el('mant-end-time'), buscar = el('mant-buscar'), todosChk = el('mant-chk-header');
  var filas = [].slice.call(document.querySelectorAll('.mant-fila'));
  var checks = [].slice.call(document.querySelectorAll('.mant-chk'));
  var botonesArea = [].slice.call(document.querySelectorAll('.mant-area-btn'));
  var AREAS = { all: 'Todas las áreas', bilingue: 'Bilingüe', colegio: 'Colegio', staff: 'Staff' };
  var area = 'all', activo = null, ocupado = false, reloj = null;

  // ── Lista de usuarios ───────────────────────────────────────────────
  function chk(tr) { return tr.querySelector('.mant-chk'); }
  function marcados() { return checks.filter(function (c) { return c.checked; }); }
  function esDelArea(tr) {
    var staff = tr.dataset.staff === '1', grupos = (tr.dataset.groups || '').split(/\s+/);
    if (area === 'all') return true;
    if (area === 'staff') return staff;
    return !staff && grupos.indexOf('maestros_' + area) !== -1;
  }
  // visible = (es del área, o ya está elegido) y coincide con la búsqueda
  function pintarFilas() {
    var q = buscar.value.trim().toLowerCase();
    filas.forEach(function (tr) {
      var coincide = tr.dataset.nombre.indexOf(q) !== -1 || tr.dataset.email.indexOf(q) !== -1;
      tr.style.display = (esDelArea(tr) || chk(tr).checked) && coincide ? '' : 'none';
    });
    contar();
  }
  function visibles() { return filas.filter(function (tr) { return tr.style.display !== 'none'; }); }
  function contar() {
    var n = marcados().length, v = visibles();
    el('mant-contador').textContent = n + (n === 1 ? ' seleccionado' : ' seleccionados');
    el('mant-blocked-count').textContent = n + (n === 1 ? ' usuario elegido' : ' usuarios elegidos');
    el('mant-blocked-count').style.display = n ? '' : 'none';
    todosChk.checked = v.length > 0 && v.every(function (tr) { return chk(tr).checked; });
  }
  function pintarArea() {
    botonesArea.forEach(function (b) {
      var si = b.dataset.area === area;
      b.classList.toggle('btn-primary', si);
      b.classList.toggle('btn-outline-primary', !si);
    });
    Object.keys(AREAS).forEach(function (a) { var h = el('mant-hint-' + a); if (h) h.style.display = a === area ? '' : 'none'; });
  }
  function marcarVisibles(si) { visibles().forEach(function (tr) { chk(tr).checked = si; }); contar(); }

  botonesArea.forEach(function (b) {
    b.addEventListener('click', function () {
      area = b.dataset.area;
      filas.forEach(function (tr) { if (!esDelArea(tr)) chk(tr).checked = false; });
      pintarArea(); pintarFilas();
    });
  });
  buscar.addEventListener('input', pintarFilas);
  el('mant-sel-todos').addEventListener('click', function () { marcarVisibles(true); });
  el('mant-desel-todos').addEventListener('click', function () { checks.forEach(function (c) { c.checked = false; }); pintarFilas(); });
  todosChk.addEventListener('change', function () { marcarVisibles(todosChk.checked); });
  checks.forEach(function (c) { c.addEventListener('change', contar); });

  // ── Tiempo restante ─────────────────────────────────────────────────
  function dos(n) { return (n < 10 ? '0' : '') + n; }
  function plural(n, uno, varios) { return n + ' ' + (n === 1 ? uno : varios); }
  function restante(ms) {
    var t = Math.max(0, Math.floor(ms / 1000));
    var d = Math.floor(t / 86400), h = Math.floor(t % 86400 / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
    if (d) return plural(d, 'día', 'días') + ', ' + plural(h, 'hora', 'horas') + ' y ' + plural(m, 'minuto', 'minutos');
    if (h) return plural(h, 'hora', 'horas') + ', ' + dos(m) + ' min y ' + dos(s) + ' s';
    return m ? plural(m, 'minuto', 'minutos') + ' y ' + dos(s) + ' s' : plural(s, 'segundo', 'segundos');
  }
  function fechaLarga(f) {
    return f.toLocaleDateString('es-HN', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' }) +
      ', ' + f.toLocaleTimeString('es-HN', { hour: 'numeric', minute: '2-digit' });
  }
  function escapar(t) { var d = document.createElement('div'); d.textContent = t; return d.innerHTML; }
  function pararReloj() { if (reloj) clearInterval(reloj); reloj = null; }
  function iniciarReloj(hasta) {
    function tic() {
      var falta = hasta - Date.now(), t = el('mant-restante');
      if (t) t.textContent = falta > 0 ? 'Faltan ' + restante(falta) : 'Finalizando…';
      if (badgeTxt) badgeTxt.textContent = 'ACTIVO' + (falta >= 86400000 ? ' · ' + plural(Math.floor(falta / 86400000), 'día', 'días') : '');
      if (falta <= 0) { pararReloj(); setTimeout(function () { consultar(true); }, 2000); }
    }
    reloj = setInterval(tic, 1000);
    tic();
  }

  // ── Estado ──────────────────────────────────────────────────────────
  function aviso(tipo, html) {
    barra.className = 'alert alert-' + tipo + ' py-2 mb-3';
    barra.style.display = '';
    barra.innerHTML = html;
  }
  function controles() {
    var fijo = ocupado || activo !== false;     // activo, cambiando o sin saber el estado: no se edita
    [mensaje, fin, buscar, todosChk, el('mant-sel-todos'), el('mant-desel-todos')].concat(botonesArea, checks)
      .forEach(function (x) { x.disabled = fijo; });
    btnOn.style.display = activo === true ? 'none' : '';
    btnOff.style.display = activo === true ? '' : 'none';
    btnOn.disabled = ocupado || activo === null;
    btnOff.disabled = ocupado;
  }
  function aplicar(d) {
    pararReloj();
    activo = !!d.activo;
    area = AREAS[d.area] ? d.area : 'all';
    var elegidos = (d.blocked_users || []).map(function (e) { return e.toLowerCase(); });
    mensaje.value = d.message || '';
    fin.value = activo ? (d.end_time || '') : '';
    buscar.value = '';
    checks.forEach(function (c) { c.checked = elegidos.indexOf(c.value.toLowerCase()) !== -1; });
    pintarArea(); pintarFilas();
    if (badge) { badge.style.display = activo ? '' : 'none'; badgeTxt.textContent = 'ACTIVO'; }
    if (activo) {
      var hasta = d.end_time ? new Date(d.end_time) : null;
      if (hasta && isNaN(hasta)) hasta = null;
      var quien = elegidos.length ? plural(elegidos.length, 'usuario específico', 'usuarios específicos') : AREAS[area];
      aviso('danger', '<div class="d-flex flex-wrap justify-content-between gap-2"><div><i class="ti ti-lock me-1"></i>' +
        '<strong>Mantenimiento ACTIVO</strong> · ' + quien + '</div><div class="text-md-end">' +
        (hasta ? '<div>Termina: <strong>' + escapar(fechaLarga(hasta)) + '</strong></div><div class="small" id="mant-restante"></div>'
               : 'Sin fecha de fin: termina cuando lo desactives.') + '</div></div>');
      if (hasta) iniciarReloj(hasta);
    } else {
      aviso('success', '<i class="ti ti-check me-1"></i>Sistema <strong>disponible</strong>: no hay mantenimiento general activo.');
    }
    controles();
    // mantenimiento_modo.js (bloqueo por formulario) espera este aviso para no guardar con la lista vacía
    document.dispatchEvent(new CustomEvent('tc-mant-estado', { detail: { activo: activo } }));
  }
  function leer(r) {
    return r.json().catch(function () { throw new Error('Respuesta no válida. Puede que tu sesión haya vencido: recarga la página.'); });
  }
  function falla(e, texto) {
    var t = e instanceof TypeError ? 'Sin conexión con el servidor.' : (e && e.message) || '';
    aviso('warning', '<i class="ti ti-alert-triangle me-1"></i><strong>' + texto + '</strong> ' + escapar(t));
  }
  // soloSiCambio: no pisa lo que se esté escribiendo si el estado sigue igual
  function consultar(soloSiCambio) {
    if (ocupado) return Promise.resolve();
    return fetch(URL_ESTADO, { cache: 'no-store' }).then(leer).then(function (d) {
      if (!d.ok) throw new Error(d.error || '');
      if (ocupado || (soloSiCambio && d.activo === activo && !d.activo)) return;
      aplicar(d);
    }).catch(function (e) {
      if (soloSiCambio && activo !== null) return;
      activo = null; controles();
      falla(e, 'No se pudo consultar el estado. Recarga la página antes de hacer cambios.');
    });
  }

  function confirmar(accion) {
    if (!window.Swal) {
      if (accion === 'desactivar') return Promise.resolve(true);
      falla(new Error('Recarga la página con internet e inténtalo de nuevo.'), 'No se pudo abrir la confirmación; no se activó nada.');
      return Promise.resolve(false);
    }
    var n = marcados().length, hasta = fin.value ? new Date(fin.value) : null, html;
    if (accion === 'activar') {
      html = (n ? 'Se bloqueará solo a <strong>' + plural(n, 'usuario elegido', 'usuarios elegidos') + '</strong>.'
                : 'No elegiste usuarios: se bloqueará a <strong>' + AREAS[area] + '</strong>.') + '<br>' +
        (hasta ? 'Termina: <strong>' + escapar(fechaLarga(hasta)) + '</strong>.' : 'No tiene fecha de fin.') +
        '<br><br>Se enviará un correo a las personas bloqueadas.';
    } else {
      html = 'Las personas bloqueadas podrán volver a entrar y recibirán un correo.' +
        '<br><br>El bloqueo por formulario no se quita.';
    }
    return window.Swal.fire({
      icon: accion === 'activar' ? 'warning' : 'question',
      title: accion === 'activar' ? '¿Activar el mantenimiento?' : '¿Desactivar el mantenimiento?',
      html: html, showCancelButton: true, cancelButtonText: 'Cancelar', focusCancel: true,
      confirmButtonText: accion === 'activar' ? 'Sí, activar' : 'Sí, desactivar',
      confirmButtonColor: accion === 'activar' ? '#d63939' : '#2fb344'
    }).then(function (r) { return r.isConfirmed; });
  }

  function cambiar(accion) {
    if (ocupado || activo === null) return;
    if (accion === 'activar' && fin.value && new Date(fin.value) <= new Date()) {
      falla(new Error('Elige una fecha futura o déjala vacía.'), 'La fecha de fin ya pasó.');
      fin.focus();
      return;
    }
    confirmar(accion).then(function (si) {
      if (!si || ocupado) return;
      var datos = { accion: accion };
      if (accion === 'activar') {
        datos.area = area; datos.message = mensaje.value.trim(); datos.end_time = fin.value;
        datos.blocked_users = marcados().map(function (c) { return c.value; });
      }
      ocupado = true; controles();
      fetch(URL_TOGGLE, {
        method: 'POST', headers: { 'X-CSRFToken': CSRF, 'Content-Type': 'application/json' }, body: JSON.stringify(datos)
      }).then(leer).then(function (d) {
        ocupado = false;
        if (!d.ok) { controles(); falla(new Error(d.error || ''), 'No se aplicó el cambio.'); return; }
        aplicar(d);
      }).catch(function (e) {
        // no se sabe si el servidor alcanzó a aplicarlo: se vuelve a consultar el estado real
        ocupado = false; controles();
        falla(e, 'No se recibió respuesta; consultando el estado real…');
        setTimeout(function () { consultar(false); }, 1500);
      });
    });
  }
  btnOn.addEventListener('click', function () { cambiar('activar'); });
  btnOff.addEventListener('click', function () { cambiar('desactivar'); });

  var modal = el('modalMantenimiento');
  if (modal) modal.addEventListener('show.bs.modal', function () { consultar(true); });
  document.addEventListener('visibilitychange', function () { if (!document.hidden) consultar(true); });

  aviso('secondary', '<span class="spinner-border spinner-border-sm me-2"></span>Consultando el estado del mantenimiento…');
  controles();
  consultar(false);
})();
