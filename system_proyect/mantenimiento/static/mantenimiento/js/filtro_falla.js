/* <--- hecho por claude code (23-nov-2026): clasifica la tabla de computadoras por tipo de falla (columna 3) y sus descargas. */
(function () {
  $(function () {
    var caja = document.getElementById('filtro-falla');
    if (!caja || !$.fn.dataTable.isDataTable('#tabla-computadoras')) return;
    var tabla = $('#tabla-computadoras').DataTable();
    caja.addEventListener('click', function (e) {
      var btn = e.target.closest('.mant-falla');
      if (!btn) return;
      caja.querySelectorAll('.mant-falla').forEach(function (b) {
        b.classList.toggle('active', b === btn);
        b.setAttribute('aria-pressed', b === btn ? 'true' : 'false');
      });
      var valor = btn.dataset.falla;
      var patron = valor ? '^\\s*' + $.fn.dataTable.util.escapeRegex(valor) + '\\s*$' : '';
      tabla.column(3).search(patron, true, false, false).draw();
      // PDF, Excel y Fichas descargan solo el tipo elegido
      document.querySelectorAll('[data-falla-link]').forEach(function (a) {
        var url = new URL(a.href);
        if (valor) { url.searchParams.set('falla', valor); } else { url.searchParams.delete('falla'); }
        a.href = url.toString();
      });
      var alcance = document.getElementById('fichas-alcance');
      if (alcance) { alcance.textContent = valor ? btn.dataset.total : 'todas'; }
    });
  });
})();
