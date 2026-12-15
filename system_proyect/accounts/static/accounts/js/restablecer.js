/* <--- hecho por claude code (15-dic-2026): Configuración → Restablecer contraseñas. Un solo ámbito: IIFE. */
(function () {
  var radios = document.querySelectorAll('.rs-alcance');
  function mostrar() {
    var sel = document.querySelector('.rs-alcance:checked');
    var v = sel ? sel.value : 'todos';
    document.querySelectorAll('.rs-panel').forEach(function (p) { p.hidden = p.dataset.alcance !== v; });
  }
  radios.forEach(function (r) { r.addEventListener('change', mostrar); });
  mostrar();

  var conf = document.getElementById('rs-confirmar');
  var btn = document.getElementById('rs-btn-lanzar');
  if (conf && btn) {
    conf.addEventListener('input', function () {
      btn.disabled = conf.value.trim().toUpperCase() !== conf.dataset.esperado;
    });
    // Anti doble clic: tras el primer envío el botón queda bloqueado.
    var form = document.getElementById('rs-lanzar');
    if (form) {
      form.addEventListener('submit', function (e) {
        if (form.dataset.enviado === '1') { e.preventDefault(); return; }
        form.dataset.enviado = '1';
        setTimeout(function () { btn.disabled = true; }, 0);
      });
    }
  }
})();
