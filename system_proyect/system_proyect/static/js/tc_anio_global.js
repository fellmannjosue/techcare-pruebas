/* <--- hecho por claude code (16-dic-2026): selector de año GLOBAL de la barra superior.
   Hace POST a /core/anio/ (guarda el año en la sesión) y recarga sin ?anio= para que todas las pantallas usen el mismo año. */
(function () {
  var box = document.querySelector('.tc-anio-global');
  var sel = box && box.querySelector('[data-tc-anio]');
  if (!sel) return;
  var ocupado = false;
  function csrf() {
    var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }
  sel.addEventListener('change', function () {
    if (ocupado) return;
    ocupado = true;
    sel.disabled = true;
    var fd = new FormData();
    fd.append('anio', sel.value);
    fetch(box.dataset.tcAnioUrl, { method: 'POST', body: fd, credentials: 'same-origin',
                                   headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' } })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (!d.ok) throw new Error(d.error || 'Año no válido');
        var url = new URL(window.location.href);   // ?anio= viejo en la URL pisaría el año recién elegido
        url.searchParams.delete('anio');
        url.searchParams.delete('nuevo');
        url.searchParams.delete('caso_especial');
        window.location.assign(url.toString());
      })
      .catch(function () { ocupado = false; sel.disabled = false; window.location.reload(); });
  });
})();
