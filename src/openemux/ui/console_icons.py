"""The console artwork the sidebar, the dropdowns and the settings all show.

One console id maps to one icon everywhere in the UI: the sidebar row, the
console dropdown in the scan/sync/import prompts, and six rows in the
preferences dialog. That factory lived on `OpenEmuxWindow`, so the
preferences dialog reached back into the window for a picture (issue #237).

The texture cache is module-level on purpose. Dropdown list factories rebuild
their rows on every scroll frame, so the PNG decode has to happen once per
console for the life of the process -- reading and decoding it per bind made
those lists stutter badly.
"""

import logging
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk

from openemux.core.systems import get_icon_name
from openemux.ui.icons import STATISTICS_ICON, TROPHY_ICON
from openemux.ui.scopes import (
    ALL_CONSOLES_ID, FAVORITES_ID, HIDDEN_ID, RECENT_ID, SAVE_STATES_ID, SCREENSHOTS_ID, STATISTICS_ID, TROPHIES_ID,
    is_collection_scope,
)

logger = logging.getLogger(__name__)

#: The slot of a console icon in a row (sidebar, preferences, dropdowns): the
#: art was authored for 16 points, the same as the symbolic icons beside it,
#: so the 16-px PNG lands 1:1 at scale 1 and the 32-px one at scale 2 (issue 966).
CONSOLE_ICON_SIZE = 16

#: From this many physical pixels per art pixel up, the art gets the soft grid.
#: Android's ``PixelGrid.kt`` says 4, where its 64 dp shelf icon is 5x to 7x;
#: the desktop's slots are 1x to 4x (Big Picture's shelf at 2x on a 1080p
#: screen, its chips at 1x), so at 4 its grid never showed (issue 1257). Where both
#: apps grid an icon they draw it the same: same seam, same shade.
SOFT_GRID_FROM = 2
#: A seam's colour: its pixel's, this much as bright (same alpha).
SOFT_GRID_SHADE = 0.8

CONSOLE_ICON_FILES = {
    "A2600": "atari_2600__atari2600_library@2x.png",
    "A5200": "atari_5200__atari5200_library@2x.png",
    "A7800": "atari_7800__atari7800_library@2x.png",
    # OpenEmu's cabinet; its @2x is drawn for OpenEmux (ATTRIBUTION.md).
    "ARCADE": "arcade__arcade_library@2x.png",
    "LYNX": "lynx__lynx_library@2x.png",
    "CV": "colecovision__colecovision_library@2x.png",
    "FDS": "nintendo_fds__famicom_library@2x.png",
    "FC": "nintendo_fds__famicom_library@2x.png",
    "GB": "gameboy__gameboy_library@2x.png",
    # OpenEmu has no Game Boy Color icon; this is its Game Boy recoloured to
    # the yellow Pikachu edition, the one the Android app shows (see
    # assets/icons/ATTRIBUTION.md), so the two rows do not look alike.
    "GBC": "gameboy_color__gbc_library@2x.png",
    "GBA": "gameboy_advance__gba_library@2x.png",
    "GG": "gamegear__gamegear_library@2x.png",
    "INTV": "intellivision__intellivision_library@2x.png",
    "NGP": "neogeopocket__neogeopocket_library@2x.png",
    "N64": "n64__n64_library@2x.png",
    "NDS": "nds__nds_library@2x.png",
    # OpenEmux's own drawing: OpenEmu has no 3DS icon (see ATTRIBUTION.md).
    "N3DS": "nintendo_3ds__n3ds_library@2x.png",
    "GC": "gamecube__gamecube_library@2x.png",
    # OpenEmux's own drawings: OpenEmu has no Wii or Pokémon Mini icon (see
    # ATTRIBUTION.md).
    "WII": "nintendo_wii__wii_library@2x.png",
    "POKEMINI": "pokemon_mini__pokemini_library@2x.png",
    "O2": "odyssey2__odyssey2_library@2x.png",
    "SG1000": "sg_1000__sg1000_library@2x.png",
    "S32X": "sega_32x__32x_na_library@2x.png",
    "MCD": "sega_cd__segacd_library@2x.png",
    "MD": "genesis__megadrive_library@2x.png",
    "SMS": "segamastersystem__sms_library@2x.png",
    "SATURN": "saturn__saturn_library@2x.png",
    # OpenEmux's own drawing: OpenEmu has no Dreamcast icon (see ATTRIBUTION.md).
    "DC": "dreamcast__dreamcast_library@2x.png",
    "PS": "playstation__psx_library@2x.png",
    # OpenEmux's own drawing: OpenEmu has no PS2 icon (see ATTRIBUTION.md).
    "PS2": "playstation_2__ps2_library@2x.png",
    "PSP": "psp__psp_library@2x.png",
    "SFC": "supernes__snes_usa_library@2x.png",
    "PCE": "pc_engine__pcengine_library@2x.png",
    "PCECD": "pc_engine_cd__pcenginecd_library@2x.png",
    "VECTREX": "vectrex__vectrex_library@2x.png",
    "VB": "virtual_boy__vb_library@2x.png",
    "WS": "wonderswan__wonderswan_library@2x.png",
}


#: console_id -> Gdk.Texture, or None for a console that ships no asset.
#: Misses are cached too, so a console without one does not re-stat per bind.
_TEXTURES = {}


def asset_path(category, filename):
    return Path(__file__).parent / "assets" / "icons" / category / filename


def console_texture(console_id):
    """Load (once) the console's PNG as a texture, or None if it has no asset."""
    if console_id in _TEXTURES:
        return _TEXTURES[console_id]

    candidates = []
    preferred = CONSOLE_ICON_FILES.get(console_id)
    if preferred:
        candidates.append(preferred)
        if preferred.endswith("@2x.png"):
            candidates.append(preferred.replace("@2x.png", ".png"))

    texture = None
    for icon_filename in candidates:
        icon_path = asset_path("systems", icon_filename)
        if not icon_path.exists():
            continue
        try:
            texture = Gdk.Texture.new_from_filename(str(icon_path))
        except GLib.Error as exc:
            logger.info("console icon failed to load: %s (%s)", icon_path, exc)
            continue
        break

    _TEXTURES[console_id] = texture
    return texture


#: console_id -> the 1x (16-px) texture, or None; the chips draw it below 1080p.
_SMALL_TEXTURES = {}


def console_texture_1x(console_id):
    """Load (once) the console's 1x PNG, the art at half the size, or None."""
    if console_id in _SMALL_TEXTURES:
        return _SMALL_TEXTURES[console_id]
    texture = None
    preferred = CONSOLE_ICON_FILES.get(console_id)
    if preferred and preferred.endswith("@2x.png"):
        icon_path = asset_path("systems", preferred.replace("@2x.png", ".png"))
        if icon_path.exists():
            try:
                texture = Gdk.Texture.new_from_filename(str(icon_path))
            except GLib.Error as exc:
                logger.info("console icon failed to load: %s (%s)", icon_path, exc)
    _SMALL_TEXTURES[console_id] = texture
    return texture


#: The glyph of a hand-made playlist, and of a smart one (issue 1170).
PLAYLIST_ICON = "user-bookmarks-symbolic"
SMART_PLAYLIST_ICON = "folder-saved-search-symbolic"
#: Hiding a game, and the page of the hidden ones (issue 1459).
HIDDEN_ICON = "view-conceal-symbolic"


def scope_icon_name(scope_id, smart=False):
    """The symbolic icon of a view that is not a console, or None for a console.

    All, Favorites, Recently played and the playlists: one glyph each, the
    same in the sidebar and Big Picture's chips. ``smart``: the playlist is a
    smart one (issue 1170), which the scope id alone does not say.
    """
    if scope_id == ALL_CONSOLES_ID:
        return "view-grid-symbolic"
    if scope_id == FAVORITES_ID:
        return "starred-symbolic"
    if scope_id == RECENT_ID:
        return "document-open-recent-symbolic"
    if scope_id == SAVE_STATES_ID:
        return "media-floppy-symbolic"
    if scope_id == SCREENSHOTS_ID:
        return "camera-photo-symbolic"
    if scope_id == HIDDEN_ID:
        return HIDDEN_ICON
    if scope_id == STATISTICS_ID:
        return STATISTICS_ICON
    if scope_id == TROPHIES_ID:
        return TROPHY_ICON
    if is_collection_scope(scope_id):
        return SMART_PLAYLIST_ICON if smart else PLAYLIST_ICON
    return None


def console_art_textures(console_id):
    """The console's art at every size it ships (32 px first), or ``[]``."""
    return [t for t in (console_texture(console_id), console_texture_1x(console_id)) if t is not None]


def pixel_icon_geometry(width, height, native, scale=1):
    """Where a ``native``-px pixel-art icon goes in a ``width`` x ``height`` slot.

    ``(x, y, size, nearest)`` in logical pixels: the largest whole multiple of
    ``native`` that fits the slot *in physical pixels* (``scale`` is the
    surface's scale, fractional ones included), nearest-neighbour, so every
    source pixel stays a sharp square (issues 962, 966). A slot smaller than
    the art draws it at the slot's size with the smooth filter instead:
    nearest-neighbour shrinking drops pixel rows unevenly. Centred on whole
    physical pixels.
    """
    scale = max(1, scale)
    physical_width, physical_height = int(width * scale), int(height * scale)
    side = max(0, min(physical_width, physical_height))
    multiple = side // max(1, native)
    nearest = multiple >= 1
    size = multiple * native if nearest else side
    x, y = (physical_width - size) // 2, (physical_height - size) // 2
    if scale == 1:
        return x, y, size, nearest
    return x / scale, y / scale, size / scale, nearest


def pick_pixel_art(width, height, natives, scale=1, grid=False):
    """Which of the art's sizes fills the slot crisply: ``(index, x, y, size, nearest)``.

    The one drawn biggest at a whole multiple wins, the more detailed one on a
    tie: at 1080p the 32-px art at 1x, at 720p the 16-px art at 1x (the 32-px
    one would have to shrink, and blur), at a 48-px slot the 16-px art at 3x.
    Only a slot smaller than every size falls back to the smooth filter, with
    the biggest art.

    ``grid``: on a tie, the art drawn big enough for the soft grid wins over
    a more detailed one that is not -- in Big Picture's 32-px chip, the 16-px
    art at 2x with its grid rather than the 32-px art at 1x (issue 1257).
    """
    def rank(native, size):
        gridded = grid and round(size * max(1, scale) / native) >= SOFT_GRID_FROM
        return size, gridded, native

    best = None
    for index, native in enumerate(natives):
        x, y, size, nearest = pixel_icon_geometry(width, height, native, scale)
        if not nearest:
            continue
        if best is None or rank(native, size) > rank(natives[best[0]], best[3]):
            best = (index, x, y, size, nearest)
    if best is None:
        index = max(range(len(natives)), key=natives.__getitem__)
        best = (index,) + pixel_icon_geometry(width, height, natives[index], scale)
    return best


def soft_grid_seam(cell):
    """The seam of a ``cell``-px art pixel: an eighth of it, at least one pixel."""
    return max(1, (cell + 4) // 8)


#: texture -> {cell: the art blown up with its soft grid}. A shelf card's cell
#: follows the window's size, so only the latest few per art are kept: a
#: resize must not leave a full-size copy behind for every size it went past.
_GRIDDED = {}
_GRIDDED_PER_ART = 2


def soft_grid_texture(texture, cell, grid=True):
    """``texture`` at ``cell`` physical pixels per art pixel, with the soft grid.

    Every opaque pixel gets a seam on its right and bottom edges
    (``soft_grid_seam``), in its own colour at ``SOFT_GRID_SHADE``, alpha kept;
    a transparent one gets nothing, so no grid shows on the background
    (issue 966, the POC's variant D). Drawn 1:1, nearest-neighbour.
    ``grid=False``: the same blow-up with no seam, for an icon that stays
    plain but must still be drawn one texture pixel per screen pixel.
    """
    key = (cell, grid)
    cells = _GRIDDED.setdefault(texture, {})
    gridded = cells.get(key)
    if gridded is not None:
        return gridded
    width, height = texture.get_width(), texture.get_height()
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = downloader.download_bytes()
    pixels = data.get_data()
    seam = soft_grid_seam(cell) if grid else 0
    clear = bytes(4) * cell
    out = bytearray()
    for row in range(height):
        start = row * stride
        cell_row, seam_row = bytearray(), bytearray()
        for col in range(width):
            r, g, b, a = pixels[start + col * 4:start + col * 4 + 4]
            if a == 0:
                cell_row += clear
                seam_row += clear
                continue
            shade = bytes((round(r * SOFT_GRID_SHADE), round(g * SOFT_GRID_SHADE),
                           round(b * SOFT_GRID_SHADE), a))
            cell_row += bytes((r, g, b, a)) * (cell - seam) + shade * seam
            seam_row += shade * cell
        out += cell_row * (cell - seam) + seam_row * seam
    side = width * cell
    gridded = Gdk.MemoryTexture.new(side, height * cell, Gdk.MemoryFormat.R8G8B8A8,
                                    GLib.Bytes.new(bytes(out)), side * 4)
    while len(cells) >= _GRIDDED_PER_ART:
        cells.pop(next(iter(cells)))
    cells[key] = gridded
    return gridded


class ConsolePixelArt(Gtk.Widget):
    """A console's pixel art, crisp at any size: every console icon's renderer.

    ``Gtk.Image`` and ``Gtk.Picture`` scale with a linear filter, which blurs
    the art big and smears it small. This draws it itself, picking among
    ``textures`` (the same art at several sizes) with ``pick_pixel_art`` in
    physical pixels, one texture pixel per screen pixel, and from
    ``SOFT_GRID_FROM`` pixels per art pixel up with the soft grid, blown up
    nearest-neighbour (issues 966, 1257). The slot's size is the
    caller's (``set_size_request`` or the stylesheet).

    ``grid``: the soft grid, from ``SOFT_GRID_FROM``, and the art that carries
    it on a tie (``pick_pixel_art``), for Big Picture's icons. Without it (the
    16-px rows) the icon stays plain at any scale and keeps the detailed art.
    """

    def __init__(self, textures, grid=False):
        super().__init__()
        # A size the console does not ship (``None``) is left out.
        self.textures = [texture for texture in textures if texture is not None]
        self.grid = grid
        self.set_valign(Gtk.Align.CENTER)

    def _device_scale(self):
        """The surface's real scale: ``get_scale_factor`` rounds 1.25 up to 2."""
        native = self.get_native()
        surface = native.get_surface() if native is not None else None
        if surface is not None:
            return surface.get_scale()
        return self.get_scale_factor()

    def do_snapshot(self, snapshot):
        if not self.textures:
            return
        scale = max(1, self._device_scale())
        natives = [max(texture.get_width(), texture.get_height()) for texture in self.textures]
        index, x, y, size, nearest = pick_pixel_art(self.get_width(), self.get_height(), natives, scale, self.grid)
        if size <= 0:
            return
        texture = self.textures[index]
        rect = Graphene.Rect().init(x, y, size, size)
        if not nearest:
            snapshot.append_scaled_texture(texture, Gsk.ScalingFilter.TRILINEAR, rect)
            return
        cell = round(size * scale / natives[index])
        gridded = self.grid and cell >= SOFT_GRID_FROM
        whole = scale == int(scale)
        if gridded or (whole and cell > 1):
            texture = soft_grid_texture(texture, cell, grid=gridded)
        if whole:
            # A texture of the physical size, drawn pixel for pixel:
            # ``append_scaled_texture`` goes through an offscreen at the
            # logical size, which blurred every icon at scale 2 (issue 1257).
            snapshot.append_texture(texture, rect)
        else:
            # At 125 % or 150 % the widget's origin can fall between physical
            # pixels, where ``append_texture`` would blend neighbours: the
            # nearest-neighbour filter keeps the edges hard.
            snapshot.append_scaled_texture(texture, Gsk.ScalingFilter.NEAREST, rect)


def console_icon(console_id, smart=False):
    """A fresh icon for ``console_id``, or for one of the virtual views.

    A console with art gets a ``ConsolePixelArt`` at ``CONSOLE_ICON_SIZE``;
    the virtual views and a console with no art, a symbolic ``Gtk.Image``.

    A widget cannot have two parents, so every caller gets its own -- only the
    texture behind it is shared.
    """
    icon_name = scope_icon_name(console_id, smart=smart)
    if icon_name is not None:
        icon = Gtk.Image.new_from_icon_name(icon_name)
        if console_id == FAVORITES_ID:
            icon.add_css_class("favorites-sidebar-icon")
        return icon

    textures = console_art_textures(console_id)
    if not textures:
        return Gtk.Image.new_from_icon_name(get_icon_name(console_id))
    art = ConsolePixelArt(textures)
    art.set_size_request(CONSOLE_ICON_SIZE, CONSOLE_ICON_SIZE)
    return art
