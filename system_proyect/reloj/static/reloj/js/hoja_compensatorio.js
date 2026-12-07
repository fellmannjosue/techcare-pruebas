/* <--- hecho por claude code (16-nov-2026): hoja «Cálculo compensatorio» por empleado — autoguardado y fórmula de derecho a días */
(function () {
  var cfg = document.getElementById('hoja-config');
  if (!cfg) return;
  var URL_HOJA = cfg.dataset.url, CSRF_HOJA = cfg.dataset.csrf, ANIO_HOJA = cfg.dataset.anio;
  var EDITA = cfg.dataset.edit === '1';
  var FACTOR = parseFloat(cfg.dataset.factor) || 8;   // <--- hecho por claude code (07-dic-2026): horas por día (8.8 desde el Excel 2026)

  function num(v) { var n = parseFloat(String(v || '').replace(',', '.')); return isNaN(n) ? 0 : n; }
  function fmt(n) { return Math.round(n * 1000) / 1000; }
  function f2(n) { return (Math.round(n * 100) / 100).toFixed(2); }   // <--- (07-dic-2026) en pantalla, dos decimales como el Excel
  function fecha(v) { if (!v || parseInt(v.slice(0, 4), 10) < 2000) return null; var d = new Date(v + 'T00:00:00'); return isNaN(d) ? null : d; }

  // Fórmula 1: años cumplidos entre ingreso y corte → 1=10, 2=12, 3=15, 4 o más=20 (menos de 1 = 0)
  function derecho(ing, corte) {
    if (!ing || !corte || corte < ing) return 0;
    var a = corte.getFullYear() - ing.getFullYear();
    if (corte.getMonth() < ing.getMonth() || (corte.getMonth() === ing.getMonth() && corte.getDate() < ing.getDate())) a--;
    if (a < 1) return 0;
    return a === 1 ? 10 : a === 2 ? 12 : a === 3 ? 15 : 20;
  }

  function dmY(d) { return d ? ('0' + d.getDate()).slice(-2) + '/' + ('0' + (d.getMonth() + 1)).slice(-2) + '/' + String(d.getFullYear()).slice(-2) : '—'; }

  function recalcular(hoja) {
    var ing = fecha(hoja.querySelector('[data-k=fecha_ingreso]').value);
    var corte = fecha(hoja.querySelector('[data-k=fecha_corte]').value);
    hoja.querySelector('.hc-derecho').textContent = derecho(ing, corte);
    var rango = hoja.querySelector('.hc-rango');
    if (rango) rango.textContent = dmY(ing) + ' - ' + dmY(corte);
    // Fórmulas (usuario 16-nov-2026): Saldo de vacación = Derecho − Deuda; Permiso = suma de los días elegidos del detalle;
    // Saldo vacación (año actual) = Saldo de vacación − Permiso
    var der = derecho(ing, corte);
    var saldoAnt = der - num(hoja.querySelector('[data-k=deuda]').value);
    hoja.querySelector('[data-k=saldo_ant]').value = fmt(saldoAnt);
    var filas = hoja.querySelectorAll('.hc-det-fila');
    // Detalle: horas = días × FACTOR; Días que necesita = suma de los días del detalle (cierre ANA)
    var totDias = 0, hayDias = false;
    filas.forEach(function (tr) {
      var dv = tr.querySelector('[data-d=dias]').value;
      tr.querySelector('[data-d=horas]').value = dv.trim() === '' ? '' : f2(num(dv) * FACTOR);
      if (dv.trim() !== '') hayDias = true;
      totDias += num(dv);
    });
    hoja.querySelector('[data-k=dias_necesita]').value = hayDias ? fmt(totDias) : '';
    var perm = 0;
    hoja._sel = (hoja._sel || []).filter(function (i) { return i < filas.length; });
    hoja._sel.forEach(function (i) { perm += num(filas[i].querySelector('[data-d=dias]').value); });
    hoja.querySelector('[data-k=permiso_vac]').value = hoja._sel.length ? fmt(perm) : '';
    hoja.querySelector('.hc-perm-val').textContent = hoja._sel.length ? fmt(perm) : '—';
    hoja.querySelector('[data-k=saldo_act]').value = fmt(saldoAnt - perm);
    // Días que debe compensar = Días que necesita − Saldo vacación; Horas a compensar = días × FACTOR
    var debe = (hayDias ? totDias : 0) - (saldoAnt - perm);
    hoja.querySelector('[data-k=dias_compensar]').value = fmt(debe);
    hoja.querySelector('[data-k=horas_compensar]').value = fmt(debe * FACTOR);
    // Extra 3 días (solo con «Tiene derecho»): Pendiente = Debe tomar − Tomadas; Saldo = Hechas − Debe tomar;
    // Disponible extra = ese saldo (0 sin el derecho)
    var on = hoja.querySelector('.hc-3dias-chk') && hoja.querySelector('.hc-3dias-chk').checked;
    var tabla3 = hoja.querySelector('.hc-extra');
    if (tabla3) tabla3.classList.toggle('hc-off', !on);
    var ex = {};
    ['ex_hechas', 'ex_debe_tomar', 'ex_tomadas'].forEach(function (k) {
      var inp = hoja.querySelector('[data-k=' + k + ']');
      ex[k] = on ? num(inp.dataset.orig) : 0;
      inp.value = fmt(ex[k]);
    });
    hoja.querySelector('[data-k=ex_pendiente]').value = fmt(ex.ex_debe_tomar - ex.ex_tomadas);
    var saldo3 = ex.ex_hechas - ex.ex_debe_tomar;
    hoja.querySelector('[data-k=ex_saldo]').value = fmt(saldo3);
    hoja.querySelector('[data-k=disponible_extra]').value = fmt(on ? saldo3 : 0);
    // Total trabajado = Horas compensada + Disponible extra; Saldo final disponible = Total trabajado − Horas a compensar
    var total = num(hoja.querySelector('[data-k=horas_compensada]').value) + num(hoja.querySelector('[data-k=disponible_extra]').value);
    hoja.querySelector('[data-k=total_trabajado]').value = fmt(total);
    hoja.querySelector('[data-k=saldo_final]').value = fmt(total - debe * FACTOR);
    cierre(hoja, ing, num(hoja.querySelector('[data-k=deuda]').value), hayDias ? totDias : 0, total);
    pintarMenu(hoja);
    ['dias', 'horas'].forEach(function (k) {
      var t = 0, hay = false;
      hoja.querySelectorAll('.hc-det-fila [data-d=' + k + ']').forEach(function (i) { if (i.value.trim() !== '') hay = true; t += num(i.value); });
      hoja.querySelector('[data-tot=' + k + ']').textContent = hay ? f2(t) : '';
    });
  }


  // <--- hecho por claude code (07-dic-2026): hoja «Cierre» (Excel COMPENSATORIO ACTUALIZADO 2026)
  // Saldo = Derecho (al corte del cierre) − Deuda; Días a compensar = Necesita − Saldo; Horas = × FACTOR;
  // Saldo final h = Tiempo realizado (auto = Total trabajado) − Horas; días = ÷ FACTOR; Disponible = días − Semana Santa
  function diasHoras(d) {
    if (d < 0) return 'Debe ' + f2(-d * FACTOR) + ' h (' + f2(-d) + ' días)';
    var dias = Math.floor(d + 1e-9), h = Math.round((d - dias) * FACTOR * 10) / 10;
    if (h >= FACTOR) { dias += 1; h = 0; }   // 0.999… días no debe salir como «8.8 horas»
    return dias + (dias === 1 ? ' día' : ' días') + ' y ' + h + (h === 1 ? ' hora' : ' horas');
  }
  function cierre(hoja, ing, deuda, necesita, totalTrab) {
    var cajaCorte = hoja.querySelector('[data-k=cierre_corte]');
    if (!cajaCorte) return;
    var corte = fecha(cajaCorte.value) || fecha(ANIO_HOJA + '-12-31');   // vacío = 31-dic (igual que el servidor)
    var der = derecho(ing, corte);
    var saldo = der - deuda;
    var dias = necesita - saldo;
    var horas = dias * FACTOR;
    var cajaReal = hoja.querySelector('[data-k=cierre_realizado]');
    // <--- (07-dic-2026) automático = «= Total trabajado» del Detalle horas trabajadas (data-auto); sin él, el del Consolidado
    var auto = cajaReal.dataset.auto !== undefined && cajaReal.dataset.auto !== '' ? num(cajaReal.dataset.auto) : totalTrab;
    cajaReal.placeholder = f2(auto);
    var real = cajaReal.value.trim() === '' ? auto : num(cajaReal.value);
    var saldoH = real - horas, saldoD = saldoH / FACTOR;
    var ssDef = 0;
    hoja.querySelectorAll('.hc-det-fila').forEach(function (tr) {
      if (/santa/i.test(tr.querySelector('[data-d=concepto]').value)) ssDef = num(tr.querySelector('[data-d=dias]').value);
    });
    ssDef = Math.max(0, Math.min(ssDef, saldoD));
    var cajaSS = hoja.querySelector('[data-k=cierre_ss]');
    cajaSS.placeholder = f2(ssDef);
    var ss = cajaSS.value.trim() === '' ? ssDef : num(cajaSS.value);
    var disp = saldoD - ss;
    function pon(sel, v) { var e = hoja.querySelector(sel); if (e) e.textContent = v; }
    pon('.hc-c-ingreso', ing ? ing.toLocaleDateString('es-HN') : '—');
    pon('.hc-c-derecho', der);
    pon('.hc-c-deuda', f2(deuda));
    pon('.hc-c-saldo', f2(saldo));
    pon('.hc-c-necesita', f2(necesita));
    pon('.hc-c-dias', f2(dias));
    pon('.hc-c-horas', f2(horas));
    pon('.hc-c-saldo-h', f2(saldoH));
    pon('.hc-c-saldo-d', f2(saldoD));
    pon('.hc-c-disp', f2(disp));
    pon('.hc-c-texto', diasHoras(disp));
    var celda = hoja.querySelector('.hc-c-disp');
    if (celda) celda.parentNode.classList.toggle('hc-neg', disp < 0);
  }

  // Lista desplegable de selección múltiple con las filas del detalle (concepto + días)
  function pintarMenu(hoja) {
    var menu = hoja.querySelector('.hc-perm-menu');
    if (!menu) return;
    menu.innerHTML = '';
    hoja.querySelectorAll('.hc-det-fila').forEach(function (tr, i) {
      var concepto = tr.querySelector('[data-d=concepto]').value || ('Fila ' + (i + 1));
      var dias = tr.querySelector('[data-d=dias]').value;
      var lab = document.createElement('label');
      lab.className = 'dropdown-item d-flex align-items-center gap-2';
      var cb = document.createElement('input');
      cb.type = 'checkbox'; cb.className = 'form-check-input m-0'; cb.checked = hoja._sel.indexOf(i) !== -1; cb.disabled = !EDITA;
      cb.addEventListener('change', function () {
        hoja._sel = hoja._sel.filter(function (x) { return x !== i; });
        if (cb.checked) hoja._sel.push(i);
        hoja._sel.sort(function (a, b) { return a - b; });
        recalcular(hoja);
        guardar(hoja, hoja.querySelector('.hc-perm-btn'));
      });
      var t = document.createElement('span'); t.className = 'flex-fill'; t.textContent = concepto;
      var n = document.createElement('span'); n.className = 'text-muted ms-3'; n.textContent = dias || '0';
      lab.appendChild(cb); lab.appendChild(t); lab.appendChild(n);
      menu.appendChild(lab);
    });
  }

  function datosDe(hoja) {
    var d = {};
    hoja.querySelectorAll('[data-k]').forEach(function (i) { d[i.dataset.k] = i.value; });
    d.detalle = [];
    hoja.querySelectorAll('.hc-det-fila').forEach(function (tr) {
      d.detalle.push({
        concepto: tr.querySelector('[data-d=concepto]').value,
        dias: tr.querySelector('[data-d=dias]').value,
        horas: tr.querySelector('[data-d=horas]').value
      });
    });
    d.permiso_sel = hoja._sel || [];
    return d;
  }

  function guardar(hoja, input) {
    var estados = hoja.querySelectorAll('.hc-estado');   // una por sub-pestaña (Consolidado y Cierre)
    function estadoTxt(t) { estados.forEach(function (e) { e.textContent = t; }); }
    fetch(URL_HOJA, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF_HOJA },
      body: JSON.stringify({ emp_code: hoja.dataset.emp, anio: ANIO_HOJA, datos: datosDe(hoja) })
    }).then(function (r) { return r.json(); }).then(function (j) {
      input.classList.remove('hc-ok', 'hc-err');
      if (j.ok) {
        input.classList.add('hc-ok');
        setTimeout(function () { input.classList.remove('hc-ok'); }, 1200);
        estadoTxt('Guardado ' + new Date().toLocaleTimeString());
      } else {
        input.classList.add('hc-err');
        estadoTxt(j.error || 'No se pudo guardar.');
      }
    }).catch(function () {
      input.classList.add('hc-err');
      estadoTxt('Error de conexión: no se guardó.');
    });
  }

  // Recordar el empleado abierto (al cambiar el «Año» la página se recarga)
  try {
    var ultimo = sessionStorage.getItem('hc_emp');
    var btnU = ultimo && document.querySelector('.hc-emp-tabs [data-bs-target="#hoja-' + ultimo + '"]');
    if (btnU && window.bootstrap) bootstrap.Tab.getOrCreateInstance(btnU).show();
  } catch (e) {}
  document.querySelectorAll('.hc-emp-tabs [data-bs-toggle=tab]').forEach(function (b) {
    b.addEventListener('shown.bs.tab', function () {
      try { sessionStorage.setItem('hc_emp', b.dataset.bsTarget.replace('#hoja-', '')); } catch (e) {}
    });
  });

  document.querySelectorAll('.hc-hoja').forEach(function (hoja) {
    var chk3 = hoja.querySelector('.hc-3dias-chk');
    if (chk3) {
      chk3.disabled = !EDITA;
      chk3.addEventListener('change', function () {
        hoja.querySelector('[data-k=tiene_3dias]').value = chk3.checked ? '1' : '0';
        recalcular(hoja);
        guardar(hoja, chk3);
      });
    }
    var selTxt = (hoja.querySelector('.hc-perm-sel') || {}).textContent || '';
    hoja._sel = selTxt.split(',').filter(function (x) { return x.trim() !== ''; }).map(Number);
    recalcular(hoja);
    hoja.querySelectorAll('.hc-in').forEach(function (i) {
      if (i.classList.contains('hc-calc') || i.tagName === 'BUTTON') return;
      if (!EDITA) { i.readOnly = true; if (i.type === 'date') i.disabled = true; return; }
      i.addEventListener('input', function () { recalcular(hoja); });
      i.addEventListener('change', function () {
        if (i.type === 'date' && i.value && parseInt(i.value.slice(0, 4), 10) < 2000) return;  // mientras escribe el año
        recalcular(hoja);
        guardar(hoja, i);
      });
    });
  });
})();
