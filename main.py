import yt_dlp
import os
import re
import hashlib
import logging
import questionary
import conf_management as cfg
from yt_dlp.downloader import http as ytdlp_http


def _js_runtimes():
    import shutil
    from pathlib import Path

    # Prefer highest nvm version available
    nvm_dir = Path.home() / '.nvm' / 'versions' / 'node'
    if nvm_dir.exists():
        versions = sorted(nvm_dir.iterdir(), key=lambda p: tuple(
            int(x) for x in p.name.lstrip('v').split('.')
        ), reverse=True)
        for v in versions:
            node_bin = v / 'bin' / 'node'
            if node_bin.exists():
                return {'node': {'path': str(node_bin)}}

    for candidate in ['node', 'nodejs']:
        path = shutil.which(candidate)
        if path:
            return {'node': {'path': path}}
    return {}

YTDLP_BASE_OPTS = {
    'js_runtimes': _js_runtimes(),
    'remote_components': {'ejs:github'},
    # Si la URL trae ?list=..., descargar solo el video y no la playlist completa.
    'noplaylist': True,
    # Sin códigos ANSI en los mensajes de error (se guardan en el log y en el reporte).
    'color': 'no_color',
    # La API de Python no reintenta por defecto. En HTTP son intentos seguidos sin
    # avanzar (ver ReintentosConAvance); en fragmentos, intentos por fragmento.
    'retries': 20,
    'fragment_retries': 20,
    'retry_sleep_functions': {
        'http': lambda n: min(2 ** n, 30),
        'fragment': lambda n: min(2 ** n, 30),
    },
}

# Bytes nuevos necesarios para considerar que un intento avanzó.
AVANCE_MINIMO = 1024 * 1024


class ReintentosConAvance(ytdlp_http.RetryManager):
    """RetryManager que reinicia el contador cuando la descarga avanza.

    yt-dlp cuenta los reintentos como un total por archivo. Se compara con el
    máximo ya alcanzado, para que un servidor sin Range, que repite siempre el
    mismo tramo, no reinicie el contador indefinidamente.
    """

    def __iter__(self):
        marca = maximo = None

        def anota(estado):
            nonlocal marca, maximo
            bajado = estado.get('downloaded_bytes') or 0
            if marca is None:
                marca = maximo = bajado
            maximo = max(maximo, bajado)

        # El callback es el report_retry del descargador en curso.
        self.error_callback.func.__self__.add_progress_hook(anota)
        for intento in super().__iter__():
            yield intento
            if marca is not None and maximo - marca >= AVANCE_MINIMO:
                self.attempt = 1
                marca = maximo


# Parche sobre un detalle interno de yt-dlp: revisar al actualizarlo.
ytdlp_http.RetryManager = ReintentosConAvance

# Largo máximo en bytes del nombre, dejando margen para ".ext.part".
MAX_BYTES_NOMBRE = 200


def abrevia(texto):
    """Recorta URLs y tokens largos para no mostrarlos ni guardarlos completos."""
    def corta_url(m):
        url = m.group(0)
        if len(url) <= 80:
            return url
        esquema, resto = url.split('://', 1)
        host = re.split(r'[/?#]', resto, maxsplit=1)[0].rsplit('@', 1)[-1]
        return '{0}://{1}/...{2}'.format(esquema, host, url[-6:])

    texto = re.sub(r'https?://[^\s\'"<>]+', corta_url, str(texto))
    # Tokens sueltos (p. ej. el ID que el extractor generic saca de la URL).
    return re.sub(r'[\w.~%+=-]{60,}', lambda m: m.group(0)[:8] + '...' + m.group(0)[-4:], texto)


class YoutubeDL(yt_dlp.YoutubeDL):
    """YoutubeDL que abrevia las URLs en todo lo que escribe en pantalla."""

    def _write_string(self, message, out=None, only_once=False):
        super()._write_string(abrevia(message), out, only_once)


class FormatterAbreviado(logging.Formatter):
    def format(self, record):
        return abrevia(super().format(record))


def setup_logging(parent_dir):
    log_path = os.path.join(parent_dir, 'downloader.log')
    handler = logging.FileHandler(log_path, encoding='utf-8')
    handler.setFormatter(FormatterAbreviado('%(asctime)s %(levelname)s %(message)s'))
    logging.basicConfig(level=logging.DEBUG, handlers=[handler])
    # urllib3 registra en DEBUG la ruta completa de cada petición.
    logging.getLogger('urllib3').setLevel(logging.WARNING)
    return log_path


def clear():
    os.system('clear')
    print('\n' * 3, end='')  # padding so questionary doesn't render at the very top


def print_separador():
    print('-------------------------------------------------------')


def procesa_fichero(ruta):
    with open(ruta, 'r') as f:
        return [line.strip() for line in f if line.strip()]


def get_info(link):
    with YoutubeDL({**YTDLP_BASE_OPTS, 'quiet': True}) as ydl:
        return ydl.extract_info(link, download=False)


def nombre_por_defecto(link):
    return 'video-' + hashlib.sha256(link.encode('utf-8')).hexdigest()[:10]


def sanea_nombre(nombre):
    # "$" se reemplaza porque yt-dlp expande variables de entorno en outtmpl.
    nombre = re.sub(r'[/\\$\x00-\x1f]', '_', nombre).strip().lstrip('.')
    return nombre.encode('utf-8')[:MAX_BYTES_NOMBRE].decode('utf-8', 'ignore').strip()


def pide_nombre(link, carpeta, ext, ext_final):
    """Pide el nombre de un enlace directo. Devuelve None si se cancela."""
    while True:
        respuesta = questionary.text(
            'Nombre del archivo (sin extensión):', default=nombre_por_defecto(link)
        ).ask()
        if respuesta is None:
            return None
        nombre = sanea_nombre(respuesta)
        if not nombre:
            print('Nombre no válido.')
            continue

        base = os.path.join(carpeta, nombre)
        final = '{0}.{1}'.format(base, ext_final)
        if os.path.exists(final):
            print('Ya existe {0}. Elige otro nombre.'.format(final))
            continue

        # En modo audio también puede quedar el original ya bajado sin convertir.
        previos = ['{0}.{1}.part'.format(base, ext), '{0}.{1}'.format(base, ext)]
        if any(os.path.exists(p) for p in previos):
            accion = questionary.select(
                'Hay una descarga previa con ese nombre. Continúala solo si es el mismo vídeo.',
                choices=[
                    questionary.Choice('Continuar la descarga', value='continuar'),
                    questionary.Choice('Usar otro nombre', value='otro'),
                ],
            ).ask()
            if accion is None:
                return None
            if accion == 'otro':
                continue
        return nombre


def inicia_proceso_descarga(link, job, loop, parent_dir):
    """Descarga un enlace. Devuelve (ok, motivo_del_error)."""
    link = link.strip()
    if not link:
        return False, 'Enlace vacío'

    try:
        info = get_info(link)
    except Exception as e:
        logging.error('Error obteniendo info del link %s: %s', link, e, exc_info=True)
        print('No se pudo obtener información del enlace: {0}'.format(abrevia(link)))
        print('Motivo: {0}'.format(abrevia(e)))
        return False, abrevia(e)

    carpeta = os.path.join(parent_dir, 'audio' if job == 'audio' else 'video')
    titulo = info.get('title', 'Desconocido')
    plantilla = '%(title)s.%(ext)s'
    # Enlace directo a un archivo: el "título" sería el último tramo de la URL.
    if info.get('direct'):
        if loop:
            titulo = nombre_por_defecto(link)
        else:
            ext = info.get('ext')
            titulo = pide_nombre(link, carpeta, ext, 'mp3' if job == 'audio' else ext)
            if titulo is None:
                return False, 'Cancelado por el usuario'
        plantilla = titulo.replace('%', '%%') + '.%(ext)s'
    outtmpl = os.path.join(carpeta, plantilla)

    print('')
    print_separador()
    print('Título : {0}'.format(titulo))
    print('Canal  : {0}'.format(info.get('uploader', 'Desconocido')))
    print('')
    logging.info('Iniciando descarga: %s (job=%s)', titulo, job)

    try:
        if job == 'fast':
            opts = {
                **YTDLP_BASE_OPTS,
                # Máxima calidad disponible (sin tope de resolución). YouTube ya no
                # entrega streams con video+audio combinados, así que se descargan
                # por separado y se unen con ffmpeg en un MP4.
                'format': 'bestvideo+bestaudio[ext=m4a]/bestvideo+bestaudio/best',
                'outtmpl': outtmpl,
                'merge_output_format': 'mp4',
            }
            with YoutubeDL(opts) as ydl:
                ydl.download([link])

        elif job == 'audio':
            opts = {
                **YTDLP_BASE_OPTS,
                'format': 'bestaudio/best',
                'outtmpl': outtmpl,
                'postprocessors': [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }],
            }
            with YoutubeDL(opts) as ydl:
                ydl.download([link])

        elif job == 'quality':
            formats = [
                f for f in info.get('formats', [])
                if f.get('vcodec') != 'none' and f.get('height')
            ]
            seen, unique_formats = set(), []
            for f in sorted(formats, key=lambda x: x.get('height', 0), reverse=True):
                if f['height'] not in seen:
                    seen.add(f['height'])
                    unique_formats.append(f)

            if not unique_formats:
                print('No hay resoluciones para elegir; se usará el mejor formato disponible.')
                formato = 'best'
            else:
                if loop:
                    selected = unique_formats[0]
                else:
                    clear()
                    selected = questionary.select(
                        'Selecciona la calidad:',
                        choices=[
                            questionary.Choice('{0}p'.format(f['height']), value=f)
                            for f in unique_formats
                        ]
                    ).ask()
                    if selected is None:
                        return False, 'Cancelado por el usuario'
                formato = '{0}+bestaudio/best'.format(selected['format_id'])

            opts = {
                **YTDLP_BASE_OPTS,
                'format': formato,
                'outtmpl': outtmpl,
                'merge_output_format': 'mp4',
            }
            with YoutubeDL(opts) as ydl:
                ydl.download([link])

        print('')
        print_separador()
        print('Descarga completada')
        print_separador()
        return True, None

    except Exception as e:
        logging.error('Error durante la descarga de %s: %s', link, e, exc_info=True)
        motivo = ' '.join(abrevia(e).split())
        print('Error durante la descarga: {0}'.format(motivo))
        print('Revisa el log en: {0}'.format(os.path.join(parent_dir, 'downloader.log')))
        return False, motivo


def descarga_lote(enlaces, job, parent_dir):
    """Descarga los enlaces de forma secuencial, muestra un reporte y ofrece
    reintentar los fallidos hasta que todo termine o el usuario decida parar."""
    total = len(enlaces)
    exitosos = []
    pendientes = list(enlaces)

    while pendientes:
        fallidos = []
        for i, enlace in enumerate(pendientes, 1):
            print('\n[{0}/{1}] {2}'.format(i, len(pendientes), abrevia(enlace)))
            ok, motivo = inicia_proceso_descarga(enlace, job, True, parent_dir)
            if ok:
                exitosos.append(enlace)
            else:
                fallidos.append((enlace, motivo))

        print('')
        print_separador()
        print('REPORTE: {0} de {1} descargados correctamente'.format(len(exitosos), total))
        print_separador()
        for enlace in exitosos:
            print('  OK     {0}'.format(abrevia(enlace)))
        for enlace, motivo in fallidos:
            print('  ERROR  {0}'.format(abrevia(enlace)))
            print('         {0}'.format(motivo))
        print_separador()

        if not fallidos:
            break

        reintentar = questionary.confirm(
            '¿Reintentar los {0} enlaces que fallaron?'.format(len(fallidos)),
            default=True,
        ).ask()
        if not reintentar:
            break
        pendientes = [enlace for enlace, _ in fallidos]


if __name__ == '__main__':
    parent_dir = cfg.get_ruta_descargas()
    setup_logging(parent_dir)

    while True:
      try:
        clear()
        tarea = questionary.select(
            '¿Qué deseas hacer?',
            choices=[
                questionary.Choice('Descargar un enlace', value='link'),
                questionary.Choice('Descargar varios enlaces (pegar lista)', value='multi'),
                questionary.Choice('Descargar desde fichero de enlaces', value='file'),
                questionary.Choice('Salir', value='exit'),
            ]
        ).ask()

        if tarea is None or tarea == 'exit':
            break

        enlaces = []
        loop = False

        if tarea == 'link':
            url = questionary.text('URL del vídeo:', erase_when_done=True).ask()
            if url:
                enlaces.append(url.strip())
            else:
                print('No se ingresó ninguna URL.')
                input('Presiona Enter para continuar...')
                continue
        elif tarea == 'multi':
            loop = True
            texto = questionary.text(
                'Pega las URLs (una por línea; Esc+Enter para terminar):',
                multiline=True,
                erase_when_done=True,
            ).ask()
            if texto:
                # Admite saltos de línea, espacios o comas como separadores y quita duplicados.
                enlaces = list(dict.fromkeys(texto.replace(',', ' ').split()))
        elif tarea == 'file':
            loop = True
            ruta = questionary.path('Ruta del fichero de enlaces:').ask()
            try:
                enlaces = procesa_fichero(ruta)
            except Exception as e:
                print('Error leyendo fichero: {0}'.format(e))
                input('Presiona Enter para continuar...')
                continue

        if not enlaces:
            print('Lista de enlaces vacía.')
            input('Presiona Enter para continuar...')
            continue

        clear()
        job = questionary.select(
            '¿Cómo deseas descargarlo?',
            choices=[
                questionary.Choice('Máxima calidad (vídeo + audio, por defecto)', value='fast'),
                questionary.Choice('Seleccionar calidad manualmente', value='quality'),
                questionary.Choice('Solo audio (MP3 192kbps)', value='audio'),
            ]
        ).ask()

        if job is None:
            print('No se seleccionó modo de descarga.')
            input('Presiona Enter para continuar...')
            continue

        if len(enlaces) > 1 or loop:
            descarga_lote(enlaces, job, parent_dir)
        else:
            inicia_proceso_descarga(enlaces[0], job, loop, parent_dir)

        input('\nPresiona Enter para volver al menú...')
        clear()
      except Exception as e:
        print('\nError inesperado: {0}'.format(abrevia(e)))
        logging.error('Error inesperado en el loop principal: %s', e, exc_info=True)
        input('Presiona Enter para continuar...')
