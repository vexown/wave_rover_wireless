#!/usr/bin/env python3
"""Render OpenStreetMap raster tiles for FoxtrotGPS on the ground station (INSTALL.md §9).

    render_tiles.py OUT_DIR WEST SOUTH EAST NORTH ZMIN ZMAX [--procs N]

WEST..NORTH: the area in degrees (longitude, latitude). Writes OUT_DIR/<z>/<x>/<y>.png for every tile
of zoom ZMIN..ZMAX that touches the area, in the standard XYZ tile scheme (Web Mercator, 256 px tiles,
y counted from the north). FoxtrotGPS keeps its tiles in the same layout (INSTALL.md §3.8).

Draws from the PostGIS database `gis` with the openstreetmap-carto style from the Ubuntu package
(INSTALL.md §9). Tiles are drawn in blocks of 8x8 (metatiles), as the OSM tile servers do: labels
are placed once per block instead of being cut differently at every tile edge, and the style's
queries run once per 64 tiles. Tiles that already exist are skipped, so an interrupted run
continues where it stopped when run again.
"""
import math
import multiprocessing
import os
import sys
import time

import mapnik

STYLE = '/usr/share/openstreetmap-carto/style.xml'   # written by the openstreetmap-carto package
STYLE_DIR = os.path.dirname(STYLE)                   # the style's relative paths (symbols/) start here
# The package ships no patterns/ folder; INSTALL.md §9 fetches the style's pattern SVGs into this one.
PATTERN_DIR = os.path.expanduser('~/osm-tiles/carto-patterns')
# The style's font-directory="fonts" does not exist in the package; its fonts are the system font
# packages it depends on (fonts-noto-*, fonts-dejavu-core), in subfolders of this one.
FONT_DIR = '/usr/share/fonts'
# Fallback faces in the style's font sets that no Ubuntu 24.04 package installed by INSTALL.md §9
# provides: rare Chinese characters, black-and-white emoji, a heavy Syriac weight. Polish map data
# does not need them; they are removed from the style. Any other missing face fails the load.
FONTS_NOT_INSTALLED = ('HanaMinA Regular', 'HanaMinB Regular', 'Noto Emoji Bold',
                       'Noto Emoji Regular', 'Noto Sans Syriac Black')

TILE = 256      # XYZ tile size in pixels (standard)
META = 8        # tiles per metatile edge: the default of mod_tile, the OSM tile server's renderer
BUFFER = 128    # pragmatic: pixels drawn around a metatile so labels and symbols at its edge are whole
HALF = math.pi * 6378137.0   # Web Mercator half-extent in metres: pi x the WGS 84 equatorial radius


def lonlat_to_tile(lon, lat, z):
    """Tile (x, y) containing a point at zoom z (the XYZ formula used by OSM and FoxtrotGPS)."""
    n = 2 ** z
    x = int((lon + 180.0) / 360.0 * n)
    r = math.radians(lat)
    y = int((1.0 - math.log(math.tan(r) + 1.0 / math.cos(r)) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def metatiles(west, south, east, north, zmin, zmax):
    """(z, x, y, size) of every metatile touching the area; x, y = its top-left tile."""
    for z in range(zmin, zmax + 1):
        size = min(META, 2 ** z)
        x0, y0 = lonlat_to_tile(west, north, z)
        x1, y1 = lonlat_to_tile(east, south, z)
        for mx in range(x0 // size * size, x1 + 1, size):
            for my in range(y0 // size * size, y1 + 1, size):
                yield z, mx, my, size


def load_style():
    """The style as a mapnik.Map, with the package's gaps (fonts, patterns) filled in."""
    with open(STYLE, encoding='utf-8') as f:
        xml = f.read()
    for old in (' font-directory="fonts"', 'file="patterns/'):
        if old not in xml:
            raise RuntimeError(f'{STYLE} has changed: {old!r} not found')
    # font-directory is not searched recursively: drop it, register the system fonts recursively.
    xml = xml.replace(' font-directory="fonts"', '')
    if not mapnik.FontEngine.register_fonts(FONT_DIR, True):
        raise RuntimeError(f'no fonts registered from {FONT_DIR}')
    for face in FONTS_NOT_INSTALLED:
        xml = xml.replace(f'<Font face-name="{face}" />', '')
    xml = xml.replace('file="patterns/', f'file="{PATTERN_DIR}/')
    m = mapnik.Map(META * TILE, META * TILE)
    mapnik.load_map_from_string(m, xml, True, STYLE_DIR)   # strict: any other style error stops here
    m.buffer_size = BUFFER
    return m


_map = None   # one loaded style per worker process (loading takes ~12 s)


def worker_init():
    global _map
    _map = load_style()


def render(job):
    """Draw one metatile and write its missing tiles; returns how many were written."""
    out, z, mx, my, size = job
    todo = [(x, y) for x in range(mx, mx + size) for y in range(my, my + size)
            if not os.path.exists(f'{out}/{z}/{x}/{y}.png')]
    if not todo:
        return 0
    px = size * TILE
    _map.resize(px, px)
    _map.buffer_size = BUFFER
    t = 2 * HALF / 2 ** z   # tile edge in metres at zoom z
    minx = -HALF + mx * t
    maxy = HALF - my * t
    _map.zoom_to_box(mapnik.Box2d(minx, maxy - size * t, minx + size * t, maxy))
    im = mapnik.Image(px, px)
    mapnik.render(_map, im)
    for x, y in todo:
        os.makedirs(f'{out}/{z}/{x}', exist_ok=True)
        tmp = f'{out}/{z}/{x}/{y}.png.tmp'
        # png256: 8-bit palette PNG, a fraction of the size of 32-bit PNG for map images
        im.view((x - mx) * TILE, (y - my) * TILE, TILE, TILE).save(tmp, 'png256')
        os.replace(tmp, f'{out}/{z}/{x}/{y}.png')   # a .png exists only once it is complete
    return len(todo)


def main(argv):
    procs = os.cpu_count()   # all cores by default: rendering is CPU-bound; --procs N for fewer
    if '--procs' in argv:
        i = argv.index('--procs')
        procs = int(argv[i + 1])
        del argv[i:i + 2]
    if len(argv) != 8:
        sys.exit(__doc__)
    out = os.path.expanduser(argv[1])
    west, south, east, north = (float(v) for v in argv[2:6])
    zmin, zmax = int(argv[6]), int(argv[7])

    load_style()   # once here, so a style error stops the run instead of failing in every worker
    jobs = [(out, *m) for m in metatiles(west, south, east, north, zmin, zmax)]
    print(f'{len(jobs)} metatiles (up to {sum(j[4] ** 2 for j in jobs)} tiles), zoom {zmin}-{zmax}, '
          f'{procs} processes, into {out}', flush=True)
    t0 = time.time()
    written = 0
    with multiprocessing.Pool(procs, worker_init) as pool:
        for i, n in enumerate(pool.imap_unordered(render, jobs), 1):
            written += n
            if i % max(1, len(jobs) // 20) == 0 or i == len(jobs):   # about every 5 %
                print(f'  {i}/{len(jobs)} metatiles, {written} tiles written, '
                      f'{time.time() - t0:.0f} s', flush=True)
    print(f'done: {written} tiles in {time.time() - t0:.0f} s', flush=True)


if __name__ == '__main__':
    main(sys.argv)
