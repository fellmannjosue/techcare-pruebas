/* <--- hecho por claude code: elevación de rack. Numeración estándar (U1 abajo, U42 arriba),
   caras frente/atrás, arrastre por U y tipo bandeja. */
(function () {
  var cfg = document.getElementById('rack-cfg'); if (!cfg) return;
  var CSRF = cfg.dataset.csrf, U = parseInt(cfg.dataset.unidades, 10) || 42;
  var URL_ADD = cfg.dataset.add, URL_EDIT = cfg.dataset.edit, URL_MOVE = cfg.dataset.move, URL_DEL = cfg.dataset.del;
  /* <--- hecho por claude code (27-nov-2026): MISMO dibujo que el rack del registro de Infraestructura
     (U de 20 px, gabinete angosto con marco, equipos que comparten U lado a lado, carga encima de la bandeja) */
  var U_PX = 20;
  var body = document.getElementById('rack-body'), ruler = document.getElementById('rack-ruler');
  function J(v) { try { return JSON.parse(v || '[]'); } catch (e) { return []; } }
  function post(url, data) {
    return fetch(url, { method: 'POST', headers: { 'X-CSRFToken': CSRF, 'Content-Type': 'application/x-www-form-urlencoded' }, body: new URLSearchParams(data) })
      .then(function (r) { return r.json(); });
  }
  function esc(s) { var d = document.createElement('div'); d.textContent = s || ''; return d.innerHTML; }

  var ICON = {
    switch: 'ti-topology-star-3', patch: 'ti-layout-grid', servidor: 'ti-server-2',
    firewall: 'ti-shield-lock', router: 'ti-router', nvr: 'ti-device-cctv', mediaconv: 'ti-arrows-exchange',
    bandeja: 'ti-layout-rows', pdu: 'ti-plug', organizador: 'ti-line-dashed',
    kvm: 'ti-device-desktop', ups: 'ti-battery-2', blank: 'ti-minus', otro: 'ti-box'
  };

  body.style.height = (U * U_PX + 6) + 'px';
  for (var n = U; n >= 1; n--) {       // regla: arriba el número más alto (U), abajo el 1
    var r = document.createElement('div'); r.className = 'ru'; r.style.height = U_PX + 'px';
    r.textContent = (n % 2 === 0 || U <= 24) ? n : ''; ruler.appendChild(r);
  }
  function topDe(it) { return 3 + (U - (it.u_pos + it.u_alto - 1)) * U_PX; }

  var ALL = [];        // todos los ítems (ambas caras)
  var ITEMS = {};      // id -> {el,data} de la cara visible
  var cara = 'frente';

  function cargarBandejas(lista) {     // lo que comparte U con una bandeja (misma cara) va ENCIMA de ella
    var bandejas = lista.filter(function (it) { return it.tipo === 'bandeja'; });
    bandejas.forEach(function (b) { b._hijos = []; });
    lista.forEach(function (it) {
      it._sobre = null;
      if (it.tipo === 'bandeja') return;
      var fin = it.u_pos + it.u_alto - 1;
      bandejas.some(function (b) {
        if (it.u_pos <= b.u_pos + b.u_alto - 1 && fin >= b.u_pos) { it._sobre = b; b._hijos.push(it); return true; }
        return false;
      });
    });
  }
  function carriles(lista) {           // equipos que comparten U (p. ej. dos UPS) se dibujan uno al lado del otro
    var orden = lista.slice().sort(function (a, b) { return a.u_pos - b.u_pos || b.u_alto - a.u_alto; });
    var grupo = [], fin = -1;
    function cerrar() {
      var libres = [];
      grupo.forEach(function (it) {
        var c = 0;
        while (libres[c] !== undefined && libres[c] >= it.u_pos) c += 1;
        libres[c] = it.u_pos + it.u_alto - 1; it._carril = c;
      });
      grupo.forEach(function (it) { it._carriles = libres.length; });
      grupo = [];
    }
    orden.forEach(function (it) {
      if (grupo.length && it.u_pos > fin) cerrar();
      grupo.push(it); fin = Math.max(fin, it.u_pos + it.u_alto - 1);
    });
    if (grupo.length) cerrar();
  }
  function pinta(el, it) {
    var topU = it.u_pos + it.u_alto - 1;
    el.className = 'ri ri-' + it.tipo; el.dataset.id = it.id;
    el.style.borderLeftColor = it.color || '#495057';
    el.style.right = 'auto';
    if (it._sobre) {
      var b = it._sobre, m = b._hijos.length, k = b._hijos.indexOf(it);
      var anchoB = '((100% - 20px) / ' + b._carriles + ' - 2px)', izqB = '(10px + (100% - 20px) * ' + b._carril + ' / ' + b._carriles + ')';
      el.style.left = 'calc(' + izqB + ' + 28px + (' + anchoB + ' - 32px) * ' + k + ' / ' + m + ')';
      el.style.width = 'calc((' + anchoB + ' - 32px) / ' + m + ' - 3px)';
      el.style.top = (topDe(it) + 2) + 'px';
      el.style.height = Math.max(10, it.u_alto * U_PX - 5) + 'px';
      el.classList.add('ub-sobre');
    } else {
      el.style.left = 'calc(10px + (100% - 20px) * ' + it._carril + ' / ' + it._carriles + ')';
      el.style.width = 'calc((100% - 20px) / ' + it._carriles + ' - 2px)';
      el.style.top = topDe(it) + 'px';
      el.style.height = (it.u_alto * U_PX - 1) + 'px';
      if (it.tipo === 'bandeja' && it._hijos && it._hijos.length) el.classList.add('ub-con-carga');
    }
    el.title = (it._sobre ? 'Sobre la bandeja · ' : '') + it.nombre + ' · U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') +
               (it._hijos && it._hijos.length ? ' · lleva: ' + it._hijos.map(function (h) { return h.nombre; }).join(', ') : '');
    el.innerHTML = '<i class="ti ' + (ICON[it.tipo] || 'ti-box') + '"></i>' +
      '<span class="ri-name">' + esc(it.nombre) + '</span><span class="ri-u">U' + it.u_pos + (it.u_alto > 1 ? '–' + topU : '') + '</span>';
  }
  function render(it) {
    var el = document.createElement('div'); pinta(el, it);
    body.appendChild(el); ITEMS[it.id] = { el: el, data: it }; return el;
  }
  function contarCaras() {
    var nF = ALL.filter(function (it) { return (it.cara || 'frente') === 'frente'; }).length;
    var on = function (c) { return cara === c ? 'bg-white text-primary' : 'bg-primary-lt text-primary'; };
    btnF.innerHTML = 'Frente <span class="badge ' + on('frente') + ' ms-1">' + nF + '</span>';
    btnA.innerHTML = 'Atrás <span class="badge ' + on('atras') + ' ms-1">' + (ALL.length - nF) + '</span>';
  }
  function repintarCara() {
    body.innerHTML = ''; ITEMS = {};
    var lista = ALL.filter(function (it) { return (it.cara || 'frente') === cara; });
    cargarBandejas(lista);
    carriles(lista.filter(function (it) { return !it._sobre; }));
    lista.sort(function (a, b) { return (a._sobre ? 1 : 0) - (b._sobre ? 1 : 0); }).forEach(render);
    contarCaras();
  }

  // ── Arrastre vertical (cambia la U inferior); un solo juego de manejadores para todo el rack ──
  var drag = null;
  body.addEventListener('mousedown', function (e) {
    var el = e.target.closest('.ri');
    if (!el || !ITEMS[el.dataset.id]) return;
    drag = { el: el, d: ITEMS[el.dataset.id].data, sy: e.clientY, top0: parseInt(el.style.top, 10) || 0, moved: false };
    e.preventDefault();
  });
  document.addEventListener('mousemove', function (e) {
    if (!drag) return;
    if (Math.abs(e.clientY - drag.sy) > 3) drag.moved = true;
    var top = Math.min(3 + (U - drag.d.u_alto) * U_PX, Math.max(3, drag.top0 + (e.clientY - drag.sy)));
    drag.el.style.top = top + 'px';
  });
  document.addEventListener('mouseup', function () {
    if (!drag) return;
    var g = drag, d = g.d; drag = null;
    if (g.moved) {
      var topU = U - Math.round((parseInt(g.el.style.top, 10) - 3) / U_PX);   // U del borde superior
      var upos = Math.min(U - d.u_alto + 1, Math.max(1, topU - d.u_alto + 1));
      var delta = upos - d.u_pos;
      d.u_pos = upos;
      post(URL_MOVE.replace('/0/', '/' + d.id + '/'), { u_pos: upos });
      (d._hijos || []).forEach(function (h) {          // la bandeja se lleva lo que tiene encima
        h.u_pos = Math.min(U - h.u_alto + 1, Math.max(1, h.u_pos + delta));
        post(URL_MOVE.replace('/0/', '/' + h.id + '/'), { u_pos: h.u_pos });
      });
      repintarCara();
    } else {
      cargarEdicion(d);
    }
  });

  // ── Caras (frente / atrás) ──
  var btnF = document.getElementById('cara-frente'), btnA = document.getElementById('cara-atras');
  function setCara(c) {
    cara = c;
    btnF.className = 'btn ' + (c === 'frente' ? 'btn-primary' : 'btn-outline-primary');
    btnA.className = 'btn ' + (c === 'atras' ? 'btn-primary' : 'btn-outline-primary');
    if (fCara) fCara.value = c;
    modoAgregar(); repintarCara();
  }
  btnF.addEventListener('click', function () { setCara('frente'); });
  btnA.addEventListener('click', function () { setCara('atras'); });

  // ── Formulario (agregar / editar) ──
  var fTitle = document.getElementById('ri-form-title');
  var fNom = document.getElementById('ri-nombre'), fTipo = document.getElementById('ri-tipo');
  var fCara = document.getElementById('ri-cara');
  var fUpos = document.getElementById('ri-upos'), fUalto = document.getElementById('ri-ualto');
  var fVinc = document.getElementById('ri-vinc'), fColor = document.getElementById('ri-color');
  var bAdd = document.getElementById('ri-add'), editBtns = document.getElementById('ri-editbtns');
  var bSave = document.getElementById('ri-save'), bDel = document.getElementById('ri-del'), bCancel = document.getElementById('ri-cancel');
  var editId = null;

  function splitVinc() {
    var v = fVinc.value;
    if (v.charAt(0) === 's') return { ref_kind: 'switch', ref_pk: v.slice(2) };
    if (v.charAt(0) === 'd') return { ref_kind: 'device', ref_pk: v.slice(2) };
    return { ref_kind: '', ref_pk: '' };
  }
  function payload() {
    var vc = splitVinc();
    return { nombre: fNom.value || 'Equipo', tipo: fTipo.value, cara: fCara.value,
      u_pos: fUpos.value || 1, u_alto: fUalto.value || 1, color: fColor.value, ref_kind: vc.ref_kind, ref_pk: vc.ref_pk };
  }
  function modoAgregar() {
    if (document.getElementById('ri-confirmar')) document.getElementById('ri-confirmar').hidden = true;
    if (document.getElementById('ri-encima')) document.getElementById('ri-encima').hidden = true;
    editId = null; fTitle.textContent = 'Agregar equipo';
    bAdd.style.display = ''; editBtns.style.setProperty('display', 'none', 'important');
    fNom.value = ''; fVinc.value = ''; if (fCara) fCara.value = cara;
  }
  function cargarEdicion(d) {
    if (document.getElementById('ri-confirmar')) document.getElementById('ri-confirmar').hidden = true;
    editId = d.id; fTitle.textContent = 'Editar equipo';
    fNom.value = d.nombre || ''; fTipo.value = d.tipo || 'switch'; fCara.value = d.cara || 'frente';
    fUpos.value = d.u_pos; fUalto.value = d.u_alto; fColor.value = d.color || '#495057';
    fVinc.value = d.ref || '';
    bAdd.style.display = 'none'; editBtns.style.setProperty('display', 'flex', 'important');
    editData = d;
    if (bEncima) bEncima.hidden = d.tipo !== 'bandeja';
  }
  /* <--- hecho por claude code (27-nov-2026): «Poner equipo encima» = formulario de agregar ya ubicado en la U de la bandeja */
  var editData = null, bEncima = document.getElementById('ri-encima');
  if (bEncima) bEncima.addEventListener('click', function () {
    var b = editData;
    if (!b) return;
    modoAgregar();
    fTitle.textContent = 'Agregar sobre «' + (b.nombre || 'la bandeja') + '»';
    fTipo.value = 'otro'; fCara.value = b.cara || 'frente';
    fUpos.value = b.u_pos; fUalto.value = 1;
    fNom.focus();
  });

  bAdd.addEventListener('click', function () {
    post(URL_ADD, payload()).then(function (r) {
      if (!r.ok) return;
      ALL.push(r.it);
      if ((r.it.cara || 'frente') === cara) render(r.it);
      fNom.value = '';
    });
  });
  bSave.addEventListener('click', function () {
    if (!editId) return;
    post(URL_EDIT.replace('/0/', '/' + editId + '/'), payload()).then(function (r) {
      if (!r.ok) return;
      for (var i = 0; i < ALL.length; i++) if (ALL[i].id === r.it.id) ALL[i] = r.it;
      modoAgregar(); repintarCara();
    });
  });
  /* <--- hecho por claude code (27-nov-2026): confirmar dentro de la página, no con confirm() del navegador */
  var cBox = document.getElementById('ri-confirmar');
  function ocultarConfirmar() { if (cBox) cBox.hidden = true; }
  bDel.addEventListener('click', function () {
    if (!editId || !cBox) return;
    document.getElementById('ri-confirmar-nombre').textContent = '«' + (fNom.value || 'este equipo') + '»';
    cBox.hidden = false;
    document.getElementById('ri-confirmar-no').focus();
  });
  if (cBox) {
    document.getElementById('ri-confirmar-no').addEventListener('click', ocultarConfirmar);
    document.getElementById('ri-confirmar-si').addEventListener('click', function () {
      if (!editId) return;
      var id = editId;
      ocultarConfirmar();
      post(URL_DEL.replace('/0/', '/' + id + '/'), {}).then(function () {
        ALL = ALL.filter(function (x) { return x.id !== id; });
        modoAgregar(); repintarCara();
      });
    });
  }
  bCancel.addEventListener('click', modoAgregar);

  // ── Carga inicial ──
  ALL = J(cfg.dataset.items);
  setCara('frente');
})();
