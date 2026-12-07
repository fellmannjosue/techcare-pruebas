/* <--- hecho por claude code (27-nov-2026): confirmación DENTRO de la página para todo el módulo Red
   (reemplaza confirm() del navegador). Uso:
     · JS:  TC_RED_CONFIRMAR('¿Eliminar…?', { ok: 'Sí, eliminar' }).then(function (si) { if (si) … });
     · formulario:  <form data-confirmar="¿Eliminar…?" data-confirmar-ok="Sí, eliminar"> … (lo intercepta solo) */
(function () {
  'use strict';
  if (window.TC_RED_CONFIRMAR) return;
  var yo = document.currentScript;
  if (yo && yo.src) {                                 // su hoja de estilos va al lado (confirmar.css), sin tocar cada plantilla
    var css = document.createElement('link');
    css.rel = 'stylesheet';
    css.href = yo.src.replace('/js/confirmar.js', '/css/confirmar.css');
    document.head.appendChild(css);
  }
  var caja = null, txt = null, bSi = null, bNo = null, resolver = null;

  function armar() {
    if (caja) return;
    caja = document.createElement('div');
    caja.className = 'tc-conf';
    caja.hidden = true;
    caja.setAttribute('role', 'dialog');
    caja.setAttribute('aria-modal', 'true');
    caja.innerHTML = '<div class="tc-conf-caja"><div class="tc-conf-icono"><i class="ti ti-alert-triangle"></i></div>' +
      '<div class="tc-conf-texto"></div><div class="tc-conf-botones">' +
      '<button type="button" class="btn btn-ghost-secondary tc-conf-no">Cancelar</button>' +
      '<button type="button" class="btn btn-danger tc-conf-si">Aceptar</button></div></div>';
    document.body.appendChild(caja);
    txt = caja.querySelector('.tc-conf-texto');
    bSi = caja.querySelector('.tc-conf-si');
    bNo = caja.querySelector('.tc-conf-no');
    bSi.addEventListener('click', function () { cerrar(true); });
    bNo.addEventListener('click', function () { cerrar(false); });
    caja.addEventListener('click', function (e) { if (e.target === caja) cerrar(false); });   // clic fuera = cancelar
    document.addEventListener('keydown', function (e) {
      if (!caja.hidden && e.key === 'Escape') { e.preventDefault(); cerrar(false); }
    });
  }
  function cerrar(valor) {
    caja.hidden = true;
    var r = resolver; resolver = null;
    if (r) r(valor);
  }

  window.TC_RED_CONFIRMAR = function (mensaje, op) {
    op = op || {};
    armar();
    if (resolver) cerrar(false);                      // una pregunta a la vez
    txt.textContent = mensaje;
    bSi.textContent = op.ok || 'Aceptar';
    bSi.className = 'btn ' + (op.peligro === false ? 'btn-primary' : 'btn-danger') + ' tc-conf-si';
    caja.hidden = false;
    bNo.focus();
    return new Promise(function (ok) { resolver = ok; });
  };

  /* formularios con data-confirmar: se pregunta y, si acepta, se envía */
  document.addEventListener('submit', function (e) {
    var f = e.target;
    if (!f || !f.dataset || !f.dataset.confirmar) return;
    if (f.dataset.confirmado === '1') { delete f.dataset.confirmado; return; }
    e.preventDefault();
    window.TC_RED_CONFIRMAR(f.dataset.confirmar, { ok: f.dataset.confirmarOk }).then(function (si) {
      if (!si) return;
      f.dataset.confirmado = '1';
      if (f.requestSubmit) f.requestSubmit(); else f.submit();
    });
  }, true);
})();
