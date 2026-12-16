/* <--- hecho por claude code (16-dic-2026): al cambiar el año recarga la página con ?anio= y conserva lo demás.
   También pasa el año elegido a los reportes (PDF/Excel/Fichas PDF) de la página. */
(function () {
  var sel = document.querySelector('[data-anio-selector]');
  if (!sel) return;
  sel.addEventListener('change', function () {
    var url = new URL(window.location.href);
    url.searchParams.set('anio', sel.value);
    url.searchParams.delete('nuevo');           // no reabrir el modal de alta en el otro año
    url.searchParams.delete('caso_especial');
    window.location.assign(url.toString());
  });
  var RE = /\/(reporte\/[^\/]+\.(pdf|xlsx)|reporte\.pdf|fichas\.pdf)$/;
  document.querySelectorAll('a[href]').forEach(function (a) {
    var u = new URL(a.href, window.location.href);
    if (u.origin === window.location.origin && RE.test(u.pathname)) {
      u.searchParams.set('anio', sel.value);
      a.href = u.toString();
    }
  });
})();
