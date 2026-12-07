/* <--- hecho por claude code: migración de VLAN — "seleccionar todos" + confirmación final */
(function () {
  var todos = document.getElementById('chk-todos');
  var form = document.getElementById('form-migrar');
  if (!form) return;
  var devs = function () { return form.querySelectorAll('.chk-dev'); };

  if (todos) todos.addEventListener('change', function () {
    devs().forEach(function (c) { c.checked = todos.checked; });
  });

  form.addEventListener('submit', function (e) {
    if (form.dataset.confirmado === '1') { delete form.dataset.confirmado; return; }
    var n = Array.prototype.filter.call(devs(), function (c) { return c.checked; }).length;
    e.preventDefault();
    if (n === 0) {
      TC_RED_CONFIRMAR('Selecciona al menos un dispositivo para migrar.', { ok: 'Entendido', peligro: false });
      return;
    }
    // <--- hecho por claude code (27-nov-2026): confirmación en la página (antes confirm() del navegador)
    TC_RED_CONFIRMAR('Se migrarán ' + n + ' equipo(s) y se les asignará una IP nueva. ¿Continuar?', { ok: 'Sí, migrar' })
      .then(function (si) {
        if (!si) return;
        form.dataset.confirmado = '1';
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
      });
  });
})();
