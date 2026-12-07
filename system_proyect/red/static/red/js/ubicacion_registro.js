/* <--- hecho por claude code (26-nov-2026): formulario único de ubicaciones.
   Muestra los campos de «Nuevo» de cada paso y filtra cada lista por el paso anterior. */
(function () {
  'use strict';
  var form = document.getElementById('ub-form');
  if (!form) return;
  var ids = ['sel-campus', 'sel-area', 'sel-edificio', 'sel-ubicacion', 'sel-gabinete'];   /* <--- (27-nov-2026) paso 2 = área */
  var sels = ids.map(function (id) { return document.getElementById(id); });
  /* los campos que el servidor deja bloqueados (Código automático) nunca se reactivan */
  form.querySelectorAll('.ub-nuevo [disabled]').forEach(function (el) { el.dataset.fijo = '1'; });

  function filtrar(sel) {
    if (!sel.dataset.filtro) return;
    /* el filtro puede depender de varios pasos (edificio = campus|área) */
    var partes = sel.dataset.filtro.split(',').map(function (id) { var x = document.getElementById(id); return x ? x.value : ''; });
    if (partes.some(function (v) { return !v || v === 'nuevo'; })) partes = [''];
    var padre = partes.join('|');
    Array.prototype.forEach.call(sel.options, function (o) {
      if (!o.dataset.padre) return;           /* «Sin…» y «Nuevo» siempre visibles */
      var ok = padre && padre !== 'nuevo' && o.dataset.padre === padre;
      o.hidden = !ok; o.disabled = !ok;
    });
    var actual = sel.options[sel.selectedIndex];
    if (actual && actual.disabled) sel.value = '';
  }

  function refrescar() {
    sels.forEach(function (sel, i) {
      if (!sel) return;
      filtrar(sel);
      /* un paso solo se puede usar si el anterior tiene algo elegido */
      if (i > 0) {
        var previo = sels[i - 1].value;
        sel.disabled = !previo;
        if (!previo) sel.value = '';
      }
      var bloque = form.querySelector('.ub-nuevo[data-para="' + sel.id + '"]');
      if (bloque) {
        var ver = sel.value === 'nuevo' && !sel.disabled;
        bloque.hidden = !ver;
        bloque.querySelectorAll('input,select,textarea').forEach(function (el) { if (!el.dataset.fijo) el.disabled = !ver; });
      }
    });
    /* «Dentro de»: solo ubicaciones del edificio elegido */
    var padreU = form.querySelector('[name="u-padre"]');
    var edi = sels[2].value;
    var ubSel = sels[3];
    if (padreU && ubSel) {
      var mapa = {};
      Array.prototype.forEach.call(ubSel.options, function (o) { if (o.dataset.padre) mapa[o.value] = o.dataset.padre; });
      Array.prototype.forEach.call(padreU.options, function (o) {
        if (!o.value) return;
        var ok = mapa[o.value] && mapa[o.value] === edi;
        o.hidden = !ok; o.disabled = !ok;
      });
      if (padreU.selectedOptions[0] && padreU.selectedOptions[0].disabled) padreU.value = '';
    }
  }

  sels.forEach(function (s) { if (s) s.addEventListener('change', refrescar); });
  form.addEventListener('submit', function () {
    /* los select deshabilitados no se envían: dejarlos activos y vacíos para que el servidor los lea */
    sels.forEach(function (s) { if (s && s.disabled) { s.disabled = false; s.value = ''; } });
  });
  refrescar();
})();

/* <--- hecho por claude code (26-nov-2026): escáner del gabinete con IA + ingreso manual de los equipos del rack */
(function () {
  'use strict';
  var box = document.getElementById('ub-escaner');
  if (!box) return;
  var form = document.getElementById('ub-form');
  /* <--- hecho por claude code (26-nov-2026): varias fotos; se acumulan (cámara una a una o galería) y la 1.ª pasa a la fotografía del gabinete */
  var MAX_FOTOS = 5;
  var fotosInput = document.getElementById('ub-fotos');
  var fotoPrincipal = document.querySelector('#ub-foto-principal input[type="file"]');
  var listaFotos = document.getElementById('ub-fotos-lista');
  var fotos = [];
  function sincronizarPrincipal() {
    if (!fotoPrincipal || typeof DataTransfer === 'undefined') return;
    var dt = new DataTransfer();
    if (fotos.length) dt.items.add(fotos[0]);
    fotoPrincipal.files = dt.files;
  }
  /* <--- hecho por claude code (26-nov-2026): cada foto lleva una nota para la IA («parte de atrás», «acercamiento al switch»…) */
  var notas = [];
  function pintarFotos() {
    listaFotos.innerHTML = '';
    fotos.forEach(function (f, i) {
      var fila = document.createElement('div');
      fila.className = 'ub-foto-fila d-flex align-items-center gap-2 border rounded p-2';
      var img = document.createElement('img');
      img.src = URL.createObjectURL(f); img.alt = ''; img.width = 44; img.height = 44;
      img.className = 'rounded object-fit-cover flex-shrink-0';
      img.onload = function () { URL.revokeObjectURL(img.src); };
      var txt = document.createElement('span');
      txt.className = 'badge bg-purple-lt text-purple flex-shrink-0';
      txt.textContent = 'Foto ' + (i + 1) + (i === 0 ? ' (principal)' : '');
      var nota = document.createElement('input');
      nota.type = 'text'; nota.maxLength = 200; nota.className = 'form-control form-control-sm';
      nota.placeholder = '¿Qué muestra? Ej.: parte de atrás del rack, acercamiento al switch de arriba…';
      nota.setAttribute('aria-label', 'Nota para la IA sobre la foto ' + (i + 1));
      nota.value = notas[i] || '';
      nota.addEventListener('input', function () { notas[i] = nota.value; });
      var x = document.createElement('button');
      x.type = 'button'; x.className = 'btn-close flex-shrink-0'; x.setAttribute('aria-label', 'Quitar foto ' + (i + 1));
      x.addEventListener('click', function () { fotos.splice(i, 1); notas.splice(i, 1); pintarFotos(); });
      fila.appendChild(img); fila.appendChild(txt); fila.appendChild(nota); fila.appendChild(x);
      listaFotos.appendChild(fila);
    });
    sincronizarPrincipal();
  }
  if (fotosInput) fotosInput.addEventListener('change', function () {
    var nuevas = Array.prototype.slice.call(fotosInput.files || []);
    var sobran = Math.max(0, fotos.length + nuevas.length - MAX_FOTOS);
    fotos = fotos.concat(nuevas).slice(0, MAX_FOTOS);
    notas = notas.slice(0, fotos.length);
    fotosInput.value = '';
    pintarFotos();
    if (sobran) aviso('Máximo ' + MAX_FOTOS + ' fotos: ' + sobran + ' no se agregaron.', 'text-orange');
  });
  var btnIA = document.getElementById('ub-btn-escanear');
  var btnManual = document.getElementById('ub-btn-manual');
  var estado = document.getElementById('ub-escaner-estado');
  var panel = document.getElementById('ub-equipos');
  var filas = document.getElementById('ub-eq-filas');
  var vacio = document.getElementById('ub-eq-vacio');
  var plantilla = document.getElementById('ub-eq-fila');
  var inputU = form.querySelector('[name="g-unidades_rack"]');

  /* <--- hecho por claude code (26-nov-2026): reduce cada foto a 1600 px JPEG en el navegador (sube rápido y no choca
     con el límite de 13 MB por envío de ModSecurity). Si el navegador no puede, se manda la original. */
  var LADO_MAX = 1600;
  function reducir(file) {
    return new Promise(function (ok) {
      if (!window.createImageBitmap || !document.createElement('canvas').toBlob) return ok(file);
      createImageBitmap(file, { imageOrientation: 'from-image' }).then(function (bmp) {
        var k = Math.min(1, LADO_MAX / Math.max(bmp.width, bmp.height));
        var c = document.createElement('canvas');
        c.width = Math.round(bmp.width * k); c.height = Math.round(bmp.height * k);
        c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
        if (bmp.close) bmp.close();
        c.toBlob(function (b) { ok(b && b.size < file.size ? b : file); }, 'image/jpeg', 0.88);
      }).catch(function () { ok(file); });
    });
  }
  function aviso(texto, clase) {
    estado.className = 'mt-2 small ' + (clase || 'text-muted');
    estado.textContent = texto;
  }
  function contar() { vacio.hidden = filas.children.length > 0; }
  function agregarFila(eq) {
    var tr = plantilla.content.firstElementChild.cloneNode(true);
    if (eq) {
      tr.querySelector('[name="eq_tipo"]').value = eq.tipo;
      tr.querySelector('[name="eq_cara"]').value = eq.cara === 'atras' ? 'atras' : 'frente';
      tr.querySelector('[name="eq_nombre"]').value = eq.nombre || '';
      tr.querySelector('[name="eq_u_pos"]').value = eq.u_pos || 1;
      tr.querySelector('[name="eq_u_alto"]').value = eq.u_alto || 1;
      tr.querySelector('[name="eq_obs"]').value = eq.observaciones || '';
    }
    filas.appendChild(tr);
    contar();
    return tr;
  }
  function abrirPanel() { panel.hidden = false; contar(); }

  filas.addEventListener('click', function (ev) {
    var b = ev.target.closest('.ub-eq-quitar');
    if (b) { b.closest('tr').remove(); contar(); }
  });
  document.getElementById('ub-eq-agregar').addEventListener('click', function () {
    agregarFila().querySelector('[name="eq_nombre"]').focus();
  });
  btnManual.addEventListener('click', function () {
    abrirPanel();
    if (!filas.children.length) agregarFila();
    aviso('Ingreso manual: escriba las U del gabinete arriba y agregue cada equipo.', 'text-muted');
    if (inputU) inputU.focus();
  });

  /* <--- hecho por claude code (26-nov-2026): animación de escaneo; recorre las fotos mientras la IA trabaja */
  var scan = { caja: document.getElementById('ub-scan'), img: document.getElementById('ub-scan-img'),
               hud: document.getElementById('ub-scan-hud'), timer: null, urls: [] };
  function scanPintar(i) {
    var n = scan.urls.length;
    scan.img.classList.add('ub-cambio');
    setTimeout(function () {
      scan.img.src = scan.urls[i];
      scan.caja.querySelectorAll('.ub-scan-capa').forEach(function (c) { c.src = scan.urls[i]; });   /* grosor 3D de la losa */
      scan.img.classList.remove('ub-cambio');
      var nota = (notas[i] || '').trim();
      scan.hud.textContent = 'FOTO ' + (i + 1) + '/' + n + (nota ? ' · ' + nota.toUpperCase() : '');
    }, n > 1 ? 250 : 0);
  }
  function scanIniciar() {
    if (!scan.caja) return;
    scanDetener();
    if (window.TC_UB_RACK3D) window.TC_UB_RACK3D.ocultar();
    scan.urls = fotos.map(function (f) { return URL.createObjectURL(f); });
    var i = 0;
    scanPintar(0);
    scan.caja.hidden = false;
    if (scan.urls.length > 1) scan.timer = setInterval(function () { i = (i + 1) % scan.urls.length; scanPintar(i); }, 3400);
  }
  function scanDetener() {
    if (!scan.caja) return;
    clearInterval(scan.timer); scan.timer = null;
    scan.caja.hidden = true;
    scan.urls.forEach(function (u) { URL.revokeObjectURL(u); });
    scan.urls = [];
  }

  if (btnIA) btnIA.addEventListener('click', function () {
    if (!fotos.length) {
      aviso('Primero tome o elija al menos una foto del gabinete.', 'text-danger');
      if (fotosInput) fotosInput.focus();
      return;
    }
    var csrf = form.querySelector('[name="csrfmiddlewaretoken"]');
    btnIA.disabled = true;
    scanIniciar();
    aviso('Preparando ' + (fotos.length === 1 ? 'la foto' : 'las ' + fotos.length + ' fotos') + '…', 'text-purple');
    Promise.all(fotos.map(reducir))
      .then(function (listas) {
        var fd = new FormData();
        listas.forEach(function (b, i) {
          fd.append('foto', b, 'foto' + (i + 1) + '.jpg');
          fd.append('nota', (notas[i] || '').trim());   // misma posición que su foto
        });
        var ind = document.getElementById('ub-indicaciones');
        if (ind && ind.value.trim()) fd.append('indicaciones', ind.value.trim());
        aviso('Analizando ' + (fotos.length === 1 ? 'la foto' : 'las ' + fotos.length + ' fotos') + '… puede tardar hasta un minuto.', 'text-purple');
        return fetch(box.dataset.url, { method: 'POST', body: fd, credentials: 'same-origin',
                                        headers: { 'X-CSRFToken': csrf ? csrf.value : '', 'X-Requested-With': 'XMLHttpRequest' } })
          .catch(function () { throw new Error('Se perdió la conexión con el servidor mientras se analizaba. Vuelva a intentar.'); });
      })
      .then(function (r) { return r.json().catch(function () { return { ok: false, error: 'Respuesta inválida del servidor.' }; }); })
      .then(function (d) {
        if (!d.ok) throw new Error(d.error || 'No se pudo analizar la foto.');
        if (!d.es_gabinete) throw new Error('La foto no parece un gabinete. ' + (d.notas || ''));
        if (inputU && d.unidades_rack) inputU.value = d.unidades_rack;
        filas.innerHTML = '';
        /* <--- hecho por claude code (26-nov-2026): switches y equipos enlazables pasan al paso 5 (para enlazarlos al switch) */
        var P5 = window.TC_UB_PASO5, n5sw = 0, n5dv = 0;
        var A_EQUIPO = { servidor: 'servidor', nvr: 'nvr', router: 'router', firewall: 'otro' };
        d.equipos.forEach(function (eq) {
          if (eq.cara === 'atras') agregarFila(eq);   /* la cara trasera va al rack, nunca al paso 5 (no duplica el equipo) */
          else if (P5 && P5.activo() && eq.tipo === 'switch') {
            P5.agregarSwitch({ sw_nombre: eq.nombre, sw_u_pos: eq.u_pos, sw_u_alto: eq.u_alto }); n5sw += 1;
          } else if (P5 && P5.activo() && A_EQUIPO[eq.tipo]) {
            P5.agregarEquipo({ dv_tipo: A_EQUIPO[eq.tipo], dv_nombre: eq.nombre, dv_u_pos: eq.u_pos,
                               dv_u_alto: eq.u_alto, dv_obs: eq.observaciones }); n5dv += 1;
          } else agregarFila(eq);
        });
        abrirPanel();
        if (window.TC_UB_RACK) window.TC_UB_RACK.repintar();
        if (window.TC_UB_RACK3D) window.TC_UB_RACK3D.mostrar(d);
        var txt = 'Detectado: ' + (d.unidades_rack ? d.unidades_rack + ' U' : 'U sin determinar') + ' · ' +
                  d.equipos.length + ' equipo' + (d.equipos.length === 1 ? '' : 's') +
                  ' · confianza ' + d.confianza + '. Revise y corrija antes de guardar.';
        var nAtras = d.equipos.filter(function (e) { return e.cara === 'atras'; }).length;
        if (nAtras) txt += ' ' + nAtras + ' en la parte de atrás (vea «Atrás» en la vista del rack).';
        if (n5sw || n5dv) txt += ' Pasaron al paso 6 para enlazarlos: ' + (n5sw ? n5sw + ' switch' + (n5sw === 1 ? '' : 'es') : '') +
                                (n5sw && n5dv ? ' y ' : '') + (n5dv ? n5dv + ' equipo' + (n5dv === 1 ? '' : 's') : '') + '.';
        if (d.notas) txt += ' Nota: ' + d.notas;
        aviso(txt, d.confianza === 'baja' ? 'text-orange' : 'text-green');
      })
      .catch(function (e) {
        aviso((e && e.message ? e.message : 'No se pudo analizar la foto.') + ' Puede usar «Ingreso manual».', 'text-danger');
      })
      .then(function () { btnIA.disabled = false; scanDetener(); });
  });
  contar();
})();

/* <--- hecho por claude code (26-nov-2026): paso 5 · switches del gabinete y sus enlaces (a mano) */
(function () {
  'use strict';
  var card = document.getElementById('ub-paso-sw');
  if (!card) return;
  var selGab = document.getElementById('sel-gabinete');
  var swBody = document.getElementById('ub-sw-filas');
  var lnBody = document.getElementById('ub-ln-filas');
  function isla(id) { var el = document.getElementById(id); try { return el ? JSON.parse(el.textContent) : []; } catch (e) { return []; } }
  var SW_EXIST = isla('ub-sw-existentes'), DEV_EXIST = isla('ub-dev-existentes'), VLANS = isla('ub-vlans');
  var TIPOS = isla('ub-tipos-enlace'), MODOS = isla('ub-modos-enlace'), TIPOS_EQ = isla('ub-tipos-equipo');
  var dvBody = document.getElementById('ub-dv-filas');
  var contador = 0;

  function el(tag, attrs, hijos) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === 'text') e.textContent = attrs[k]; else e.setAttribute(k, attrs[k]);
    });
    (hijos || []).forEach(function (h) { e.appendChild(h); });
    return e;
  }
  function input(name, extra) {
    return el('input', Object.assign({ name: name, class: 'form-control form-control-sm' }, extra || {}));
  }
  function select(name, opciones, valor) {
    var s = el('select', { name: name, class: 'form-select form-select-sm' });
    opciones.forEach(function (o) {
      if (o.grupo) {
        var g = el('optgroup', { label: o.grupo });
        o.items.forEach(function (it) { g.appendChild(el('option', { value: it.v, text: it.t })); });
        s.appendChild(g);
      } else s.appendChild(el('option', { value: o.v, text: o.t }));
    });
    if (valor !== undefined && valor !== null) s.value = String(valor);
    return s;
  }
  function td(n) { return el('td', {}, [n]); }
  function quitar() { return el('button', { type: 'button', class: 'btn btn-sm btn-ghost-danger ub-fila-quitar', title: 'Quitar', 'aria-label': 'Quitar' }, [el('i', { class: 'ti ti-x' })]); }

  /* ── switches ── */
  function nuevosSwitches() {
    return Array.prototype.map.call(swBody.querySelectorAll('tr'), function (tr, i) {
      var nombre = tr.querySelector('[name="sw_nombre"]').value.trim();
      return { v: 'n:' + tr.querySelector('[name="sw_key"]').value, t: (nombre || 'Switch nuevo ' + (i + 1)) + ' (nuevo)' };
    });
  }
  function agregarSwitch(d) {
    d = d || {};
    contador += 1;
    var tr = el('tr', {}, [
      td(el('span', {}, [input('sw_key', { type: 'hidden', value: d.sw_key || ('n' + contador) }),
                         input('sw_nombre', { maxlength: 120, placeholder: 'SW-Core', value: d.sw_nombre || '' })])),
      td(input('sw_fabricante', { maxlength: 80, value: d.sw_fabricante || '' })),
      td(input('sw_modelo', { maxlength: 80, value: d.sw_modelo || '' })),
      td(input('sw_ip', { maxlength: 15, placeholder: '192.168.x.x', inputmode: 'decimal', value: d.sw_ip || '' })),
      td(input('sw_puertos', { type: 'number', min: 0, max: 96, value: d.sw_puertos || 24 })),
      td(input('sw_sfp', { type: 'number', min: 0, max: 16, value: d.sw_sfp || 0 })),
      td(select('sw_poe', [{ v: '0', t: 'No' }, { v: '1', t: 'Sí' }], d.sw_poe || '0')),
      td(select('sw_adm', [{ v: '1', t: 'Sí' }, { v: '0', t: 'No' }], d.sw_adm || '1')),
      td(input('sw_u_pos', { type: 'number', min: 1, max: 60, value: d.sw_u_pos || 1 })),
      td(input('sw_u_alto', { type: 'number', min: 1, max: 4, value: d.sw_u_alto || 1 })),
      td(quitar())
    ]);
    swBody.appendChild(tr);
    refrescarOpciones();
    return tr;
  }

  /* ── <--- hecho por claude code (26-nov-2026): equipos que se conectan (servidores, NVR…) ── */
  function nuevosEquipos() {
    return Array.prototype.map.call(dvBody.querySelectorAll('tr'), function (tr, i) {
      var nombre = tr.querySelector('[name="dv_nombre"]').value.trim();
      return { v: 'e:' + tr.querySelector('[name="dv_key"]').value, t: (nombre || 'Equipo nuevo ' + (i + 1)) + ' (nuevo)' };
    });
  }
  function agregarEquipo(d) {
    d = d || {};
    contador += 1;
    var tr = el('tr', {}, [
      td(el('span', {}, [input('dv_key', { type: 'hidden', value: d.dv_key || ('e' + contador) }),
                         select('dv_tipo', TIPOS_EQ.map(function (t) { return { v: t[0], t: t[1] }; }), d.dv_tipo || 'servidor')])),
      td(input('dv_nombre', { maxlength: 120, placeholder: 'NVR 1', value: d.dv_nombre || '' })),
      td(input('dv_fabricante', { maxlength: 80, value: d.dv_fabricante || '' })),
      td(input('dv_modelo', { maxlength: 80, value: d.dv_modelo || '' })),
      td(input('dv_ip', { maxlength: 15, placeholder: '192.168.x.x', inputmode: 'decimal', value: d.dv_ip || '' })),
      td(input('dv_u_pos', { type: 'number', min: 1, max: 60, placeholder: '—', value: d.dv_u_pos || '' })),
      td(input('dv_u_alto', { type: 'number', min: 1, max: 20, value: d.dv_u_alto || 1 })),
      td(input('dv_obs', { maxlength: 200, value: d.dv_obs || '' })),
      td(quitar())
    ]);
    dvBody.appendChild(tr);
    refrescarOpciones();
    return tr;
  }

  /* ── enlaces ── */
  function opcionesExtremo() {
    var ops = [{ v: '', t: '— Elegir —' }];
    var nuevos = nuevosSwitches(), eqs = nuevosEquipos();
    if (nuevos.length) ops.push({ grupo: 'Switches nuevos (este formulario)', items: nuevos });
    if (eqs.length) ops.push({ grupo: 'Equipos nuevos (este formulario)', items: eqs });
    if (SW_EXIST.length) ops.push({ grupo: 'Switches ya registrados', items: SW_EXIST });
    if (DEV_EXIST.length) ops.push({ grupo: 'Otros equipos ya registrados (router, servidor, AP…)', items: DEV_EXIST });
    return ops;
  }
  function agregarEnlace(d) {
    d = d || {};
    var vlanOps = [{ v: '', t: '—' }].concat(VLANS);
    var tr = el('tr', {}, [
      td(select('ln_origen', opcionesExtremo(), d.ln_origen)),
      td(input('ln_p_origen', { type: 'number', min: 1, max: 200, value: d.ln_p_origen || '' })),
      td(select('ln_destino', opcionesExtremo(), d.ln_destino)),
      td(input('ln_p_destino', { type: 'number', min: 1, max: 200, value: d.ln_p_destino || '' })),
      td(select('ln_tipo', TIPOS.map(function (t) { return { v: t[0], t: t[1] }; }), d.ln_tipo || 'rj45')),
      td(select('ln_modo', MODOS.map(function (t) { return { v: t[0], t: t[1] }; }), d.ln_modo || 'trunk')),
      td(select('ln_vlan', vlanOps, d.ln_vlan)),
      td(input('ln_vlans', { maxlength: 120, placeholder: '10,20,30', value: d.ln_vlans || '' })),
      td(quitar())
    ]);
    lnBody.appendChild(tr);
    return tr;
  }
  /* al cambiar el nombre de un switch nuevo (o quitarlo) se rehacen las listas de los enlaces, conservando lo elegido */
  function refrescarOpciones() {
    lnBody.querySelectorAll('tr').forEach(function (tr) {
      ['ln_origen', 'ln_destino'].forEach(function (nombre) {
        var viejo = tr.querySelector('[name="' + nombre + '"]');
        var nuevo = select(nombre, opcionesExtremo(), viejo.value);
        if (nuevo.value !== viejo.value) nuevo.value = '';
        viejo.replaceWith(nuevo);
      });
    });
    document.getElementById('ub-sw-vacio').hidden = swBody.children.length > 0;
    document.getElementById('ub-dv-vacio').hidden = dvBody.children.length > 0;
    document.getElementById('ub-ln-vacio').hidden = lnBody.children.length > 0;
  }

  card.addEventListener('click', function (ev) {
    var b = ev.target.closest('.ub-fila-quitar');
    if (b) { b.closest('tr').remove(); refrescarOpciones(); }
  });
  swBody.addEventListener('change', function (ev) { if (ev.target.name === 'sw_nombre') refrescarOpciones(); });
  dvBody.addEventListener('change', function (ev) { if (ev.target.name === 'dv_nombre') refrescarOpciones(); });
  document.getElementById('ub-dv-agregar').addEventListener('click', function () {
    agregarEquipo().querySelector('[name="dv_nombre"]').focus();
  });
  document.getElementById('ub-sw-agregar').addEventListener('click', function () {
    agregarSwitch().querySelector('[name="sw_nombre"]').focus();
  });
  document.getElementById('ub-ln-agregar').addEventListener('click', function () {
    agregarEnlace(); refrescarOpciones();
  });

  /* el paso 5 solo se usa con un gabinete elegido (existente o nuevo) */
  function visible() {
    var ok = !!(selGab && selGab.value && !selGab.disabled);
    card.hidden = !ok;
    card.querySelectorAll('input,select').forEach(function (x) { x.disabled = !ok; });
  }
  ['sel-campus', 'sel-edificio', 'sel-ubicacion', 'sel-gabinete'].forEach(function (id) {
    var s = document.getElementById(id);
    if (s) s.addEventListener('change', function () { setTimeout(visible, 0); });
  });

  /* si el servidor devolvió errores, se vuelven a pintar las filas tal como estaban */
  var re = document.getElementById('ub-reintento');
  if (re && re.dataset.filas) {
    try {
      var datos = JSON.parse(re.dataset.filas);
      (datos.sw || []).forEach(function (d) { agregarSwitch(d); });
      (datos.dv || []).forEach(function (d) { agregarEquipo(d); });
      (datos.ln || []).forEach(function (d) { agregarEnlace(d); });
      contador = swBody.children.length + dvBody.children.length + 100;
    } catch (e) { /* sin filas previas */ }
  }
  refrescarOpciones();
  visible();
  /* el escáner (otro bloque de este archivo) manda aquí los switches y equipos que detecta */
  window.TC_UB_PASO5 = {
    activo: function () { return !card.hidden; },
    agregarSwitch: agregarSwitch,
    agregarEquipo: agregarEquipo
  };
})();

/* <--- hecho por claude code (26-nov-2026): VISTA DEL RACK en vivo. Dibuja lo que hay en «Equipos en el rack» y, del paso 5,
   los switches y los equipos con U. Tocar un equipo abre su editor (los campos editan la MISMA fila del formulario);
   arrastrarlo cambia su U. La tabla sigue existiendo (es lo que se envía) y se ve con «Ver como lista». */
(function () {
  'use strict';
  var body = document.getElementById('ub-rack-body');
  if (!body) return;
  var form = document.getElementById('ub-form');
  var ruler = document.getElementById('ub-rack-ruler');
  var resumen = document.getElementById('ub-rack-resumen');
  var choques = document.getElementById('ub-rack-choques');
  var tbEq = document.getElementById('ub-eq-filas');
  var tbSw = document.getElementById('ub-sw-filas');
  var tbDv = document.getElementById('ub-dv-filas');
  var inputU = form.querySelector('[name="g-unidades_rack"]');
  var ed = {
    vacio: document.getElementById('ub-rack-editor-vacio'), campos: document.getElementById('ub-rack-editor-campos'),
    titulo: document.getElementById('ub-rack-editor-titulo'), origen: document.getElementById('ub-rack-editor-origen'),
    form: document.getElementById('ub-rack-editor-form'), quitar: document.getElementById('ub-rack-editor-quitar')
  };
  var U_PX = 20;
  var ICON = {
    switch: 'ti-topology-star-3', patch: 'ti-layout-grid', servidor: 'ti-server-2', firewall: 'ti-shield-lock',
    router: 'ti-router', nvr: 'ti-device-cctv', mediaconv: 'ti-arrows-exchange', bandeja: 'ti-layout-rows',
    pdu: 'ti-plug', organizador: 'ti-line-dashed', kvm: 'ti-device-desktop', ups: 'ti-battery-2', otro: 'ti-box'
  };
  var RACK_DE_EQUIPO = { servidor: 'servidor', nvr: 'nvr', router: 'router', mikrotik: 'router', fibra_conv: 'mediaconv', ups: 'ups' };
  var COLOR = { switch: '#1d4ed8', servidor: '#2f9e44', nvr: '#9c36b5', router: '#e8590c', firewall: '#e8590c',
                patch: '#6741d9', mediaconv: '#0ca678', ups: '#f59f00', pdu: '#f59f00', bandeja: '#868e96',
                organizador: '#adb5bd', kvm: '#495057', otro: '#495057' };
  var rid = 0, seleccion = null, arrastrando = false, caraVista = 'frente';
  var cajaCaras = document.getElementById('ub-rack-caras');
  function ponerCara(c) {
    caraVista = c;
    cajaCaras.querySelectorAll('[data-cara]').forEach(function (b) {
      var on = b.dataset.cara === c;
      b.className = 'btn ' + (on ? 'btn-primary' : 'btn-outline-primary');
      b.setAttribute('aria-pressed', String(on));
      var bd = b.querySelector('.badge');
      if (bd) bd.className = 'badge ms-1 ' + (on ? 'bg-white text-primary' : 'bg-primary-lt text-primary');
    });
    pintar();
  }
  if (cajaCaras) cajaCaras.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-cara]');
    if (b) ponerCara(b.dataset.cara);
  });

  function campo(tr, n) { return tr.querySelector('[name="' + n + '"]'); }
  function num(v, d) { var n = parseInt(v, 10); return isNaN(n) ? d : n; }
  function idDe(tr) { if (!tr.dataset.rid) { rid += 1; tr.dataset.rid = 'r' + rid; } return tr.dataset.rid; }

  /* todo lo que va montado: [{tr, origen, pref, tipo, nombre, u_pos, u_alto}] */
  function items() {
    var out = [];
    tbEq.querySelectorAll('tr').forEach(function (tr) {
      var nombre = campo(tr, 'eq_nombre').value.trim();
      out.push({ tr: tr, origen: 'rack', pref: 'eq', tipo: campo(tr, 'eq_tipo').value, nombre: nombre || '(sin nombre)',
                 cara: campo(tr, 'eq_cara') && campo(tr, 'eq_cara').value === 'atras' ? 'atras' : 'frente',
                 u_pos: num(campo(tr, 'eq_u_pos').value, 1), u_alto: Math.max(1, num(campo(tr, 'eq_u_alto').value, 1)) });
    });
    if (tbSw) tbSw.querySelectorAll('tr').forEach(function (tr) {
      out.push({ tr: tr, origen: 'switch', pref: 'sw', cara: 'frente', tipo: 'switch', nombre: campo(tr, 'sw_nombre').value.trim() || 'Switch nuevo',
                 u_pos: num(campo(tr, 'sw_u_pos').value, 1), u_alto: Math.max(1, num(campo(tr, 'sw_u_alto').value, 1)) });
    });
    if (tbDv) tbDv.querySelectorAll('tr').forEach(function (tr) {
      var u = campo(tr, 'dv_u_pos').value;
      if (!u) return;                                   // sin U = no está montado
      out.push({ tr: tr, origen: 'equipo', pref: 'dv', cara: 'frente', tipo: RACK_DE_EQUIPO[campo(tr, 'dv_tipo').value] || 'otro',
                 nombre: campo(tr, 'dv_nombre').value.trim() || 'Equipo nuevo',
                 u_pos: num(u, 1), u_alto: Math.max(1, num(campo(tr, 'dv_u_alto').value, 1)) });
    });
    return out;
  }

  /* equipos que comparten U (p. ej. media converters sobre una bandeja) se dibujan uno al lado del otro */
  function carriles(lista) {
    var orden = lista.slice().sort(function (a, b) { return a.u_pos - b.u_pos || b.u_alto - a.u_alto; });
    var grupo = [], fin = -1;
    function cerrar() {
      var libres = [];
      grupo.forEach(function (it) {
        var c = 0;
        while (libres[c] !== undefined && libres[c] >= it.u_pos) c += 1;
        libres[c] = it.u_pos + it.u_alto - 1; it.carril = c;
      });
      grupo.forEach(function (it) { it.carriles = libres.length; });
      grupo = [];
    }
    orden.forEach(function (it) {
      if (grupo.length && it.u_pos > fin) cerrar();
      grupo.push(it); fin = Math.max(fin, it.u_pos + it.u_alto - 1);
    });
    if (grupo.length) cerrar();
  }

  function esc(t) { var d = document.createElement('div'); d.textContent = t; return d.innerHTML; }

  /* <--- hecho por claude code (26-nov-2026): si el dibujo falla, se avisa en pantalla en vez de quedar en blanco */
  function pintar() {
    try { pintarRack(); } catch (e) {
      if (window.console) console.error('Vista del rack:', e);
      choques.className = 'small mt-2 text-danger';
      choques.textContent = 'No se pudo dibujar el rack (' + e.message + '). Use «Ver como lista» y avise a Soporte.';
    }
  }
  function pintarRack() {
    if (arrastrando) return;
    var todos = items();
    if (cajaCaras) ['frente', 'atras'].forEach(function (c) {
      cajaCaras.querySelector('[data-cuenta="' + c + '"]').textContent = todos.filter(function (it) { return it.cara === c; }).length;
    });
    var lista = todos.filter(function (it) { return it.cara === caraVista; });
    var maxU = lista.reduce(function (m, it) { return Math.max(m, it.u_pos + it.u_alto - 1); }, 0);
    var U = num(inputU && inputU.value, 0) || Math.max(12, maxU);
    body.style.height = (U * U_PX + 6) + 'px';
    ruler.innerHTML = '';
    for (var n = U; n >= 1; n--) {
      var r = document.createElement('div'); r.className = 'ru'; r.style.height = U_PX + 'px';
      r.textContent = (n % 2 === 0 || U <= 24) ? n : ''; ruler.appendChild(r);
    }
    /* <--- hecho por claude code (26-nov-2026): lo que cabe en las U de una bandeja se dibuja ENCIMA de ella */
    var bandejas = lista.filter(function (it) { return it.tipo === 'bandeja'; });
    bandejas.forEach(function (b) { b.hijos = []; });
    lista.forEach(function (it) {
      it.sobre = null;
      if (it.tipo === 'bandeja') return;
      var fin = it.u_pos + it.u_alto - 1;
      bandejas.some(function (b) {
        /* basta con que COMPARTA alguna U con la bandeja (un equipo de 2U puede sobresalir de una bandeja de 1U) */
        if (it.u_pos <= b.u_pos + b.u_alto - 1 && fin >= b.u_pos) { it.sobre = b; b.hijos.push(it); return true; }
        return false;
      });
    });
    carriles(lista.filter(function (it) { return !it.sobre; }));
    lista.sort(function (a, b) { return (a.sobre ? 1 : 0) - (b.sobre ? 1 : 0); });   // primero las bandejas, encima su carga
    body.innerHTML = '';
    var fuera = [], ocupadas = 0;
    lista.forEach(function (it) {
      var el = document.createElement('div');
      var topU = it.u_pos + it.u_alto - 1;
      var afuera = topU > U || it.u_pos < 1;
      if (afuera) fuera.push(it.nombre);
      el.className = 'ri ri-' + it.tipo + (afuera ? ' ub-fuera' : '') + (seleccion === it.tr ? ' ub-sel' : '');
      el.style.borderLeftColor = COLOR[it.tipo] || '#495057';
      el.style.top = (3 + Math.max(0, U - topU) * U_PX) + 'px';
      el.style.height = (Math.min(it.u_alto, U) * U_PX - 1) + 'px';
      if (it.sobre) {                                   // repartidos a lo ancho de su bandeja, dejando ver su ícono
        var b = it.sobre, m = b.hijos.length, k = b.hijos.indexOf(it);
        var anchoB = '((100% - 20px) / ' + b.carriles + ' - 2px)';
        var izqB = '(10px + (100% - 20px) * ' + b.carril + ' / ' + b.carriles + ')';
        el.style.left = 'calc(' + izqB + ' + 28px + (' + anchoB + ' - 32px) * ' + k + ' / ' + m + ')';
        el.style.right = 'auto'; el.style.width = 'calc((' + anchoB + ' - 32px) / ' + m + ' - 3px)';
        el.style.top = (5 + Math.max(0, U - topU) * U_PX) + 'px';
        el.style.height = Math.max(10, Math.min(it.u_alto, U) * U_PX - 5) + 'px';
        el.classList.add('ub-sobre');
      } else {
        var ancho = 'calc((100% - 20px) / ' + it.carriles + ')';
        el.style.left = 'calc(10px + (100% - 20px) * ' + it.carril + ' / ' + it.carriles + ')';
        el.style.right = 'auto'; el.style.width = 'calc(' + ancho + ' - 2px)';
      }
      if (it.tipo === 'bandeja' && it.hijos && it.hijos.length) {
        el.classList.add('ub-con-carga');
        it.titulo_extra = ' · lleva: ' + it.hijos.map(function (h) { return h.nombre; }).join(', ');
      }
      el.title = (it.sobre ? 'Sobre la bandeja · ' : '') + it.nombre + ' · U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') + (it.titulo_extra || '');
      el.innerHTML = '<i class="ti ' + (ICON[it.tipo] || 'ti-box') + '"></i><span class="ri-name">' + esc(it.nombre) + '</span>' +
        (it.origen !== 'rack' ? '<span class="ub-tag">' + (it.origen === 'switch' ? 'switch' : 'enlazable') + '</span>' : '') +
        '<span class="ri-u">U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') + '</span>';
      el.dataset.rid = idDe(it.tr);
      el._it = it;
      body.appendChild(el);
      ocupadas += it.u_alto;
    });
    resumen.textContent = (caraVista === 'atras' ? 'Parte de atrás · ' : 'Frente · ') + (lista.length ? (U + ' U · ' + lista.length + ' equipo' +
      (lista.length === 1 ? '' : 's')) : 'sin equipos de este lado.');
    choques.className = 'small mt-2 ' + (fuera.length ? 'text-danger' : 'text-muted');
    choques.textContent = fuera.length ? ('Fuera de las ' + U + ' U del gabinete: ' + fuera.join(', ') + '. Corrija su U o el total de U.') : '';
    if (seleccion && !document.body.contains(seleccion)) cerrarEditor();
  }

  /* ── editor: cada campo escribe en la MISMA fila del formulario ── */
  var CAMPOS = {
    eq: [['eq_tipo', 'Tipo', 6], ['eq_cara', 'Cara', 6], ['eq_nombre', 'Nombre / modelo', 12], ['eq_u_pos', 'U inicio', 6], ['eq_u_alto', 'Alto (U)', 6], ['eq_obs', 'Observaciones', 12]],
    sw: [['sw_nombre', 'Nombre', 12], ['sw_u_pos', 'U inicio', 6], ['sw_u_alto', 'Alto (U)', 6], ['sw_puertos', 'Puertos RJ45', 6], ['sw_sfp', 'SFP', 6]],
    dv: [['dv_tipo', 'Tipo', 12], ['dv_nombre', 'Nombre', 12], ['dv_ip', 'IP', 12], ['dv_u_pos', 'U inicio', 6], ['dv_u_alto', 'Alto (U)', 6], ['dv_obs', 'Observaciones', 12]]
  };
  function abrirEditor(it) {
    seleccion = it.tr;
    ed.vacio.hidden = true; ed.campos.hidden = false;
    ed.titulo.textContent = it.nombre;
    ed.origen.className = 'badge ' + (it.origen === 'rack' ? 'bg-secondary-lt text-secondary' : 'bg-blue-lt text-blue');
    ed.origen.textContent = it.origen === 'rack' ? 'Solo en el rack' : (it.origen === 'switch' ? 'Switch · paso 6' : 'Equipo enlazable · paso 6');
    ed.quitar.innerHTML = '<i class="ti ti-trash me-1"></i>' + (it.origen === 'equipo' ? 'Sacar del rack (sigue como equipo)' : 'Quitar');
    ed.form.innerHTML = '';
    CAMPOS[it.pref].forEach(function (c) {
      var orig = campo(it.tr, c[0]);
      if (!orig) return;
      var col = document.createElement('div'); col.className = 'col-' + c[2];
      var lab = document.createElement('label'); lab.className = 'form-label small mb-1'; lab.textContent = c[1];
      var x = orig.cloneNode(true);
      x.removeAttribute('name'); x.removeAttribute('required'); x.id = 'ub-ed-' + c[0];
      lab.setAttribute('for', x.id);
      x.value = orig.value; x.disabled = false;
      x.addEventListener('input', function () { orig.value = x.value; orig.dispatchEvent(new Event('input', { bubbles: true })); });
      x.addEventListener('change', function () { orig.value = x.value; orig.dispatchEvent(new Event('change', { bubbles: true })); });
      col.appendChild(lab); col.appendChild(x); ed.form.appendChild(col);
    });
    if (it.tipo === 'bandeja' && it.pref === 'eq') {     /* <--- hecho por claude code (26-nov-2026): cargar la bandeja */
      var fila = document.createElement('div'); fila.className = 'col-12';
      var fin = it.u_pos + it.u_alto - 1;
      fila.innerHTML = '<div class="small text-muted mb-1">Lo que tenga la U inicio entre ' + it.u_pos + (fin > it.u_pos ? ' y ' + fin : '') +
                       ' se dibuja encima de esta bandeja.</div>';
      var poner = document.createElement('button'); poner.type = 'button'; poner.className = 'btn btn-sm btn-outline-primary';
      poner.innerHTML = '<i class="ti ti-plus me-1"></i>Poner equipo encima';
      poner.addEventListener('click', function () {
        var cara = campo(it.tr, 'eq_cara') ? campo(it.tr, 'eq_cara').value : 'frente';
        document.getElementById('ub-eq-agregar').click();        // crea la fila (y luego abre su editor)
        var tr = tbEq.lastElementChild;
        if (!tr) return;
        campo(tr, 'eq_tipo').value = 'otro';
        campo(tr, 'eq_cara').value = cara;
        campo(tr, 'eq_u_pos').value = it.u_pos;
        campo(tr, 'eq_u_alto').value = 1;
        campo(tr, 'eq_u_pos').dispatchEvent(new Event('input', { bubbles: true }));
      });
      fila.appendChild(poner); ed.form.appendChild(fila);
    }
    if (it.origen !== 'rack') {
      var ir = document.createElement('div'); ir.className = 'col-12';
      var b = document.createElement('button'); b.type = 'button'; b.className = 'btn btn-sm btn-ghost-primary px-0';
      b.innerHTML = '<i class="ti ti-arrow-down me-1"></i>Ver la fila completa en el paso 6';
      b.addEventListener('click', function () {
        it.tr.scrollIntoView({ behavior: 'smooth', block: 'center' });
        it.tr.classList.remove('ub-fila-flash'); void it.tr.offsetWidth; it.tr.classList.add('ub-fila-flash');
      });
      ir.appendChild(b); ed.form.appendChild(ir);
    }
    pintar();
  }
  function cerrarEditor() {
    seleccion = null; ed.vacio.hidden = false; ed.campos.hidden = true; ed.form.innerHTML = '';
    body.querySelectorAll('.ub-sel').forEach(function (e) { e.classList.remove('ub-sel'); });
  }
  document.getElementById('ub-rack-editor-cerrar').addEventListener('click', cerrarEditor);
  ed.quitar.addEventListener('click', function () {
    if (!seleccion) return;
    var tr = seleccion;
    if (tr.parentNode === tbDv) {
      var u = campo(tr, 'dv_u_pos'); u.value = ''; u.dispatchEvent(new Event('input', { bubbles: true }));
    } else {
      var q = tr.querySelector('.ub-eq-quitar, .ub-fila-quitar');
      if (q) q.click(); else tr.remove();
    }
    cerrarEditor(); pintar();
  });
  function nombreDe(tr) {
    var n = tr.querySelector('[name$="_nombre"]');
    return n ? n.value.trim() : '';
  }

  /* ── tocar = editar · arrastrar = mover de U ── */
  body.addEventListener('pointerdown', function (ev) {
    var el = ev.target.closest('.ri');
    if (!el || !el._it) return;
    var it = el._it, y0 = ev.clientY, top0 = parseInt(el.style.top, 10) || 0, movido = false;
    var U = num(inputU && inputU.value, 0) || Math.max(12, parseInt(body.style.height, 10) / U_PX | 0);
    el.setPointerCapture(ev.pointerId);
    arrastrando = true;
    function mover(e) {
      var dy = e.clientY - y0;
      if (Math.abs(dy) > 4) movido = true;
      if (!movido) return;
      var top = Math.max(3, Math.min(3 + (U - it.u_alto) * U_PX, top0 + dy));
      el.style.top = (3 + Math.round((top - 3) / U_PX) * U_PX) + 'px';
    }
    function soltar() {
      el.removeEventListener('pointermove', mover); el.removeEventListener('pointerup', soltar);
      el.removeEventListener('pointercancel', soltar);
      arrastrando = false;
      if (movido) {
        var topU = U - Math.round((parseInt(el.style.top, 10) - 3) / U_PX);
        var u = campo(it.tr, it.pref + '_u_pos');
        var nuevo = Math.max(1, topU - it.u_alto + 1), delta = nuevo - it.u_pos;
        u.value = nuevo;
        (it.hijos || []).forEach(function (h) {           // la bandeja se lleva lo que tiene encima
          var hu = campo(h.tr, h.pref + '_u_pos');
          if (hu) hu.value = Math.max(1, h.u_pos + delta);
        });
        u.dispatchEvent(new Event('input', { bubbles: true }));
        if (seleccion === it.tr) abrirEditor(Object.assign({}, it, { nombre: nombreDe(it.tr) || it.nombre }));
      } else {
        abrirEditor(it);
      }
      pintar();
    }
    el.addEventListener('pointermove', mover); el.addEventListener('pointerup', soltar);
    el.addEventListener('pointercancel', soltar);
  });

  /* ── repintar ante cualquier cambio ── */
  form.addEventListener('input', function (ev) {
    var n = ev.target.name || '';
    if (/^(eq|sw|dv)_/.test(n) || n === 'g-unidades_rack') {
      pintar();
      if (seleccion && ev.target.closest('tr') === seleccion) {
        ed.titulo.textContent = nombreDe(seleccion) || ed.titulo.textContent;
        var espejo = document.getElementById('ub-ed-' + n);
        if (espejo && espejo !== document.activeElement) espejo.value = ev.target.value;
      }
    }
  });
  form.addEventListener('change', function (ev) {
    if (ev.target.name === 'eq_cara' && ev.target.closest('tr') === seleccion) { ponerCara(ev.target.value); return; }
    if (/^(eq|sw|dv)_/.test(ev.target.name || '')) pintar();
  });
  var obs = new MutationObserver(pintar);
  [tbEq, tbSw, tbDv].forEach(function (t) { if (t) obs.observe(t, { childList: true }); });

  /* «Ver como lista» muestra la tabla de siempre */
  var btnLista = document.getElementById('ub-eq-vista-lista'), tabla = document.getElementById('ub-eq-tabla');
  btnLista.addEventListener('click', function () {
    tabla.hidden = !tabla.hidden;
    btnLista.setAttribute('aria-expanded', String(!tabla.hidden));
    btnLista.innerHTML = tabla.hidden ? '<i class="ti ti-list me-1"></i>Ver como lista' : '<i class="ti ti-eye-off me-1"></i>Ocultar lista';
  });
  /* al agregar un equipo (botón o ingreso manual) se abre su editor */
  ['ub-eq-agregar', 'ub-btn-manual'].forEach(function (id) {
    var b = document.getElementById(id);
    if (b) b.addEventListener('click', function () {
      setTimeout(function () {
        var tr = tbEq.lastElementChild;
        if (!tr || !tabla.hidden) return;
        var cf = campo(tr, 'eq_cara'), c = cf && cf.value === 'atras' ? 'atras' : 'frente';
        if (caraVista !== c) ponerCara(c);                 // se muestra la cara donde quedó la fila nueva
        var el = body.querySelector('[data-rid="' + idDe(tr) + '"]');
        if (el && el._it) { abrirEditor(el._it); var n = document.getElementById('ub-ed-eq_nombre'); if (n) n.focus(); }
      }, 0);
    });
  });
  /* el escáner pide un redibujado al terminar (y suelta un arrastre que haya quedado a medias) */
  window.TC_UB_RACK = { repintar: function () { arrastrando = false; pintar(); } };
  pintar();
})();


/* <--- hecho por claude code (26-nov-2026): rack 3D que se arma equipo por equipo con el resultado del escaneo.
   Solo CSS 3D (sin librerías). Frente y parte de atrás en el mismo gabinete; se gira arrastrando o con los botones. */
(function () {
  var caja = document.getElementById('ub-r3');
  if (!caja) return;
  var escena = document.getElementById('ub-r3-escena'), rack = document.getElementById('ub-r3-rack'),
      pie = document.getElementById('ub-r3-pie');
  var rotY = -25, rotX = -12, anim = null;
  var GRUESO = { servidor: .8, nvr: .75, ups: .85, kvm: .6, switch: .45, router: .4, mikrotik: .4, firewall: .45,
                 bandeja: .65, mediaconv: .3, patch: .2, organizador: .25, pdu: .15, blank: .05, otro: .4 };

  function aplicar() { rack.style.transform = 'rotateX(' + rotX + 'deg) rotateY(' + rotY + 'deg)'; }
  function detener() { if (anim) cancelAnimationFrame(anim); anim = null; }
  function ir(destino, ms) {
    detener();
    var desde = rotY, t0 = null;
    function paso(t) {
      if (t0 === null) t0 = t;
      var k = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - k, 3);
      rotY = desde + (destino - desde) * e; aplicar();
      if (k < 1) anim = requestAnimationFrame(paso); else anim = null;
    }
    anim = requestAnimationFrame(paso);
  }
  function cercano(base) { return base + 360 * Math.round((rotY - base) / 360); }   // gira por el camino corto

  function div(clase, w, h, transform) {
    var el = document.createElement('div');
    el.className = clase;
    el.style.width = w + 'px'; el.style.height = h + 'px';
    el.style.left = (-w / 2) + 'px'; el.style.top = (-h / 2) + 'px';
    if (transform) el.style.transform = transform;
    return el;
  }

  function construir(d) {
    rack.innerHTML = '';
    var U = parseInt(d.unidades_rack, 10) || 42;
    var alto = escena.clientHeight || 430;
    /* proporción real: 19" de ancho ≈ 10.7 U, así un gabinete de 15U se ve más alto que ancho */
    var U3 = Math.max(5, Math.min(22, Math.floor((alto - 90) / U)));
    var H = U * U3, W = Math.max(110, Math.min(230, Math.round(U3 * 10.7))), D = Math.round(W * 0.9);
    rack.style.setProperty('--u3', U3 + 'px');

    /* gabinete: marco frontal y trasero con rieles, laterales, techo y piso */
    [['frente', 0], ['atras', 180]].forEach(function (c) {
      var f = div('ub-r3-cara ub-r3-hueco', W, H, 'rotateY(' + c[1] + 'deg) translateZ(' + (D / 2) + 'px)');
      f.innerHTML = '<span class="ub-r3-riel izq"></span><span class="ub-r3-riel der"></span>';
      rack.appendChild(f);
    });
    rack.appendChild(div('ub-r3-cara ub-r3-panel', D, H, 'rotateY(-90deg) translateZ(' + (W / 2) + 'px)'));
    rack.appendChild(div('ub-r3-cara ub-r3-panel', D, H, 'rotateY(90deg) translateZ(' + (W / 2) + 'px)'));
    rack.appendChild(div('ub-r3-cara ub-r3-panel', W, D, 'rotateX(90deg) translateZ(' + (H / 2) + 'px)'));
    rack.appendChild(div('ub-r3-cara ub-r3-panel', W, D, 'rotateX(-90deg) translateZ(' + (H / 2) + 'px)'));

    /* equipos: de abajo hacia arriba; los que se enciman en la misma cara van un poco más adelante y más angostos */
    var conU = [], sinU = 0, cuenta = { frente: 0, atras: 0 };
    (d.equipos || []).forEach(function (e) {
      var u = parseInt(e.u_pos, 10), h = Math.max(1, parseInt(e.u_alto, 10) || 1);
      if (!u || u < 1 || u > U) { sinU += 1; return; }
      conU.push({ e: e, u: u, h: Math.min(h, U - u + 1), cara: e.cara === 'atras' ? 'atras' : 'frente' });
    });
    conU.sort(function (a, b) { return a.u - b.u; });
    var puestos = [];
    conU.forEach(function (it, i) {
      cuenta[it.cara] += 1;
      var k = puestos.filter(function (p) { return p.cara === it.cara && p.u <= it.u + it.h - 1 && it.u <= p.u + p.h - 1; }).length;
      puestos.push(it);
      var hpx = it.h * U3 - 1, wpx = Math.max(50, W - 20 - k * Math.round(W * 0.15));
      var yc = (U - (it.u + it.h - 1)) * U3 + hpx / 2 - H / 2;
      var z = D / 2 - 1 + k * 4;
      var giro = it.cara === 'atras' ? 'rotateY(180deg) ' : '';
      var cont = div('ub-r3-item', wpx, hpx, giro + 'translate3d(0,' + yc + 'px,' + z + 'px)');
      var tipo = /^[a-z_]+$/.test(it.e.tipo || '') ? it.e.tipo : 'otro';
      var placa = document.createElement('div');
      placa.className = 'ub-r3-placa ub-r3-t-' + tipo;
      placa.textContent = hpx >= 8 ? (it.e.nombre || tipo) : '';
      placa.style.fontSize = Math.max(7, Math.min(11, Math.round(U3 * 0.5))) + 'px';
      placa.title = (it.cara === 'atras' ? 'Atrás · ' : 'Frente · ') + 'U' + it.u + ' · ' + (it.e.nombre || tipo);
      var demora = Math.min(i * 80, 2600) + 'ms';
      placa.style.animationDelay = demora;
      var tapa = document.createElement('div');
      tapa.className = 'ub-r3-tapa ub-r3-t-' + tipo;
      tapa.style.height = Math.round(D * (GRUESO[tipo] || .4)) + 'px';
      tapa.style.transform = 'rotateX(-90deg)';
      tapa.style.animationDelay = demora;
      cont.appendChild(tapa); cont.appendChild(placa);
      rack.appendChild(cont);
    });
    pie.textContent = cuenta.frente + ' al frente · ' + cuenta.atras + ' atrás' +
                      (sinU ? ' · ' + sinU + ' sin U (no se dibujan)' : '') + ' · arrastre para girar';
  }

  window.TC_UB_RACK3D = {
    mostrar: function (d) {
      caja.hidden = false;
      construir(d);
      rotY = -200; aplicar();
      ir(-25, 4200);                      // entra girando: se ve la parte de atrás y termina de frente
    },
    ocultar: function () { detener(); caja.hidden = true; rack.innerHTML = ''; }
  };

  caja.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-r3]');
    if (!b) return;
    var a = b.dataset.r3;
    if (a === 'cerrar') { window.TC_UB_RACK3D.ocultar(); return; }
    if (a === 'frente') ir(cercano(-20), 900);
    else if (a === 'atras') ir(cercano(160), 900);
    else if (a === 'girar') ir(rotY + 360, 3000);
  });

  var drag = null;
  escena.addEventListener('pointerdown', function (ev) {
    detener();
    drag = { x: ev.clientX, y: ev.clientY, ry: rotY, rx: rotX };
    escena.classList.add('agarrando');
    try { escena.setPointerCapture(ev.pointerId); } catch (e) { /* sin captura: igual funciona */ }
  });
  escena.addEventListener('pointermove', function (ev) {
    if (!drag) return;
    rotY = drag.ry + (ev.clientX - drag.x) * 0.6;
    rotX = Math.max(-40, Math.min(25, drag.rx - (ev.clientY - drag.y) * 0.3));
    aplicar();
  });
  function soltar() { drag = null; escena.classList.remove('agarrando'); }
  escena.addEventListener('pointerup', soltar);
  escena.addEventListener('pointercancel', soltar);
})();


/* <--- hecho por claude code (26-nov-2026): con un gabinete EXISTENTE elegido, enlaces a editar sus datos y a ver su rack */
(function () {
  var sel = document.getElementById('sel-gabinete'), caja = document.getElementById('ub-gab-existente');
  if (!sel || !caja) return;
  function actualizar() {
    var v = sel.value, ok = /^[0-9]+$/.test(v) && !sel.disabled;
    caja.hidden = !ok;
    if (!ok) return;
    document.getElementById('ub-gab-editar').href = caja.dataset.editar.replace('/0/', '/' + v + '/');
    document.getElementById('ub-gab-rack').href = caja.dataset.rack.replace('/0/', '/' + v + '/');
  }
  sel.addEventListener('change', actualizar);
  actualizar();
})();

/* <--- hecho por claude code (26-nov-2026): lo mismo para una ubicación existente (sus datos se editan aparte) */
(function () {
  var sel = document.getElementById('sel-ubicacion'), caja = document.getElementById('ub-ubi-existente');
  if (!sel || !caja) return;
  function actualizar() {
    var v = sel.value, ok = /^[0-9]+$/.test(v) && !sel.disabled;
    caja.hidden = !ok;
    if (ok) document.getElementById('ub-ubi-editar').href = caja.dataset.editar.replace('/0/', '/' + v + '/');
  }
  sel.addEventListener('change', actualizar);
  actualizar();
})();

/* <--- hecho por claude code (26-nov-2026): rack del gabinete EXISTENTE elegido en el paso 4 (solo lectura) */
(function () {
  var sel = document.getElementById('sel-gabinete'), caja = document.getElementById('ub-gab-rack-vista');
  if (!sel || !caja) return;
  var ruler = document.getElementById('ub-ro-ruler'), body = document.getElementById('ub-ro-body'),
      resumen = document.getElementById('ub-ro-resumen');
  var U_PX = 34, datos = null, cara = 'frente', pedido = 0;
  var ICON = { switch: 'ti-topology-star-3', patch: 'ti-layout-grid', servidor: 'ti-server-2', firewall: 'ti-shield-lock',
    router: 'ti-router', nvr: 'ti-device-cctv', mediaconv: 'ti-arrows-exchange', bandeja: 'ti-layout-rows', pdu: 'ti-plug',
    organizador: 'ti-line-dashed', kvm: 'ti-device-desktop', ups: 'ti-battery-2', blank: 'ti-minus', otro: 'ti-box' };
  function esc(t) { var d = document.createElement('div'); d.textContent = t || ''; return d.innerHTML; }

  function pintar() {
    if (!datos) return;
    var U = datos.unidades, todos = datos.items;
    caja.querySelectorAll('[data-ro-cuenta]').forEach(function (b) {
      b.textContent = todos.filter(function (it) { return (it.cara || 'frente') === b.dataset.roCuenta; }).length;
    });
    caja.querySelectorAll('[data-ro-cara]').forEach(function (b) {
      b.className = 'btn ' + (b.dataset.roCara === cara ? 'btn-primary' : 'btn-outline-primary');
    });
    body.style.height = (U * U_PX + 6) + 'px';
    ruler.innerHTML = '';
    for (var n = U; n >= 1; n--) {
      var r = document.createElement('div'); r.className = 'ru'; r.style.height = U_PX + 'px';
      r.textContent = (n % 2 === 0 || U <= 24) ? n : ''; ruler.appendChild(r);
    }
    var lista = todos.filter(function (it) { return (it.cara || 'frente') === cara; })
                     .map(function (it) { return Object.assign({ hijos: [], sobre: null }, it); });
    var bandejas = lista.filter(function (it) { return it.tipo === 'bandeja'; });
    lista.forEach(function (it) {                       // lo que comparte U con una bandeja va encima de ella
      if (it.tipo === 'bandeja') return;
      var fin = it.u_pos + it.u_alto - 1;
      bandejas.some(function (b) {
        if (it.u_pos <= b.u_pos + b.u_alto - 1 && fin >= b.u_pos) { it.sobre = b; b.hijos.push(it); return true; }
        return false;
      });
    });
    var sueltos = lista.filter(function (it) { return !it.sobre; }).sort(function (a, b) { return a.u_pos - b.u_pos; });
    var grupo = [], finG = -1;                          // carriles: equipos encimados lado a lado
    function cerrar() {
      var libres = [];
      grupo.forEach(function (it) { var c = 0; while (libres[c] !== undefined && libres[c] >= it.u_pos) c += 1; libres[c] = it.u_pos + it.u_alto - 1; it.carril = c; });
      grupo.forEach(function (it) { it.carriles = libres.length; }); grupo = [];
    }
    sueltos.forEach(function (it) { if (grupo.length && it.u_pos > finG) cerrar(); grupo.push(it); finG = Math.max(finG, it.u_pos + it.u_alto - 1); });
    if (grupo.length) cerrar();
    body.innerHTML = '';
    sueltos.concat(lista.filter(function (it) { return it.sobre; })).forEach(function (it) {
      var el = document.createElement('div'), topU = it.u_pos + it.u_alto - 1;
      el.className = 'ri ri-' + it.tipo;
      el.style.borderLeftColor = it.color || '#495057';
      if (it.sobre) {
        var b = it.sobre, m = b.hijos.length, k = b.hijos.indexOf(it);
        var anchoB = '((100% - 20px) / ' + b.carriles + ' - 2px)', izqB = '(10px + (100% - 20px) * ' + b.carril + ' / ' + b.carriles + ')';
        el.style.left = 'calc(' + izqB + ' + 28px + (' + anchoB + ' - 32px) * ' + k + ' / ' + m + ')';
        el.style.width = 'calc((' + anchoB + ' - 32px) / ' + m + ' - 3px)';
        el.style.top = (5 + Math.max(0, U - topU) * U_PX) + 'px';
        el.style.height = Math.max(10, it.u_alto * U_PX - 5) + 'px';
        el.classList.add('ub-sobre');
      } else {
        el.style.left = 'calc(10px + (100% - 20px) * ' + it.carril + ' / ' + it.carriles + ')';
        el.style.width = 'calc((100% - 20px) / ' + it.carriles + ' - 2px)';
        el.style.top = (3 + Math.max(0, U - topU) * U_PX) + 'px';
        el.style.height = (it.u_alto * U_PX - 1) + 'px';
        if (it.tipo === 'bandeja' && it.hijos.length) el.classList.add('ub-con-carga');
      }
      el.style.right = 'auto';
      el.title = it.nombre + ' · U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') +
                 (it.hijos.length ? ' · lleva: ' + it.hijos.map(function (h) { return h.nombre; }).join(', ') : '');
      el.innerHTML = '<i class="ti ' + (ICON[it.tipo] || 'ti-box') + '"></i><span class="ri-name">' + esc(it.nombre) + '</span>' +
                     '<span class="ri-u">U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') + '</span>';
      body.appendChild(el);
    });
    resumen.textContent = datos.nombre + ' · ' + U + ' U · ' + (lista.length ? lista.length + ' equipo' + (lista.length === 1 ? '' : 's') +
      (cara === 'atras' ? ' atrás' : ' al frente') : 'sin equipos ' + (cara === 'atras' ? 'atrás' : 'al frente')) + ' · se edita en «Ver rack».';
  }

  /* paso 5: lo YA registrado del gabinete (switches, equipos y enlaces), solo lectura, con su enlace para editar */
  function tabla(id, titulo, cols, filas) {
    var cont = document.getElementById(id);
    if (!cont) return;
    if (!filas || !filas.length) { cont.hidden = true; cont.innerHTML = ''; return; }
    var h = '<div class="small fw-semibold text-green mb-1"><i class="ti ti-circle-check me-1"></i>' + titulo + ' (' + filas.length + ')</div>' +
            '<div class="table-responsive mb-2"><table class="table table-sm table-vcenter ub-tabla-reg"><thead><tr>' +
            cols.map(function (c) { return '<th>' + c[0] + '</th>'; }).join('') + '<th></th></tr></thead><tbody>';
    filas.forEach(function (f) {
      h += '<tr>' + cols.map(function (c) { var v = f[c[1]]; return '<td>' + (v === true ? 'Sí' : v === false ? 'No' : esc(v === '' || v == null ? '—' : String(v))) + '</td>'; }).join('') +
           '<td class="text-end"><a href="' + esc(f.url) + '" class="btn btn-sm btn-ghost-secondary" title="Editar" target="_blank" rel="noopener"><i class="ti ti-edit"></i></a></td></tr>';
    });
    cont.innerHTML = h + '</tbody></table></div>';
    cont.hidden = false;
  }
  function registrados(r) {
    r = r || {};
    tabla('ub-reg-sw', 'Ya registrados en este gabinete', [['Nombre', 'nombre'], ['Marca', 'marca'], ['Modelo', 'modelo'], ['IP admin.', 'ip'], ['Puertos', 'puertos'], ['SFP', 'sfp'], ['PoE', 'poe'], ['Rack', 'u']], r.switches);
    tabla('ub-reg-dv', 'Ya registrados en este gabinete', [['Tipo', 'tipo'], ['Nombre', 'nombre'], ['IP', 'ip'], ['Rack', 'u']], r.equipos);
    tabla('ub-reg-ln', 'Enlaces ya registrados', [['Origen', 'origen'], ['Puerto', 'p_origen'], ['Destino', 'destino'], ['Puerto', 'p_destino'], ['Tipo', 'tipo'], ['Modo', 'modo'], ['VLAN nativa', 'vlan'], ['VLAN permitidas', 'vlans']], r.enlaces);
  }

  function cargar() {
    var v = sel.value;
    datos = null;
    registrados(null);
    if (!/^[0-9]+$/.test(v) || sel.disabled) { caja.hidden = true; return; }
    var mio = ++pedido;
    fetch(caja.dataset.url.replace('/0/', '/' + v + '/'), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (mio !== pedido || !d.ok) return;
        datos = d; cara = 'frente'; caja.hidden = false; pintar();
        registrados(d.registrado || {});
      })
      .catch(function () { caja.hidden = true; });
  }
  caja.addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-ro-cara]');
    if (b) { cara = b.dataset.roCara; pintar(); }
  });
  sel.addEventListener('change', cargar);
  cargar();
})();
