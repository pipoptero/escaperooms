# Portadas oficiales

`scripts/discover_covers.py` escribe solo informes y caché fuera del repositorio. No actualiza el catálogo, el manifiesto de producción ni GitHub. Se ejecuta manualmente. Las pruebas de CI usan datos sintéticos y no consultan a operadores.

## Inventario sin conexión

Desde la raíz del repositorio, con Python 3.11 o posterior, se pueden listar pendientes o consultar un operador exacto en una caché existente.

```sh
python scripts/discover_covers.py --out ../informes --cache ../cache
python scripts/discover_covers.py --out ../informes --cache ../cache --operator "Escape Play"
```

La segunda orden no inicia descargas. Si no existe caché, la falta de evidencia quedará registrada. Cada ejecución reemplaza los informes en el directorio elegido. Usar carpetas separadas para conservar mediciones. No compartir la caché ni introducirla en el repositorio.

- `grupos.csv` y `pendientes.csv` agrupan por dominio y operador las salas visibles sin imagen. El campo permitido indica que el host está en la lista técnica, no acredita derechos.
- `auditoria.csv` muestra los resultados por ID con fuente, indicios, puntuación, motivo, errores y huellas si se comprobaron los archivos.
- `revision.csv` contiene las imágenes verificadas técnicamente a revisar. Se generan también archivos JSON y un resumen. No hay publicación automática.

## Descubrimiento opcional

Revisar las condiciones del titular para cada dominio y comprobar que se trata de una fuente oficial autorizada. Excluir agregadores, anuncios, montajes de terceros y galerías que revelen enigmas. No intentar acceder a páginas bloqueadas. Preparar un JSON externo con un máximo de 100 IDs de catálogo únicos y visibles. La opción `--sample` sustituye a `--operator`. Evitar ejecuciones simultáneas sobre el mismo dominio.

```sh
python scripts/discover_covers.py --out ../metadatos --cache ../cache --sample ../ids.json --online
python scripts/discover_covers.py --out ../revision --cache ../cache --sample ../ids.json --online --images
```

Solo la segunda orden descarga candidatos de imagen y requiere Pillow. Para repetir el análisis local con imágenes ya guardadas, omitir `--online` y mantener `--images`. Si se encuentra una restricción, excluir el dominio y revisar el acceso antes de seguir. El programa no interpreta por sí solo contratos ni licencias.

Se exige HTTPS y una correspondencia explícita entre operador y host. No se siguen redirecciones. Se comprueba robots.txt. Los bloqueos, 403 y 429 detienen ese dominio. Hay un máximo de cuatro dominios a la vez, una consulta por host cada 2,5 segundos o más según robots y como máximo un reintento en 502 o 504 sin Retry-After. Con red, la caché de robots caduca al día y la de páginas e imágenes a los siete días.

La confianza es una heurística. Se comparan nombre, título, municipio, texto alternativo y nombre del fichero. Una imagen social aislada es insuficiente. Las páginas compartidas, duplicados, miniaturas y ausencia de localidad se retienen. La detección textual de logotipos, anuncios y spoilers es parcial. Verificar visualmente cada archivo, título, ubicación, identidad, vigencia y permiso explícito. Registrar la aprobación por ID y hash antes de integrar.

## Incorporación manual tras revisión

1. Conservar los originales fuera de la publicación. Elegir la variante más ligera sin ampliar, recortar ni ocultar marcas o títulos. Comprobar el resultado en móvil y escritorio. Mantener cualquier imagen preexistente.
2. Para los IDs aprobados, guardar la variante en `images/official/` y registrar su ruta, dimensiones, peso, fuentes y hashes en `scripts/official_covers.json`. Es la única fuente mantenida del mapa y la orientación de portadas.
3. Ejecutar `python scripts/sync_official_covers.py --write` en la copia aislada para actualizar el bloque generado y `python scripts/sync_official_covers.py` para verificarlo. El navegador recibe datos en línea sin precargar imágenes.
4. Ejecutar `python scripts/build_seo_pages.py` en una copia desechable. Comparar y conservar solo las fichas autorizadas. Probar la búsqueda y el regreso por ID, especialmente ante homónimos. Pasar la validación estricta y la release gestionada.
