/* <--- hecho por claude code (26-nov-2026): autocorrector con IA en «Observaciones» y «Descripción» de los formularios de Red.
   Al salir del campo (si el texto cambió) la IA corrige ortografía y gramática SIN tocar términos técnicos, IP, VLAN,
   marcas ni modelos (contexto 'tecnico' del endpoint /asistente/redactar/). Siempre se puede «Deshacer». */
(function () {
  'use strict';
  var cfg = document.getElementById('tc-ia-corrector');
  if (!cfg || !cfg.dataset.url) return;
  var URL_IA = cfg.dataset.url;
  var PATRON = /(^|[-_])(observaciones|descripcion)$/;

  function csrf(form) {
    var i = form && form.querySelector('[name="csrfmiddlewaretoken"]');
    return i ? i.value : '';
  }

  function preparar(campo) {
    if (campo.dataset.iaCorr) return;
    campo.dataset.iaCorr = '1';
    var form = campo.form;
    var barra = document.createElement('div');
    barra.className = 'small text-muted mt-1 d-flex flex-wrap align-items-center gap-2';
    var lbl = document.createElement('span');
    lbl.innerHTML = '<i class="ti ti-sparkles text-purple"></i> Se corrige con IA al salir del campo';
    var btnYa = document.createElement('button');
    btnYa.type = 'button'; btnYa.className = 'btn btn-link btn-sm p-0'; btnYa.textContent = 'Corregir ahora';
    var btnDeshacer = document.createElement('button');
    btnDeshacer.type = 'button'; btnDeshacer.className = 'btn btn-link btn-sm p-0 text-orange'; btnDeshacer.textContent = 'Deshacer';
    btnDeshacer.hidden = true;
    var estado = document.createElement('span');
    estado.setAttribute('role', 'status'); estado.setAttribute('aria-live', 'polite');
    barra.appendChild(lbl); barra.appendChild(btnYa); barra.appendChild(btnDeshacer); barra.appendChild(estado);
    campo.insertAdjacentElement('afterend', barra);

    var antes = null, ultimoCorregido = null, ocupado = false;

    function corregir() {
      var texto = (campo.value || '').trim();
      if (ocupado || campo.disabled || texto.length < 3 || texto === ultimoCorregido) return;
      ocupado = true;
      estado.className = 'text-purple'; estado.textContent = 'Corrigiendo…';
      fetch(URL_IA, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf(form), 'X-Requested-With': 'XMLHttpRequest' },
        body: JSON.stringify({ accion: 'corregir', contexto: 'tecnico', texto: texto })
      }).then(function (r) { return r.json().catch(function () { return { ok: false }; }); })
        .then(function (j) {
          if (!j || !j.ok) throw new Error((j && j.error) || 'No se pudo corregir.');
          /* si la persona siguió escribiendo mientras tanto, no se pisa lo nuevo */
          if ((campo.value || '').trim() !== texto) { estado.textContent = ''; return; }
          if (j.texto === texto) {
            ultimoCorregido = texto;
            estado.className = 'text-green'; estado.textContent = 'Sin errores ✓';
          } else {
            antes = campo.value;
            campo.value = j.texto;
            ultimoCorregido = j.texto;
            btnDeshacer.hidden = false;
            estado.className = 'text-green'; estado.textContent = 'Corregido ✓';
          }
          setTimeout(function () { if (estado.textContent.indexOf('✓') > -1) estado.textContent = ''; }, 4000);
        })
        .catch(function (e) { estado.className = 'text-danger'; estado.textContent = e.message || 'Error de conexión.'; })
        .then(function () { ocupado = false; });
    }

    campo.addEventListener('change', corregir);          /* change = salió del campo y el texto cambió */
    btnYa.addEventListener('click', function () { ultimoCorregido = null; corregir(); });
    btnDeshacer.addEventListener('click', function () {
      if (antes === null) return;
      campo.value = antes; ultimoCorregido = antes; antes = null;
      btnDeshacer.hidden = true; estado.className = 'text-muted'; estado.textContent = 'Se restauró tu texto.';
      campo.focus();
    });
  }

  document.querySelectorAll('form textarea[name], form input[type="text"][name]').forEach(function (c) {
    if (PATRON.test(c.name)) preparar(c);
  });
})();
