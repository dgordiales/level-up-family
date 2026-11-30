🌐 **Language / Idioma:** [English](#english) · [Español](#español)

<a id="english"></a>

# Automatic seasons and backgrounds

A season lasts 28 calendar days in Home Assistant's local timezone. Start on a **Monday** so it contains four complete scoring weeks. The calendar sensors keep their existing behaviour: day 28 stays active until midnight, then shows `finalizada` until the final weekly closes have been applied.

`script.luf_advance_season` updates only the season number, display name and start date. It waits for **every active registered player** to have applied the final week, advanced their active week and stopped their closing script. Retired players do not block the change; registry entity prefixes support additional players and migrated installations. XP, tasks, levels, penalties, streaks and SQLite history are not reset.

The automation checks at **00:15**, after the default 00:10/00:12 weekly closes. It retries every 30 minutes and 30 seconds after Home Assistant starts. A late close delays the change until the next check. A persistent `input_text.luf_season_transition` journal records the destination before updating helpers, allowing a failed operation to resume without advancing twice. Do not give that helper an `initial` value or clear it during recovery.

For example, a season starting on 2026-11-02 closes on 2026-11-29. Once the last weekly closes are saved, the next season starts on **2026-11-30**, with 28 days remaining. Calendar boundaries are retained after downtime; a jump over multiple cycles requires the final boundary week to have been applied for every active player. Season 12 wraps to 1 after its last four weeks, including across an ISO year boundary. An invalid or non-Monday start, maintenance mode, unavailable registry or unfinished close blocks the operation without changing player data.

## Dynamic background

The child views use `background: var(--level-up-family-background)`. The included theme renders that variable from `sensor.luf_season_path` through card-mod, so changing the season updates the background as well as the banner. It retains a centred, fixed, cover image with 55% opacity. The opacity rule applies only to views using that variable.

1. Install/register card-mod as described in [Installation](INSTALLATION.md).
2. Copy `config/themes/level_up_family.yaml` along with the other configuration files. Merge the complete `frontend` block in `examples/configuration.yaml` into the existing configuration, keeping a single themes include.
3. Reload themes, or restart after adding the themes integration. Select **Level Up Family** as the theme in your Home Assistant profile; the shipped child views use the same theme.
4. Keep the `season_01` through `season_12` asset directories. Each must include `fondo_vertical.png` for its background.

To retain an existing theme, merge the `card-mod-root` rules from the supplied theme into its existing rules, set `card-mod-theme` to that theme's name and keep that name in both the profile and the game views. Preserve any existing header/sidebar rules. For older entity namespaces, adapt the single season-path sensor reference, as described in [Repository namespace](REPOSITORY_NAMESPACE.md). No household-specific theme file is distributed.

## Upgrade and verification

Back up the complete installation and preserve its database, registry mappings, tasks and helper values. Install the updated season package, child views, provisioning templates and theme together. Reload text helpers, scripts, automations and themes after Home Assistant validates the configuration; a full restart also loads them.

Do not overwrite the current season start with today's date. When its final closes are already complete, run `script.luf_advance_season` once from Developer Tools → Actions, or wait for the next scheduled check. Confirm the new date, title, remaining days, backdrop and unchanged player totals. Running it again during an active season must leave those values unchanged. See [Family configuration](FAMILY_CONFIGURATION.md) for generated installations.

The script is tested with an isolated HA-style action interpreter, calendar-boundary tests and the repository's static checks. The equivalent rollover and CSS rules were verified in an existing Home Assistant installation using its preserved identifiers and theme; the public `luf` distribution still requires an installation-specific HA configuration/UI check.

---

<a id="español"></a>

# Temporadas y fondos automáticos

Una temporada dura 28 días naturales según la zona horaria de Home Assistant. Debe empezar un **lunes** para incluir cuatro semanas completas de puntuación. Los sensores conservan su comportamiento: el día 28 sigue activo hasta medianoche y después muestran `finalizada` hasta que se hayan aplicado los últimos cierres semanales.

`script.luf_advance_season` actualiza únicamente número, nombre y fecha de inicio de la temporada. Espera a que **todos los jugadores activos del registro** hayan aplicado la última semana, avanzado su semana activa y terminado su script de cierre. Los retirados no bloquean el cambio. Se usan los prefijos del registro para admitir más hijos e instalaciones migradas. Se conservan XP, tareas, niveles, multas, rachas e histórico SQLite.

La automatización comprueba el cambio a las **00:15**, después de los cierres predeterminados de las 00:10/00:12. Reintenta cada 30 minutos y 30 segundos después de arrancar Home Assistant. Si un cierre se retrasa, el cambio espera a la siguiente comprobación. El registro persistente `input_text.luf_season_transition` guarda el destino antes de modificar los helpers y permite reanudar un fallo sin avanzar dos veces. No añadas un valor `initial` a ese helper ni lo vacíes durante una recuperación.

Por ejemplo, una temporada iniciada el 02/11/2026 termina el 29/11/2026. Tras guardar los últimos cierres, la siguiente comienza el **30/11/2026**, con 28 días restantes. Los límites del calendario se conservan después de una interrupción; saltar varios ciclos exige que todos hayan aplicado la última semana del límite de destino. Tras sus cuatro semanas, la temporada 12 vuelve a la 1, también al cambiar de año ISO. Una fecha inválida o distinta de lunes, mantenimiento, registro no disponible o cierre pendiente bloquea el cambio sin alterar el progreso.

## Fondo dinámico

Las vistas infantiles usan `background: var(--level-up-family-background)`. El tema incluido calcula esa variable mediante card-mod a partir de `sensor.luf_season_path`: el fondo sigue la temporada igual que el banner. Se mantiene centrado, fijo, ajustado con cover y con opacidad del 55 %. La regla de opacidad afecta solo a las vistas que usan esa variable.

1. Instala y registra card-mod siguiendo [Instalación](INSTALLATION.md).
2. Copia `config/themes/level_up_family.yaml` junto con el resto de archivos. Combina el bloque completo `frontend` de `examples/configuration.yaml` con tu configuración, conservando una sola inclusión de temas.
3. Recarga los temas o reinicia si acabas de añadir su integración. Selecciona **Level Up Family** como tema de tu perfil de Home Assistant; las vistas distribuidas usan ese mismo tema.
4. Conserva las carpetas de recursos de `season_01` a `season_12`, cada una con su `fondo_vertical.png`.

Para conservar otro tema, integra las reglas `card-mod-root` suministradas en las que ya tenga, configura `card-mod-theme` con su nombre y conserva ese nombre tanto en el perfil como en las vistas del juego. Mantén los estilos existentes de cabecera y barra lateral. Si usas identificadores anteriores, adapta la referencia al sensor de ruta siguiendo [Nomenclatura](REPOSITORY_NAMESPACE.md). La distribución no incluye archivos privados de temas domésticos.

## Actualización y comprobación

Guarda una copia completa y conserva la base de datos, las equivalencias del registro, las tareas y los valores de los helpers. Instala juntos el paquete de temporada, vistas infantiles, plantillas de altas y tema. Tras validar la configuración en Home Assistant, recarga campos de texto, scripts, automatizaciones y temas; un reinicio completo también los carga.

No sustituyas la fecha actual de inicio por la de hoy. Si los cierres ya están completos, ejecuta una vez `script.luf_advance_season` desde Herramientas → Acciones o espera a la siguiente comprobación. Comprueba fecha, título, días restantes, imagen de fondo y totales de los jugadores. Una segunda ejecución durante una temporada activa debe conservar esos valores. Consulta [Configurar la familia](FAMILY_CONFIGURATION.md) para instalaciones generadas.

El script se comprueba con un intérprete aislado de acciones de HA, pruebas de límites de calendario y validaciones estáticas del repositorio. La lógica equivalente y el CSS se verificaron en una instalación existente con sus identificadores y tema conservados; la distribución pública `luf` requiere su propia comprobación de configuración e interfaz en HA.
