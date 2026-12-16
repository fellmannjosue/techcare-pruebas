/* <--- hecho por claude code (13-nov-2026): Configuración → Respaldo y limpieza de módulos */
(function () {
  var cfg = document.getElementById('lp-cfg');
  if (!cfg) return;
  var frase = cfg.dataset.frase || 'BORRAR TODO';
  if (cfg.dataset.descarga) { window.location.href = cfg.dataset.descarga; }

  var fr = document.getElementById('lp-form-respaldo');
  var btnR = document.getElementById('lp-btn-respaldo');
  function syncR() { btnR.disabled = !fr.querySelector('.lp-chk:checked'); }
  fr.addEventListener('change', syncR); syncR();
  fr.addEventListener('submit', function () {
    btnR.disabled = true;
    btnR.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Guardando… no cierres la página';
  });

  var modal = document.getElementById('lp-modal');
  var inFrase = document.getElementById('lp-frase');
  var btnL = document.getElementById('lp-btn-limpiar');
  inFrase.addEventListener('input', function () { btnL.disabled = inFrase.value.trim() !== frase; });
  document.querySelectorAll('.lp-limpiar').forEach(function (b) {
    b.addEventListener('click', function () {
      document.getElementById('lp-respaldo').value = b.dataset.respaldo;
      document.getElementById('lp-nom').textContent = b.dataset.respaldo;
      document.getElementById('lp-mods').textContent = b.dataset.modulos;
      inFrase.value = ''; btnL.disabled = true;
      bootstrap.Modal.getOrCreateInstance(modal).show();
    });
  });
  document.getElementById('lp-form-limpiar').addEventListener('submit', function () {
    btnL.disabled = true;
    btnL.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Limpiando…';
  });

  // <--- hecho por claude code (07-dic-2026): paso 3 · subir un ZIP y Restaurar (con análisis previo)
  var fraseR = cfg.dataset.fraseRestaurar || 'RESTAURAR';
  var zip = document.getElementById('lp-zip'), btnS = document.getElementById('lp-btn-subir');
  if (zip && btnS) {
    zip.addEventListener('change', function () { btnS.disabled = !zip.files.length; });
    document.getElementById('lp-form-subir').addEventListener('submit', function () {
      btnS.disabled = true;
      btnS.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Subiendo… no cierres la página';
    });
  }
  var mR = document.getElementById('lp-modal-restaurar');
  if (!mR) return;
  var el = function (id) { return document.getElementById(id); };
  var btnRes = el('lp-btn-restaurar'), frR = el('lp-r-frase'), passR = el('lp-r-pass');
  var hayQue = false;
  function fmt(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, '.'); }
  function syncRes() { btnRes.disabled = !hayQue || frR.value.trim() !== fraseR || !passR.value; }
  frR.addEventListener('input', syncRes); passR.addEventListener('input', syncRes);
  document.querySelectorAll('.lp-restaurar').forEach(function (b) {
    b.addEventListener('click', function () {
      el('lp-r-respaldo').value = b.dataset.respaldo;
      el('lp-r-nom').textContent = b.dataset.respaldo;
      el('lp-r-mods').textContent = b.dataset.modulos;
      el('lp-r-cargando').hidden = false; el('lp-r-res').hidden = true; el('lp-r-error').hidden = true;
      frR.value = ''; passR.value = ''; hayQue = false; syncRes();
      bootstrap.Modal.getOrCreateInstance(mR).show();
      fetch(cfg.dataset.analizar + '?f=' + encodeURIComponent(b.dataset.respaldo), {credentials: 'same-origin'})
        .then(function (r) { return r.json(); })
        .then(function (d) {
          el('lp-r-cargando').hidden = true;
          if (!d.ok) { el('lp-r-error').textContent = d.error || 'No se pudo revisar el respaldo.'; el('lp-r-error').hidden = false; return; }
          el('lp-r-agregar').textContent = fmt(d.agregar);
          el('lp-r-existen').textContent = fmt(d.existen);
          el('lp-r-arch').textContent = fmt(d.archivos.copiar);
          var tb = el('lp-r-filas'); tb.innerHTML = '';
          d.tablas.forEach(function (t) {
            var tr = document.createElement('tr');
            [t.nombre, fmt(t.respaldo), fmt(t.existen), fmt(t.agregar)].forEach(function (v, i) {
              var td = document.createElement('td'); td.textContent = v;
              if (i) td.className = 'text-end'; if (i === 3 && t.agregar) td.className += ' fw-bold text-green';
              tr.appendChild(td);
            });
            tb.appendChild(tr);
          });
          var cf = d.conflictos || [], ul = el('lp-r-conf-lista'); ul.innerHTML = '';
          cf.forEach(function (c) {
            var li = document.createElement('li');
            li.textContent = c.tabla + ' · ' + c.campo + ': ' + c.n + ' (ej. ' + c.ejemplos.join(', ') + ')';
            ul.appendChild(li);
          });
          el('lp-r-conflictos').hidden = !cf.length;
          hayQue = d.agregar > 0 || d.archivos.copiar > 0;
          el('lp-r-nada').hidden = hayQue; el('lp-r-confirmar').hidden = !hayQue;
          el('lp-r-res').hidden = false; syncRes();
        })
        .catch(function () { el('lp-r-cargando').hidden = true; el('lp-r-error').textContent = 'No se pudo revisar el respaldo.'; el('lp-r-error').hidden = false; });
    });
  });
  el('lp-form-restaurar').addEventListener('submit', function () {
    btnRes.disabled = true;
    btnRes.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span>Restaurando… no cierres la página';
  });
})();
